"""Installazione guidata da terminale, avviata da SlopperSetup.exe (crea_exe.ps1) o con: python wizard.py

Ogni domanda ha una risposta predefinita: Invio la accetta. Se sul PC c'e' gia' Slopper ne propone una seconda
installazione separata: cartella, archivio, porta e attivita' pianificata suoi, e la prima non viene toccata."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time

import ia
import impostazioni
import installa

SOURCE = os.path.dirname(os.path.abspath(__file__))
WINGET = ["winget", "install", "-e", "--accept-source-agreements", "--accept-package-agreements", "--id"]
# program = cosa cercare nel PATH; model vuoto = quello predefinito del programma
AI_CHOICES = (
    {"key": "claude", "label": "Claude (Claude Code)", "model": "opus", "install": WINGET + ["Anthropic.ClaudeCode"],
     "login": ["claude", "auth", "login"]},
    {"key": "codex", "label": "Codex di OpenAI (non ancora provata con Slopper)", "model": "",
     "install": ["npm", "install", "-g", "@openai/codex"], "login": ["codex", "login"]},
    {"key": "gemini", "label": "Gemini di Google (non ancora provata con Slopper)", "model": "",
     "install": ["npm", "install", "-g", "@google/gemini-cli"], "login": ["gemini"]},
    {"key": "ollama", "label": "Modello locale con Ollama (non ancora provata con Slopper)", "model": "qwen2.5:14b",
     "install": WINGET + ["Ollama.Ollama"], "login": None},
)
PROGRAMS = (                                    # (cosa, nome, comando); l'IA si aggiunge in base alla scelta
    ("pwsh", "PowerShell 7", WINGET + ["Microsoft.PowerShell"]),
    ("node", "Node.js", WINGET + ["OpenJS.NodeJS.LTS"]),
    ("edge", "Microsoft Edge", WINGET + ["Microsoft.Edge"]),
    ("playwright", "playwright-core", ["npm", "install", "--prefix", ".", "playwright-core@1.56.1"]),
)
ONLY_FOR_TEAMS = ("node", "edge", "playwright")
DEFAULTS = {"teams": True, "days": 7, "minutes": 10}


class Stop(Exception):
    """L'installazione si ferma qui; il testo dice perche' e come riprendere."""


class Console:
    def __init__(self, read=input, write=print):
        self._read, self.say = read, write

    def ask(self, question, default="", valid=None):
        while True:
            answer = self._read("%s%s: " % (question, " [%s]" % default if default else "")).strip() or default
            if not valid or valid(answer):
                return answer
            self.say("  Risposta non valida.")

    def confirm(self, question, default=True):
        answer = self.ask("%s %s" % (question, "[S/n]" if default else "[s/N]"), "",
                          lambda a: a.lower() in ("", "s", "si", "sì", "n", "no"))
        return default if not answer else answer.lower() != "n" and answer.lower() != "no"

    def choose(self, question, options):
        for i, option in enumerate(options, 1):
            self.say("  %d. %s" % (i, option))
        return int(self.ask(question, "1", lambda a: a.isdigit() and 1 <= int(a) <= len(options))) - 1


class System:
    """Tutto cio' che tocca il PC; nei test e' sostituito."""
    def __init__(self):
        self.local = os.environ["LOCALAPPDATA"]
        self.home = os.path.expanduser("~")          # non Documenti: sui PC aziendali e' spesso dentro OneDrive
        self.skills = installa.SKILLS

    @staticmethod
    def _powershell(script):
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        return r.stdout.strip() if r.returncode == 0 else ""

    def outlook_accounts(self):
        """Indirizzi configurati in Outlook classico, prima quello della casella predefinita."""
        out = self._powershell("$s=(New-Object -ComObject Outlook.Application).Session; $d=$s.DefaultStore.StoreID; "
                               "$s.Accounts | Sort-Object { $_.DeliveryStore.StoreID -ne $d } | ForEach-Object { $_.SmtpAddress }")
        return list(dict.fromkeys(x.strip().lower() for x in out.splitlines() if "@" in x))

    def scheduled_folder(self):
        """Cartella dello Slopper gia' attivo su questo PC; vuoto se non c'e'."""
        return self._powershell("(Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue).Actions[0].WorkingDirectory" % impostazioni.ATTIVITA)

    def synced_folders(self):
        return [v for k, v in os.environ.items() if k.upper().startswith("ONEDRIVE") and v]

    def port_is_free(self, port):
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", port)) != 0

    def is_present(self, what, cfg, folder):
        self._refresh_path()
        return installa._presente(what, cfg, folder)

    def _refresh_path(self):
        """Un programma appena installato cambia il PATH nel registro, non quello di questo processo."""
        fresh = self._powershell("[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')")
        known = os.environ["PATH"].split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(known + [os.path.expandvars(p) for p in fresh.split(";") if p and p not in known])

    def ai_answers(self, cfg):
        try:
            return bool(ia._cli(dict(cfg, timeout_s=180), "Rispondi solo: ok").strip())
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            return False

    def run(self, command, folder):
        program = sys.executable if command[0] == "python" else shutil.which(command[0])
        return bool(program) and subprocess.run([program] + command[1:], cwd=folder).returncode == 0

    def shortcut(self, name, folder):
        quoted = [x.replace("'", "''") for x in (name, os.path.join(folder, "slopper.bat"), folder)]
        self._powershell("$l=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) '%s.lnk')); "
                         "$l.TargetPath='%s'; $l.WorkingDirectory='%s'; $l.Save()" % tuple(quoted))


class Wizard:
    def __init__(self, system, console, source=SOURCE):
        self.system, self.console, self.source = system, console, source
        self.name, self.instance, self.port = "Slopper", "", impostazioni.PORTA

    @property
    def folder(self):
        return os.path.join(self.system.local, "Programs", self.name)

    def run(self):
        """-> 0 installato, 1 fermato prima della fine."""
        try:
            self._ask_consent()
            if self._choose_installation() == "update":
                self._update_program()
                self.console.say("Programma aggiornato in %s. Configurazione e archivio sono rimasti com'erano." % self.folder)
                return 0
            choices = self._ask_choices()
            self._install_program(choices)
            self._install_requirements(choices)
            self._check_ai(choices)
            self._first_round(choices)
            self.system.shortcut(self.name, self.folder)
            self.console.say("\nFatto. Sul desktop c'è «%s»." % self.name)
            if self.console.confirm("Apro Slopper adesso?"):
                self.system.run(["cmd", "/c", os.path.join(self.folder, "slopper.bat")], self.folder)
            return 0
        except Stop as e:
            self.console.say("\n%s" % e)
            return 1

    # ---------- domande ----------

    def _ask_consent(self):
        self.console.say("Installazione di Slopper. Invio accetta la risposta tra parentesi quadre.\n\n"
                         "Slopper legge le tue mail di Outlook e, se vuoi, le chat di Teams; ne passa il testo all'IA che scegli\n"
                         "e tiene l'archivio su questo PC.")
        if not self.console.confirm("La tua azienda lo consente, anche per i dati dei clienti?", False):
            raise Stop("Installazione annullata, non è stato modificato nulla. Chiedi prima a IT o al referente privacy.")

    def _choose_installation(self):
        installed = self._installed()
        if installed:
            self.console.say("\nSlopper è già installato su questo PC.")
            i = self.console.choose("Cosa faccio", ["Aggiorno «%s», senza toccare dati e impostazioni" % n for n in installed]
                                    + ["Creo un'altra installazione separata"])
            if i < len(installed):
                self.name = installed[i]
                return "update"
        else:
            other = self.system.scheduled_folder()
            if not other or not os.path.isfile(os.path.join(other, "config.json")):
                return "new"
            self.console.say("\nSu questo PC c'è già Slopper, in %s. Resta com'è." % other)
            if not self.console.confirm("Creo una seconda installazione separata, con archivio e impostazioni suoi?"):
                raise Stop("Installazione annullata, non è stato modificato nulla.")
        self._separate_from_others()
        return "new"

    def _installed(self):
        programs = os.path.join(self.system.local, "Programs")
        return sorted(n for n in (os.listdir(programs) if os.path.isdir(programs) else [])
                      if n.startswith("Slopper") and os.path.isfile(os.path.join(programs, n, "config.json")))

    def _separate_from_others(self):
        number = 2
        while os.path.exists(os.path.join(self.system.local, "Programs", "Slopper %d" % number)):
            number += 1
        self.name, self.instance = "Slopper %d" % number, str(number)
        self.port = next(p for p in range(impostazioni.PORTA + 1, impostazioni.PORTA + 100) if self.system.port_is_free(p))

    def _ask_choices(self):
        say, ask = self.console.say, self.console.ask
        say("\nIA che legge e raggruppa i messaggi")
        ai = AI_CHOICES[self.console.choose("Quale IA uso", [c["label"] for c in AI_CHOICES])]
        model = ask("Modello" + ("" if ai["model"] else " (Invio = quello predefinito del programma)"), ai["model"],
                    lambda m: not m or not m.startswith("-") and " " not in m)
        say("\nPosta: cerco la casella in Outlook...")
        email = self._ask_mailbox()
        clients = self._ask_clients_folder()
        choices = dict(DEFAULTS, ai=ai, model=model, email=email, clients=clients)
        say("\nAltre impostazioni predefinite: Teams letto, mail degli ultimi 7 giorni, %s,\nmessaggi con password bloccati. "
            "Tutto si cambia dopo dalla pagina Impostazioni."
            % ("solo aggiornamento manuale" if self.instance else "aggiornamento ogni 10 minuti"))
        if not self.console.confirm("Vanno bene le impostazioni predefinite?"):
            choices["teams"] = self.console.confirm("Leggo anche le chat di Teams?")
            choices["days"] = int(ask("Da quanti giorni leggo le mail", "7", lambda a: a.isdigit() and 1 <= int(a) <= 90))
            if not self.instance:
                choices["minutes"] = int(ask("Ogni quanti minuti aggiorno", "10", lambda a: a.isdigit() and 2 <= int(a) <= 1440))
        return choices

    def _ask_clients_folder(self):
        while True:
            folder = os.path.abspath(os.path.expandvars(self.console.ask(
                "\nCartella con le sottocartelle dei clienti (se manca la creo)", os.path.join(self.system.home, "Clienti")).strip('"')))
            synced = any(os.path.normcase(folder + os.sep).startswith(os.path.normcase(os.path.abspath(d) + os.sep)) for d in self.system.synced_folders())
            if not synced or self.console.confirm("  Questa cartella è su OneDrive. La uso lo stesso?", False):
                return folder

    def _ask_mailbox(self):
        accounts = self.system.outlook_accounts()
        if len(accounts) == 1 and self.console.confirm("Ho trovato %s. Uso questa?" % accounts[0]):
            return accounts[0]
        if len(accounts) > 1:
            return accounts[self.console.choose("Quale casella uso", accounts)]
        if not accounts:
            self.console.say("  Non ho trovato caselle: serve Outlook classico, il nuovo Outlook non si può leggere.")
        return self.console.ask("Il tuo indirizzo email", "", installa.is_email).lower()

    # ---------- installazione ----------

    def _install_program(self, choices):
        os.makedirs(choices["clients"], exist_ok=True)
        installa.crea_pacchetto(self.folder, self.source)
        self.console.say("")
        for line in installa.configura(choices["email"], choices["clients"], self.folder, None if self.instance else self.system.skills,
                                       lambda cfg: self._apply(cfg, choices), choices["days"]):
            self.console.say("  " + line)

    def _apply(self, cfg, choices):
        key, model = choices["ai"]["key"], choices["model"]
        if key != "claude":
            cfg["ia"] = dict(cfg["ia"], **cfg["ia"]["_esempi"][key])
        command = cfg["ia"]["comando"]
        cfg["ia"]["comando"] = ["ollama", "run", model] if key == "ollama" else impostazioni._con_modello(command, model)
        cfg["agente_default"] = key if key in cfg["agenti"] else "claude"
        cfg["teams"]["attivo"] = choices["teams"]
        if self.instance:
            cfg.update(istanza=self.instance, porta=self.port, cartella_dati=os.path.join(self.system.local, "slopper-" + self.instance))

    def _update_program(self):
        """I file sostituiti restano in backup; config.json e dati non fanno parte del programma."""
        saved = os.path.join(self.folder, "backup", "pre_installazione_" + time.strftime("%Y%m%d_%H%M%S"))
        installa.crea_pacchetto(saved, self.folder)
        installa.crea_pacchetto(self.folder, self.source, aggiorna=True)

    def _config(self):
        with open(os.path.join(self.folder, "config.json"), encoding="utf-8") as f:
            return json.load(f)

    def _install_requirements(self, choices):
        self.console.say("\nProgrammi necessari")
        cfg, ai = self._config(), choices["ai"]
        needed = [p for p in PROGRAMS if choices["teams"] or p[0] not in ONLY_FOR_TEAMS] + [("ia", ai["label"].split(" (")[0], ai["install"])]
        if ai["install"][0] == "npm" and not choices["teams"]:
            needed.insert(1, next(p for p in PROGRAMS if p[0] == "node"))
        for what, name, command in needed:
            if self.system.is_present(what, cfg, self.folder):
                self.console.say("  ok     %s" % name)
            elif not self.console.confirm("  manca  %s. Installo %s adesso?" % (name, name)):
                self.console.say("  %s non installato: finché manca, Slopper non funziona del tutto." % name)
            elif not self.system.run(command, self.folder):
                self.console.say("  Installazione di %s non riuscita. Comando: %s" % (name, " ".join(command)))

    def _check_ai(self, choices):
        cfg, login = self._config()["ia"], choices["ai"]["login"]
        self.console.say("\nProvo l'IA (può volerci un minuto)...")
        if self.system.ai_answers(cfg):
            self.console.say("  ok, risponde.")
            return
        if login and self.console.confirm("  Non risponde, forse manca l'accesso. Lo faccio partire adesso?"):
            self.system.run(login, self.folder)
            if self.system.ai_answers(cfg):
                self.console.say("  ok, risponde.")
                return
        raise Stop("L'IA non risponde. Slopper è copiato in %s ma non ha letto nessuna mail.\nSistema l'accesso, poi da quella cartella: "
                   "python aggiorna.py" % self.folder)

    def _first_round(self, choices):
        if not self.console.confirm("\nLeggo adesso i messaggi (giorni indietro: %d)? Può durare diversi minuti." % choices["days"]):
            return
        if choices["teams"]:
            self.console.say("  Se Teams chiede l'accesso, completalo nella finestra di Edge che si apre.")
            self.system.run(["node", "teams.js", "login"], self.folder)
        self.console.say("  Lettura in corso...")
        if not self.system.run(["python", "aggiorna.py"], self.folder):
            raise Stop("La prima lettura non è riuscita. Il motivo è in fondo a %s" % os.path.join(self.folder, "aggiorna.log"))
        self.console.say("  ok, messaggi letti.")
        question = "Attivo l'aggiornamento automatico ogni %d minuti?" % choices["minutes"]
        if self.instance:
            question += " Le stesse mail sarebbero lette da due installazioni."
        if self.console.confirm(question, not self.instance):
            self.system.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "installa_pianificazione.ps1",
                             "-Nome", impostazioni.nome_attivita(self.folder), "-Minuti", str(choices["minutes"])], self.folder)


def main():
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    try:
        return Wizard(System(), Console()).run()
    except (KeyboardInterrupt, EOFError):
        print("\nInstallazione interrotta.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
