"""Stato attuale, tipi di task con le loro fasi, task collegati. Solo nomi inventati."""
import json
import os
import sqlite3
import unittest

from test_avanzamento import BaseA, IASegnali, riga
from test_tutto import CFG, IAFinta, TestDispatcher as _D, mail
import avanzamento as av
import db
import dispatcher
import raggruppa


class TestRegoleTipi(unittest.TestCase):
    def test_percentuali_per_tipo(self):
        for tipo, attese in (("sviluppo", [0, 25, 60, 85, 100]), ("analisi", [0, 30, 70, 100]),
                             ("trasporto", [0, 20, 40, 60, 80, 100])):
            fasi = ["nessuna"] + [f["id"] for f in av.fasi_di(tipo)]
            self.assertEqual([av.percentuale(riga(tipo=tipo, fase=f, fase_tipo=tipo)) for f in fasi], attese, tipo)

    def test_promemoria_senza_percentuale(self):
        for stato in ("aperto", "completato"):
            self.assertIsNone(av.percentuale(riga(tipo="promemoria", stato=stato)))
        self.assertEqual(av.priorita(riga(tipo="promemoria"))[0], "bassa")

    def test_chi_aspetta_una_prova_non_e_al_cento(self):
        for tipo, fase in (("sviluppo", "quality"), ("trasporto", "verifica")):
            self.assertEqual(av.percentuale(riga(tipo=tipo, fase=fase)), 100)
            p = av.percentuale(riga(tipo=tipo, fase=fase, in_attesa_di="Lucia: prova"))
            self.assertTrue(85 < p < 100, p)
        self.assertEqual(av.percentuale(riga(fase="quality", in_attesa_di="x", stato="completato")), 100)
        x = av.arricchisci(riga(tipo="trasporto", fase="quality"))
        self.assertTrue(x["attende_prova"])
        self.assertLess(x["percentuale"], 100)

    def test_analisi_registrata_con_le_regole_vecchie_resta_al_cento(self):
        self.assertEqual(av.percentuale(riga(tipo="analisi", fase="analisi", fase_tipo="")), 100)
        self.assertEqual(av.arricchisci(riga(tipo="analisi", fase="analisi", fase_tipo=""))["fase"], "consegna")

    def test_regole_non_valide(self):
        def cambia(f):
            r = av.copia(av.REGOLE)
            f(r["tipi"])
            return r
        for f in (lambda t: t.clear(), lambda t: t[0].update(nome=""), lambda t: t[1].update(nome="SVILUPPO"),
                  lambda t: t[0]["fasi"][0].update(percento=101), lambda t: t[0]["fasi"][0].update(percento=99),
                  lambda t: t[0]["fasi"][3].update(attende_prova=True), lambda t: t[0]["fasi"][0].update(id="nessuna"),
                  lambda t: t[0]["fasi"][0].update(percento="x"), lambda t: t[0].update(id="A B")):
            with self.assertRaises(ValueError):
                av.valida_regole(cambia(f))
        self.assertEqual(av.valida_regole(av.copia(av.REGOLE)), av.REGOLE)


class TestTipo(BaseA):
    def setUp(self):
        super().setUp()
        self.cli("aggiungi", "--task", "Uno", "--cliente", "Alfa")
        self.cod = self.uno()["codice"]

    def uno(self, titolo="Uno"):
        with db.apri(self.db) as con:
            return next(r for r in db.lista(con, "tutti") if r["titolo"] == titolo)

    def test_i_task_nascono_sviluppo(self):
        self.assertEqual((self.uno()["tipo"], self.uno()["tipo_manuale"]), ("sviluppo", 0))

    def test_aggiungi_con_tipo_priorita_e_padre(self):
        self.cli("aggiungi", "--task", "Due", "--tipo", "trasporto", "--priorita", "alta", "--nato-da", "Uno")
        c = self.uno("Due")
        self.assertEqual((c["tipo"], c["priorita"], c["padre"]), ("trasporto", "alta", self.cod))
        out = self.cli("mostra", "Due")
        self.assertIn("nato da: %s" % self.cod, out)
        self.assertIn(c["codice"], self.cli("mostra", "Uno"))

    def test_aggiungi_con_valori_sbagliati_non_scrive(self):
        for x in (("--tipo", "boh"), ("--nato-da", "inesistente")):
            with self.assertRaises(SystemExit):
                self.cli("aggiungi", "--task", "Tre", *x)
        with self.assertRaises(SystemExit):
            self.cli("aggiungi", "--a", self.cod, "--testo", "x", "--senza-ia", "--tipo", "analisi")
        with db.apri(self.db) as con:
            self.assertEqual(len(db.lista(con, "tutti")), 1)

    def test_tipo_e_fasi_da_riga_di_comando(self):
        self.assertIn("trasporto", self.cli("tipo", "Uno", "trasporto"))
        self.assertIn("40%", self.cli("avanza", "Uno", "--fase", "quality", "--motivo", "importata"))
        with self.assertRaises(SystemExit) as e:
            self.cli("avanza", "Uno", "--fase", "sviluppo", "--motivo", "x")
        self.assertIn("rilascio", str(e.exception))
        self.cli("tipo", "Uno", "Promemoria")
        with self.assertRaises(SystemExit):
            self.cli("avanza", "Uno", "--fase", "test", "--motivo", "x")
        self.assertNotIn("%", self.cli("lista"))
        self.assertIn("aperto o fatto", self.cli("mostra", "Uno"))
        self.cli("esporta", "--out", os.path.join(self.dir, "x.csv"))

    def test_attesa(self):
        self.cli("avanza", "Uno", "--fase", "quality", "--motivo", "CR importata", "--attesa", "Lucia: prova")
        self.assertEqual(self.uno()["percentuale"], 90)
        self.assertIn("100%", self.cli("avanza", "Uno", "--attesa", ""))
        with self.assertRaises(SystemExit):
            self.cli("avanza", "Uno")

    def test_cambio_tipo_converte_la_fase(self):
        with db.apri(self.db) as con:
            for da, fase, a, attesa in (("sviluppo", "quality", "trasporto", "quality"), ("trasporto", "verifica", "sviluppo", "quality"),
                                        ("sviluppo", "test", "trasporto", "nessuna"), ("sviluppo", "test", "analisi", "analisi"),
                                        ("analisi", "consegna", "sviluppo", "analisi"), ("sviluppo", "test", "promemoria", "nessuna")):
                db.imposta_tipo(con, self.cod, da)
                db.imposta_fase(con, self.cod, fase, "prova", "agente")
                self.assertEqual(db.imposta_tipo(con, self.cod, a)["fase"], attesa, (da, fase, a))
            # in quality ma ancora da provare: passando a sviluppo non diventa finito
            db.imposta_tipo(con, self.cod, "trasporto")
            db.imposta_fase(con, self.cod, "quality", "prova", "agente")
            self.assertLess(av.percentuale(dict(db.imposta_tipo(con, self.cod, "sviluppo"))), 100)

    def test_l_ia_non_cambia_il_tipo_scelto_a_mano(self):
        with db.apri(self.db) as con:
            db.applica_segnali(con, self.cod, {"tipo": "analisi"})
            self.assertEqual(db.contesto(con, self.cod)["tipo"], "analisi")
            db.imposta_tipo(con, self.cod, "trasporto")
            db.applica_segnali(con, self.cod, {"tipo": "sviluppo", "fase": "test", "urgenza": "alta"})
            c = db.contesto(con, self.cod)
            self.assertEqual((c["tipo"], c["fase"], c["urgenza"]), ("trasporto", "nessuna", "alta"))
            db.applica_segnali(con, self.cod, {"fase": "prova"})
            self.assertEqual(db.contesto(con, self.cod)["fase"], "prova")

    def test_l_ia_riceve_le_fasi_configurate(self):
        ia1 = IASegnali([("esistente", self.cod)], {})
        self.giro([mail(1, "a")], ia1)
        self.assertNotIn("{fasi}", ia1.chiamate[-1])
        self.assertIn("consegna", ia1.chiamate[-1])


class TestStatoAttuale(BaseA):
    def setUp(self):
        super().setUp()
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", "Alfa", "Uno", "prompt vecchio")["codice"]

    def test_si_sostituisce_e_sta_in_cima(self):
        self.cli("stato", self.cod, "primo")
        self.cli("nota", self.cod, "una nota")
        self.cli("decidi", self.cod, "una decisione")
        self.assertIn("secondo", self.cli("stato", self.cod, "secondo"))
        out = self.cli("mostra", self.cod)
        self.assertNotIn("primo", out)
        self.assertLess(out.index("secondo"), out.index("una decisione"))
        self.assertLess(out.index("una decisione"), out.index("--- PROMPT ---"))
        with db.apri(self.db) as con:
            self.assertRegex(db.contesto(con, self.cod)["stato_attuale_data"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        for t in ("  ", "x" * (db.STATO_MAX + 1)):
            with self.assertRaises(SystemExit):
                self.cli("stato", self.cod, t)

    def test_l_ia_del_giro_lo_riceve(self):
        self.cli("stato", self.cod, "resta solo la prova")
        finta = IAFinta([("esistente", self.cod)])
        self.giro([mail(1, "novita")], finta)
        self.assertIn("resta solo la prova", finta.chiamate[-1])

    def test_unisci_non_perde_nulla(self):
        with db.apri(self.db) as con:
            b, figlio = (db.nuovo_contesto(con, x, "Alfa", x)["codice"] for x in ("b", "figlio"))
            db.imposta_stato_attuale(con, self.cod, "stato di A")
            db.imposta_stato_attuale(con, b, "stato di B")
            db.imposta_padre(con, figlio, self.cod)
            db.imposta_padre(con, b, self.cod)
            db.unisci(con, self.cod, b, self.dir)
            c = db.contesto(con, b)
            self.assertEqual((c["stato_attuale"], c["padre"]), ("stato di B", ""))
            self.assertIn("stato di A", c["note"])
            self.assertEqual(db.contesto(con, figlio)["padre"], b)

    def test_colonne_nuove_su_db_vecchio_e_codice_vecchio_sul_nuovo(self):
        with db.apri(self.db) as con:
            for k in ("stato_attuale", "stato_attuale_data", "padre", "tipo_manuale", "fase_tipo"):
                con.execute("ALTER TABLE contesti DROP COLUMN " + k)
        for _ in range(2):
            with db.apri(self.db) as con:
                self.assertEqual(db.contesto(con, self.cod)["padre"], "")
        con = sqlite3.connect(self.db)             # come scrive la versione di prima
        con.execute("INSERT INTO contesti(codice,cliente,titolo,prompt,creato,aggiornato) VALUES('aaaaaa','','v','','x','x')")
        con.commit()
        con.close()
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, "aaaaaa")["stato_attuale"], "")


class TestCollegati(BaseA):
    def test_collega_cambia_e_scollega(self):
        with db.apri(self.db) as con:
            a, b, c = (db.nuovo_contesto(con, x, "Alfa", "Task " + x)["codice"] for x in "abc")
        self.cli("nato-da", b, a)
        self.cli("nato-da", c, b)
        for chi, da in ((a, a), (a, c)):               # se stesso, un suo discendente
            with self.assertRaises(SystemExit):
                self.cli("nato-da", chi, da)
        with db.apri(self.db) as con:
            p = db.parenti(con, b)
            self.assertEqual((p["padre"]["codice"], [f["codice"] for f in p["figli"]]), (a, [c]))
        self.cli("nato-da", b, "nessuno")
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, b)["padre"], "")
            db.imposta_padre(con, c, a)
            con.execute("DELETE FROM contesti WHERE codice=?", (a,))      # padre tolto dalla pulizia
            self.assertEqual(db.parenti(con, c)["padre"]["titolo"], "")
        self.assertIn("non", self.cli("mostra", c))


class TestRegoleNelDb(BaseA):
    def setUp(self):
        super().setUp()
        with db.apri(self.db) as con:
            self.cod = db.nuovo_contesto(con, "s", "Alfa", "Uno")["codice"]
            db.imposta_tipo(con, self.cod, "trasporto")
            db.imposta_fase(con, self.cod, "prova", "ok", "agente")
            self.r = av.copia(db.regole(con))
        self.t = next(t for t in self.r["tipi"] if t["id"] == "trasporto")

    def salva(self, **k):
        with db.apri(self.db) as con:
            return db.salva_regole(con, self.r, **k)

    def riga(self):
        with db.apri(self.db) as con:
            return db.lista(con)[0]

    def test_rinominare_non_cambia_l_avanzamento(self):
        self.t["nome"] = "Rilascio in altri sistemi"
        self.t["fasi"][2]["nome"] = "collaudo fatto"
        self.salva()
        r = self.riga()
        self.assertEqual((r["percentuale"], r["fase_nome"], r["tipo_nome"]), (60, "collaudo fatto", "Rilascio in altri sistemi"))
        self.assertIn("80%", self.cli("avanza", self.cod, "--fase", "produzione", "--motivo", "x"))
        self.assertIn("60%", self.cli("avanza", self.cod, "--fase", "Collaudo fatto", "--motivo", "x"))

    def test_tipo_nuovo(self):
        self.r["tipi"].append({"id": "", "nome": "Formazione", "fasi": [{"id": "", "nome": "Materiale pronto", "percento": 50}]})
        self.salva()
        self.cli("tipo", self.cod, "formazione")
        self.assertIn("50%", self.cli("avanza", self.cod, "--fase", "materiale-pronto", "--motivo", "x"))

    def test_fase_usata_non_si_toglie_in_silenzio(self):
        self.t["fasi"] = [f for f in self.t["fasi"] if f["id"] != "prova"]
        with self.assertRaises(db.InUso) as e:
            self.salva()
        self.assertIn("1 task", str(e.exception))
        self.assertEqual(self.riga()["percentuale"], 60)
        self.salva(sostituzioni={"fasi": {"trasporto": {"prova": "quality"}}})
        self.assertEqual((self.riga()["fase"], self.riga()["percentuale"]), ("quality", 40))

    def test_tipo_usato_non_si_toglie_in_silenzio(self):
        self.r["tipi"].remove(self.t)
        with self.assertRaises(db.InUso):
            self.salva()
        with self.assertRaises(ValueError):
            self.salva(sostituzioni={"tipi": {"trasporto": "inventato"}})
        self.salva(sostituzioni={"tipi": {"trasporto": "sviluppo"}})
        self.assertEqual(self.riga()["tipo"], "sviluppo")

    def test_tipi_usati_dal_giro_non_si_tolgono(self):
        self.r["tipi"] = [t for t in self.r["tipi"] if t["id"] != "analisi"]
        with self.assertRaises(ValueError):
            self.salva()

    def test_conflitto(self):
        with db.apri(self.db) as con:
            v = db.versione_regole(con)
        self.t["nome"] = "A"
        self.salva(versione=v)
        with self.assertRaises(db.Conflitto):
            self.salva(versione=v)

    def test_soglie(self):
        self.r["giorni_media"] = 10
        self.salva()
        with db.apri(self.db) as con:
            import datetime as dt
            db.aggiorna_contesto(con, self.cod, scadenza=(dt.date.today() + dt.timedelta(days=8)).isoformat())
        self.assertEqual(self.riga()["priorita"], "media")


class TestSessione(_D):
    def file_sessione(self, sola_lettura=False):
        with db.apri(self.dbp) as con:
            nome = dispatcher.scrivi_istruzioni(con, self.cod, {"cartella": self.tl, "server_sap": []}, "", self.tl, sola_lettura)
        with open(nome, encoding="utf-8") as f:
            return f.read()

    def test_stato_in_cima_e_note_sotto(self):
        with db.apri(self.dbp) as con:
            db.imposta_stato_attuale(con, self.cod, "STATO ORA")
            db.aggiungi_decisione(con, self.cod, "DECISO")
            for k in range(20):
                db.aggiungi_nota(con, self.cod, "nota numero %02d" % k, oggi="2026-12-01")
        t = self.file_sessione()
        self.assertLess(t.index("STATO ORA"), t.index("Ti ha avviato"))
        self.assertLess(t.index("STATO ORA"), t.index("DECISO"))
        self.assertLess(t.index("DECISO"), t.index("fai X"))
        self.assertLess(t.index("fai X"), t.index("nota numero 19"))
        self.assertNotIn("nota numero 00", t)
        self.assertIn("6 di 20", t)
        self.assertIn('stato %s "' % self.cod, t)
        with db.apri(self.dbp) as con:
            self.assertEqual(db.contesto(con, self.cod)["note"].count("nota numero"), 20)

    def test_istruzioni_per_tipo(self):
        self.assertIn("--fase analisi|sviluppo|test|quality", self.file_sessione())
        with db.apri(self.dbp) as con:
            db.imposta_tipo(con, self.cod, "trasporto")
            db.imposta_padre(con, self.cod, self.codb)
        t = self.file_sessione()
        self.assertIn("--fase rilascio|quality|prova|produzione|verifica", t)
        self.assertIn(self.codb, t)
        with db.apri(self.dbp) as con:
            db.imposta_tipo(con, self.cod, "promemoria")
        self.assertNotIn("avanza " + self.cod, self.file_sessione())

    def test_verifica_per_tipo(self):
        with db.apri(self.dbp) as con:
            db.imposta_tipo(con, self.cod, "trasporto")
        visto = []

        def avvia(cmd, cart, cfg, fondo):
            d = os.path.join(self.tl, "sessioni", self.cod)
            with open(os.path.join(d, sorted(f for f in os.listdir(d) if f.endswith(".md"))[-1]), encoding="utf-8") as f:
                visto.append(f.read())
            return json.dumps({"tipo": "sviluppo", "fase": "produzione", "fase_motivo": "importata"})
        self.assertEqual(dispatcher.verifica(self.cod, self.cfg, self.tl, self.dbp, avvia)["esito"], "scritta")
        self.assertIn('"produzione"', visto[0])
        with db.apri(self.dbp) as con:
            c = db.contesto(con, self.cod)
            self.assertEqual((c["tipo"], c["fase"]), ("trasporto", "produzione"))
            db.imposta_tipo(con, self.cod, "promemoria")
        with self.assertRaises(ValueError):
            dispatcher.verifica(self.cod, self.cfg, self.tl, self.dbp, avvia)


del _D       # i suoi test girano gia' in test_tutto


if __name__ == "__main__":
    unittest.main()
