"""Installazione guidata (passi in INSTALLA.md).

  python installa.py controlla                                 requisiti presenti e mancanti; non cambia nulla
  python installa.py configura --email E --clienti CARTELLA    crea config.json e installa la skill; non sovrascrive
  python installa.py pacchetto CARTELLA_NUOVA                  copia del solo programma, senza dati, da dare a un collega
"""
import argparse
import datetime as dt
import fnmatch
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

CARTELLA = os.path.dirname(os.path.abspath(__file__))
SKILLS = os.path.join(os.path.expanduser("~"), ".claude", "skills")
# Elenco di cio' che si copia, non di cio' che si esclude: un file nuovo con dati personali resta fuori da solo.
PROGRAMMA = ("*.py", "*.ps1", "teams.js", "prompt_*.md", "AGENTI.md", "INSTALLA.md", "slopper.bat", "config.esempio.json", ".gitignore", "web/*", "skill/SKILL.md")
NON_COPIARE = ("migra_v1.py", "crea_exe.ps1", "prepara.ps1")      # gli ultimi due servono solo a creare SlopperSetup.exe
GIORNI_INDIETRO = 7


def is_email(testo):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", testo or ""))


def crea_pacchetto(destinazione, origine=CARTELLA, aggiorna=False):
    if os.path.exists(destinazione) and not aggiorna:
        raise ValueError("%s esiste già: indica una cartella nuova" % destinazione)
    copiati = []
    for modello in PROGRAMMA:
        for p in sorted(glob.glob(os.path.join(origine, modello))):
            rel = os.path.relpath(p, origine)
            if os.path.isfile(p) and not any(fnmatch.fnmatch(rel, x) for x in NON_COPIARE):
                os.makedirs(os.path.dirname(os.path.join(destinazione, rel)), exist_ok=True)
                shutil.copyfile(p, os.path.join(destinazione, rel))
                copiati.append(rel)
    return copiati


def configura(email, clienti, cartella=CARTELLA, skills=SKILLS, personalizza=None, giorni=GIORNI_INDIETRO):
    """-> cosa ha fatto, una riga per file. Cio' che esiste gia' resta com'e'.
    skills None = la skill non si installa; personalizza(cfg) cambia la configurazione prima che sia scritta."""
    if not is_email(email):
        raise ValueError("email non valida: %s" % email)
    if not os.path.isdir(clienti):
        raise ValueError("la cartella dei clienti non esiste: %s" % clienti)
    fatto, destinazione = [], os.path.join(cartella, "config.json")
    if os.path.exists(destinazione):
        fatto.append("config.json: c'era già, non modificato")
    else:
        with open(os.path.join(cartella, "config.esempio.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        oggi = dt.date.today()
        cfg["utente"]["email"] = email
        cfg["clienti_radice"] = clienti
        cfg["mail"]["inizio"] = (oggi - dt.timedelta(days=giorni)).isoformat() + "T00:00:00"
        cfg["timesheet"]["dal"] = oggi.isoformat()
        if personalizza:
            personalizza(cfg)
        with open(destinazione, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        fatto.append("config.json: creato; la prima lettura prenderà le mail degli ultimi %d giorni" % giorni)
    if skills is None:
        return fatto
    skill = os.path.join(skills, "slopper", "SKILL.md")
    vecchia = os.path.join(skills, "task-mail")              # nome della skill fino al 29/12/2026
    if os.path.exists(os.path.join(vecchia, "SKILL.md")) and not os.path.exists(os.path.dirname(skill)):
        os.rename(vecchia, os.path.dirname(skill))
        with open(skill, encoding="utf-8") as f:
            testo = f.read()
        with open(skill, "w", encoding="utf-8") as f:
            f.write(testo.replace("name: task-mail\n", "name: slopper\n", 1))
        fatto.append("skill task-mail: rinominata in slopper")
    elif os.path.exists(skill):
        fatto.append("skill slopper: c'era già, non modificata")
    else:
        with open(os.path.join(cartella, "skill", "SKILL.md"), encoding="utf-8") as f:
            testo = f.read().replace("{cartella_app}", cartella)
        os.makedirs(os.path.dirname(skill), exist_ok=True)
        with open(skill, "w", encoding="utf-8") as f:
            f.write(testo)
        fatto.append("skill slopper: installata in " + os.path.dirname(skill))
    return fatto


# ---------- requisiti ----------

def _outlook_classico():
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Outlook.Application\CLSID"))
        return True
    except OSError:
        return False


def _presente(cosa, cfg, cartella=CARTELLA):
    dati = os.path.expandvars(cfg.get("cartella_dati") or cartella)
    if cosa == "outlook":
        return _outlook_classico()
    if cosa == "edge":
        return any(os.path.isfile(os.path.join(os.environ.get(v, ""), r"Microsoft\Edge\Application\msedge.exe"))
                   for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"))
    if cosa == "playwright":             # gli stessi posti in cui lo cerca teams.js
        return any(os.path.isdir(os.path.join(p, "node_modules", "playwright-core"))
                   for p in (cartella, os.path.join(os.path.expanduser("~"), ".claude", "drg-super-consultant")))
    if cosa == "pythonw":                # gli stessi posti in cui lo cerca installa_pianificazione.ps1
        return bool(shutil.which("pythonw")) or os.path.isfile(os.path.expandvars(r"%LOCALAPPDATA%\Python\bin\pythonw.exe"))
    if cosa == "pywin32":
        return importlib.util.find_spec("win32com") is not None
    if cosa == "ia":
        return (cfg.get("ia") or {}).get("tipo") == "openai" or bool(shutil.which(((cfg.get("ia") or {}).get("comando") or ["claude"])[0]))
    if cosa == "accesso_teams":
        return os.path.isdir(os.path.join(dati, "profilo-teams"))
    if cosa == "pianificazione":
        return subprocess.run(["schtasks", "/query", "/tn", "TaskDaMail" + ("-" + cfg["istanza"] if cfg.get("istanza") else "")], capture_output=True).returncode == 0
    return bool(shutil.which(cosa))


def controlla(cfg, presente=None):
    """-> [{nome, ok, necessario, rimedio}]. cfg None = config.json non ancora creato."""
    c = cfg or {}
    presente = presente or (lambda k: _presente(k, c))
    posta = any((c.get("mail") or {}).get(k, True) for k in ("attivo", "inviate"))
    teams = (c.get("teams") or {}).get("attivo", True)
    righe = [("Configurazione", bool((c.get("utente") or {}).get("email")), True,
              'python installa.py configura --email nome@azienda.it --clienti "cartella dei clienti"')]
    for nome, chiave, necessario, rimedio in (
            ("PowerShell 7", "pwsh", True, "winget install --source winget Microsoft.PowerShell"),
            ("Python per il giro automatico", "pythonw", True, "winget install --source winget Python.Python.3.14"),
            ("Outlook classico", "outlook", posta, "serve Outlook classico con la casella configurata: il nuovo Outlook non si può leggere"),
            ("IA del giro automatico", "ia", True, "installa Claude Code e fai l'accesso, oppure scegli un'altra IA in Impostazioni"),
            ("Node.js", "node", teams, "winget install --source winget OpenJS.NodeJS.LTS"),
            ("playwright-core", "playwright", teams, "npm install --prefix . playwright-core@1.56.1"),
            ("Microsoft Edge", "edge", teams, "winget install --source winget Microsoft.Edge"),
            ("pywin32", "pywin32", False, "python -m pip install pywin32 (serve per inviare le ore con SAP GUI)"),
            ("Windows Terminal", "wt", False, "winget install --source winget Microsoft.WindowsTerminal (serve per aprire gli agenti)"),
            ("Profilo Teams", "accesso_teams", False, "si crea alla prima lettura; se chiede l'accesso: node teams.js login"),
            ("Giro ogni 10 minuti", "pianificazione", False, "pwsh -File installa_pianificazione.ps1 (ultimo passo)")):
        righe.append((nome, bool(presente(chiave)), necessario, rimedio))
    return [dict(zip(("nome", "ok", "necessario", "rimedio"), r)) for r in righe]


def _config():
    try:
        with open(os.path.join(CARTELLA, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def main(argv=None):
    p = argparse.ArgumentParser(description="Installazione guidata")
    sub = p.add_subparsers(dest="cosa", required=True)
    sub.add_parser("controlla")
    c = sub.add_parser("configura")
    c.add_argument("--email", required=True)
    c.add_argument("--clienti", required=True)
    sub.add_parser("pacchetto").add_argument("cartella")
    a = p.parse_args(argv)
    try:
        if a.cosa == "configura":
            print("\n".join(configura(a.email, os.path.abspath(a.clienti))))
        elif a.cosa == "pacchetto":
            n = len(crea_pacchetto(os.path.abspath(a.cartella)))
            print("Copiati %d file del programma in %s, senza dati personali." % (n, os.path.abspath(a.cartella)))
        else:
            righe = controlla(_config())
            for r in righe:
                stato = "ok       " if r["ok"] else "MANCA    " if r["necessario"] else "facoltat."
                print("%s %s%s" % (stato, r["nome"], "" if r["ok"] else "  ->  " + r["rimedio"]))
            return int(any(r["necessario"] and not r["ok"] for r in righe))
    except (ValueError, FileNotFoundError) as e:
        print("Errore: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
