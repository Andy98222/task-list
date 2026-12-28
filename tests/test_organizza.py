"""«Organizza ore con IA»: task tecnico nascosto, agente del timesheet e modifiche controllate dal codice."""
import datetime as dt
import http.client
import json
import os
import sys
import threading
import unittest

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import avanzamento  # noqa: E402
import db  # noqa: E402
import organizza  # noqa: E402
import server  # noqa: E402
import statistiche  # noqa: E402
import timesheet as ts  # noqa: E402
from test_timesheet import G, Base  # noqa: E402

M, TODAY = "2026-12", dt.date(2026, 12, 24)
MON, TUE, HOLIDAY, SAT = "2026-12-14", "2026-12-15", "2026-12-08", "2026-12-19"


class OrgBase(Base):
    def setUp(self):
        super().setUp()
        f = os.path.join(self.app, "config.json")
        with open(f) as h:
            cfg = json.load(h)
        cfg.update(agente_default="fake", terminale=["wt", "{lanciatore}"], agenti={"fake": {
            "id_sessione": "uuid", "nuovo": ["a", "new", "{sessione}", "{istruzione}"], "riprendi": ["a", "resume", "{sessione}", "{istruzione}"]}})
        with open(f, "w") as h:
            json.dump(cfg, h)
        self.commessa("AB", "1.01"), self.commessa("CD", "2.02"), self.commessa(ts.ASSENZE, "9.09")
        self.launched = []

    def add(self, day, client="AB", hours=4, posid="1.01", **other):
        with db.apri(self.db) as con:
            return ts._inserisci(con, dict({"workdate": day, "cliente": client, "posid": posid, "catshours": hours,
                                            "ore_calcolate": hours, "longtext": "lavoro"}, **other))

    def hours(self):
        with db.apri(self.db) as con:
            return {(r["workdate"], r["cliente"]): r["catshours"] for r in ts.righe(con, M)}

    def open(self, request="", month=M, alive=()):
        return organizza.apri(month, request, self.app, self.db, avvia=lambda *a, **k: self.launched.append(a) or "",
                              vivi=lambda c: {x: "attivo" for x in alive})

    def apply(self, *changes, **k):
        with db.apri(self.db) as con:
            return organizza.applica(con, M, list(changes), self.app, **k)

    def undo(self):
        with db.apri(self.db) as con:
            return organizza.annulla(con, M, self.app)


class TestHiddenTask(OrgBase):
    def test_task_is_hidden_everywhere_and_reused_for_the_month(self):
        a, b, c = self.open(), self.open(), self.open(month="2026-11")
        self.assertEqual(a["codice"], b["codice"])
        self.assertNotEqual(a["codice"], c["codice"])
        with db.apri(self.db) as con:
            self.assertEqual(db.contesto(con, a["codice"])["tipo"], avanzamento.TECNICO)
            self.assertEqual((db.lista(con, "tutti"), db.candidati(con), statistiche._task(con), db.usi_regole(con)), ([], [], [], {}))

    def test_users_cannot_create_the_reserved_type(self):
        r = avanzamento.copia(avanzamento.REGOLE)
        r["tipi"].append({"nome": "Tecnico", "fasi": []})
        self.assertNotIn(avanzamento.TECNICO, [t["id"] for t in avanzamento.valida_regole(r)["tipi"]])

    def test_agent_opens_in_the_app_folder_with_its_own_instructions(self):
        out = self.open("sposta ClienteA a lunedì")
        self.assertEqual(os.path.normcase(out["cartella"]), os.path.normcase(self.app))
        with open(out["istruzioni"], encoding="utf-8") as f:
            text = f.read()
        for x in ("sposta ClienteA a lunedì", "organizza mostra " + M, "--prova", "Immacolata", "conferma", "DATI"):
            self.assertIn(x, text)
        self.assertEqual(len(self.launched), 1)

    def test_second_click_does_not_open_twice(self):
        code = self.open()["codice"]
        self.assertTrue(self.open(alive=[code])["gia_aperto"])
        self.assertEqual(len(self.launched), 1)

    def test_bad_month(self):
        with self.assertRaises(ValueError):
            self.open(month="dicembre")

    def test_time_spent_with_this_agent_is_not_counted(self):
        s = self.open()["sessione"]
        self.eventi("09:00", "09:20", cartella="_task-mail", sessione=s[:8])
        self.assertEqual(self.sinc(), [])
        self.eventi("09:00", "09:20", cartella="_task-mail", sessione="bbbbbbbb")
        self.assertEqual(len(self.sinc()), 1)


class TestChanges(OrgBase):
    def test_moves_hours_and_undo_restores_everything(self):
        self.add(MON, hours=10), self.add(TUE, hours=6)
        before = self.hours()
        self.apply({"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 8}, {"giorno": TUE, "cliente": "CD", "commessa": "2.02", "ore": 2, "descrizione": "Analisi"})
        self.assertEqual(self.hours(), {(MON, "AB"): 8, (TUE, "AB"): 6, (TUE, "CD"): 2})
        with db.apri(self.db) as con:
            self.assertEqual([r["ltxa1"] for r in ts.righe(con, M) if r["cliente"] == "CD"], ["Analisi"])
        self.undo()
        self.assertEqual(self.hours(), before)
        with db.apri(self.db) as con:
            self.assertEqual({r["manuale"] for r in ts.righe(con, M)}, {0})
        with self.assertRaises(ValueError):
            self.undo()

    def test_undo_leaves_what_the_user_changed_later(self):
        i = self.add(MON, hours=10)
        self.apply({"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 8})
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": i, "catshours": 7})
        self.assertEqual(self.undo()["lasciate"], 1)
        self.assertEqual(self.hours(), {(MON, "AB"): 7})

    def test_trial_writes_nothing(self):
        self.add(MON, hours=10)
        out = self.apply({"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 8}, prova=True)
        self.assertEqual((out["prima"], out["dopo"], self.hours()), (10, 8, {(MON, "AB"): 10}))

    def test_refused_changes_write_nothing_at_all(self):
        self.add(MON, hours=4), self.add(TUE, ts.ASSENZE, 8, "9.09")
        sent = self.add("2026-12-16", hours=8)
        with db.apri(self.db) as con:
            ts.segna_inviate(con, [sent])
        before, ok = self.hours(), {"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 5}
        for bad, force in (({"giorno": TUE, "cliente": ts.ASSENZE, "commessa": "9.09", "ore": 0}, True),
                           ({"giorno": "2026-12-16", "cliente": "AB", "commessa": "1.01", "ore": 6}, True),
                           ({"giorno": "2026-12-16", "cliente": "CD", "commessa": "2.02", "ore": 1}, False),
                           ({"giorno": MON, "cliente": "AB", "commessa": "inventata", "ore": 1}, True),
                           ({"giorno": MON, "cliente": "Nuovo", "commessa": "", "ore": 1}, True),
                           ({"giorno": "2026-11-30", "cliente": "AB", "commessa": "1.01", "ore": 1}, True),
                           ({"giorno": MON, "cliente": "CD", "commessa": "2.02", "ore": -1}, True),
                           ({"giorno": MON, "cliente": "CD", "commessa": "2.02"}, True),
                           ({"giorno": HOLIDAY, "cliente": "AB", "commessa": "1.01", "ore": 1}, False),
                           ({"giorno": SAT, "cliente": "AB", "commessa": "1.01", "ore": 1}, False),
                           ({"giorno": TUE, "cliente": "AB", "commessa": "1.01", "ore": 1}, False),
                           (dict(ok, ore=9), False), (ok, False)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.apply(ok, bad, forza=force)
            self.assertEqual(self.hours(), before)

    def test_a_sent_absence_does_not_block_the_work_of_that_day(self):
        with db.apri(self.db) as con:
            i = ts._inserisci(con, {"workdate": MON, "cliente": ts.ASSENZE, "posid": "9.09", "catshours": 4})
            ts.segna_inviate(con, [i])
        self.apply({"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 4})
        self.assertEqual(self.hours()[MON, "AB"], 4)

    def test_overtime_only_when_forced(self):
        self.apply({"giorno": SAT, "cliente": "AB", "commessa": "1.01", "ore": 3}, forza=True)
        self.assertEqual(self.hours(), {(SAT, "AB"): 3})

    def test_a_day_already_over_can_be_lowered(self):
        self.add(MON, hours=12)
        self.apply({"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 10})
        self.assertEqual(self.hours(), {(MON, "AB"): 10})

    def test_summary_knows_holidays_absences_and_sent_days(self):
        self.add(MON, hours=5), self.add(TUE, ts.ASSENZE, 8, "9.09", longtext="Ferie")
        with db.apri(self.db) as con:
            ts.segna_inviate(con, [self.add("2026-12-16", hours=8)])
            text = organizza.mostra(con, M, self.app, TODAY)
        line = {x[:10]: x for x in text.splitlines() if x.startswith("2026-12-")}
        for day, words in ((HOLIDAY, "Immacolata"), (MON, "mancano 3"), (TUE, "Ferie"), ("2026-12-16", "inviato"), (SAT, "fine settimana"),
                           ("2026-12-28", "futuro"), ("2026-12-17", "senza ore")):
            self.assertIn(words, line[day])
        self.assertIn("2.02", text)


class TestClientCheck(OrgBase):
    def check(self, reply="fatto il 14", readonly=True, alive=()):
        with open(os.path.join(self.app, "config.json")) as h:
            cfg = json.load(h)
        cfg["agenti"]["fake"].update(fondo_nuovo=["a", "-p", "{sessione}", "{istruzione}"], fondo=["a", "-p", "{sessione}"])
        if readonly:
            cfg["agenti"]["fake"]["sola_lettura"] = {"opzione": "--deny", "strumenti": ["Edit"]}
        with open(os.path.join(self.app, "config.json"), "w") as h:
            json.dump(cfg, h)

        def run(cmd, folder, c, fondo):
            with open(cmd[-1], encoding="utf-8") as f:
                self.launched.append((folder, f.read()))
            if isinstance(reply, Exception):
                raise reply
            return reply
        self.closed = []
        return organizza.verifica(M, "AB", "che cosa il 14?", self.app, self.db, avvia=run, vivi=lambda c: {x: "attivo" for x in alive},
                                  chiudi=lambda cod, c: self.closed.append(cod))

    def test_reads_only_answers_and_closes(self):
        self.assertEqual(self.check(), "fatto il 14")
        folder, script = self.launched[0]
        self.assertTrue(folder.endswith("AB"))
        self.assertIn("'--deny' 'Edit'", script)
        self.assertEqual(len(self.closed), 1)
        with db.apri(self.db) as con:
            c = db.contesto(con, self.closed[0])
            self.assertEqual((c["tipo"], c["cliente"], db.lista(con, "tutti")), (avanzamento.TECNICO, "AB", []))
            s = con.execute("SELECT sessione FROM sessioni").fetchone()[0]
        self.eventi("09:00", "09:20", sessione=s[:8])
        self.assertEqual(self.sinc(), [])                      # la verifica non diventa ore sul cliente

    def test_closes_even_when_it_fails(self):
        with self.assertRaises(RuntimeError):
            self.check(RuntimeError("x"))
        self.assertEqual(len(self.closed), 1)

    def test_refused_without_a_read_only_mode_or_when_running(self):
        with self.assertRaises(ValueError):
            self.check(readonly=False)
        code = (self.check(), self.closed[0])[1]
        with self.assertRaises(ValueError):
            self.check(alive=[code])


class TestReset(OrgBase):
    def rows(self):
        with db.apri(self.db) as con:
            return {(r["workdate"], r["cliente"]): r for r in ts.righe(con, M)}

    def reset(self, **k):
        with db.apri(self.db) as con:
            return organizza.azzera(con, M, **k)

    def fill(self):
        self.add(MON, hours=5, nr_ticket="EWM_054"), self.add(TUE, ts.ASSENZE, 8, "9.09"), self.add("2026-11-30", hours=8)
        with db.apri(self.db) as con:
            ts.segna_inviate(con, [self.sent_id(con)])

    def sent_id(self, con):
        return ts._inserisci(con, {"workdate": "2026-12-16", "cliente": "AB", "posid": "1.01", "catshours": 8, "ore_calcolate": 8})

    def test_clears_work_even_if_sent_but_not_absences_or_other_months(self):
        self.fill()
        out = self.reset()
        self.assertEqual((out["righe"], out["ore"], out["inviate"]), (2, 13, [{"giorno": "2026-12-16", "cliente": "AB", "commessa": "1.01", "ore": 8}]))
        rr = self.rows()
        self.assertEqual({k: r["catshours"] for k, r in rr.items()}, {(MON, "AB"): 0, (TUE, ts.ASSENZE): 8, ("2026-12-16", "AB"): 0})
        r = rr["2026-12-16", "AB"]
        self.assertEqual((r["inviata"], r["stato"], r["manuale"], rr[MON, "AB"]["nr_ticket"]), ("", "Bozza", 1, ""))
        with db.apri(self.db) as con:
            self.assertEqual(ts.righe(con, "2026-11")[0]["catshours"], 8)
        self.assertEqual(self.reset()["righe"], 0)

    def test_trial_writes_nothing_and_undo_restores_all(self):
        self.fill()
        before = self.rows()
        self.assertEqual(self.reset(prova=True)["righe"], 2)
        self.assertEqual(self.rows(), before)
        self.reset()
        self.undo()
        keys = ("catshours", "inviata", "stato", "manuale", "nr_ticket", "ore_prima")
        self.assertEqual({k: [r[x] for x in keys] for k, r in self.rows().items()}, {k: [r[x] for x in keys] for k, r in before.items()})

    def test_recalculation_does_not_bring_the_hours_back(self):
        self.eventi("09:00", "09:20")
        self.sinc()
        with db.apri(self.db) as con:
            month = con.execute("SELECT substr(workdate,1,7) FROM timesheet WHERE catshours>0").fetchone()[0]
            organizza.azzera(con, month)
        self.assertEqual([r["catshours"] for r in self.sinc()], [0])

    def test_bad_month(self):
        with db.apri(self.db) as con, self.assertRaises(ValueError):
            organizza.azzera(con, "%")


class TestAllFields(OrgBase):
    def test_changes_reach_every_field_and_undo_restores_them(self):
        self.add(MON, hours=4, nr_ticket="OLD")
        extra = {"descrizione": "d", "testo": "lungo", "tipo_ticket": "CR", "nr_ticket": "EWM_054", "cdc": "1", "tda": "2", "ordine": "3",
                 "tipo_attivita": "4", "stato": "Confermato"}
        self.apply(dict(extra, giorno=MON, cliente="AB", commessa="1.01", ore=4))
        with db.apri(self.db) as con:
            r = ts.righe(con, M)[0]
            self.assertIn("EWM_054", organizza.mostra(con, M, self.app, TODAY))
        self.assertEqual([r[k] for k in ("ltxa1", "longtext", "tipo_ticket", "nr_ticket", "skostl", "lstar", "raufnr", "awart", "stato")],
                         ["d", "lungo", "CR", "EWM_054", "1", "2", "3", "4", "Confermato"])
        self.undo()
        with db.apri(self.db) as con:
            r = ts.righe(con, M)[0]
        self.assertEqual((r["nr_ticket"], r["longtext"], r["stato"], r["testo_manuale"]), ("OLD", "lavoro", "Bozza", 0))

    def test_unknown_field_or_state_is_refused(self):
        for bad in ({"ticket": "X"}, {"stato": "Boh"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.apply(dict(bad, giorno=MON, cliente="AB", commessa="1.01", ore=1))
        self.assertEqual(self.hours(), {})


class TestPageAndCommand(OrgBase):
    def test_reset_from_api_and_command(self):
        import contextlib
        import io
        import task
        self.add(MON, hours=8)
        s = server.crea_server(self.db, 0, self.app)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

        def post(**body):
            c = http.client.HTTPConnection("127.0.0.1", s.server_address[1])
            c.request("POST", "/api/timesheet/azzera", json.dumps(body), {"Content-Type": "application/json"})
            return c.getresponse().status, self.hours()[MON, "AB"]
        self.assertEqual(post(mese=M, prova=True), (200, 8))
        self.assertEqual(post(mese=M), (200, 0))
        self.assertEqual(post(), (400, 0))
        self.undo()
        for extra, left in ((["--prova"], 8), ([], 0)):
            with contextlib.redirect_stdout(io.StringIO()):
                task.main(["organizza", "azzera", M] + extra, self.app, self.db)
            self.assertEqual(self.hours()[MON, "AB"], left)

    def test_api_changes_and_undoes_the_internal_timesheet(self):
        self.add(MON, hours=10)
        s = server.crea_server(self.db, 0, self.app, manda=lambda *a: self.fail("SAP"))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

        def post(**body):
            c = http.client.HTTPConnection("127.0.0.1", s.server_address[1])
            c.request("POST", "/api/timesheet/modifiche", json.dumps(dict(body, mese=M)), {"Content-Type": "application/json"})
            return c.getresponse().status, self.hours()[MON, "AB"]
        change = [{"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 8}]
        self.assertEqual(post(modifiche=change, prova=True), (200, 10))
        self.assertEqual(post(modifiche=change), (200, 8))
        self.assertEqual(post(annulla=True), (200, 10))
        self.assertEqual(post(annulla=True), (400, 10))
        self.assertEqual(post(), (400, 10))

    def test_route_passes_month_and_request(self):
        seen = []
        s = server.crea_server(self.db, 0, self.app, organizza_ore=lambda *a: seen.append(a) or {"codice": "abc123"})
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", s.server_address[1])
        c.request("POST", "/api/timesheet/organizza", json.dumps({"mese": M, "richiesta": "ciao"}), {"Content-Type": "application/json"})
        r = c.getresponse()
        self.assertEqual((r.status, json.loads(r.read())["codice"]), (200, "abc123"))
        self.assertEqual(seen, [(M, "ciao", self.app, self.db)])

    def test_command_line(self):
        import contextlib
        import io
        import task
        self.add(MON, hours=10)
        f = os.path.join(self.dir, "p.json")
        with open(f, "w", encoding="utf-8") as h:
            json.dump([{"giorno": MON, "cliente": "AB", "commessa": "1.01", "ore": 8}], h)

        def run(*a):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                task.main(["organizza"] + list(a), self.app, self.db)
            return out.getvalue()
        self.assertIn(MON, run("mostra", M))
        self.assertIn("PROVA", run("applica", M, "--file", f, "--prova"))
        self.assertEqual(self.hours()[MON, "AB"], 10)
        run("applica", M, "--file", f)
        self.assertEqual(self.hours()[MON, "AB"], 8)
        run("annulla", M)
        self.assertEqual(self.hours()[MON, "AB"], 10)
        with self.assertRaises(SystemExit):
            run("annulla", M)


if __name__ == "__main__":
    unittest.main()
