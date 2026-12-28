import datetime as dt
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
import timesheet as ts  # noqa: E402

G = "2026-12-22"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.radice = os.path.join(self.dir, "Clienti")
        self.app = os.path.join(self.radice, "_task-mail")
        os.makedirs(self.app)
        for c in ("AB", "AB_local", "RossiMeccanica"):
            os.makedirs(os.path.join(self.radice, c))
        for f in ("index.html", "timesheet.html"):
            shutil.copy(os.path.join(QUI, "web" if f.endswith(".html") else "", f), self.app)
        self.db = os.path.join(self.app, "task.db")
        self.buffer = os.path.join(self.dir, "buffer.jsonl")
        self.xlsx = os.path.join(self.dir, "ts.xlsx")
        with open(os.path.join(self.app, "config.json"), "w") as f:
            json.dump({"clienti_radice": "..", "timesheet": {"buffer": self.buffer, "excel": self.xlsx, "dal": "2026-12-01"}}, f)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def eventi(self, *righe, cartella="AB", sessione="aaaaaaaa"):
        with open(self.buffer, "a", encoding="utf-8") as f:
            for ora in righe:
                f.write(json.dumps({"ts": "%sT%s:00" % (G, ora), "evento": "prompt", "sessione": sessione,
                                    "cwd": os.path.join(self.radice, cartella, "x"), "prompt": "p"}) + "\n")

    def excel(self, righe, wbs=(("AB", "AB", "100.04"), ("AB_local", "AB", "100.04"))):
        import openpyxl
        wb = openpyxl.Workbook()
        a = wb.active
        a.title = "Accorpato"
        a.append(ts.ACC_COLS)
        for r in righe:
            a.append(r)
        w = wb.create_sheet("WBS")
        w.append(ts.WBS_COLS)
        for c in wbs:
            w.append([c[0], c[1], c[2], "Def " + c[1], "X", "123456", "ZAA", "0800", ""])
        wb.save(self.xlsx)

    def acc(self, giorno, cliente, wbs, calc, ore, descr="", stato="Bozza"):
        return ["k", dt.datetime.fromisoformat(giorno), cliente, wbs, calc, ore, descr, 1, None, None, stato, None]

    def sinc(self):
        with db.apri(self.db) as con:
            ts.sincronizza(con, self.app)
            return ts.righe(con, "2026-12")

    def commessa(self, cliente="AB", posid="100.04", **k):
        with db.apri(self.db) as con:
            return ts.salva_commessa(con, dict(k, cliente=cliente, posid=posid, predefinita=1))

    def chiamata(self, inizio, fine, titolo="SAL AB", rif="c1", tipo="riunione", **k):
        with db.apri(self.db) as con:
            ts.salva_chiamate(con, [dict(k, rif=rif, inizio="%s %s" % (G, inizio), fine="%s %s" % (G, fine),
                                         titolo=titolo, partecipanti=k.get("partecipanti", ""), tipo=tipo)])


class TestImport(Base):
    def test_importa_ore_e_commesse_una_volta_sola(self):
        self.excel([self.acc("2026-12-02", "AB", "100.04", 2.5, 4.5, "Verifica qualitÃ\xa0"),
                    self.acc("2026-11-30", "AB", "100.04", 1, 1)])
        r = self.sinc()
        self.assertEqual([(x["workdate"], x["posid"], x["catshours"], x["longtext"]) for x in r],
                         [("2026-12-02", "100.04", 4.5, "Verifica qualità")])
        self.assertEqual((r[0]["skostl"], r[0]["lstar"], r[0]["awart"]), ("123456", "ZAA", "0800"))
        with db.apri(self.db) as con:
            self.assertEqual(len(ts.commesse(con)), 1)           # AB e AB_local: stessa commessa
            self.assertEqual(len(ts.righe(con, "2026-11")), 1)
            ts.salva_riga(con, {"id": r[0]["id"], "catshours": 3})
        self.assertEqual(self.sinc()[0]["catshours"], 3)         # l'Excel non torna sopra la modifica

    def test_senza_excel_non_si_ferma(self):
        self.assertEqual(self.sinc(), [])

    def test_l_import_si_ritenta_se_l_excel_non_si_legge(self):
        open(self.xlsx, "w").write("non e' un excel")
        self.assertEqual(self.sinc(), [])
        self.excel([self.acc("2026-12-02", "AB", "100.04", 1, 1)])
        self.assertEqual(len(self.sinc()), 1)


class TestOre(Base):
    def test_ore_dagli_eventi_con_pausa(self):
        self.commessa()
        self.eventi("09:00", "09:20", "09:50", "14:00")        # 9:00-10:00 + 14:00-14:10
        r = self.sinc()
        self.assertEqual([(x["cliente"], x["posid"], x["catshours"]) for x in r], [("AB", "100.04", 1.0)])

    def test_eventi_letti_due_volte_non_si_sommano(self):
        self.eventi("09:00", "09:20", "09:50")
        self.assertEqual(self.sinc()[0]["catshours"], self.sinc()[0]["catshours"])

    def test_gli_eventi_restano_se_la_vecchia_skill_svuota_il_buffer(self):
        self.eventi("09:00", "09:20", "09:50")
        self.sinc()
        os.remove(self.buffer)
        self.eventi("14:00", "14:25", "14:50")
        self.assertEqual(self.sinc()[0]["catshours"], 2.0)

    def test_ore_modificate_a_mano_o_confermate_non_cambiano(self):
        self.eventi("09:00")
        r = self.sinc()[0]
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": r["id"], "catshours": 0})
        self.eventi("11:00", "11:30", "12:00")
        x = self.sinc()
        self.assertEqual((len(x), x[0]["catshours"], x[0]["ore_calcolate"]), (1, 0, 1.5))

    def test_spostata_su_altra_commessa_resta_li(self):
        self.commessa()
        self.eventi("09:00")
        r = self.sinc()[0]
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": r["id"], "posid": "200.01"})
        self.eventi("11:00", "11:30", "12:00")
        self.assertEqual([(x["posid"], x["catshours"]) for x in self.sinc()], [("200.01", 1.5)])

    def test_prima_della_data_di_inizio_non_si_calcola(self):
        with open(self.buffer, "w") as f:
            f.write(json.dumps({"ts": "2026-11-20T09:00:00", "evento": "prompt", "sessione": "a",
                                "cwd": os.path.join(self.radice, "AB")}) + "\n")
        self.sinc()
        with db.apri(self.db) as con:
            self.assertEqual(ts.righe(con, "2026-11"), [])


class TestTask(Base):
    def test_descrizione_dai_task_della_sessione(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "a", "RossiMeccanica", "Report venduto")["codice"]
            con.execute("CREATE TABLE IF NOT EXISTS sessioni(codice TEXT PRIMARY KEY, agente TEXT, sessione TEXT)")
            con.execute("INSERT INTO sessioni VALUES(?,?,?)", (cod, "claude", "bbbbbbbb-1"))
        self.eventi("09:00", cartella="AB", sessione="bbbbbbbb")
        r = self.sinc()
        self.assertEqual([(x["cliente"], x["longtext"], x["task"]) for x in r], [("RossiMeccanica", "Report venduto", cod)])

    def test_task_completato_senza_ore_da_riga_a_zero(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "a", "AB", "Dump RF")["codice"]
            db.imposta_completato(con, cod, True, G)
        self.assertEqual([(x["workdate"], x["catshours"], x["longtext"]) for x in self.sinc()], [(G, 0, "Dump RF")])

    def test_descrizione_scritta_a_mano_resta(self):
        self.eventi("09:00")
        r = self.sinc()[0]
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": r["id"], "longtext": "mia"})
            db.imposta_completato(con, db.nuovo_contesto(con, "a", "AB", "Altro")["codice"], True, G)
        self.assertEqual(self.sinc()[0]["longtext"], "mia")

    def test_il_timesheet_resta_se_il_task_viene_eliminato(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "a", "AB", "Dump RF")["codice"]
            db.imposta_completato(con, cod, True, G)
        self.sinc()
        with db.apri(self.db) as con:
            db.elimina_vecchi(con, "2027-03-01", 60, self.app)
        self.assertEqual(self.sinc()[0]["longtext"], "Dump RF")


class TestChiamate(Base):
    def test_riunione_conta_e_non_si_somma_al_lavoro_contemporaneo(self):
        self.eventi("09:00", "09:20")                           # 9:00-9:30
        self.chiamata("09:00", "10:00")
        r = self.sinc()
        self.assertEqual([(x["cliente"], x["catshours"], x["longtext"]) for x in r], [("AB", 1.0, "Call SAL AB")])

    def test_senza_cliente_resta_da_assegnare_e_poi_si_ricorda(self):
        self.chiamata("09:00", "10:00", "Mario Rossi", tipo="chiamata")
        self.assertEqual(self.sinc(), [])
        with db.apri(self.db) as con:
            self.assertEqual(ts.chiamate(con, "2026-12")[0]["cliente"], "")
            ts.assegna_chiamata(con, "c1", "AB")
        self.chiamata("11:00", "12:00", "Mario Rossi", rif="c2", tipo="chiamata")
        self.assertEqual([(x["cliente"], x["catshours"]) for x in self.sinc()], [("AB", 2.0)])

    def test_cambio_cliente_sposta_le_ore(self):
        self.chiamata("09:00", "10:00")
        self.sinc()
        with db.apri(self.db) as con:
            ts.assegna_chiamata(con, "c1", "RossiMeccanica")
        self.assertEqual([(x["cliente"], x["catshours"]) for x in self.sinc()], [("RossiMeccanica", 1.0)])

    def test_nome_cliente_solo_come_parola_intera(self):
        self.chiamata("09:00", "10:00", "Budget e forecast")
        self.assertEqual(self.sinc(), [])

    def test_cliente_dal_titolo_con_spazi_o_solo_prima_parola(self):
        self.chiamata("09:00", "10:00", "Rossi Meccanica: SAL")
        self.chiamata("11:00", "12:00", "Fix Rossi", rif="c2")
        self.assertEqual([(x["cliente"], x["catshours"]) for x in self.sinc()], [("RossiMeccanica", 2.0)])

    def test_nomi_interni_dal_config(self):
        p = os.path.join(self.app, "config.json")
        with open(p) as f:
            cfg = json.load(f)
        cfg["timesheet"]["interni"] = ["Azienda"]
        with open(p, "w") as f:
            json.dump(cfg, f)
        self.eventi("09:00", cartella="Azienda")
        self.assertEqual(self.sinc()[0]["cliente"], ts.INTERNO)

    def test_chiamata_di_pochi_minuti_da_sola_non_fa_mezz_ora(self):
        self.chiamata("09:00", "09:02")
        self.assertEqual(self.sinc(), [])

    def test_stessa_riunione_da_due_fonti_una_volta_sola(self):
        self.chiamata("09:00", "10:00")
        self.chiamata("09:01", "10:00", "Riunione", rif="c2", tipo="chiamata")
        with db.apri(self.db) as con:
            self.assertEqual([c["rif"] for c in ts.chiamate(con, "2026-12")], ["c1"])


    def test_riunione_troppo_lunga_conta_solo_se_confermata(self):
        self.chiamata("15:59", "23:05")
        self.assertEqual(self.sinc(), [])
        with db.apri(self.db) as con:
            self.assertTrue(ts.chiamate(con, "2026-12")[0]["da_verificare"])
            ts.assegna_chiamata(con, "c1", "AB")
        self.assertEqual(self.sinc()[0]["catshours"], 7.0)

    def test_chiamata_di_gruppo_senza_titolo_usa_gli_orari_del_registro(self):
        self.chiamata("16:06", "17:01", "Anna, Ugo", partecipanti="Anna, Ugo")
        self.chiamata("16:29", "17:01", "Ugo", rif="c2", tipo="chiamata")
        with db.apri(self.db) as con:
            self.assertEqual([c["rif"] for c in ts.chiamate(con, "2026-12")], ["c2"])

    def test_recupero_dalle_trascrizioni(self):
        d = os.path.join(self.dir, "tr", "p")
        os.makedirs(d)
        base = {"entrypoint": "cli", "cwd": os.path.join(self.radice, "AB"), "sessionId": "abcdefgh-1"}
        righe = [dict(base, type="user", promptSource="typed", timestamp=G + "T09:00:00Z"),
                 dict(base, type="user", promptSource="sdk", entrypoint="sdk-cli", timestamp=G + "T09:10:00Z"),
                 dict(base, type="assistant", message={"stop_reason": "end_turn"}, timestamp=G + "T09:20:00Z")]
        with open(os.path.join(d, "x.jsonl"), "w") as f:
            f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in righe)
        with db.apri(self.db) as con:
            n = [ts.recupera_eventi(con, G, G, self.app, os.path.join(self.dir, "tr")) for _ in range(2)]
        self.assertEqual(n, [2, 0])


class TestCommesse(Base):
    def test_nuova_predefinita_riempie_le_righe_senza_commessa(self):
        self.eventi("09:00")
        self.assertEqual(self.sinc()[0]["posid"], "")
        self.commessa()
        self.assertEqual(self.sinc()[0]["posid"], "100.04")

    def test_una_sola_predefinita_per_cliente(self):
        self.commessa()
        self.commessa(posid="100.05")
        with db.apri(self.db) as con:
            self.assertEqual([c["posid"] for c in ts.commesse(con) if c["predefinita"]], ["100.05"])

    def test_cambio_numero_aggiorna_le_bozze_non_le_confermate(self):
        c = self.commessa()
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"workdate": "2026-12-01", "cliente": "AB", "posid": "100.04", "catshours": 1, "stato": "Confermato"})
            ts.salva_riga(con, {"workdate": "2026-12-02", "cliente": "AB", "posid": "100.04", "catshours": 1})
            ts.salva_commessa(con, {"id": c["id"], "posid": "300.01"})
            self.assertEqual([r["posid"] for r in ts.righe(con, "2026-12")], ["100.04", "300.01"])

    def test_non_si_elimina_una_commessa_usata(self):
        c = self.commessa()
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"workdate": G, "cliente": "AB", "posid": "100.04", "catshours": 1})
            with self.assertRaises(ValueError):
                ts.elimina_commessa(con, c["id"])

    def test_valori_non_validi(self):
        with db.apri(self.db) as con:
            for r in ({"workdate": "2026-13-01", "cliente": "AB", "catshours": 1}, {"workdate": G, "cliente": "", "catshours": 1},
                      {"workdate": G, "cliente": "AB", "catshours": 25}, {"workdate": G, "cliente": "AB", "catshours": -1},
                      {"workdate": G, "cliente": "AB", "catshours": "nan"}):
                with self.assertRaises(ValueError):
                    ts.salva_riga(con, r)


class TestPagina(Base):
    def setUp(self):
        super().setUp()
        self.srv = server.crea_server(self.db, 0, self.app)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def chiama(self, p, corpo=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.srv.server_address[1], p),
                                     data=None if corpo is None else json.dumps(corpo).encode())
        return urllib.request.urlopen(req).read()

    def test_giro_completo_dalla_pagina(self):
        self.assertIn(b"Timesheet", self.chiama("/timesheet"))
        self.assertIn(b'href="/timesheet"', self.chiama("/"))
        self.eventi("09:00")
        self.chiama("/api/timesheet/commesse", {"cliente": "AB", "posid": "100.04", "predefinita": True})
        self.chiama("/api/timesheet/sincronizza", {})
        d = json.loads(self.chiama("/api/timesheet?mese=2026-12"))
        self.assertEqual((d["righe"][0]["posid"], d["commesse"][0]["posid"]), ("100.04", "100.04"))
        r = json.loads(self.chiama("/api/timesheet/righe", {"id": d["righe"][0]["id"], "catshours": "2,5"}))
        self.assertEqual(r["catshours"], 2.5)

    def test_errore_chiaro(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.chiama("/api/timesheet/righe", {"workdate": G, "cliente": "AB", "catshours": "abc"})
        self.assertEqual(e.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
