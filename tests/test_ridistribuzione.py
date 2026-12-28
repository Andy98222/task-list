"""Tasto «Ridistribuisci ore»: porta a 8 ore i giorni lavorati, si puo' annullare e non tocca cio' che ha deciso l'utente."""
import datetime as dt
import os
import sys
import unittest
import unittest.mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import db  # noqa: E402
import timesheet as ts  # noqa: E402
from test_timesheet import Base  # noqa: E402

TODAY = dt.date(2026, 12, 24)
MON, TUE, WED, FRI, SAT = "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-18", "2026-12-19"


class TestRedistribution(Base):
    def add(self, day, client, hours, **other):
        """Riga calcolata dal programma, non scritta a mano."""
        with db.apri(self.db) as con:
            ts.prepara(con)
            return ts._inserisci(con, dict({"workdate": day, "cliente": client, "posid": "1.01", "catshours": hours, "ore_calcolate": hours,
                                            "longtext": "lavoro %s %s" % (client, day)}, **other))

    def run_it(self):
        with db.apri(self.db) as con:
            return ts.ridistribuisci(con, "2026-12", self.app, TODAY)

    def rows(self):
        with db.apri(self.db) as con:
            return {(r["workdate"], r["cliente"]): r["catshours"] for r in ts.righe(con, "2026-12") if r["catshours"]}

    def per_day(self):
        out = {}
        for (day, _), h in self.rows().items():
            out[day] = out.get(day, 0) + h
        return out

    def test_excess_moves_to_the_nearest_short_day(self):
        self.add(MON, "A", 5), self.add(TUE, "A", 11)
        out = self.run_it()
        self.assertEqual(self.rows(), {(MON, "A"): 8, (TUE, "A"): 8})
        self.assertEqual((out["prima"], out["dopo"], out["spostate"]), (16, 16, 3))

    def test_a_client_missing_that_day_gets_a_row_with_its_own_text(self):
        self.add(MON, "A", 4), self.add(TUE, "B", 12)
        self.run_it()
        self.assertEqual(self.rows(), {(MON, "A"): 4, (MON, "B"): 4, (TUE, "B"): 8})
        with db.apri(self.db) as con:
            new = next(r for r in ts.righe(con, "2026-12") if r["workdate"] == MON and r["cliente"] == "B")
        self.assertEqual((new["posid"], new["longtext"]), ("1.01", "lavoro B " + TUE))

    def test_weekend_hours_move_to_working_days(self):
        self.add(FRI, "A", 4), self.add(SAT, "A", 4)
        self.run_it()
        self.assertEqual(self.per_day(), {FRI: 8})

    def test_too_many_or_too_few_hours_keep_the_proportions(self):
        for a, b in ((12, 12), (2, 2)):
            with self.subTest(a=a):
                with db.apri(self.db) as con:
                    ts.prepara(con)
                    con.execute("DELETE FROM timesheet")
                self.add(MON, "A", a), self.add(TUE, "B", b)
                self.run_it()
                self.assertEqual(self.rows(), {(MON, "A"): 8, (TUE, "B"): 8})

    def test_halves_are_kept_and_small_rows_survive(self):
        self.add(MON, "A", 15), self.add(MON, "B", 0.5), self.add(MON, "C", 0.5)
        self.run_it()
        self.assertEqual(self.per_day(), {MON: 8})
        self.assertEqual(self.rows()[MON, "B"], 0.5)

    def test_absences_confirmed_and_manual_rows_do_not_change(self):
        self.add(MON, ts.ASSENZE, 2), self.add(MON, "A", 12)
        self.add(TUE, "A", 3, stato="Confermato"), self.add(TUE, "B", 9)
        self.add(WED, "A", 1, manuale=1), self.add(WED, "B", 1)
        self.run_it()
        r = self.rows()
        self.assertEqual((r[MON, ts.ASSENZE], r[TUE, "A"], r[WED, "A"]), (2, 3, 1))
        self.assertEqual(self.per_day(), {MON: 8, TUE: 8, WED: 8})

    def test_days_without_work_and_future_days_stay_as_they_are(self):
        self.add(MON, "A", 10), self.add("2026-12-28", "A", 2)
        out = self.run_it()
        self.assertEqual(self.per_day(), {MON: 8, "2026-12-28": 2})
        self.assertIn(TUE, out["vuoti"])
        self.assertNotIn(SAT, out["vuoti"])

    def test_pressing_again_gives_the_same_result_and_undo_restores(self):
        self.add(MON, "A", 4), self.add(TUE, "B", 13), self.add(SAT, "C", 3)
        before = self.rows()
        self.run_it()
        first = self.rows()
        self.run_it()
        self.assertEqual(self.rows(), first)
        self.assertNotEqual(first, before)
        with db.apri(self.db) as con:
            ts.annulla_ridistribuzione(con, "2026-12")
        self.assertEqual(self.rows(), before)

    def test_recalculation_does_not_bring_the_old_hours_back(self):
        i = self.add(MON, "A", 10, ore_excel=10)
        self.run_it()
        with db.apri(self.db) as con:
            work = {(MON, "A"): {"ore": 10, "task": {}, "chiamate": ["x"]}}
            with unittest.mock.patch.object(ts, "_calcola", return_value=work):
                ts.sincronizza(con, self.app)
            self.assertEqual(con.execute("SELECT catshours FROM timesheet WHERE id=?", (i,)).fetchone()[0], 8)

    def test_a_row_edited_afterwards_belongs_to_the_user(self):
        i = self.add(MON, "A", 10)
        self.run_it()
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": i, "catshours": 7})
            ts.annulla_ridistribuzione(con, "2026-12")
        self.assertEqual(self.rows(), {(MON, "A"): 7})

    def test_hours_typed_beyond_the_day_go_to_a_day_with_only_decided_rows(self):
        self.add(TUE, "A", 3, stato="Confermato"), self.add(TUE, "B", 1, stato="Confermato"), self.add(TUE, "C", 1.5, manuale=1)
        self.add(WED, "A", 11, manuale=1)
        before = self.rows()
        self.run_it()
        self.assertEqual(self.rows(), {(TUE, "A"): 5.5, (TUE, "B"): 1, (TUE, "C"): 1.5, (WED, "A"): 8})
        with db.apri(self.db) as con:
            ts.annulla_ridistribuzione(con, "2026-12")
        self.assertEqual(self.rows(), before)

    def test_a_zero_typed_by_the_user_is_not_filled(self):
        self.add(MON, "A", 4), self.add(MON, "B", 0, manuale=1), self.add(TUE, "B", 12)
        self.run_it()
        self.assertEqual(self.rows(), {(MON, "A"): 8, (TUE, "B"): 8})

    def test_holidays_are_like_weekends(self):
        self.add("2026-12-07", "A", 5), self.add("2026-12-08", "A", 3)
        out = self.run_it()
        self.assertEqual(self.per_day(), {"2026-12-07": 8})
        self.assertNotIn("2026-12-08", out["vuoti"])

    def test_holiday_calendar(self):
        y = ts.festivi(2026, ["07/12"])
        for d in ("2026-01-01", "2026-04-06", "2026-05-01", "2026-10-04", "2026-12-08", "2026-12-25", "2026-12-26", "2026-12-07"):
            self.assertIn(d, y)
        self.assertNotIn("2025-10-04", ts.festivi(2025))
        self.assertIn("2027-03-29", ts.festivi(2027))               # lunedì dell'Angelo
        self.assertTrue(ts.feriale("2026-12-09") and not ts.feriale("2026-12-08") and not ts.feriale(SAT))

    def test_days_already_sent_are_closed(self):
        i = self.add(MON, "A", 6)
        with db.apri(self.db) as con:
            ts.segna_inviate(con, [i])
        self.add(TUE, "B", 10), self.add(WED, "B", 4)
        self.run_it()
        self.assertEqual(self.per_day(), {MON: 6, TUE: 8, WED: 8})
        self.assertNotIn((MON, "B"), self.rows())

    def test_page_button_and_undo(self):
        import http.client
        import json
        import threading
        import server
        self.add(MON, "A", 10, manuale=0, ore_excel=10)
        s = server.crea_server(self.db, 0, cartella=self.app)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

        def post(body):
            c = http.client.HTTPConnection("127.0.0.1", s.server_address[1])
            c.request("POST", "/api/timesheet/ridistribuisci", json.dumps(body), {"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        code, out = post({"mese": "2026-12"})
        self.assertEqual((code, out["dopo"] % 8), (200, 0), out)
        self.assertEqual(post({"mese": "2026-12", "annulla": True})[0], 200)
        self.assertEqual(self.rows(), {(MON, "A"): 10})
        self.assertEqual(post({"mese": "x"})[0], 400)


if __name__ == "__main__":
    unittest.main()
