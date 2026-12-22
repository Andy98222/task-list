import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, QUI)
import aggiorna  # noqa: E402
import db  # noqa: E402
import ia  # noqa: E402
import server  # noqa: E402
import sicurezza  # noqa: E402
import task as taskcli  # noqa: E402

CFG = {"ia": {"tipo": "cli", "comando": ["finta"]}, "mail": {"attivo": True}, "teams": {"attivo": True},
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
            "data_iso": "2026-12-2%dT10:00:00" % (i % 10), "mittente": "Cliente", "email": "x@clientea.it",
            "oggetto": oggetto, "testo": "corpo", "link": "", "allegati": list(allegati)}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for f in ("prompt_assegna.md", "prompt_contesto.md", "prompt_segnali.md", "prompt_valuta.md", "index.html"):
            shutil.copy(os.path.join(QUI, f), self.dir)
        self.db = os.path.join(self.dir, "task.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def giro(self, elementi, ia_finta, teams=None, valutatori=()):
        return aggiorna.giro(self.dir, CFG, estrai_m=lambda *a: list(elementi),
                             estrai_t=lambda *a: ("2026-12-21T12:00:00", list(teams or [])),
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
        aggiorna.giro(self.dir, CFG, estrai_m=lambda *a: [mail(1, "x")], estrai_t=rotto,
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
        m2 = dict(mail(2, "CR 12"), testo="specifiche su https://clientea.it/doc")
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
            self.assertEqual(el[0]["testo"], "specifiche su hxxps://clientea[.]it/doc")

    def test_teams_non_valutato(self):
        v = ValutatoreFinto({"Chat"})
        t = dict(mail(5, "Chat", []), fonte="teams", rif="teams:1", testo="https://x.y/")
        self.giro([], IAFinta([("nuovo", "N1")]), teams=[t], valutatori=[v])
        self.assertEqual(v.visti, [])
        with db.apri(self.db) as con:
            self.assertEqual(db.quarantena(con), [])
            self.assertEqual(db.elementi(con, db.lista(con, "tutti")[0]["codice"])[0]["testo"], "https://x.y/")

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
        cfg = dict(CFG, utente={"email": "io@azienda.it"})
        prompts = []

        def esegui(c, p):
            prompts.append(p)
            el = json.loads(p.split("MAIL:")[1])
            return json.dumps({"elementi": [{"n": e["n"], "sospetto": "xyz" in e["dominio_mittente"],
                                             "motivi": ["dominio .xyz"]} for e in el]})
        v = sicurezza.ValutatoreIA({"tipo": "ia"}, cfg, self.dir, esegui)
        interno = dict(mail(1, "interna"), email="collega@azienda.it",
                       testo="https://azienda.sharepoint.com/x")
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
        out = self.cli("aggiungi", "--task", "Controllare coda", "--cliente", "ClienteA")
        self.assertIn("Aggiunto", out)
        with db.apri(self.db) as con:
            self.assertEqual(db.lista(con)[0]["cliente"], "ClienteA")

    def test_rif_ambiguo(self):
        self.prepara()
        with self.assertRaises(SystemExit) as e:
            self.cli("mostra", "Titolo")
        self.assertIn("indica il codice", str(e.exception))


class TestArchivio(Base):
    def test_archivia_oltre_60_giorni_con_foto(self):
        with db.apri(self.db) as con:
            c = db.nuovo_contesto(con, "s1", titolo="vecchio")["codice"]
            img = os.path.join(self.dir, "f.png")
            open(img, "wb").write(b"x")
            db.aggiungi_elemento(con, c, {"fonte": "mail", "rif": "r1", "data": "2026-09-01 10:00",
                                          "allegati": [img]}, self.dir)
            db.imposta_completato(con, c, True, "2026-09-01")
            n = db.nuovo_contesto(con, "s2", titolo="recente")["codice"]
            db.imposta_completato(con, n, True, "2026-12-01")
            self.assertEqual(db.archivia(con, "2026-12-21", 60, self.dir), 1)
            self.assertIsNone(db.contesto(con, c))
            self.assertIsNotNone(db.contesto(con, n))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "allegati", c)))
        z = zipfile.ZipFile(os.path.join(self.dir, "archivio", "archivio_202612.zip"))
        self.assertEqual(sorted(x.split("/")[1] for x in z.namelist()), ["1_f.png", "contesto.json"])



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
