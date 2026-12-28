import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, QUI)
import aggiorna  # noqa: E402
import db  # noqa: E402
import fonti  # noqa: E402
import ia  # noqa: E402
import server  # noqa: E402
import sicurezza  # noqa: E402
import task as taskcli  # noqa: E402

CFG = {"ia": {"tipo": "cli", "comando": ["finta"]}, "mail": {"attivo": True, "inviate": False}, "teams": {"attivo": True},
       "lotto": 10, "testo_max": 3000, "giorni_contesti_chiusi": 30, "giorni_archivio": 60}


class IAFinta:
    """Risponde al passo 'assegna' con `decisioni` e al passo 'prompt' riscrivendo ogni chiave."""
    def __init__(self, decisioni, errore=False):
        self.decisioni, self.errore, self.chiamate = decisioni, errore, []

    def __call__(self, cfg, prompt):
        self.chiamate.append(prompt)
        if self.errore:
            raise RuntimeError("IA giu'")
        if "CONTESTI DA AGGIORNARE" in prompt:
            blocchi = json.loads(prompt.split("CONTESTI DA AGGIORNARE:")[1])
            return "Ecco:\n```json\n" + json.dumps({"contesti": [
                {"chiave": b["chiave"], "cliente": "ClienteA", "titolo": "Titolo " + b["chiave"],
                 "prompt": (b["prompt_attuale"] + " | " if b["prompt_attuale"] else "") +
                 "+".join(e["oggetto"] for e in b["elementi_nuovi"])} for b in blocchi]}) + "\n```"
        return json.dumps({"elementi": [{"n": n, "azione": a, "contesto": c} for n, (a, c) in
                                        enumerate(self.decisioni)]})


def mail(i, oggetto, allegati=()):
    return {"fonte": "mail", "rif": "M%d" % i, "data": "2026-12-2%d 10:00" % (i % 10),
            "data_iso": "2026-12-2%dT10:00:00" % (i % 10), "mittente": "Cliente", "email": "x@clientea.example",
            "oggetto": oggetto, "testo": "corpo", "link": "", "allegati": list(allegati)}


def giro_finto(cartella, cfg, estrai_m=None, estrai_t=None, estrai_i=None, **k):
    """Il giro con le fonti vere, ma con gli script di lettura sostituiti."""
    with mock.patch.multiple(fonti, estrai_mail=estrai_m or (lambda *a: []), estrai_inviate=estrai_i or (lambda *a: []),
                             estrai_teams=estrai_t or (lambda *a: ("2026-12-21T12:00:00", [], []))):
        return aggiorna.giro(cartella, cfg, **k)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for f in ("prompt_assegna.md", "prompt_contesto.md", "prompt_segnali.md", "prompt_valuta.md", "index.html"):
            shutil.copy(os.path.join(QUI, "web" if f.endswith(".html") else "", f), self.dir)
        self.db = os.path.join(self.dir, "task.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def giro(self, elementi, ia_finta, teams=None, valutatori=()):
        return giro_finto(self.dir, CFG, estrai_m=lambda *a: list(elementi),
                             estrai_t=lambda *a: ("2026-12-21T12:00:00", list(teams or []), []),
                             esegui=ia_finta, dbpath=self.db, valutatori=list(valutatori))

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            taskcli.main(list(argv), cartella=self.dir, dbpath=self.db)
        return out.getvalue()


class TestIA(unittest.TestCase):
    def test_estrai_json_con_testo_e_blocco(self):
        self.assertEqual(ia.estrai_json('bla ```json\n{"a": [1]}\n``` fine'), {"a": [1]})
        self.assertEqual(ia.estrai_json('prima {"a": 1} dopo {"b": 2}'), {"a": 1})

    def test_estrai_json_assente(self):
        with self.assertRaises(ValueError):
            ia.estrai_json("niente qui")

    def test_secondo_tentativo(self):
        risposte = iter(["non json", '{"ok": true}'])
        r = ia.chiedi("p", lambda d: d["ok"], {"tipo": "cli"}, lambda c, p: next(risposte))
        self.assertTrue(r)

    def test_involucro_claude(self):
        class R:
            returncode, stderr = 0, ""
            stdout = json.dumps({"type": "result", "result": 'ok {"x": 1}', "is_error": False})
        orig = ia.subprocess.run
        ia.subprocess.run = lambda *a, **k: R()
        try:
            self.assertEqual(ia.estrai_json(ia._cli({"comando": ["claude"]}, "p")), {"x": 1})
        finally:
            ia.subprocess.run = orig


class TestGiro(Base):
    def test_raggruppa_mail_con_oggetti_diversi(self):
        st = self.giro([mail(1, "CR 12 errore"), mail(2, "Re: problema stampa"), mail(3, "newsletter")],
                       IAFinta([("nuovo", "N1"), ("nuovo", "N1"), ("scarta", "")]))
        self.assertEqual((st["nuovi"], st["scartati"]), (1, 1))
        with db.apri(self.db) as con:
            ctx = db.lista(con, "tutti")
            self.assertEqual(len(ctx), 1)
            self.assertEqual(ctx[0]["n_elementi"], 2)
            self.assertEqual(db.visti(con, ["M1", "M2", "M3"]), {"M1", "M2", "M3"})

    def test_aggancio_a_contesto_esistente_e_riapertura(self):
        self.giro([mail(1, "CR 12")], IAFinta([("nuovo", "N1")]))
        with db.apri(self.db) as con:
            cod = db.lista(con, "tutti")[0]["codice"]
            db.imposta_completato(con, cod, True)
        st = self.giro([mail(2, "altro oggetto stessa CR")], IAFinta([("esistente", cod)]))
        self.assertEqual((st["aggiornati"], st["riaperti"], st["nuovi"]), (1, 1, 0))
        with db.apri(self.db) as con:
            c = db.contesto(con, cod)
            self.assertEqual(c["stato"], "aperto")
            self.assertIn("CR 12 | altro oggetto", c["prompt"])

    def test_codice_inventato_diventa_nuovo(self):
        st = self.giro([mail(1, "x")], IAFinta([("esistente", "zzzzzz")]))
        self.assertEqual(st["nuovi"], 1)

    def test_errore_ia_non_scrive_e_non_avanza(self):
        with self.assertRaises(RuntimeError):
            self.giro([mail(1, "x")], IAFinta([], errore=True))
        with db.apri(self.db) as con:
            self.assertEqual(db.lista(con, "tutti"), [])
            self.assertEqual(db.visti(con, ["M1"]), set())
            self.assertEqual(db.leggi_stato(con, "ultimo_mail"), "")

    def test_dedup_e_nessuna_chiamata_senza_novita(self):
        f = IAFinta([("nuovo", "N1")])
        self.giro([mail(1, "x")], f)
        n = len(f.chiamate)
        self.giro([mail(1, "x")], f)
        self.assertEqual(len(f.chiamate), n)

    def test_case_sap_esclusi_senza_ia(self):
        f = IAFinta([])
        e = mail(1, "Case 123456/2026 aggiornato")
        self.giro([e], f)
        self.assertEqual(f.chiamate, [])

    def test_teams_e_allegati(self):
        img = os.path.join(self.dir, "tmp_img.png")
        with open(img, "wb") as fh:
            fh.write(b"\x89PNG")
        t = dict(mail(5, "Chat con Mario", [img]), fonte="teams", rif="teams:19:x:1")
        self.giro([], IAFinta([("nuovo", "N1")]), teams=[t])
        with db.apri(self.db) as con:
            cod = db.lista(con, "tutti")[0]["codice"]
            el = db.elementi(con, cod)
            self.assertEqual(el[0]["fonte"], "teams")
            f = os.path.join(self.dir, el[0]["allegati"][0]["file"])
            self.assertTrue(os.path.exists(f))
            self.assertEqual(db.leggi_stato(con, "ultimo_teams"), "2026-12-21T12:00:00")

    def test_teams_in_errore_non_ferma_le_mail(self):
        def rotto(*a):
            raise RuntimeError("Teams giu'")
        giro_finto(self.dir, CFG, estrai_m=lambda *a: [mail(1, "x")], estrai_t=rotto,
                      esegui=IAFinta([("nuovo", "N1")]), dbpath=self.db, valutatori=[])
        with db.apri(self.db) as con:
            self.assertEqual(len(db.lista(con, "tutti")), 1)
            self.assertEqual(db.leggi_stato(con, "ultimo_teams"), "")


class ValutatoreFinto:
    nome = "finto"

    def __init__(self, sospetti):
        self.sospetti, self.visti = sospetti, []

    def valuta(self, elementi):
        self.visti.append([e["oggetto"] for e in elementi])
        return {i: ["dominio strano"] for i, e in enumerate(elementi) if e["oggetto"] in self.sospetti}


class TestSicurezza(Base):
    def test_link_disattivati_e_safelinks(self):
        t = sicurezza.disattiva("vedi https://evil.example.com/x?a=1 e http://a.b/")
        self.assertEqual(t, "vedi hxxps://evil[.]example[.]com/x?a=1 e hxxp://a[.]b/")
        sl = "https://eur01.safelinks.protection.outlook.com/?url=https%3A%2F%2Fphish.xyz%2Flogin&data=1"
        self.assertEqual(sicurezza.dominio(sl), "phish.xyz")
        self.assertEqual(sicurezza.link_di("a " + sl + "."), ["https://phish.xyz/login"])

    def test_sospetta_in_quarantena_le_altre_con_link_disattivati(self):
        img = os.path.join(self.dir, "img.png")
        with open(img, "wb") as fh:
            fh.write(b"\x89PNG")
        m1 = dict(mail(1, "Fattura scaduta", [img]), testo="paga su https://pay.strano.xyz/f")
        m2 = dict(mail(2, "CR 12"), testo="specifiche su https://clientea.example/doc")
        f = IAFinta([("nuovo", "N1")])
        st = self.giro([m1, m2], f, valutatori=[ValutatoreFinto({"Fattura scaduta"})])
        self.assertEqual(st["nuovi"], 1)
        self.assertNotIn("strano", "".join(f.chiamate))           # la sospetta non arriva all'IA
        self.assertFalse(os.path.exists(img))
        with db.apri(self.db) as con:
            q = db.quarantena(con)
            self.assertEqual([x["oggetto"] for x in q], ["Fattura scaduta"])
            self.assertEqual(q[0]["motivi"], ["finto: dominio strano"])
            self.assertIn("hxxps://pay[.]strano[.]xyz/f", q[0]["testo"])
            self.assertEqual(db.visti(con, ["M1"]), {"M1"})
            el = db.elementi(con, db.lista(con, "tutti")[0]["codice"])
            self.assertEqual(el[0]["testo"], "specifiche su hxxps://clientea[.]example/doc")

    def test_teams_valutato_e_con_i_link_disattivati(self):
        def chat(i, testo):
            return dict(mail(i, "Chat %d" % i, []), fonte="teams", rif="teams:%d" % i, email="", testo=testo,
                        messaggi=[{"data": "2026-12-25 10:00", "testo": t, "allegati": []} for t in testo.split("\n")])
        v, f = ValutatoreFinto({"Chat 6"}), IAFinta([("nuovo", "N1")])
        self.giro([], f, teams=[chat(5, "ciao\nhttps://x.y/"), chat(6, "https://pay.strano.xyz/")], valutatori=[v])
        self.assertEqual(v.visti, [["Chat 5", "Chat 6"]])
        self.assertNotIn("https://x.y", "".join(f.chiamate))        # neanche nei singoli messaggi
        with db.apri(self.db) as con:
            self.assertEqual([x["oggetto"] for x in db.quarantena(con)], ["Chat 6"])
            self.assertIn("hxxps://x[.]y/", db.elementi(con, db.lista(con, "tutti")[0]["codice"])[0]["testo"])

    def test_chat_giudicata_dall_ia_solo_con_link_non_fidati(self):
        v = sicurezza.ValutatoreIA({"tipo": "ia"}, dict(CFG, utente={"email": "io@acme.it"}), self.dir)
        chat = dict(mail(1, "Chat"), fonte="teams", email="")
        for testo, atteso in (("ciao", False), ("https://x.sharepoint.com/a", False), ("https://strano.xyz/a", True)):
            self.assertEqual(v.da_valutare(dict(chat, testo=testo)), atteso, testo)
        self.assertTrue(v.da_valutare(dict(mail(1, "x"), email="", testo="ciao")))      # una mail senza mittente si', sempre

    def test_valutatore_in_errore_non_scrive(self):
        class Rotto:
            nome = "rotto"

            def valuta(self, el):
                raise RuntimeError("IA giu'")
        with self.assertRaises(RuntimeError):
            self.giro([mail(1, "x")], IAFinta([("nuovo", "N1")]), valutatori=[Rotto()])
        with db.apri(self.db) as con:
            self.assertEqual((db.lista(con, "tutti"), db.visti(con, ["M1"])), ([], set()))

    def test_valutatore_ia(self):
        shutil.copy(os.path.join(QUI, "prompt_sicurezza.md"), self.dir)
        cfg = dict(CFG, utente={"email": "io@acme.it"})
        prompts = []

        def esegui(c, p):
            prompts.append(p)
            el = json.loads(p.split("MAIL:")[1])
            return json.dumps({"elementi": [{"n": e["n"], "sospetto": "xyz" in e["dominio_mittente"],
                                             "motivi": ["dominio .xyz"]} for e in el]})
        v = sicurezza.ValutatoreIA({"tipo": "ia"}, cfg, self.dir, esegui)
        interno = dict(mail(1, "interna"), email="collega@acme.it",
                       testo="https://acmespa.sharepoint.com/x")
        self.assertEqual(v.valuta([interno]), {})                  # tutto fidato: nessuna chiamata
        self.assertEqual(prompts, [])
        strana = dict(mail(2, "Microsoft 365"), email="admin@m1crosoft-support.xyz",
                      testo="accedi https://login.m1crosoft-support.xyz/a")
        self.assertEqual(v.valuta([interno, strana]), {1: ["dominio .xyz"]})
        self.assertIn("hxxps://login[.]m1crosoft-support[.]xyz/a", prompts[0])
        self.assertNotIn("https://login.m1crosoft", prompts[0])
        self.assertNotIn('"n": 0', prompts[0].split("MAIL:")[1])

    def test_cli_quarantena(self):
        with db.apri(self.db) as con:
            db.metti_in_quarantena(con, dict(mail(1, "Phish"), motivi=["ia: dominio strano"]))
        out = self.cli("quarantena")
        self.assertIn("Phish", out)
        self.assertIn("ia: dominio strano", out)
        self.assertIn("Eliminato", self.cli("quarantena", "--elimina", "1"))
        with db.apri(self.db) as con:
            self.assertEqual(db.quarantena(con), [])


class TestComandi(Base):
    def prepara(self):
        self.giro([mail(1, "CR 12"), mail(2, "CR 13")], IAFinta([("nuovo", "N1"), ("nuovo", "N2")]))
        with db.apri(self.db) as con:
            return sorted(r["codice"] for r in db.lista(con, "tutti"))

    def test_completa_nota_riapri(self):
        a, _ = self.prepara()
        self.cli("completa", a, "--note", "fatto")
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, a)["stato"], "completato")
            self.assertIn("fatto", db.contesto(con, a)["note"])
        self.cli("riapri", a)
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, a)["stato"], "aperto")

    def test_unisci_e_sposta(self):
        a, b = self.prepara()
        self.cli("unisci", a, b, "--senza-ia")
        with db.apri(self.db) as con:
            self.assertIsNone(db.contesto(con, a))
            el = db.elementi(con, b)
            self.assertEqual(len(el), 2)
            c = db.nuovo_contesto(con, "seme", titolo="altro")["codice"]
        self.cli("sposta", str(el[0]["id"]), c, "--senza-ia")
        with db.apri(self.db) as con:
            self.assertEqual(len(db.elementi(con, c)), 1)

    def test_aggiungi_manuale(self):
        out = self.cli("aggiungi", "--task", "Controllare coda PRD", "--cliente", "ClienteA")
        self.assertIn("Aggiunto", out)
        with db.apri(self.db) as con:
            self.assertEqual(db.lista(con)[0]["cliente"], "ClienteA")

    def test_rif_ambiguo(self):
        self.prepara()
        with self.assertRaises(SystemExit) as e:
            self.cli("mostra", "Titolo")
        self.assertIn("indica il codice", str(e.exception))


class TestArchivio(Base):
    def test_elimina_oltre_60_giorni_con_foto_senza_copia(self):
        with db.apri(self.db) as con:
            c = db.nuovo_contesto(con, "s1", titolo="vecchio")["codice"]
            img = os.path.join(self.dir, "f.png")
            open(img, "wb").write(b"x")
            db.aggiungi_elemento(con, c, {"fonte": "mail", "rif": "r1", "data": "2026-09-01 10:00",
                                          "allegati": [img]}, self.dir)
            db.imposta_completato(con, c, True, "2026-09-01")
            n = db.nuovo_contesto(con, "s2", titolo="recente")["codice"]
            db.imposta_completato(con, n, True, "2026-12-01")
            os.makedirs(os.path.join(self.dir, "sessioni", c))
            self.assertEqual(db.elimina_vecchi(con, "2026-12-21", 60, self.dir), 1)
            self.assertIsNone(db.contesto(con, c))
            self.assertIsNotNone(db.contesto(con, n))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "allegati", c)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "sessioni", c)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "archivio")))


class TestServer(Base):
    def setUp(self):
        super().setUp()
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", titolo="t")["codice"]
            img = os.path.join(self.dir, "f.png")
            open(img, "wb").write(b"PNG")
            db.aggiungi_elemento(con, self.cod, {"fonte": "mail", "rif": "r", "data": "2026-12-21 10:00",
                                                 "allegati": [img]}, self.dir)
        self.srv = server.crea_server(self.db, 0, self.dir)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def get(self, p):
        return urllib.request.urlopen(self.url + p).read()

    def test_lista_dettaglio_allegato_completa(self):
        self.assertEqual(len(json.loads(self.get("/api/contesti"))), 1)
        det = json.loads(self.get("/api/contesti/" + self.cod))
        self.assertEqual(self.get("/" + det["elementi"][0]["allegati"][0]["file"]), b"PNG")
        req = urllib.request.Request(self.url + "/api/contesti", method="POST",
                                     data=json.dumps({"codice": self.cod, "completato": True}).encode())
        self.assertEqual(json.loads(urllib.request.urlopen(req).read())["stato"], "completato")

    def test_tema_predefinito_dal_config(self):
        def base(cfg=None):
            if cfg is not None:
                with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
                    f.write(cfg)
            return self.get("/").decode("utf-8").split('data-base="')[1].split('"')[0]
        self.assertEqual(base(), "sistema")                                  # senza config
        self.assertEqual(base('{"utente": {"tema": "scuro"}}'), "scuro")
        self.assertEqual(base('{"utente": {"tema": "<x>"}}'), "sistema")     # valore non previsto
        self.assertEqual(base("{rotto"), "sistema")

    def test_path_traversal(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/allegati/..%2F..%2Ftask.db")

    def test_bind_localhost(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")




def inviata(i, oggetto, testo="ok"):
    return dict(mail(i, oggetto), fonte="mail-inviata", rif="S%d" % i, email="", testo=testo)


class TestChatDivise(Base):
    """Una chat Teams con piu' argomenti: ogni messaggio va nel suo contesto."""
    def chat(self, n, *testi, foto=()):
        msgs = [{"data": "2026-12-23 08:%02d" % (10 * n + k), "testo": "[23/12 08:%02d] Rossi: %s" % (10 * n + k, t),
                 "allegati": [f for i, f in foto if i == k]} for k, t in enumerate(testi)]
        return {"fonte": "teams", "rif": "teams:19:abc@x:%d" % n, "data": msgs[0]["data"],
                "data_iso": "2026-12-23T08:%02d:00" % (10 * n + 9), "mittente": "Rossi", "email": "",
                "oggetto": "Chat con Rossi", "testo": "\n".join(m["testo"] for m in msgs), "messaggi": msgs,
                "link": "", "allegati": [f for _, f in foto]}

    def foto(self, nome):
        p = os.path.join(self.dir, "tmp", nome)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x")
        return p

    @staticmethod
    def risposta(*righe):
        finta = IAFinta([])

        def esegui(cfg, prompt):
            if "CONTESTI DA AGGIORNARE" in prompt:
                return finta(cfg, prompt)
            finta.chiamate.append(prompt)
            return json.dumps({"elementi": [dict(zip(("n", "azione", "contesto", "messaggi"), r)) for r in righe]})
        esegui.chiamate = finta.chiamate
        return esegui

    def per_titolo(self):
        with db.apri(self.db) as con:
            return {c["titolo"]: db.elementi(con, c["codice"]) for c in db.lista(con)}

    def test_messaggi_e_immagini_vanno_nel_loro_contesto(self):
        e = self.chat(1, "prezzo", "report", "totali", foto=[(0, self.foto("a.png")), (2, self.foto("b.png"))])
        self.giro([], self.risposta((0, "nuovo", "N1", [1]), (0, "nuovo", "N2", [2, 3])), teams=[e])
        c = self.per_titolo()
        self.assertEqual([x["testo"] for x in c["Titolo N1"]], ["[23/12 08:10] Rossi: prezzo"])
        self.assertEqual([x["testo"] for x in c["Titolo N2"]], ["[23/12 08:11] Rossi: report\n[23/12 08:12] Rossi: totali"])
        self.assertEqual([[a["nome"] for a in c[t][0]["allegati"]] for t in ("Titolo N1", "Titolo N2")], [["a.png"], ["b.png"]])
        self.assertEqual(c["Titolo N2"][0]["data"], "2026-12-23 08:11")

    def test_messaggio_dimenticato_segue_il_precedente(self):
        self.giro([], self.risposta((0, "nuovo", "N1", [1]), (0, "nuovo", "N2", [3])),
                  teams=[self.chat(1, "uno", "due", "tre")])
        self.assertIn("due", self.per_titolo()["Titolo N1"][0]["testo"])

    def test_messaggio_in_due_contesti_porta_l_immagine_in_entrambi(self):
        e = self.chat(1, "tutti e due", "report", foto=[(0, self.foto("a.png"))])
        self.giro([], self.risposta((0, "nuovo", "N1", [1]), (0, "nuovo", "N2", [1, 2])), teams=[e])
        for els in self.per_titolo().values():
            self.assertEqual(len(els[0]["allegati"]), 1)
            self.assertTrue(os.path.exists(os.path.join(self.dir, els[0]["allegati"][0]["file"])))

    def test_parte_scartata(self):
        e = self.chat(1, "auguri", "report", foto=[(0, self.foto("a.png"))])
        st = self.giro([], self.risposta((0, "scarta", "", [1]), (0, "nuovo", "N1", [2])), teams=[e])
        self.assertEqual((st["scartati"], st["nuovi"]), (1, 1))
        self.assertFalse(os.path.exists(e["allegati"][0]))
        self.assertNotIn("auguri", self.per_titolo()["Titolo N1"][0]["testo"])

    def test_divisa_senza_messaggi_non_scrive(self):
        with self.assertRaises(ValueError):
            self.giro([], self.risposta((0, "nuovo", "N1"), (0, "nuovo", "N2")), teams=[self.chat(1, "a", "b")])
        self.assertEqual(self.per_titolo(), {})

    def test_non_si_rilegge_al_giro_dopo(self):
        e = self.chat(1, "a", "b")
        self.giro([], self.risposta((0, "nuovo", "N1", [1]), (0, "nuovo", "N2", [2])), teams=[e])
        st = self.giro([], IAFinta([], errore=True), teams=[e])
        self.assertEqual(st["nuovi"], 0)

    def test_l_ia_vede_i_blocchi_precedenti_della_stessa_chat(self):
        self.giro([], self.risposta((0, "nuovo", "N1")), teams=[self.chat(1, "vorrei i totali")])
        ia2 = self.risposta((0, "nuovo", "N2"))
        self.giro([], ia2, teams=[self.chat(2, "non capisco dove")])
        self.assertIn('"precedenti"', ia2.chiamate[0].split("ELEMENTI:\n")[1])
        self.assertIn("vorrei i totali", ia2.chiamate[0])

    def test_l_ia_che_assegna_vede_le_note_recenti(self):
        self.giro([mail(1, "prezzo")], IAFinta([("nuovo", "N1")]))
        with db.apri(self.db) as con:
            cod = db.lista(con)[0]["codice"]
            db.aggiorna_contesto(con, cod, note="VECCHIA " + "x" * 5000 + " netto doppio con le partite")
        ia2 = self.risposta((0, "esistente", cod))
        self.giro([], ia2, teams=[self.chat(2, "il sistema raddoppia")])
        contesti = ia2.chiamate[0].split("CONTESTI:\n")[-1].split("\n\nELEMENTI:")[0]
        self.assertIn("netto doppio con le partite", contesti)
        self.assertNotIn("VECCHIA", contesti)

    def test_sposta_un_elemento_intero_ripulisce_il_contesto_di_partenza(self):
        self.giro([mail(1, "report"), mail(2, "fattura")], IAFinta([("nuovo", "N1"), ("nuovo", "N2")]))
        with db.apri(self.db) as con:
            cod = {c["titolo"]: c["codice"] for c in db.lista(con)}
            eid = str(db.elementi(con, cod["Titolo N1"])[0]["id"])
        chiamate, vera = [], taskcli._rigenera
        taskcli._rigenera = lambda con, c, els, cfg, cartella: chiamate.append((c, els[0]["fonte"]))
        config, ia.config = ia.config, lambda cartella: CFG
        try:
            self.cli("sposta", eid, cod["Titolo N2"])
        finally:
            taskcli._rigenera, ia.config = vera, config
        self.assertEqual(chiamate, [(cod["Titolo N2"], "mail"), (cod["Titolo N1"], "messaggi spostati")])

    def test_sposta_da_un_ora_in_poi(self):
        e = self.chat(1, "prezzo [immagine]", "report", "totali [immagine]", foto=[(0, self.foto("a.png")), (2, self.foto("b.png"))])
        self.giro([mail(1, "altro")], self.risposta((0, "nuovo", "N1"), (1, "nuovo", "N2")), teams=[e])
        with db.apri(self.db) as con:
            cod = {c["titolo"]: c["codice"] for c in db.lista(con)}
        da, a = next(t for t, els in self.per_titolo().items() if els[0]["fonte"] == "teams"), None
        a = next(t for t in cod if t != da)
        eid = str(self.per_titolo()[da][0]["id"])
        with self.assertRaises(SystemExit):
            self.cli("sposta", eid, cod[a], "--da", "07:00", "--senza-ia")
        self.cli("sposta", eid, cod[a], "--da", "08:11", "--senza-ia")
        c = self.per_titolo()
        self.assertEqual(c[da][0]["testo"], "[23/12 08:10] Rossi: prezzo [immagine]")
        nuovo = next(x for x in c[a] if x["fonte"] == "teams")
        self.assertEqual((nuovo["data"], len(nuovo["allegati"])), ("2026-12-23 08:11", 1))
        self.assertIn("b.png", nuovo["allegati"][0]["file"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, nuovo["allegati"][0]["file"])))


class TestInviate(Base):
    CFG = dict(CFG, mail={"attivo": True, "inviate": True})

    def setUp(self):
        super().setUp()
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", "ClienteA", "Titolo", "prompt")["codice"]

    def giro_i(self, inviate, ia_finta, ricevute=()):
        def estrai(cartella, da, *a):
            self.da = da
            if isinstance(inviate, Exception):
                raise inviate
            return list(inviate)
        return giro_finto(self.dir, self.CFG, estrai_m=lambda *a: list(ricevute),
                             estrai_t=lambda *a: ("2026-12-21T12:00:00", [], []), estrai_i=estrai,
                             esegui=ia_finta, dbpath=self.db, valutatori=[])

    def contesti(self):
        with db.apri(self.db) as con:
            return db.lista(con, "tutti")

    def test_si_aggancia_al_contesto_con_i_link_disattivati(self):
        self.giro_i([inviata(1, "R: x", "vedi https://clientea.example/doc")], IAFinta([("esistente", self.cod)]))
        with db.apri(self.db) as con:
            el = db.elementi(con, self.cod)
            self.assertEqual(db.leggi_stato(con, "ultimo_inviate"), "2026-12-21T10:00:00")
        self.assertEqual((el[0]["fonte"], el[0]["testo"]), ("mail-inviata", "vedi hxxps://clientea[.]example/doc"))

    def test_da_sola_non_apre_contesti(self):
        st = self.giro_i([inviata(1, "auguri")], IAFinta([("nuovo", "N1")]))
        self.assertEqual((st["nuovi"], st["scartati"]), (0, 1))
        self.assertEqual(len(self.contesti()), 1)

    def test_segue_la_mail_ricevuta_che_apre_il_contesto(self):
        self.giro_i([inviata(2, "R: y")], IAFinta([("nuovo", "N1"), ("nuovo", "N1")]), [mail(1, "y")])
        self.assertEqual(sorted(r["n_elementi"] for r in self.contesti()), [0, 2])

    def test_non_riapre_un_contesto_chiuso(self):
        with db.apri(self.db) as con:
            db.imposta_completato(con, self.cod, True)
        st = self.giro_i([inviata(1, "R: x")], IAFinta([("esistente", self.cod)]))
        self.assertEqual(st["riaperti"], 0)
        self.assertEqual((self.contesti()[0]["stato"], self.contesti()[0]["n_elementi"]), ("completato", 1))

    def test_in_errore_non_ferma_le_ricevute(self):
        self.giro_i(RuntimeError("giu'"), IAFinta([("esistente", self.cod)]), [mail(1, "x")])
        self.assertEqual(self.contesti()[0]["n_elementi"], 1)

    def test_riparte_con_due_ore_di_margine_senza_doppioni(self):
        self.giro_i([inviata(1, "R: x")], IAFinta([("esistente", self.cod)]))
        finta = IAFinta([])
        self.giro_i([inviata(1, "R: x")], finta)
        self.assertEqual(self.da, "2026-12-21T08:00:00")
        self.assertEqual(finta.chiamate, [])

    def test_toglie_la_conversazione_citata(self):
        for t in ("Mia risposta\n\nDa: Marco <m@x.it>\nInviato: ieri\nvecchio",
                  "Mia risposta\r\n\r\nFrom: Marco\r\nSent: ieri\r\nvecchio",
                  "Mia risposta\n-----Messaggio originale-----\nvecchio"):
            self.assertEqual(fonti.senza_citazione(t), "Mia risposta")
        self.assertEqual(fonti.senza_citazione("Leggo da: qui"), "Leggo da: qui")
        inoltro = "Da: Marco\nInviato: ieri\ntesto"
        self.assertEqual(fonti.senza_citazione(inoltro), inoltro)


class TestAggiornaOra(Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump(CFG, f)

    def esito(self):
        return aggiorna.stato_giro(self.dir)

    def test_esito_registrato(self):
        self.assertEqual(self.esito(), {"in_corso": False, "fine": "", "ok": True, "testo": ""})
        self.assertEqual(aggiorna.main(self.dir, lambda **k: {"scartati": 4, "nuovi": 1, "aggiornati": 2, "riaperti": 0}), 0)
        self.assertEqual((self.esito()["ok"], self.esito()["testo"]), (True, "1 nuovo, 2 aggiornati"))
        aggiorna.main(self.dir, lambda **k: {"scartati": 4, "nuovi": 0, "aggiornati": 0, "riaperti": 0})
        self.assertEqual(self.esito()["testo"], "nessuna novità")

    def test_errore_registrato(self):
        def rotto(**k):
            raise RuntimeError("Outlook giu'")
        self.assertEqual(aggiorna.main(self.dir, rotto), 1)
        self.assertFalse(self.esito()["ok"])
        self.assertFalse(self.esito()["in_corso"])

    def test_due_giri_insieme_no(self):
        fatti = []

        def lungo(**k):
            self.assertTrue(self.esito()["in_corso"])
            fatti.append(aggiorna.main(self.dir, lambda **k: fatti.append("doppio"), attesa=0))
            return {"scartati": 0, "nuovi": 0, "aggiornati": 0, "riaperti": 0}
        aggiorna.main(self.dir, lungo)
        self.assertEqual(fatti, [0])

    def test_tasto_della_pagina(self):
        avvii = []

        class Finto:
            vivo = True

            def poll(self):
                return None if self.vivo else 0
        p = Finto()
        srv = server.crea_server(self.db, 0, self.dir, avvia_giro=lambda: avvii.append(1) or p)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/api/aggiorna" % srv.server_address[1]

        def chiama(metodo):
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, method=metodo)).read())
        try:
            self.assertFalse(chiama("GET")["in_corso"])
            self.assertTrue(chiama("POST")["in_corso"])
            self.assertTrue(chiama("POST")["in_corso"])          # secondo clic: resta un giro solo
            self.assertEqual(len(avvii), 1)
            p.vivo = False
            self.assertFalse(chiama("GET")["in_corso"])
        finally:
            srv.shutdown()
            srv.server_close()


class TestPercorsoDati(Base):
    def setUp(self):
        super().setUp()
        self.dati = os.path.join(self.dir, "locale")
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", "ClienteA", "Titolo", "prompt")["codice"]

    def configura(self):
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"cartella_dati": self.dati}, f)

    def test_senza_configurazione_resta_nella_cartella(self):
        self.assertEqual(db.percorso(self.dir), self.db)
        self.assertIsNone(db.sposta(self.dir))

    def test_spostamento(self):
        self.configura()
        self.assertEqual(db.percorso(self.dir), self.db)            # finche' non e' spostato vale il vecchio
        nuovo = os.path.join(self.dati, "task.db")
        self.assertEqual(db.sposta(self.dir), nuovo)
        self.assertEqual(db.percorso(self.dir), nuovo)
        self.assertFalse(os.path.exists(self.db))
        for p in (nuovo, os.path.join(self.dir, "backup", "task_prima_dello_spostamento.db")):
            with db.apri(p) as con:
                self.assertEqual(db.contesto(con, self.cod)["titolo"], "Titolo")
        self.assertIsNone(db.sposta(self.dir))

    def test_chi_scrive_durante_lo_spostamento_riceve_errore(self):
        self.configura()
        with contextlib.closing(sqlite3.connect(self.db)) as aperta:
            aperta.execute("SELECT * FROM contesti").fetchall()
            db.sposta(self.dir, attesa=0)
            with self.assertRaises(sqlite3.OperationalError):
                aperta.execute("UPDATE contesti SET titolo='perso'")

    def test_errore_a_meta_lascia_tutto_come_prima(self):
        self.configura()
        orig, db.os.replace = os.replace, lambda *a: (_ for _ in ()).throw(OSError("disco"))
        try:
            with self.assertRaises(OSError):
                db.sposta(self.dir)
        finally:
            db.os.replace = orig
        self.assertEqual(db.percorso(self.dir), self.db)
        with db.apri(self.db) as con:
            self.assertTrue(db.contesto(con, self.cod))

    def test_copia_giornaliera_e_db_sparito(self):
        self.configura()
        nuovo = db.sposta(self.dir)
        for g in range(1, 10):
            db.copia_di_riserva(self.dir, "2026-12-%02d" % g)
        copie = sorted(f for f in os.listdir(os.path.join(self.dir, "backup")) if f.startswith("task_copia_"))
        self.assertEqual((len(copie), copie[0], copie[-1]), (7, "task_copia_20261203.db", "task_copia_20261209.db"))
        with db.apri(os.path.join(self.dir, "backup", copie[-1])) as con:
            self.assertTrue(db.contesto(con, self.cod))
        os.remove(nuovo)
        with self.assertRaises(RuntimeError):                       # mai ripartire in silenzio da un archivio vuoto
            db.percorso(self.dir)


class TestDecisioni(Base):
    def setUp(self):
        super().setUp()
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", "ClienteA", "Titolo", "prompt vecchio")["codice"]

    def aggiornamento(self):
        """Arriva una mail sul contesto -> il blocco che l'IA riceve per riscrivere il prompt."""
        finta = IAFinta([("esistente", self.cod)])
        self.giro([mail(1, "novita'")], finta)
        return json.loads(finta.chiamate[-1].split("CONTESTI DA AGGIORNARE:")[1])[0]

    def test_l_ia_riceve_note_e_decisioni(self):
        self.cli("nota", self.cod, "verificato: la vista e' in SM30")
        self.cli("decidi", self.cod, "il numero e' il totale, originale compreso")
        b = self.aggiornamento()
        self.assertIn("verificato: la vista e' in SM30", b["note"])
        self.assertIn("il numero e' il totale, originale compreso", b["decisioni"])

    def test_note_lunghe_tiene_le_piu_recenti(self):
        self.cli("nota", self.cod, "INIZIO" + "x" * 20000 + "FINE")
        note = self.aggiornamento()["note"]
        self.assertLess(len(note), 9000)
        self.assertTrue(note.endswith("FINE"))
        self.assertNotIn("INIZIO", note)

    def test_le_decisioni_restano_dopo_l_aggiornamento(self):
        self.cli("decidi", self.cod, "prima")
        self.cli("decidi", self.cod, "seconda")
        self.aggiornamento()
        with db.apri(self.db) as con:
            c = db.contesto(con, self.cod)
        self.assertNotEqual(c["prompt"], "prompt vecchio")
        self.assertEqual([r.split("] ")[1] for r in c["decisioni"].splitlines()], ["prima", "seconda"])

    def test_sostituisci_e_testo_vuoto(self):
        self.cli("decidi", self.cod, "sbagliata")
        with self.assertRaises(SystemExit):
            self.cli("decidi", self.cod, "  ")
        self.cli("decidi", self.cod, "giusta", "--sostituisci")
        out = self.cli("mostra", self.cod)
        self.assertNotIn("sbagliata", out)
        self.assertLess(out.index("giusta"), out.index("--- PROMPT ---"))

    def test_unisci_conserva_le_decisioni(self):
        with db.apri(self.db) as con:
            altro = db.nuovo_contesto(con, "altro", "ClienteA", "Altro")["codice"]
        self.cli("decidi", altro, "dall'altro")
        self.cli("decidi", self.cod, "di questo")
        self.cli("unisci", altro, self.cod, "--senza-ia")
        with db.apri(self.db) as con:
            d = db.contesto(con, self.cod)["decisioni"]
        self.assertIn("dall'altro", d)
        self.assertIn("di questo", d)

    def test_db_vecchio_senza_colonna(self):
        with db.apri(self.db) as con:
            con.execute("ALTER TABLE contesti DROP COLUMN decisioni")
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, self.cod)["decisioni"], "")


import dispatcher  # noqa: E402


class TestDispatcher(Base):
    def setUp(self):
        super().setUp()
        self.radice = os.path.join(self.dir, "Clienti")
        self.tl = os.path.join(self.radice, "_task-mail")
        for d in ("ACME/progetto/sub", "BETA/project-template-claude-code-cli", self.tl):
            os.makedirs(os.path.join(self.radice, d), exist_ok=True)
        with open(os.path.join(self.radice, "ACME", "progetto", ".mcp.json"), "w") as f:
            json.dump({"mcpServers": {"arc1-DEV": {}}}, f)
        with open(os.path.join(self.radice, "BETA", "project-template-claude-code-cli", ".mcp.json"), "w") as f:
            json.dump({"mcpServers": {"arc1-B": {}}}, f)
        with open(os.path.join(self.radice, "BETA", "project-template-claude-code-cli", "start-claude.bat"), "w") as f:
            f.write("rem prepara\nif defined TASKLIST_AGENTE ( echo )\n")
        self.cfg = {"clienti_radice": "..", "agente_default": "finto", "terminale": ["wt", "{lanciatore}"],
                    "agenti": {"finto": {"id_sessione": "uuid", "nuovo": ["a", "new", "{sessione}", "{istruzione}"],
                                         "riprendi": ["a", "resume", "{sessione}"],
                                         "fondo_nuovo": ["a", "-p", "{sessione}"], "fondo": ["a", "-p", "{sessione}"]}}}
        self.dbp = os.path.join(self.tl, "task.db")
        with db.apri(self.dbp) as con:
            self.cod = db.nuovo_contesto(con, "x", cliente="ACME", titolo="t", prompt="fai X")["codice"]
            self.codb = db.nuovo_contesto(con, "y", cliente="BETA", titolo="t2")["codice"]
        self.lanci = []

    def avvia(self, cmd, cart, cfg, fondo):
        self.lanci.append((cmd, cart, fondo))
        return "risposta finta" if fondo else ""

    def lavora(self, cod, **k):
        return dispatcher.lavora(cod, cfg=self.cfg, cartella=self.tl, dbpath=self.dbp, avvia=self.avvia, **k)

    def test_istruzioni_dicono_il_ruolo(self):
        import dispatcher
        acc = {"cartella": self.tl, "server_sap": []}

        def testo(utente, sola_lettura):
            with open(os.path.join(self.tl, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"utente": utente}, f)
            with db.apri(self.dbp) as con:
                nome = dispatcher.scrivi_istruzioni(con, self.cod, acc, "", self.tl, sola_lettura)
            with open(nome, encoding="utf-8") as f:
                return f.read()

        for sola_lettura in (False, True):
            self.assertIn("Lavori come sviluppatore SAP ABAP.",
                          testo({"nome": "Mario Rossi", "ruolo": "sviluppatore SAP ABAP"}, sola_lettura))
            self.assertIn("Tieni sempre conto della cartella in cui ti trovi", testo({}, sola_lettura))
        self.assertNotIn("Lavori come", testo({"nome": "Mario Rossi", "ruolo": ""}, False))

    def test_scoperta_memoria_e_sessione_mantenuta(self):
        r1 = self.lavora(self.cod, richiesta="analizza")
        self.assertTrue(r1["cartella"].endswith(os.path.join("ACME", "progetto")))
        self.assertEqual((r1["avvio"], r1["modo"]), ("diretto", "nuovo"))
        acc = dispatcher.leggi_accessi(self.tl)
        self.assertEqual(acc["ACME"]["server_sap"], ["arc1-DEV"])
        r2 = self.lavora(self.cod)
        self.assertEqual((r2["modo"], r2["sessione"]), ("riprendi", r1["sessione"]))
        with open(r1["istruzioni"], encoding="utf-8") as f:
            testo = f.read()
        self.assertIn("arc1-DEV", testo)
        self.assertIn("analizza", testo)
        self.assertEqual(self.lanci[0][0], ["wt", r1["lanciatore"]])

    def test_il_prompt_e_dichiarato_ricavato_dai_messaggi(self):
        r = self.lavora(self.cod, richiesta="analizza")
        with open(r["istruzioni"], encoding="utf-8") as f:
            testo = f.read()
        self.assertLess(testo.index("chiedi conferma a"), testo.index("## Prompt del contesto"))
        self.assertIn("ricavato", testo[testo.index("## Prompt del contesto"):testo.index("fai X")])

    def test_file_dell_agente_con_le_decisioni_prima_del_prompt(self):
        with db.apri(self.dbp) as con:
            db.aggiungi_decisione(con, self.cod, "solo copie")
        with open(self.lavora(self.cod)["istruzioni"], encoding="utf-8") as f:
            testo = f.read()
        self.assertLess(testo.index("solo copie"), testo.index("fai X"))
        self.assertIn("decidi " + self.cod, testo)

    def test_bat_del_cliente(self):
        r = self.lavora(self.codb)
        self.assertEqual(r["avvio"], "bat")
        with open(r["lanciatore"], encoding="utf-8") as f:
            l = f.read()
        self.assertIn("set \"TASKLIST_AGENTE=& 'a' 'new'", l)
        self.assertIn("start-claude.bat", l)

    def test_fondo_salva_risposta(self):
        self.lavora(self.cod, fondo=True)
        with db.apri(self.dbp) as con:
            el = db.elementi(con, self.cod)
        self.assertEqual((el[-1]["fonte"], el[-1]["testo"]), ("agente", "risposta finta"))

    def test_cliente_mancante(self):
        with db.apri(self.dbp) as con:
            c = db.nuovo_contesto(con, "z", titolo="senza cliente")["codice"]
        with self.assertRaises(LookupError):
            self.lavora(c)
        r = self.lavora(c, cliente="BETA")
        self.assertEqual(r["avvio"], "bat")

    def test_cartella_sparita_riscoperta(self):
        self.lavora(self.cod)
        acc = dispatcher.leggi_accessi(self.tl)
        acc["ACME"]["cartella"] = os.path.join(self.radice, "NON-ESISTE")
        dispatcher.scrivi_accessi(acc, self.tl)
        r = self.lavora(self.cod)
        self.assertTrue(r["cartella"].endswith(os.path.join("ACME", "progetto")))
        self.assertEqual(r["modo"], "riprendi")   # riscoperta la stessa cartella: la sessione continua

    def test_ps_quoting(self):
        self.assertEqual(dispatcher._ps(["claude", "l'altro file"]), "& 'claude' 'l''altro file'")


class TestApprovaMcp(unittest.TestCase):
    def test_allinea_server_approvati(self):
        d = tempfile.mkdtemp()
        try:
            json.dump({"mcpServers": {"A": {}, "B": {}, "C": {}}}, open(os.path.join(d, ".mcp.json"), "w"))
            os.makedirs(os.path.join(d, ".claude"))
            json.dump({"enabledMcpjsonServers": ["A"], "disabledMcpjsonServers": ["C"], "altro": 1},
                      open(os.path.join(d, ".claude", "settings.local.json"), "w"))
            self.assertEqual(dispatcher.approva_mcp(d), ["B", "C"])
            s = json.load(open(os.path.join(d, ".claude", "settings.local.json")))
            self.assertEqual((s["enabledMcpjsonServers"], s["disabledMcpjsonServers"], s["altro"]), (["A", "B", "C"], [], 1))
            self.assertEqual(dispatcher.approva_mcp(d), [])
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
