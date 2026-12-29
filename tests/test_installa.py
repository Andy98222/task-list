"""Installazione guidata: copia pulita, configurazione iniziale, controllo dei requisiti."""
import json
import os
import shutil
import sys
import tempfile
import unittest

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import installa  # noqa: E402


class BaseInstall(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.app, self.skills = os.path.join(self.root, "app"), os.path.join(self.root, "skills")

    def package(self, source=QUI):
        return installa.crea_pacchetto(self.app, source)


class TestPackage(BaseInstall):
    def test_only_program_files_are_copied(self):
        source = os.path.join(self.root, "src")
        os.makedirs(os.path.join(source, "web"))
        for name in ("task.py", "config.json", "accessi.json", "aggiorna.log", "task.db", "appunti.md", "migra_v1.py", "web/index.html"):
            open(os.path.join(source, name), "w").close()
        for folder in ("allegati", "sessioni", "backup", "tests", "node_modules"):
            os.makedirs(os.path.join(source, folder))
            open(os.path.join(source, folder, "x.py"), "w").close()
        self.package(source)
        found = sorted(os.path.relpath(os.path.join(d, f), self.app).replace("\\", "/") for d, _, ff in os.walk(self.app) for f in ff)
        self.assertEqual(found, ["task.py", "web/index.html"])

    def test_existing_folder_is_never_overwritten(self):
        os.makedirs(self.app)
        with self.assertRaises(ValueError):
            self.package()

    def test_real_package_is_complete_and_impersonal(self):
        self.package()
        for name in ("aggiorna.py", "fonti.py", "teams.js", "slopper.bat", "AGENTI.md", "INSTALLA.md", "config.esempio.json", "skill/SKILL.md",
                     "web/index.html", "prompt_assegna.md", "estrai_mail.ps1"):
            self.assertTrue(os.path.isfile(os.path.join(self.app, name)), name)
        for d, _, ff in os.walk(self.app):
            for f in ff:
                with open(os.path.join(d, f), encoding="utf-8", errors="ignore") as fh:
                    text = fh.read().lower()
                for personal in ("lombardi", "lmbndr", "acme", "acmegroup"):
                    self.assertNotIn(personal, text, f)


class TestConfigure(BaseInstall):
    def configure(self, email="mario.rossi@example.com", clients=None):
        return installa.configura(email, clients or self.root, self.app, self.skills)

    def test_creates_configuration_and_skill(self):
        self.package()
        self.configure()
        with open(os.path.join(self.app, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual((cfg["utente"]["email"], cfg["clienti_radice"]), ("mario.rossi@example.com", self.root))
        self.assertRegex(cfg["mail"]["inizio"], r"^\d{4}-\d\d-\d\dT00:00:00$")
        self.assertRegex(cfg["timesheet"]["dal"], r"^\d{4}-\d\d-\d\d$")
        with open(os.path.join(self.skills, "slopper", "SKILL.md"), encoding="utf-8") as f:
            skill = f.read()
        self.assertIn(os.path.join(self.app, "AGENTI.md"), skill)
        self.assertNotIn("{cartella_app}", skill)

    def test_existing_configuration_and_skill_are_kept(self):
        self.package()
        os.makedirs(os.path.join(self.skills, "slopper"))
        for p in (os.path.join(self.app, "config.json"), os.path.join(self.skills, "slopper", "SKILL.md")):
            with open(p, "w") as f:
                f.write("mio")
        self.configure()
        for p in (os.path.join(self.app, "config.json"), os.path.join(self.skills, "slopper", "SKILL.md")):
            with open(p) as f:
                self.assertEqual(f.read(), "mio")

    def test_old_skill_is_renamed_keeping_its_content(self):
        self.package()
        old = os.path.join(self.skills, "task-mail")
        os.makedirs(old)
        with open(os.path.join(old, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: task-mail\n---\ntesto mio è task-mail\n")
        self.configure()
        self.assertFalse(os.path.exists(old))
        with open(os.path.join(self.skills, "slopper", "SKILL.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "---\nname: slopper\n---\ntesto mio è task-mail\n")

    def test_wrong_email_or_folder_is_refused(self):
        self.package()
        for args in (("mario", None), ("a@b.it", os.path.join(self.root, "manca"))):
            with self.assertRaises(ValueError):
                self.configure(*args)
        self.assertFalse(os.path.exists(os.path.join(self.app, "config.json")))


class TestCheck(unittest.TestCase):
    def missing(self, found, cfg):
        return [r["nome"] for r in installa.controlla(cfg, lambda k: k in found) if r["necessario"] and not r["ok"]]

    CFG = {"utente": {"email": "a@b.it"}, "mail": {}, "teams": {}, "ia": {"tipo": "cli", "comando": ["claude"]}}

    def test_everything_missing(self):
        m = self.missing([], None)
        self.assertIn("Configurazione", m)
        self.assertIn("PowerShell 7", m)

    def test_teams_requirements_only_if_teams_is_read(self):
        found = ["pwsh", "outlook", "ia", "pythonw"]
        self.assertIn("Node.js", self.missing(found, self.CFG))
        self.assertEqual(self.missing(found, dict(self.CFG, teams={"attivo": False})), [])


if __name__ == "__main__":
    unittest.main()
