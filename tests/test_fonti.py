"""Fonti dei messaggi: il giro conosce solo l'interfaccia, il metodo di lettura si sceglie in configurazione."""
import os
import sys
import unittest
from unittest import mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import aggiorna  # noqa: E402
import db  # noqa: E402
import fonti  # noqa: E402
import impostazioni  # noqa: E402
from test_tutto import CFG, Base, IAFinta, inviata, mail  # noqa: E402


class FakeSource(fonti.MessageSource):
    def __init__(self, kind="teams", name="", reading=None, error=None, required=False):
        self.kind, self.name, self.reading, self.error, self.required = kind, name, reading, error, required
        self.asked = []

    def fetch_since(self, since, tmp):
        self.asked.append((since, os.path.isdir(tmp)))
        if self.error:
            raise self.error
        return self.reading or fonti.Reading([])


class TestInterface(unittest.TestCase):
    def test_source_without_fetch_cannot_be_created(self):
        class Incomplete(fonti.MessageSource):
            pass
        with self.assertRaises(TypeError):
            Incomplete()


class TestFactory(unittest.TestCase):
    def created(self, **cfg):
        return [(type(s).__name__, s.kind, s.name) for s in fonti.create_sources(dict(CFG, **cfg), QUI)]

    def test_one_source_per_mailbox_and_account(self):
        self.assertEqual(self.created(mail={"caselle": ["Due@example.org"]}, teams={"account": ["Tre@example.org"]}), [
            ("OutlookInboxSource", "mail", ""), ("OutlookSentSource", "inviate", ""),
            ("OutlookInboxSource", "mail", "due@example.org"), ("OutlookSentSource", "inviate", "due@example.org"),
            ("TeamsBrowserSource", "teams", ""), ("TeamsBrowserSource", "teams", "tre@example.org")])

    def test_disabled_sources_are_not_created(self):
        self.assertEqual(self.created(mail={"attivo": False, "inviate": False}, teams={"attivo": False}), [])

    def test_method_comes_from_configuration(self):
        class Api(FakeSource):
            def __init__(self, cfg, cartella, name=""):
                super().__init__("teams", name)
        with mock.patch.dict(fonti.METHODS["teams"], {"api": Api}):
            self.assertEqual(self.created(mail={"attivo": False, "inviate": False}, teams={"metodo": "api"}), [("Api", "teams", "")])

    def test_unknown_method_is_refused(self):
        with self.assertRaisesRegex(ValueError, "piccione.*browser"):
            self.created(teams={"metodo": "piccione"})

    def test_only_main_inbox_is_required(self):
        s = fonti.create_sources(dict(CFG, mail={"caselle": ["due@example.org"]}), QUI)
        self.assertEqual([(x.kind, x.name) for x in s if x.required], [("mail", "")])


class TestSettings(unittest.TestCase):
    def voice(self, path):
        return next(v for v in impostazioni._voci(CFG) if v["percorso"] == path)

    def test_only_available_methods_are_offered(self):
        for path, kind in (("mail/metodo", "mail"), ("teams/metodo", "teams")):
            v = self.voice(path)
            self.assertEqual(v["opzioni"], list(fonti.METHODS[kind]))
            self.assertIn(v["predefinito"], v["opzioni"])
            self.assertEqual(set(v["nomi"]), set(v["opzioni"]))

    def test_a_new_method_appears_by_itself(self):
        with mock.patch.dict(fonti.METHODS["teams"], {"api": FakeSource}):
            v = self.voice("teams/metodo")
        self.assertEqual((v["opzioni"], v["nomi"]["api"]), (["browser", "api"], "api"))

    def test_mail_method_must_exist_for_inbox_and_sent(self):
        with mock.patch.dict(fonti.METHODS["mail"], {"api": FakeSource}):
            self.assertEqual(self.voice("mail/metodo")["opzioni"], ["outlook"])


class TestRun(Base):
    def run_with(self, *sources, decisions=()):
        return aggiorna.giro(self.dir, CFG, fonti_giro=list(sources), esegui=IAFinta(list(decisions)), dbpath=self.db, valutatori=[])

    def state(self, k):
        with db.apri(self.db) as con:
            return db.leggi_stato(con, k)

    def test_unknown_kind_of_source_is_read_and_resumed(self):
        s = FakeSource("jira", "x", fonti.Reading([dict(mail(1, "ticket"), fonte="jira")], "2026-12-21T09:00:00"))
        self.assertEqual(self.run_with(s, decisions=[("nuovo", "a")])["nuovi"], 1)
        self.assertEqual(self.state("ultimo_jira:x"), "2026-12-21T09:00:00")
        self.run_with(s)
        self.assertEqual(s.asked[1], ("2026-12-21T09:00:00", True))

    def test_optional_source_failing_does_not_stop_the_others(self):
        bad = FakeSource("teams", error=RuntimeError("giu'"))
        good = FakeSource("mail", reading=fonti.Reading([mail(1, "x")], "2026-12-21T10:00:00"))
        self.assertEqual(self.run_with(bad, good, decisions=[("nuovo", "a")])["nuovi"], 1)
        self.assertEqual(self.state("ultimo_teams"), "")

    def test_required_source_failing_stops_the_run(self):
        with self.assertRaises(RuntimeError):
            self.run_with(FakeSource("mail", error=RuntimeError("giu'"), required=True))

    def test_incomplete_element_is_a_source_error(self):
        e = mail(1, "x")
        del e["rif"]
        with self.assertLogs(level="WARNING") as log:
            self.run_with(FakeSource("teams", reading=fonti.Reading([e], "2026-12-21T10:00:00")))
        self.assertIn("rif", "\n".join(log.output))
        self.assertEqual(self.state("ultimo_teams"), "")

    def test_nothing_read_keeps_the_restart_point(self):
        self.run_with(FakeSource("mail"))
        self.assertEqual(self.state("ultimo_mail"), "")

    def test_links_of_sent_mail_are_disabled_whatever_the_source(self):
        with db.apri(self.db) as con:
            cod = db.nuovo_contesto(con, "s", "ClienteA", "T", "p")["codice"]
        self.run_with(FakeSource("inviate", reading=fonti.Reading([inviata(1, "R", "https://clientea.example/a")])), decisions=[("esistente", cod)])
        with db.apri(self.db) as con:
            self.assertEqual(db.elementi(con, cod)[0]["testo"], "hxxps://clientea[.]example/a")


if __name__ == "__main__":
    unittest.main()
