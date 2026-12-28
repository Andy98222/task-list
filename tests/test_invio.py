"""Assenze dalle mail inviate, descrizioni corte per CAT2, preparazione e invio di ore e rimborso spese (SAP finto)."""
import datetime as dt
import json
import os
import sys
import unittest
import unittest.mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import assenze  # noqa: E402
import db  # noqa: E402
import fonti  # noqa: E402
import http.client  # noqa: E402
import re  # noqa: E402
import threading  # noqa: E402

import impostazioni  # noqa: E402
import invio  # noqa: E402
import sapgui  # noqa: E402
import server  # noqa: E402
import timesheet as ts  # noqa: E402
from test_timesheet import Base  # noqa: E402

ORARIO = ["09:00-13:00", "14:00-18:00"]


def sent(rif, text, subject="Permesso", when="2026-12-02T10:00:00"):
    return {"fonte": "mail-inviata", "rif": rif, "data": when[:16].replace("T", " "), "data_iso": when, "mittente": "io a capo", "email": "",
            "destinatari": ["capo@x.it"], "oggetto": subject, "testo": text, "link": "", "allegati": []}


class TestAbsenceHours(unittest.TestCase):
    def test_only_working_hours_count(self):
        for start, end, hours in (("11:00", "14:00", 2), ("11:00", "15:00", 3), ("", "14:00", 4), ("", "", 8), ("13:00", "14:00", 0), ("16:30", "", 1.5)):
            self.assertEqual(assenze.ore(start, end, ORARIO), hours, (start, end))


class TestAbsences(Base):
    def setUp(self):
        super().setUp()
        p = os.path.join(self.app, "config.json")
        with open(p) as f:
            cfg = json.load(f)
        with open(p, "w") as f:
            json.dump(dict(cfg, ia={"tipo": "cli", "comando": ["finta"]}), f)

    def read(self, mails, answer=None):
        self.asked = []

        def ai(cfg, prompt):
            self.asked.append(prompt)
            return json.dumps({"assenze": answer or []})

        class Sent(fonti.MessageSource):
            kind = "inviate"

            def fetch_since(self, since, tmp):
                return fonti.Reading(list(mails))
        return assenze.aggiorna(self.db, self.app, "2026-12", fonti_inviate=[Sent()], esegui=ai)

    def row(self):
        return [(r["workdate"], r["catshours"], r["posid"], r["awart"], r["ltxa1"]) for r in self.sinc() if r["cliente"] == ts.ASSENZE]

    def test_permission_becomes_a_row_on_its_order(self):
        self.commessa(ts.ASSENZE, "1.01", awart="VF01")
        self.read([sent("a", "venerdì 4 dalle 11 alle 14 per appuntamenti in banca")], [{"n": 0, "giorno": "2026-12-04", "dalle": "11:00", "alle": "14:00", "tipo": "permesso"}])
        self.assertEqual(self.row(), [("2026-12-04", 2, "1.01", "VF01", "Permesso")])      # il motivo resta fuori

    def test_holidays_skip_the_weekend(self):
        self.read([sent("a", "sono in ferie dal 10 al 14")], [{"n": 0, "giorno": "2026-12-10", "al": "2026-12-14", "tipo": "ferie"}])
        self.assertEqual([(r[0], r[1], r[4]) for r in self.row()], [("2026-12-10", 8, "Ferie"), ("2026-12-11", 8, "Ferie"), ("2026-12-14", 8, "Ferie")])

    def test_ai_sees_only_matching_mails_and_only_once(self):
        mails = [sent("a", "testo qualsiasi", "Offerta"), sent("b", "mi dovrò assentare il 4")]
        self.read(mails, [{"n": 0, "giorno": "2026-12-04", "tipo": "permesso"}])
        self.assertNotIn("Offerta", self.asked[0])
        self.read(mails)
        self.assertEqual(self.asked, [])
        self.assertEqual(len(self.row()), 1)

    def test_cancelled_absence_disappears(self):
        self.read([sent("a", "permesso il 4")], [{"n": 0, "giorno": "2026-12-04", "tipo": "permesso"}])
        self.assertEqual(len(self.row()), 1)
        self.read([sent("b", "annullo il permesso del 4")], [{"n": 0, "giorno": "2026-12-04", "tipo": "permesso", "annulla": True}])
        self.assertEqual(self.row(), [])

    def test_blocked_words_never_reach_the_ai(self):
        self.read([sent("a", "ferie. la password è x")])
        self.assertEqual(self.asked, [])

    def test_invalid_answer_leaves_the_mail_for_next_time(self):
        with self.assertRaises(ValueError):
            self.read([sent("a", "permesso")], [{"n": 0, "giorno": "boh", "tipo": "permesso"}])
        self.read([sent("a", "permesso")], [{"n": 0, "giorno": "2026-12-04", "tipo": "permesso"}])
        self.assertEqual(len(self.row()), 1)


class TestShortDescriptions(Base):
    def setUp(self):
        super().setUp()
        p = os.path.join(self.app, "config.json")
        with open(p) as f:
            c = json.load(f)
        with open(p, "w") as f:
            json.dump(dict(c, ia={"tipo": "cli", "comando": ["finta"]}), f)

    LONG = "Correzione exit IDoc DESADV: eliminazione posizioni di imballo con soli segmenti figli"

    def prepare(self, **commessa):
        self.commessa(**commessa)
        with db.apri(self.db) as con:
            self.id = ts.salva_riga(con, {"workdate": "2026-12-22", "cliente": "AB", "posid": "100.04", "catshours": 2, "longtext": self.LONG})["id"]
        return self.sinc()[0]

    def test_order_description_wins(self):
        self.assertEqual(self.prepare(ltxa1="Supporto AMS")["ltxa1"], "Supporto AMS")

    def test_without_order_description_text_is_cut_on_a_word(self):
        r = self.prepare()
        self.assertEqual(r["ltxa1"], "Correzione exit IDoc DESADV")
        self.assertEqual(r["longtext"], self.LONG)

    def test_ai_shortens_and_result_is_kept_within_the_limit(self):
        self.prepare()
        calls = []

        def ai(cfg, prompt):
            calls.append(prompt)
            return json.dumps({"testi": [{"n": 0, "breve": "Fix IDoc DESADV imballi " + "x" * 60}]})
        for _ in range(2):
            ts.accorcia(self.db, self.app, ai)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.sinc()[0]["ltxa1"], "Fix IDoc DESADV imballi")

    def test_confirmed_row_changes_only_if_its_text_was_just_cut(self):
        self.prepare()
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": self.id, "stato": "Confermato"})
        ts.accorcia(self.db, self.app, lambda c, p: json.dumps({"testi": [{"n": 0, "breve": "Fix IDoc"}]}))
        self.assertEqual(self.sinc()[0]["ltxa1"], "Fix IDoc")
        with db.apri(self.db) as con:
            con.execute("UPDATE ts_brevi SET breve='Altro'")
        self.assertEqual(self.sinc()[0]["ltxa1"], "Fix IDoc")

    def test_a_shorter_limit_asks_again_only_for_longer_ones(self):
        self.prepare()
        ts.accorcia(self.db, self.app, lambda c, p: json.dumps({"testi": [{"n": 0, "breve": "Fix IDoc DESADV e imballi figli"}]}))
        p = os.path.join(self.app, "config.json")
        with open(p) as f:
            c = json.load(f)
        c["timesheet"]["descrizione_max"] = 20
        with open(p, "w") as f:
            json.dump(c, f)
        self.assertEqual(ts.accorcia(self.db, self.app, lambda c, p: json.dumps({"testi": [{"n": 0, "breve": "Fix IDoc"}]})), 1)
        self.assertEqual(self.sinc()[0]["ltxa1"], "Fix IDoc")

    def test_written_by_hand_stays(self):
        self.prepare(ltxa1="Supporto AMS")
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": self.id, "ltxa1": "La mia"})
            c = ts.commesse(con)[0]
            ts.salva_commessa(con, {"id": c["id"], "ltxa1": "Altro"})
        self.assertEqual(self.sinc()[0]["ltxa1"], "La mia")


class TestPrepare(Base):
    def add(self, day, hours, client="AB", posid="100.04", **k):
        with db.apri(self.db) as con:
            return ts.salva_riga(con, dict(k, workdate=day, cliente=client, posid=posid, catshours=hours))

    def conf(self, **k):
        with open(os.path.join(self.app, "config.json")) as f:
            c = json.load(f)
        c.update(k)
        return c

    def test_week_rows_with_defaults_and_warnings(self):
        self.commessa()
        self.add("2026-12-21", 8, ltxa1="Uno")
        self.add("2026-12-22", 2, client="(interno)", posid="")
        self.add("2026-12-23", 0)
        self.add("2026-12-28", 8)
        self.add("2026-11-30", 8)
        with db.apri(self.db) as con:                # prima di timesheet.dal non si invia nulla
            self.assertEqual(invio.prepara_ore(con, "2026-12-01", self.conf())["righe"], [])
        with db.apri(self.db) as con:
            p = invio.prepara_ore(con, "2026-12-23", self.conf(invio={"lstar": "ZAA", "awart": "0800"}))
        self.assertEqual((p["lunedi"], [(r["workdate"], r["catshours"], r["lstar"], r["awart"]) for r in p["righe"]]),
                         ("2026-12-21", [("2026-12-21", 8, "ZAA", "0800")]))
        self.assertTrue(any("senza commessa" in a for a in p["avvisi"]))

    def test_expenses_only_on_worked_weekdays(self):
        for d, h, c in (("2026-12-01", 8, "AB"), ("2026-12-02", 8, ts.ASSENZE), ("2026-12-03", 0, "AB"), ("2026-12-04", 1, "AB"), ("2026-12-05", 4, "AB")):
            self.add(d, h, c)
        with db.apri(self.db) as con:
            p = invio.prepara_spese(con, "2026-12", self.conf(rimborso={"max_indennita": 1}))
        self.assertEqual([(g["data"], g["pasto"], g["indennita"]) for g in p["giorni"]], [("2026-12-01", True, True), ("2026-12-04", True, False)])

    def test_trip_from_the_chosen_days(self):
        t = invio.trasferta({"mese": "2026-12", "pasto": ["2026-12-01", "2026-12-04"], "indennita": ["2026-12-04"], "motivo": "Cliente", "wbs": "1.02"},
                            {"rimborso": {"indennita_importo": 45, "localita": "Milano"}})
        self.assertEqual((t["inizio"], t["fine"], t["motivo"], t["wbs"], t["localita"]), ("2026-12-01", "2026-12-31", "Cliente", "1.02", "Milano"))
        self.assertEqual([(r["codice"], r["data"], r["importo"]) for r in t["righe"]], [("BPAS", "2026-12-01", 0), ("BPAS", "2026-12-04", 0), ("INTQ", "2026-12-04", 45)])
        for wrong in ({"pasto": ["2026-11-30"]}, {"pasto": []}, {"pasto": ["x"]}):
            with self.assertRaises(ValueError):
                invio.trasferta(dict({"mese": "2026-12", "indennita": [], "motivo": "m", "wbs": "w"}, **wrong), {})


class TestPage(Base):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.srv = server.crea_server(self.db, 0, self.app, manda=lambda what, data, cfg: self.sent.append((what, data)) or {"scritte": 1, "saltate": [], "salvato": False, "messaggio": ""})
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.commessa()
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"workdate": "2026-12-21", "cliente": "AB", "posid": "100.04", "catshours": 8})

    def call(self, path, body=None, token=""):
        port = self.srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % port, "X-Token": token})
        r = c.getresponse()
        return r.status, r.read().decode("utf-8")

    def test_preview_then_send_only_with_the_page_token(self):
        code, text = self.call("/api/invio/ore?giorno=2026-12-23")
        self.assertEqual((code, len(json.loads(text)["righe"])), (200, 1))
        self.assertEqual(self.call("/api/invio/ore", {"giorno": "2026-12-21"})[0], 403)
        self.assertEqual(self.sent, [])
        token = re.search('data-token="([^"]+)"', self.call("/timesheet")[1]).group(1)
        self.assertEqual(self.call("/api/impostazioni", {"modifiche": []}, token)[0], 403)            # non apre le Impostazioni
        self.assertEqual(self.call("/api/invio/ore", {"giorno": "2026-12-21"}, token)[0], 200)
        self.assertEqual(self.call("/api/invio/ore", {"giorno": "2026-12-07"}, token)[0], 400)      # settimana vuota
        self.assertEqual(self.call("/api/invio/spese", {"mese": "2026-12", "pasto": ["2026-12-21"], "indennita": [], "motivo": "m", "wbs": "w"}, token)[0], 200)
        self.assertEqual([(w, len(d["righe"])) for w, d in self.sent], [("ore", 1), ("spese", 1)])


    def test_sent_rows_are_marked_and_not_sent_again(self):
        token = re.search('data-token="([^"]+)"', self.call("/timesheet")[1]).group(1)
        with db.apri(self.db) as con:
            i = con.execute("SELECT id FROM timesheet").fetchone()[0]
        reply = {"scritte": 1, "saltate": [], "salvato": False, "messaggio": "", "id_scritte": [i], "id_presenti": []}
        self.srv.shutdown()
        srv = server.crea_server(self.db, 0, self.app, manda=lambda *a: dict(reply))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.srv = srv
        token = re.search('data-token="([^"]+)"', self.call("/timesheet")[1]).group(1)

        def left():
            x = json.loads(self.call("/api/invio/ore?giorno=2026-12-21")[1])
            return len(x["righe"]), x["gia_inviate"]
        self.call("/api/invio/ore", {"giorno": "2026-12-21"}, token)
        self.assertEqual(left(), (1, 0))                            # compilate ma non salvate: ancora da inviare
        reply["salvato"] = True
        self.call("/api/invio/ore", {"giorno": "2026-12-21"}, token)
        self.assertEqual(left(), (0, 1))
        with db.apri(self.db) as con:
            ts.salva_riga(con, {"id": i, "catshours": 7})
        self.assertEqual(left(), (1, 0))                            # cambiata dopo: torna fra quelle da guardare
        self.assertEqual(self.call("/api/timesheet/inviate", {"ids": [i]})[0], 200)
        self.assertEqual(left(), (0, 1))


class TestTarget(unittest.TestCase):
    def test_target_is_abstract_and_configurable(self):
        with self.assertRaises(TypeError):
            invio.SendTarget()
        self.assertIsInstance(invio.crea({"invio": {"connessione": "X"}}), sapgui.SapGuiTarget)
        with self.assertRaisesRegex(ValueError, "fax.*sapgui"):
            invio.crea({"invio": {"metodo": "fax"}})

    def test_settings_offer_the_methods(self):
        v = {x["percorso"]: x for x in impostazioni._voci({})}
        self.assertEqual(v["invio/metodo"]["opzioni"], ["sapgui"])
        for p in ("invio/salva", "invio/connessione", "rimborso/pasto_codice", "rimborso/indennita_importo", "assenze/orario", "timesheet/descrizione_max"):
            self.assertIn(p, v)


# ---------- SAP finto ----------

class Obj:
    def __init__(self, **k):
        self.__dict__.update(dict({"Text": "", "Type": "", "Changeable": True, "ScreenTop": 0, "ScreenLeft": 0, "Id": "", "Name": "", "Tooltip": ""}, **k))


class Coll(list):
    Count = property(len)

    def ElementAt(self, i):
        return self[i]


class Table(Obj):
    """Controllo a tabella: mostra `VisibleRowCount` righe a partire dalla posizione della barra."""
    def __init__(self, titles, rows, visible=3, total=20):
        super().__init__(Type="GuiTableControl")
        self.Columns = Coll(Obj(Title=t) for t in titles)
        self.data = [list(r) for r in rows] + [[""] * len(titles) for _ in range(total - len(rows))]
        self.locked, self.missing = set(), set()
        self.VisibleRowCount, self.RowCount = visible, total
        self.VerticalScrollbar = Obj(Position=0, Maximum=total - visible)

    def GetCell(self, row, col):
        table, r = self, self.VerticalScrollbar.Position + row
        if (r, col) in self.missing:
            raise RuntimeError("cella inesistente")

        class Cell:
            Changeable = (r, col) not in table.locked

            @property
            def Text(self):
                return table.data[r][col]

            @Text.setter
            def Text(self, v):
                if not self.Changeable:
                    raise RuntimeError("campo bloccato")
                table.data[r][col] = v
        return Cell()


class Session:
    """Una schermata iniziale con etichette e campi; F5 apre la tabella."""
    def __init__(self, first, second, message=("S", "")):
        self.screens, self.keys, self.message, self.now, self.txn = [first, second], [], message, 0, ""
        self.question, self.answered, self.inside = "", "", None
        self.popup, self.combo = None, Obj(Type="GuiComboBox", Key="01", Entries=Coll([Obj(Key="01", Value="Norma"), Obj(Key="02", Value="Attività in sede  ")]))
        self.Info = Obj(SystemName="ABC", User="ME")

    def StartTransaction(self, t):
        self.txn = t

    def FindById(self, i, raise_=True):
        if i == "wnd[0]/usr":
            return Obj(Children=Coll(self.screens[self.now]))
        if i == "wnd[0]/sbar":
            return Obj(MessageType=self.message[0], Text=self.message[1])
        if i == "wnd[0]":
            return Obj(SendVKey=self.press, Text="Finestra")
        if i.startswith("wnd[1]") and self.popup:
            return Obj(Text=self.popup, SendVKey=self.confirm, Children=Coll(self.inside or [self.combo]))
        return None

    def confirm(self, k):
        self.popup, self.now = None, 1

    def press(self, k):
        self.keys.append(k)
        if k == 5:
            self.now = 1
        if k == 6:
            self.popup = "Selezionare struttura trasferta"
        if k == 11 and self.question:
            self.popup, self.inside = self.question, [Obj(Type="GuiButton", Text=t, Press=lambda t=t: self.answer(t)) for t in (" Sì", " No")]

    def answer(self, t):
        self.popup, self.answered = None, t.strip()


def form(*labels):
    out = []
    for i, name in enumerate(labels):
        out += [Obj(Type="GuiLabel", Text=name, ScreenTop=i * 20, ScreenLeft=0), Obj(Type="GuiCTextField", Text="", ScreenTop=i * 20 + 1, ScreenLeft=100, Name=name)]
    return out


CAT = ["T..", "CdC mitt.", "TdA", "Elemento WBS destinatario", "Ordine ric.", "Tp. att.", "Descrizione attività", "Tipo Ticket", "Nr. Ticket", "Definizione",
       "LU  21.12", "Da", "A", "MA  22.12", "Da", "A"]


def cat_row(posid="", text="", mon="", tue=""):
    return ["", "123456" if posid else "", "ZAA", posid, "", "0800", text, "", "", "", mon, "", "", tue, "", ""] if posid else [""] * 10 + [mon, "", "", tue, "", ""]


def hours(day, h, posid="1.01", text="Uno"):
    return {"workdate": day, "catshours": h, "skostl": "123456", "lstar": "ZAA", "posid": posid, "raufnr": "", "awart": "0800", "ltxa1": text, "tipo_ticket": "", "nr_ticket": ""}


class TestConnection(unittest.TestCase):
    def test_found_by_name_or_by_system_and_client(self):
        def conn(name, system, client):
            return Obj(Description=name, Children=Coll([Obj(Info=Obj(SystemName=system, Client=client))]))
        a, b = conn("ABC 700", "QDE", "700"), conn("ERP GRUPPO", "ABC", "700")
        self.assertIs(sapgui._collegamento(Obj(Children=Coll([b])), "ABC 700"), b)
        self.assertIs(sapgui._collegamento(Obj(Children=Coll([b, a])), "ABC 700"), a)
        self.assertIsNone(sapgui._collegamento(Obj(Children=Coll([b])), "ABC 100"))


class TestCat2(unittest.TestCase):
    def send(self, existing, rows, save=False, period="21.12.2026", **k):
        self.table = Table(CAT, [cat_row(mon="0,00", tue="0,00")] + existing)
        self.table.locked = {(0, c) for c in range(len(CAT))} | {(r, 1) for r in range(20)}       # totali e CdC
        self.table.missing = {(0, c) for c in range(1, 7)}
        head = form("Periodo acquisizione")
        head[1].Text = period
        self.ses = Session(form("Profilo d'acq.", "Data iniziale", "C.I.D."), head + [self.table], **k)
        t = sapgui.SapGuiTarget({"invio": {"connessione": "X", "profilo": "Z-1"}, "timesheet": {"pernr": "123456"}}, apri=lambda c: self.ses)
        return t.send_hours({"lunedi": "2026-12-21", "righe": rows}, save)

    def test_writes_rows_beyond_the_visible_ones_without_saving(self):
        rows = [hours("2026-12-21", 2, "1.0%d" % i, "T%d" % i) for i in range(1, 6)] + [hours("2026-12-22", 1.5, "1.01", "T1")]
        out = self.send([], rows)
        self.assertEqual(self.ses.txn, "CAT2")
        self.assertEqual([f.Text for f in self.ses.screens[0] if f.Type != "GuiLabel"], ["Z-1", "21.12.2026", "123456"])
        self.assertEqual([(r[3], r[6], r[10], r[13]) for r in self.table.data[1:7]], [("1.01", "T1", "2,00", "1,50")] + [("1.0%d" % i, "T%d" % i, "2,00", "") for i in range(2, 6)] + [("", "", "", "")])
        self.assertEqual((out["scritte"], out["salvato"]), (6, False))
        self.assertNotIn(11, self.ses.keys)

    def test_hours_already_in_sap_are_not_written_twice(self):
        out = self.send([cat_row("1.01", "Scritta a mano", "4,00")], [hours("2026-12-21", 2), hours("2026-12-22", 3)])
        self.assertEqual((out["scritte"], len(out["saltate"])), (1, 1))
        self.assertEqual((self.table.data[1][10], self.table.data[2][13]), ("4,00", "3,00"))

    def test_tells_which_rows_were_written_and_which_were_already_there(self):
        rows = [dict(hours("2026-12-21", 4), id=1), dict(hours("2026-12-22", 3), id=2)]
        out = self.send([cat_row("1.01", "Scritta a mano", "4,00")], rows)
        self.assertEqual((out["id_scritte"], out["id_presenti"]), ([2], [1]))
        out = self.send([cat_row("1.01", "Scritta a mano", "5,00")], rows)
        self.assertEqual(out["id_presenti"], [])                    # ore diverse: decide l'utente

    def test_saves_only_if_asked_and_without_errors(self):
        self.assertTrue(self.send([], [hours("2026-12-21", 2)], True)["salvato"])
        self.assertIn(11, self.ses.keys)
        with self.assertRaisesRegex(sapgui.ErroreSap, "WBS bloccato"):
            self.send([], [hours("2026-12-21", 2)], True, message=("E", "WBS bloccato"))
        self.assertNotIn(11, self.ses.keys)

    def test_locked_personnel_number_is_left_alone_only_if_right(self):
        for value, error in (("123456", None), ("999999", "C.I.D")):
            f = form("C.I.D.")[1]
            f.Text, f.Changeable = value, False
            v = sapgui.Schermata(Session(form("C.I.D.")[:1] + [f], []))
            if error:
                with self.assertRaisesRegex(sapgui.ErroreSap, error):
                    v.compila("C.I.D", "123456")
            else:
                v.compila("C.I.D", "123456")

    def test_wrong_week_or_column_stops_before_writing(self):
        with self.assertRaisesRegex(sapgui.ErroreSap, "28.12"):
            self.send([], [hours("2026-12-21", 1), hours("2026-12-28", 2)])
        self.assertEqual(self.table.data[1][3], "")
        with self.assertRaisesRegex(sapgui.ErroreSap, "22.12.2025"):
            self.send([], [hours("2026-12-22", 1)], period="22.12.2025")                   # stessi giorni, altro anno
        self.assertEqual(self.table.data[1][3], "")


class TestPr05(unittest.TestCase):
    TRIP = {"inizio": "2026-12-01", "fine": "2026-12-31", "motivo": "Cliente", "localita": "Milano", "paese": "IT", "tipo": "S", "wbs": "1.02", "struttura": "Attività in sede",
            "righe": [{"codice": "BPAS", "data": "2026-12-01", "importo": 0, "divisa": "EUR"}, {"codice": "INTQ", "data": "2026-12-01", "importo": 45, "divisa": "EUR"}]}

    def send(self, trips=(), save=False, question=""):
        lst = Table(["Stato", "Trasferta", "Partenza"], [["", str(i), d] for i, d in enumerate(trips)])
        self.table = Table(["N.", "TpSp.", "Definizione", "Importo", "Divisa", "Data"], [])
        self.form = form("Inizio", "Fine", "Motivo", "Loc.", "Paese", "TTr.c.n", "100%")
        for i in (6, 12):                                   # in SAP «Loc.» e «100%» sono campi bloccati
            self.form[i].Type, self.form[i].Changeable = "GuiTextField", False
        self.end_time = Obj(Type="GuiCTextField", Text="00:00", ScreenTop=21, ScreenLeft=200)
        self.form.append(self.end_time)
        self.ses = Session(form("C.I.D.") + [lst], self.form + [self.table])
        self.ses.question = question
        t = sapgui.SapGuiTarget({"invio": {"connessione": "X"}, "timesheet": {"pernr": "1"}}, apri=lambda c: self.ses)
        return t.send_expenses(self.TRIP, save)

    def test_fills_header_and_receipts(self):
        out = self.send(["01.11.2026"])
        self.assertEqual([f.Text for f in self.form[1:14:2]], ["01.12.2026", "31.12.2026", "Cliente", "Milano", "IT", "S", "1.02"])
        self.assertEqual([(r[1], r[3], r[4], r[5]) for r in self.table.data[:2]], [("BPAS", "0,00", "EUR", "01.12.2026"), ("INTQ", "45,00", "EUR", "01.12.2026")])
        self.assertEqual((out["scritte"], out["salvato"]), (2, False))
        self.assertEqual((self.ses.combo.Key, self.end_time.Text), ("02", "24:00"))

    def test_choosing_the_structure_may_close_the_window_by_itself(self):
        class Combo(Obj):
            def __setattr__(self, k, v):
                super().__setattr__(k, v)
                if k == "Key" and v == "02":
                    self.ses.confirm(0)
        s = Session([], [])
        s.combo = Combo(Type="GuiComboBox", Key="01", Entries=s.combo.Entries, ses=s)
        s.popup = "Selezionare struttura trasferta"
        sapgui.Schermata(s).scegli("Attività in sede")
        self.assertEqual((s.popup, s.combo.Key), (None, "02"))

    def test_rows_lost_by_sap_stop_before_saving(self):
        with unittest.mock.patch.object(sapgui.Griglia, "scrivi", lambda *a: None):
            with self.assertRaisesRegex(sapgui.ErroreSap, "rilette"):
                self.send(save=True)
        self.assertNotIn(11, self.ses.keys)

    def test_saving_answers_the_known_question_only(self):
        self.assertTrue(self.send(save=True, question="Tipo Trasferta")["salvato"])
        self.assertEqual(self.ses.answered, "No")
        with unittest.mock.patch.object(TestPr05, "TRIP", dict(self.TRIP, presso_cliente=True)):
            self.send(save=True, question="Tipo Trasferta")
        self.assertEqual(self.ses.answered, "Sì")
        with self.assertRaisesRegex(sapgui.ErroreSap, "Altra domanda"):
            self.send(save=True, question="Altra domanda")
        self.assertEqual(self.ses.answered, "")

    def test_unknown_structure_stops(self):
        with self.assertRaisesRegex(sapgui.ErroreSap, "Norma, Attività in sede"):
            t = dict(self.TRIP, struttura="Altro")
            with unittest.mock.patch.object(TestPr05, "TRIP", t):
                self.send()

    def test_month_already_present_is_not_created_twice(self):
        with self.assertRaisesRegex(sapgui.ErroreSap, "già"):
            self.send(["01.12.2026"], True)
        self.assertEqual(self.ses.keys, [0])


if __name__ == "__main__":
    unittest.main()
