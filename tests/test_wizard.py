"""Installazione guidata da terminale: scelte, predefiniti, seconda installazione separata."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import impostazioni  # noqa: E402
import server  # noqa: E402
import wizard  # noqa: E402


class FakeSystem:
    """PC finto: nessun programma viene installato o avviato."""
    def __init__(self, root, accounts=("mario@example.com",), other=None, ai_works=True, busy=()):
        self.local, self.home = os.path.join(root, "local"), os.path.join(root, "home")
        self.skills = os.path.join(root, "skills")
        self._accounts, self._other, self._ai_works, self._busy = list(accounts), other, ai_works, busy
        self.present, self.calls = {"pwsh", "pythonw", "outlook", "ia", "node", "playwright", "edge"}, []

    def outlook_accounts(self): return self._accounts
    def scheduled_folder(self): return self._other
    def synced_folders(self): return [os.path.join(self.home, "OneDrive")]
    def port_is_free(self, port): return port not in self._busy
    def is_present(self, what, cfg, folder): return what in self.present
    def ai_answers(self, cfg):
        self.calls.append("ai")
        return self._ai_works
    def run(self, command, folder):
        self.calls.append(" ".join(command))
        return True
    def shortcut(self, name, folder): self.calls.append("shortcut " + name)


class BaseWizard(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def install(self, answers, **system):
        """answers: {parte della domanda: risposta}; le altre domande prendono il predefinito."""
        self.system, self.asked, self.said = FakeSystem(self.root, **system), [], []

        def read(question):
            self.asked.append(question)
            return next((a for k, a in answers.items() if k in question), "")
        w = wizard.Wizard(self.system, wizard.Console(read, self.said.append), QUI)
        self.code = w.run()
        return w

    def config(self, name="Slopper"):
        with open(os.path.join(self.root, "local", "Programs", name, "config.json"), encoding="utf-8") as f:
            return json.load(f)

    ALLOWED = {"consente": "s"}


class TestChoices(BaseWizard):
    def test_defaults_use_claude_and_detected_mailbox(self):
        self.install(self.ALLOWED)
        cfg = self.config()
        self.assertEqual(self.code, 0)
        self.assertEqual(cfg["ia"]["comando"][0], "claude")
        self.assertEqual(impostazioni._modello_di(cfg["ia"]["comando"]), "opus")
        self.assertEqual(cfg["utente"]["email"], "mario@example.com")
        self.assertEqual(cfg["clienti_radice"], os.path.join(self.root, "home", "Clienti"))
        self.assertTrue(os.path.isdir(cfg["clienti_radice"]))

    def test_without_company_consent_nothing_is_written(self):
        self.install({})
        self.assertEqual(self.code, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, "local")))

    def test_other_ai_and_model(self):
        self.install(dict(self.ALLOWED, **{"Quale IA": "2", "Modello": "gpt-x"}))
        cfg = self.config()
        self.assertEqual((cfg["ia"]["comando"][0], cfg["agente_default"]), ("codex", "codex"))
        self.assertEqual(impostazioni._modello_di(cfg["ia"]["comando"]), "gpt-x")

    def test_local_model_keeps_an_agent_that_exists(self):
        self.install(dict(self.ALLOWED, **{"Quale IA": "4", "Modello": "llama3"}))
        cfg = self.config()
        self.assertEqual((cfg["ia"]["comando"], cfg["agente_default"]), (["ollama", "run", "llama3"], "claude"))

    def test_synced_folder_needs_a_second_yes(self):
        synced = os.path.join(self.root, "home", "OneDrive", "Clienti")
        self.install(dict(self.ALLOWED, **{"Cartella con": synced, "OneDrive. La uso": "s"}))
        self.assertEqual(self.config()["clienti_radice"], synced)
        shutil.rmtree(self.system.local)
        answers = iter([synced, ""])
        self.system, self.said = FakeSystem(self.root), []
        w = wizard.Wizard(self.system, wizard.Console(
            lambda q: "s" if "consente" in q else next(answers) if "Cartella con" in q else "", self.said.append), QUI)
        w.run()
        self.assertEqual(self.config()["clienti_radice"], os.path.join(self.root, "home", "Clienti"))

    def test_choose_between_mailboxes(self):
        self.install(dict(self.ALLOWED, **{"Quale casella": "2"}), accounts=("a@example.com", "b@example.com"))
        self.assertEqual(self.config()["utente"]["email"], "b@example.com")

    def test_mailbox_typed_when_outlook_gives_none(self):
        self.install(dict(self.ALLOWED, **{"indirizzo": "io@example.com"}), accounts=())
        self.assertEqual(self.config()["utente"]["email"], "io@example.com")

    def test_reading_options_are_not_asked(self):
        self.install(self.ALLOWED)
        self.assertFalse([q for q in self.asked if any(k in q for k in ("Teams", "giorni", "minuti", "predefinite"))])


class TestSteps(BaseWizard):
    def test_missing_program_is_installed_only_after_yes(self):
        for answer, expected in (("s", 1), ("n", 0)):
            with self.subTest(answer):
                original = FakeSystem.__init__

                def without_pwsh(s, *a, **k):
                    original(s, *a, **k)
                    s.present.discard("pwsh")
                FakeSystem.__init__ = without_pwsh
                try:
                    self.install(dict(self.ALLOWED, **{"Installo PowerShell": answer}))
                finally:
                    FakeSystem.__init__ = original
                self.assertEqual(len([c for c in self.system.calls if "Microsoft.PowerShell" in c]), expected)
                shutil.rmtree(self.system.local)

    def test_installing_reads_no_message_and_schedules_nothing(self):
        for works in (True, False):
            with self.subTest(works):
                self.install(self.ALLOWED, ai_works=works)
                self.assertEqual(self.code, 0)
                self.assertFalse([c for c in self.system.calls if any(k in c for k in ("aggiorna.py", "teams.js", "installa_pianificazione"))])
                self.assertIn("shortcut Slopper", self.system.calls)
                shutil.rmtree(self.system.local)

    def test_running_again_completes_an_interrupted_installation(self):
        self.install(dict(self.ALLOWED, **{"Quale IA": "2"}))
        self.install(self.ALLOWED, ai_works=False)
        self.assertIn("codex login", self.system.calls)
        self.assertIn("shortcut Slopper", self.system.calls)

    def test_updating_with_an_unknown_ai_skips_its_check(self):
        self.install(self.ALLOWED)
        path = os.path.join(self.system.local, "Programs", "Slopper", "config.json")
        cfg = self.config()
        cfg["ia"]["comando"] = ["altra-ia"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self.install(self.ALLOWED)
        self.assertEqual((self.code, "ai" in self.system.calls), (0, False))


class TestSecondInstallation(BaseWizard):
    def existing(self):
        old = os.path.join(self.root, "vecchio")
        os.makedirs(old)
        with open(os.path.join(old, "config.json"), "w") as f:
            f.write("{}")
        return old

    def test_nothing_is_shared_with_the_first(self):
        old = self.existing()
        self.install(dict(self.ALLOWED, **{"seconda": "s"}), other=old, busy=(8765, 8766))
        cfg = self.config("Slopper 2")
        self.assertEqual((cfg["istanza"], cfg["porta"]), ("2", 8767))
        self.assertEqual(cfg["cartella_dati"], os.path.join(self.root, "local", "slopper-2"))
        self.assertFalse(os.path.exists(self.system.skills))
        self.assertEqual(os.listdir(old), ["config.json"])

    def test_second_has_no_automatic_round_by_default(self):
        self.install(dict(self.ALLOWED, **{"seconda": "s"}), other=self.existing())
        self.assertFalse([c for c in self.system.calls if "installa_pianificazione" in c])

    def test_refusing_the_second_changes_nothing(self):
        self.install(dict(self.ALLOWED, **{"seconda": "n"}), other=self.existing())
        self.assertFalse(os.path.exists(self.system.local))

    def test_reinstalling_updates_program_and_keeps_configuration(self):
        self.install(self.ALLOWED)
        folder = os.path.join(self.system.local, "Programs", "Slopper")
        before = self.config()
        with open(os.path.join(folder, "task.py"), "w") as f:
            f.write("versione vecchia")
        self.install(self.ALLOWED)
        with open(os.path.join(folder, "task.py"), encoding="utf-8") as f:
            self.assertNotEqual(f.read(), "versione vecchia")
        self.assertEqual(self.config(), before)
        self.assertTrue([d for d in os.listdir(os.path.join(folder, "backup")) if "installazione" in d])

    def test_running_again_can_update_the_second(self):
        old = self.existing()
        self.install(dict(self.ALLOWED, **{"seconda": "s"}), other=old)
        folder = os.path.join(self.system.local, "Programs", "Slopper 2")
        os.remove(os.path.join(folder, "task.py"))
        self.install(dict(self.ALLOWED, **{"Cosa faccio": "1"}), other=old)
        self.assertTrue(os.path.isfile(os.path.join(folder, "task.py")))
        self.assertEqual(os.listdir(os.path.join(self.system.local, "Programs")), ["Slopper 2"])

    def test_running_again_can_add_another(self):
        self.install(dict(self.ALLOWED, **{"seconda": "s"}), other=self.existing())
        self.install(dict(self.ALLOWED, **{"Cosa faccio": "2"}))
        self.assertEqual(self.config("Slopper 3")["istanza"], "3")

    def test_app_is_opened_with_its_full_path(self):
        self.install(self.ALLOWED)
        self.assertIn("cmd /c " + os.path.join(self.system.local, "Programs", "Slopper", "slopper.bat"), self.system.calls)


class TestInstanceIdentity(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, **cfg):
        with open(os.path.join(self.folder, "config.json"), "w") as f:
            json.dump(cfg, f)

    def test_second_never_stops_the_server_of_the_first(self):
        self.write(istanza="2", porta=8767, cartella_dati=self.folder)
        self.assertEqual(server._porte_da_fermare(self.folder), [8767])

    def test_schedule_name_depends_on_the_installation(self):
        self.write()
        self.assertEqual(impostazioni.nome_attivita(self.folder), "TaskDaMail")
        self.write(istanza="2")
        self.assertEqual(impostazioni.nome_attivita(self.folder), "TaskDaMail-2")


class TestSystem(unittest.TestCase):
    def test_a_program_just_installed_is_found_by_the_next_step(self):
        with tempfile.TemporaryDirectory() as new, mock.patch.dict(os.environ):
            system = wizard.System()
            with mock.patch.object(system, "_powershell", return_value=new):
                self.assertTrue(system.run(["python", "-c", "pass"], new))
            self.assertIn(new, os.environ["PATH"].split(os.pathsep))


if __name__ == "__main__":
    unittest.main()
