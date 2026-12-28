"""File ricevuti in mail e chat: tipi ammessi, filtri, rilettura di un task gia' creato."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import attachments  # noqa: E402
import db  # noqa: E402
import filtri  # noqa: E402
import impostazioni  # noqa: E402
import server  # noqa: E402


class TestAllowedTypes(unittest.TestCase):
    def test_documents_are_accepted_by_default(self):
        types = attachments.allowed_types({})
        for t in ("pdf", "docx", "xlsx", "png"):
            self.assertIn(t, types)

    def test_the_setting_decides(self):
        self.assertEqual(attachments.allowed_types({"allegati": {"tipi": [".PDF", "png"]}}), ["pdf", "png"])
        self.assertEqual(attachments.allowed_types({"allegati": {"tipi": []}}), [])

    def test_programs_are_never_accepted(self):
        self.assertEqual(attachments.allowed_types({"allegati": {"tipi": ["exe", "ps1", "html", "svg", "lnk", "pdf"]}}), ["pdf"])

    def test_setting_is_validated(self):
        v = next(x for x in impostazioni._voci({}) if x["percorso"] == "allegati/tipi")
        self.assertEqual(impostazioni._elenco(v, ["pdf", "xlsx"]), ["pdf", "xlsx"])
        for bad in ("exe", "p df", "../x"):
            with self.assertRaises(ValueError):
                impostazioni._elenco(v, [bad])


class TestBlockedNames(unittest.TestCase):
    CFG = {"utente": {"email": "io@example.com"}}

    def test_file_with_a_blocked_word_in_its_name_is_dropped(self):
        mail = {"fonte": "mail", "email": "a@example.com", "oggetto": "Accessi", "testo": "ecco", "allegati": ["C:/t/1_Password_SAP.xlsx", "C:/t/2_nota.pdf"]}
        clean, blocked, count = filtri.filtra([mail], self.CFG)
        self.assertEqual((clean[0]["allegati"], blocked), (["C:/t/2_nota.pdf"], []))
        self.assertEqual(sum(count.values()), 1)
        self.assertEqual(len(mail["allegati"]), 2)

    def test_same_in_chats(self):
        m = {"testo": "ciao", "email": "", "mio": False, "nome": "A", "allegati": ["C:/t/1_pwd.txt", "C:/t/2_a.pdf"]}
        clean, _, _ = filtri.filtra([{"fonte": "teams", "oggetto": "Chat", "testo": "ciao", "messaggi": [m], "allegati": m["allegati"]}], self.CFG)
        self.assertEqual((clean[0]["allegati"], clean[0]["messaggi"][0]["allegati"]), (["C:/t/2_a.pdf"], ["C:/t/2_a.pdf"]))


class BaseArchive(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.dbpath = os.path.join(self.dir, "task.db")

    def file(self, name, content=b"%PDF-1"):
        folder = tempfile.mkdtemp(dir=self.dir)
        with open(os.path.join(folder, name), "wb") as f:
            f.write(content)
        return os.path.join(folder, name)


class TestReread(BaseArchive):
    RIF = "teams:19:abc@unq.gbl.spaces:1797957446656"

    def context(self, con, **element):
        c = db.nuovo_contesto(con, self.RIF, "", "Nota", "prompt")
        el = dict({"fonte": "teams", "rif": self.RIF, "data": "2026-12-22 17:37", "testo": "[22/12 17:37] F: guarda questa nota"}, **element)
        return c["codice"], db.aggiungi_elemento(con, c["codice"], el, self.dir)

    def test_missing_file_is_added_once(self):
        with db.apri(self.dbpath) as con:
            cod, eid = self.context(con)
            for expected in (["1_nota.pdf"], []):
                fetch = mock.Mock(return_value=[self.file("1_nota.pdf")])
                self.assertEqual([n for _, names in attachments.reread(con, cod, {}, self.dir, fetch) for n in names], expected)
            el = db.elementi(con, cod)[0]
            self.assertEqual([a["nome"] for a in el["allegati"]], ["1_nota.pdf"])
            self.assertTrue(os.path.isfile(os.path.join(self.dir, el["allegati"][0]["file"])))

    def test_manual_elements_are_not_read_again(self):
        with db.apri(self.dbpath) as con:
            cod, _ = self.context(con, fonte="manuale", rif="manuale-1")
            fetch = mock.Mock()
            attachments.reread(con, cod, {}, self.dir, fetch)
            fetch.assert_not_called()

    def test_blocked_name_is_not_added(self):
        with db.apri(self.dbpath) as con:
            cod, _ = self.context(con)
            self.assertEqual(attachments.reread(con, cod, {"utente": {"email": "io@example.com"}}, self.dir, lambda *a: [self.file("1_password.pdf")]), [])

    def test_only_files_of_the_messages_in_the_element(self):
        read = [{"testo": "[22/12 17:37] F: guarda questa nota\nseconda riga [file: a.pdf]", "allegati": ["a.pdf"]},
                {"testo": "[22/12 17:37] F: altro argomento", "allegati": ["b.pdf"]}]
        self.assertEqual(attachments.files_of(read, "[22/12 17:37] F: guarda questa nota\nseconda riga"), ["a.pdf"])


class TestSplitChat(BaseArchive):
    def test_files_follow_their_message(self):
        rif = "teams:19:x@thread.v2:5"
        with db.apri(self.dbpath) as con:
            c = db.nuovo_contesto(con, rif, "", "t", "p")
            eid = db.aggiungi_elemento(con, c["codice"], {
                "fonte": "teams", "rif": rif, "data": "2026-12-22 10:00",
                "testo": "[22/12 10:00] A: uno [file: a.pdf]\n[22/12 11:00] A: due [file: b.pdf] [file non salvato: c.exe]",
                "allegati": [self.file("1_a.pdf"), self.file("2_b.pdf")]}, self.dir)
            new = db.stacca_messaggi(con, eid, "11:00")
            names = {e["id"]: [a["nome"] for a in e["allegati"]] for e in db.elementi(con, c["codice"])}
        self.assertEqual(names, {eid: ["1_a.pdf"], new: ["2_b.pdf"]})


class TestServing(unittest.TestCase):
    def test_only_harmless_files_open_in_the_page(self):
        self.assertEqual([attachments.opens_in_browser(n) for n in ("a.pdf", "a.PNG", "a.xml", "a.docx", "a.html")], [True, True, False, False, False])
        self.assertTrue(server.attachments is attachments)


if __name__ == "__main__":
    unittest.main()
