import json
import os
import shutil
import sqlite3
import unittest
import urllib.request

from test_tutto import QUI, CFG, Base, IAFinta, TestDispatcher as _D, TestServer as _S, mail
import avanzamento as av
import db
import dispatcher
import raggruppa

OGGI = "2026-12-22"


def riga(**k):
    c = {"stato": "aperto", "tipo": "sviluppo", "fase": "nessuna", "scadenza": "", "urgenza": "",
         "in_attesa_di": "", "urgenza_motivo": "", "priorita_manuale": ""}
    return dict(c, **k)


class TestRegole(unittest.TestCase):
    def test_percentuale(self):
        self.assertEqual([av.percentuale(riga(fase=f)) for f in av.FASI], [0, 25, 60, 85, 100])
        self.assertEqual(av.percentuale(riga(tipo="analisi", fase="analisi")), 100)

    def test_priorita(self):
        for attesa, k in (("alta", {"scadenza": "2026-12-20"}), ("alta", {"scadenza": "2026-12-23"}),
                          ("alta", {"scadenza": "2026-12-23", "in_attesa_di": "Rossi"}),
                          ("bassa", {"urgenza": "alta", "in_attesa_di": "Rossi"}),
                          ("bassa", {"urgenza": "alta", "fase": "quality"}), ("alta", {"urgenza": "alta"}),
                          ("media", {"scadenza": "2026-12-27", "urgenza": "bassa"}),
                          ("bassa", {"scadenza": "2026-12-28", "urgenza": "bassa"}),
                          ("media", {"urgenza": "media"}), ("bassa", {}), ("", {"stato": "completato"}),
                          ("bassa", {"priorita_manuale": "bassa", "scadenza": OGGI})):
            self.assertEqual(av.priorita(riga(**k), OGGI)[0], attesa, k)

    def test_la_scadenza_sale_da_sola(self):
        c = riga(scadenza="2026-12-31")
        self.assertEqual([av.priorita(c, g)[0] for g in (OGGI, "2026-12-27", "2026-12-30")], ["bassa", "media", "alta"])

    def test_segnali_non_validi_ignorati(self):
        self.assertEqual(av.leggi_segnali({"scadenza": "domani", "urgenza": "boh", "fase": None, "tipo": 3}), {})
        self.assertEqual(av.leggi_segnali({"scadenza": ""}), {"scadenza": ""})
        self.assertEqual(av.leggi_segnali(None), {})


class BaseA(Base):
    def setUp(self):
        super().setUp()
        for f in ("prompt_segnali.md", "prompt_valuta.md"):
            shutil.copy(os.path.join(QUI, "web" if f.endswith(".html") else "", f), self.dir)


class IASegnali(IAFinta):
    def __init__(self, decisioni, segnali):
        super().__init__(decisioni)
        self.segnali = segnali

    def __call__(self, cfg, prompt):
        r = super().__call__(cfg, prompt)
        if "CONTESTI DA AGGIORNARE" in prompt:
            d = json.loads(r.split("```json\n")[1].split("\n```")[0])
            for c in d["contesti"]:
                c.update(self.segnali)
            return json.dumps(d)
        return r


class TestGiroSegnali(BaseA):
    def test_scrive_e_riapre(self):
        ia1 = IASegnali([("nuovo", "N1")], {"scadenza": "2026-12-23", "urgenza": "alta", "fase": "sviluppo",
                                            "fase_motivo": "CR pronta"})
        self.giro([mail(1, "a")], ia1)
        self.assertNotIn("{segnali}", ia1.chiamate[1])
        self.assertNotIn("{oggi}", ia1.chiamate[1])
        with db.apri(self.db) as con:
            c = db.lista(con)[0]
            self.assertEqual((c["scadenza"], c["percentuale"], c["fase_fonte"]), ("2026-12-23", 60, "messaggi"))
            db.imposta_completato(con, c["codice"], True)
        self.giro([mail(2, "b")], IASegnali([("esistente", c["codice"])], {}))
        with db.apri(self.db) as con:
            c = db.lista(con)[0]
        self.assertEqual((c["stato"], c["percentuale"], c["scadenza"]), ("aperto", 0, "2026-12-23"))

    def test_manuale_vince(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "s", titolo="t")["codice"]
            db.imposta_fase(con, cod, "test", "", "manuale")
            db.applica_segnali(con, cod, {"fase": "analisi", "fase_motivo": "x", "urgenza": "alta"})
            c = db.contesto(con, cod)
            self.assertEqual((c["fase"], c["urgenza"]), ("test", "alta"))
            db.imposta_fase(con, cod, "auto")
            db.applica_segnali(con, cod, {"fase": "analisi"})
            self.assertEqual(db.contesto(con, cod)["fase"], "analisi")

    def test_valuta(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "s", titolo="t")["codice"]
            img = os.path.join(self.dir, "f.png")
            with open(img, "wb") as f:
                f.write(b"PNG")
            db.aggiungi_elemento(con, cod, dict(mail(1, "a"), allegati=[img]), self.dir)
            raggruppa.valuta(con, db.lista(con), CFG, lambda c, p: json.dumps(
                {"contesti": [{"chiave": cod, "tipo": "analisi", "urgenza": "media"}]}), self.dir)
            self.assertEqual(db.lista(con)[0]["priorita"], "media")

    def test_migra_db_vecchio(self):
        con = sqlite3.connect(self.db)
        con.executescript(db.SCHEMA)
        con.execute("INSERT INTO contesti(codice,titolo,creato,aggiornato) VALUES('abc123','v','x','x')")
        con.commit()
        con.close()
        for _ in range(2):
            with db.apri(self.db) as con:
                self.assertEqual(db.lista(con)[0]["fase"], "nessuna")

    def test_cli(self):
        self.cli("aggiungi", "--task", "Uno", "--cliente", "ClienteA")
        self.cli("aggiungi", "--task", "Due", "--cliente", "ClienteA")
        self.cli("priorita", "Due", "alta")
        self.assertIn("60%", self.cli("avanza", "Uno", "--fase", "sviluppo", "--motivo", "CR X", "--fonte", "sap"))
        with self.assertRaises(SystemExit):
            self.cli("avanza", "Uno", "--fase", "test")
        l = self.cli("lista")
        self.assertLess(l.index("Due"), l.index("Uno"))
        self.assertIn("CR X", self.cli("mostra", "Uno"))


class TestServerA(_S):
    def test_fase_e_priorita(self):
        def post(**k):
            req = urllib.request.Request(self.url + "/api/contesti", method="POST",
                                         data=json.dumps(dict(k, codice=self.cod)).encode())
            return json.loads(urllib.request.urlopen(req).read())
        self.assertEqual(post(fase="test")["percentuale"], 85)
        self.assertEqual(post(priorita="alta")["priorita"], "alta")
        self.assertEqual(post(priorita="auto")["priorita"], "bassa")
        self.assertIn("versione", json.loads(self.get("/api/versione")))


class TestVerifica(_D):
    def verifica(self, risposta):
        self.cfg["agenti"]["finto"]["sola_lettura"] = {"opzione": "--no", "strumenti": ["Edit"], "mcp": ["SAPWrite"]}
        self.cmd = None

        def avvia(cmd, cart, cfg, fondo):
            with open(cmd[2], encoding="utf-8") as f:
                self.cmd = f.read()
            return risposta
        return dispatcher.verifica(self.cod, self.cfg, self.tl, self.dbp, avvia)

    def test_verifica(self):
        r = self.verifica('Ecco {"fase": "quality", "fase_motivo": "CR importata", "tipo": "sviluppo"}')
        self.assertEqual(r["esito"], "scritta")
        self.assertIn("'--no' 'Edit' 'mcp__arc1-DEV__SAPWrite'", self.cmd)
        with db.apri(self.dbp) as con:
            c = db.contesto(con, self.cod)
            self.assertEqual((c["fase"], c["fase_fonte"]), ("quality", "sap"))
            self.assertEqual(db.elementi(con, self.cod), [])
            db.imposta_fase(con, self.cod, "analisi", "", "manuale")
        self.assertEqual(self.verifica('{"fase": "test"}')["esito"], "fissata")
        self.assertEqual(self.verifica('{"fase": null, "fase_motivo": "SAP giu"}')["esito"], "non determinata")
        with self.assertRaises(ValueError):
            self.verifica("SAP non raggiungibile")


if __name__ == "__main__":
    unittest.main()
