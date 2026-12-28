import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, QUI)
import db  # noqa: E402
import server  # noqa: E402
import statistiche as st  # noqa: E402

SESS = "11111111-aaaa-bbbb-cccc-000000000001"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.trascrizioni = os.path.join(self.dir, "projects")
        self.app = os.path.join(self.dir, "_task-mail")
        os.makedirs(self.app)
        for f in ("index.html", "statistiche.html"):
            shutil.copy(os.path.join(QUI, "web" if f.endswith(".html") else "", f), self.app)
        with open(os.path.join(self.app, "config.json"), "w") as f:
            json.dump({"agenti": {"claude": {"file_sessione": self.trascrizioni + "/*/{sessione}.jsonl"}}}, f)
        self.db = os.path.join(self.app, "task.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def task(self, con, seme, creato, chiuso="", cliente="AB", sessione=None):
        cod = db.nuovo_contesto(con, seme, cliente, "Titolo " + seme, quando=creato)["codice"]
        if chiuso:
            db.imposta_completato(con, cod, True, chiuso)
        if sessione is not None:
            con.execute("CREATE TABLE IF NOT EXISTS sessioni (codice TEXT PRIMARY KEY, agente TEXT NOT NULL, sessione TEXT "
                        "NOT NULL, cartella TEXT NOT NULL, creata TEXT NOT NULL, ultima TEXT NOT NULL)")
            con.execute("INSERT INTO sessioni VALUES(?,'claude',?,'','','')", (cod, sessione))
        return cod

    def righe(self, nome, *righe, modo="w"):
        p = os.path.join(self.trascrizioni, "prog", nome)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, modo, encoding="utf-8") as f:
            for r in righe:
                f.write((r if isinstance(r, str) else json.dumps(r, separators=(",", ":"))) + "\n")

    @staticmethod
    def msg(mid, quando="2026-12-22T10:00:00Z", inp=10, scritta=100, letta=1000, out=50, modello="claude-x"):
        return {"type": "assistant", "timestamp": quando, "message": {"id": mid, "model": modello, "usage": {
            "input_tokens": inp, "cache_creation_input_tokens": scritta, "cache_read_input_tokens": letta, "output_tokens": out}}}

    @staticmethod
    def turno(uid, ms, quando="2026-12-22T10:05:00Z"):
        return {"type": "system", "subtype": "turn_duration", "uuid": uid, "timestamp": quando, "durationMs": ms}

    def calcola(self, con, dal="2026-12-01", al="2026-12-23", **k):
        return st.calcola(con, dal, al, oggi="2026-12-23", **k)


class TestToken(Base):
    def test_una_risposta_su_piu_righe_conta_una_volta_e_i_sottoagenti_contano(self):
        self.righe(SESS + ".jsonl", self.msg("m1"), self.msg("m1"), self.turno("t1", 60000), '{"usage" rotta')
        self.righe(SESS + "/subagents/agent-1.jsonl", self.msg("m2", out=7))
        with db.apri(self.db) as con:
            cod = self.task(con, "a", "2026-12-20 09:00", sessione=SESS)
            st.sincronizza(con, self.app)
            t = self.calcola(con)["task"]
        self.assertEqual([(x["codice"], x["nuovi"], x["output"], x["cache"], x["secondi"], x["turni"]) for x in t],
                         [(cod, 277, 57, 2000, 60, 1)])

    def test_seconda_lettura_aggiunge_solo_il_nuovo(self):
        self.righe(SESS + ".jsonl", self.msg("m1"))
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-20 09:00", sessione=SESS)
            self.assertEqual((st.sincronizza(con, self.app), st.sincronizza(con, self.app)), (1, 0))
            self.righe(SESS + ".jsonl", self.msg("m2"), modo="a")
            self.assertEqual(st.sincronizza(con, self.app), 1)

    def test_i_token_restano_se_la_trascrizione_sparisce(self):
        self.righe(SESS + ".jsonl", self.msg("m1"))
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-20 09:00", sessione=SESS)
            st.sincronizza(con, self.app)
            shutil.rmtree(self.trascrizioni)
            st.sincronizza(con, self.app)
            self.assertEqual(self.calcola(con)["token"]["task"], 1)

    def test_sessione_vuota_o_messaggi_senza_modello_non_contano(self):
        self.righe("altra.jsonl", self.msg("m1"))
        self.righe(SESS + ".jsonl", self.msg("m2", modello="<synthetic>"))
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-20 09:00", sessione="")
            self.task(con, "b", "2026-12-20 09:00", sessione=SESS)
            self.assertEqual(st.sincronizza(con, self.app), 0)

    def test_media_per_task_solo_nel_periodo(self):
        s2 = SESS[:-1] + "2"
        self.righe(SESS + ".jsonl", self.msg("m1", out=90), self.msg("m0", quando="2026-12-10T10:00:00Z", out=5000))
        self.righe(s2 + ".jsonl", self.msg("m2", out=290))
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-05 09:00", sessione=SESS)
            self.task(con, "b", "2026-12-20 09:00", sessione=s2)
            self.task(con, "c", "2026-12-20 09:00")
            st.sincronizza(con, self.app)
            t = self.calcola(con, dal="2026-12-20")["token"]
        self.assertEqual((t["task"], t["media"], t["mediana"], t["media_output"], t["media_cache"]), (2, 300, 300, 190, 1000))


class TestTask(Base):
    def test_tempi_di_chiusura_e_aperti_a_fine_periodo(self):
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-10 09:00", "2026-12-10")
            self.task(con, "b", "2026-12-10 09:00", "2026-12-12")
            self.task(con, "c", "2026-12-01 09:00", "2026-12-11")
            self.task(con, "d", "2026-12-11 09:00", "2026-12-20")   # a fine periodo era ancora aperto
            self.task(con, "e", "2026-12-15 09:00")                 # nato dopo
            r = self.calcola(con, "2026-12-10", "2026-12-12")
        k = r["riepilogo"]
        self.assertEqual((k["arrivati"], k["completati"], k["aperti"], k["giorni_medi"], k["giorni_mediana"], k["entro_un_giorno"]),
                         (3, 3, 1, 4, 2, 1))
        self.assertEqual([x["n"] for x in r["durate"]], [1, 0, 1, 0, 1])
        self.assertEqual([(x["dal"], x["arrivati"], x["completati"]) for x in r["serie"]],
                         [("2026-12-10", 2, 1), ("2026-12-11", 1, 1), ("2026-12-12", 0, 1)])

    def test_periodo_lungo_a_settimane_senza_perdere_nulla(self):
        with db.apri(self.db) as con:
            for i, g in enumerate(("2026-11-03", "2026-11-09", "2026-12-23")):
                self.task(con, "t%d" % i, g + " 09:00")
            r = self.calcola(con, "2026-11-03", "2026-12-23")
        self.assertEqual((r["passo"], r["serie"][0]["dal"], r["serie"][0]["al"], r["serie"][-1]["al"]),
                         ("settimana", "2026-11-03", "2026-11-08", "2026-12-23"))
        self.assertEqual(sum(x["arrivati"] for x in r["serie"]), 3)

    def test_filtro_cliente(self):
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-10 09:00", "2026-12-10")
            self.task(con, "b", "2026-12-10 09:00", cliente="CD")
            r = self.calcola(con, cliente="CD")
        self.assertEqual((r["riepilogo"]["arrivati"], r["riepilogo"]["completati"], r["clienti"]), (1, 0, ["AB", "CD"]))

    def test_archivio_vuoto_e_date_sbagliate(self):
        with db.apri(self.db) as con:
            r = st.calcola(con)
            self.assertEqual((r["riepilogo"]["giorni_medi"], r["token"]["media"], r["task"]), (None, None, []))
            for dal, al in (("2026-13-01", "2026-12-01"), ("2026-12-10", "2026-12-01")):
                with self.assertRaises(ValueError):
                    self.calcola(con, dal, al)

    def test_i_task_eliminati_restano_nelle_statistiche_senza_testi(self):
        with db.apri(self.db) as con:
            cod = self.task(con, "a", "2026-09-01 09:00", "2026-09-03")
            db.elimina_vecchi(con, oggi="2026-12-23", cartella=self.app)
            self.assertIsNone(db.contesto(con, cod))
            r = self.calcola(con, "2026-09-01")
            self.assertEqual((r["riepilogo"]["completati"], r["riepilogo"]["giorni_medi"]), (1, 2))
            self.assertNotIn("Titolo", str([tuple(x) for x in con.execute("SELECT * FROM stat_archivio")]))

    def test_unendo_due_task_i_token_si_sommano(self):
        self.righe(SESS + ".jsonl", self.msg("m1"))
        with db.apri(self.db) as con:
            a = self.task(con, "a", "2026-12-20 09:00", sessione=SESS)
            b = self.task(con, "b", "2026-12-20 09:00")
            st.sincronizza(con, self.app)
            db.unisci(con, a, b, self.app)
            self.assertEqual([x["codice"] for x in self.calcola(con)["task"]], [b])


class TestPagina(Base):
    def setUp(self):
        super().setUp()
        self.srv = server.crea_server(self.db, 0, self.app)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def chiama(self, p):
        return urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.srv.server_address[1], p)).read()

    def test_pagina_e_dati(self):
        self.assertIn(b"Statistiche", self.chiama("/statistiche"))
        self.assertIn(b'href="/statistiche"', self.chiama("/"))
        self.righe(SESS + ".jsonl", self.msg("m1"))
        with db.apri(self.db) as con:
            self.task(con, "a", "2026-12-20 09:00", sessione=SESS)
        d = json.loads(self.chiama("/api/statistiche?dal=2026-12-01&al=2026-12-23"))
        self.assertEqual((d["token"]["task"], d["avviso"]), (1, ""))

    def test_data_sbagliata_400(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.chiama("/api/statistiche?dal=ieri")
        self.assertEqual(e.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
