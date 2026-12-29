"""task.py aggiungi --allegato: testo e file dell'utente o dell'agente entrano insieme nel task."""
import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, QUI)
import attachments  # noqa: E402
import db  # noqa: E402
import impostazioni  # noqa: E402
import server  # noqa: E402
import task  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.dir, self.src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(shutil.rmtree, self.src, True)
        self.dbpath = os.path.join(self.dir, "task.db")
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        with db.apri(self.dbpath) as con:
            self.cod = db.nuovo_contesto(con, "r1", "", "Diagnosi", "p")["codice"]

    def file(self, name, content=b"<h1>report</h1>"):
        p = os.path.join(self.src, name)
        with open(p, "wb") as f:
            f.write(content)
        return p

    def add(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            task.main(["aggiungi", "--a", self.cod, "--senza-ia", *args], self.dir, self.dbpath)

    def elements(self):
        with db.apri(self.dbpath) as con:
            return db.elementi(con, self.cod)


class TestAddWithAttachment(Base):
    def test_text_and_files_are_in_the_same_element(self):
        html, pdf = self.file("report.html"), self.file("nota.pdf")
        self.add("--testo", "ecco il report", "--allegato", html, "--allegato", pdf)
        (e,) = self.elements()
        self.assertEqual((e["testo"], [a["nome"] for a in e["allegati"]]), ("ecco il report", ["report.html", "nota.pdf"]))
        for a in e["allegati"]:
            self.assertTrue(os.path.isfile(os.path.join(self.dir, a["file"])))

    def test_the_original_file_stays_where_it_is(self):
        p = self.file("report.html")
        self.add("--testo", "x", "--allegato", p)
        self.assertTrue(os.path.isfile(p))

    def test_without_text_the_file_name_is_the_title(self):
        self.add("--allegato", self.file("report.html"))
        self.assertEqual(self.elements()[0]["oggetto"], "report.html")

    def test_programs_and_missing_files_are_refused_and_nothing_is_written(self):
        for p in (self.file("a.exe"), self.file("a.svg"), os.path.join(self.src, "manca.pdf")):
            with self.assertRaisesRegex(SystemExit, "allegato non"):
                self.add("--testo", "x", "--allegato", p)
        self.assertEqual(self.elements(), [])


class TestTypesFromSettings(Base):
    def types(self, *types):
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"allegati": {"tipi": types}}, f)

    def test_only_the_types_in_the_settings_are_attached(self):
        self.types("pdf")
        self.add("--allegato", self.file("a.pdf"))
        for name in ("a.html", "a.xlsx"):
            with self.assertRaisesRegex(SystemExit, "Impostazioni"):
                self.add("--allegato", self.file(name))
        self.assertEqual(len(self.elements()), 1)

    def test_programs_stay_out_even_if_listed(self):
        self.types("exe", "svg", "html")
        for name in ("a.exe", "a.svg"):
            with self.assertRaises(SystemExit):
                self.add("--allegato", self.file(name))

    def test_html_can_be_set_but_is_never_saved_from_messages(self):
        v = next(x for x in impostazioni._voci({}) if x["percorso"] == "allegati/tipi")
        self.assertEqual(impostazioni._elenco(v, ["html", "pdf"]), ["html", "pdf"])
        self.assertEqual(attachments.allowed_types({"allegati": {"tipi": ["html", "pdf"]}}), ["pdf"])
        self.assertNotIn("html", attachments.allowed_types({}))


class TestRemove(Base):
    def remove(self, eid):
        with contextlib.redirect_stdout(io.StringIO()):
            task.main(["rimuovi", str(eid)], self.dir, self.dbpath)

    def test_element_and_its_files_are_removed_and_the_others_stay(self):
        self.add("--testo", "vecchio", "--allegato", self.file("report.html"))
        self.add("--testo", "nuovo", "--allegato", self.file("report.html"))
        old, new = self.elements()
        self.remove(old["id"])
        self.assertEqual([e["id"] for e in self.elements()], [new["id"]])
        self.assertFalse(os.path.exists(os.path.join(self.dir, old["allegati"][0]["file"])))
        self.assertTrue(os.path.exists(os.path.join(self.dir, new["allegati"][0]["file"])))

    def test_messages_received_are_never_removed(self):
        with db.apri(self.dbpath) as con:
            eid = db.aggiungi_elemento(con, self.cod, {"fonte": "mail", "rif": "m1", "data": "2026-12-29 10:00"}, self.dir)
        for i in (eid, 999):
            with self.assertRaisesRegex(SystemExit, "aggiunt|esiste"):
                self.remove(i)
        self.assertEqual(len(self.elements()), 1)


class TestServing(Base):
    def get(self, path):
        srv = server.crea_server(self.dbpath, 0, self.dir)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
            c.request("GET", "/" + path)
            r = c.getresponse()
            r.read()
            return r
        finally:
            srv.shutdown()
            srv.server_close()

    def test_html_added_by_hand_opens_isolated(self):
        self.add("--allegato", self.file("report.html"))
        r = self.get(self.elements()[0]["allegati"][0]["file"])
        csp = r.getheader("Content-Security-Policy")
        self.assertEqual((r.status, r.getheader("Content-Disposition")), (200, None))
        self.assertIn("sandbox allow-scripts", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertIn("default-src 'none'", csp)

    def test_html_received_in_a_message_is_only_downloaded(self):
        with db.apri(self.dbpath) as con:
            db.aggiungi_elemento(con, self.cod, {"fonte": "mail", "rif": "m1", "data": "2026-12-29 10:00", "allegati": [self.file("x.html")]}, self.dir)
        r = self.get(self.elements()[0]["allegati"][0]["file"])
        self.assertEqual(r.getheader("Content-Disposition"), "attachment")


if __name__ == "__main__":
    unittest.main()
