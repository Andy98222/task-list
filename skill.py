"""Skill da far caricare all'agente all'inizio della sessione.

Le regole stanno in config.json -> agenti.<nome>.skill.regole. Ogni voce: nome, perche, quando, verifica.
"quando" (valgono tutte le condizioni indicate, {} = sempre):
- mcp_env: un server del .mcp.json della cartella ha quella variabile (si guarda solo il nome, mai il valore);
- mcp_server: espressione regolare sul nome di un server;
- testo: espressione regolare su titolo e richiesta del contesto.
"verifica": true = serve anche quando l'agente controlla solo lo stato in SAP.
Se una manca ma sta in un marketplace già registrato, all'avvio dell'agente si installa il suo plugin (utente corrente,
senza conferme date al posto suo); se non riesce si dicono il comando e il motivo. Chi mostra soltanto le istruzioni non
installa nulla.
"""
import glob
import json
import msvcrt
import os
import re
import shutil
import subprocess
import tempfile
import time

INSTALLA = "/plugin install "
ATTESA_S = 120           # tempo massimo di un'installazione, e dell'attesa se ne sta finendo un'altra
NOME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
BLOCCO = os.path.join(tempfile.gettempdir(), "slopper_skill.lock")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _json(*parti):
    try:
        with open(os.path.join(*parti), encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def richieste(regole, cart, testo, sola_lettura):
    server = _json(cart, ".mcp.json").get("mcpServers", {})

    def vale(q):
        return (("mcp_env" not in q or any(q["mcp_env"] in (s.get("env") or {}) for s in server.values()))
                and ("mcp_server" not in q or any(re.search(q["mcp_server"], n, re.I) for n in server))
                and ("testo" not in q or bool(re.search(q["testo"], testo, re.I))))
    return [r for r in regole if vale(r.get("quando") or {}) and (r.get("verifica") or not sola_lettura)]


def _stato(nome, cart, casa):
    """-> (nome da caricare, comando per averla, percorso della copia nel marketplace); vuoti se non serve/non c'e'."""
    if any(os.path.exists(os.path.join(b, "skills", nome, "SKILL.md")) for b in (casa, os.path.join(cart, ".claude"))):
        return nome, "", ""
    attivi = {}
    for f in (os.path.join(casa, "settings.json"), os.path.join(cart, ".claude", "settings.json"),
              os.path.join(cart, ".claude", "settings.local.json")):
        attivi.update(_json(f).get("enabledPlugins") or {})
    qui = os.path.normcase(os.path.normpath(cart))
    for chiave, voci in (_json(casa, "plugins", "installed_plugins.json").get("plugins") or {}).items():
        for v in voci:
            if v.get("projectPath") and os.path.normcase(os.path.normpath(v["projectPath"])) != qui:
                continue
            if os.path.exists(os.path.join(v.get("installPath", ""), "skills", nome, "SKILL.md")):
                if attivi.get(chiave) is False:
                    return "", "/plugin enable " + chiave, ""
                return "%s:%s" % (chiave.split("@")[0], nome), "", ""
    for md in glob.glob(os.path.join(casa, "plugins", "marketplaces", "*", "plugins", "*", "skills", nome, "SKILL.md")):
        plugin = os.path.normpath(md).split(os.sep)[-4]
        radice = os.path.normpath(os.path.join(md, *[os.pardir] * 5))
        if any(p.get("name") == plugin for p in _json(radice, ".claude-plugin", "marketplace.json").get("plugins", [])):
            return "", INSTALLA + "%s@%s" % (plugin, os.path.basename(radice)), md
    return "", "", ""


def _esegui(cmd, env):
    """-> (codice di uscita, testo). Allo scadere del tempo chiude anche i processi figli (claude.cmd ne apre uno)."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", env=env, creationflags=NO_WINDOW)
    try:
        testo, _ = p.communicate(timeout=ATTESA_S)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        try:
            p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        raise
    return p.returncode, testo


def _installa(nome, cart, casa, env):
    """Installa il plugin di una skill dichiarata nella configurazione. -> motivo se non riesce, "" se e' a posto."""
    try:
        with open(BLOCCO, "a+") as f:        # una alla volta, anche tra processi diversi
            fine = time.monotonic() + ATTESA_S
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= fine:
                        return "un'altra installazione è ancora in corso"
                    time.sleep(0.2)
            try:
                return _installa_plugin(nome, cart, casa, env)
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except subprocess.TimeoutExpired:
        return "tempo scaduto dopo %d secondi" % ATTESA_S
    except OSError as e:
        return str(e)[:300]


def _installa_plugin(nome, cart, casa, env):
    comando = _stato(nome, cart, casa)[1]
    if not comando.startswith(INSTALLA):
        return ""                            # l'ha appena installata un altro avvio
    chiave = comando[len(INSTALLA):]
    plugin, _, mercato = chiave.partition("@")
    if not (NOME.fullmatch(plugin) and NOME.fullmatch(mercato)):
        return "nome del plugin non valido"
    if mercato not in _json(casa, "plugins", "known_marketplaces.json"):
        return "marketplace %s non registrato" % mercato
    exe = shutil.which("claude")
    if not exe:
        return "comando claude non trovato"
    uscita, testo = _esegui([exe, "plugin", "install", chiave, "--scope", "user"], env)
    if uscita:
        return (testo.strip().splitlines() or ["uscita %s" % uscita])[-1][-300:]      # prima ci sono solo avvisi
    return "il plugin non risulta installato" if _stato(nome, cart, casa)[1].startswith(INSTALLA) else ""


def _percorso(nome, casa):
    """SKILL.md del plugin appena installato."""
    for voci in (_json(casa, "plugins", "installed_plugins.json").get("plugins") or {}).values():
        for v in voci:
            md = os.path.join(v.get("installPath", ""), "skills", nome, "SKILL.md")
            if os.path.exists(md):
                return md
    return ""


def per_sessione(ag, cart, testo, sola_lettura, chi, installare=False):
    """-> (righe per le istruzioni, ["nome: comando" delle skill necessarie che mancano]).
    installare=True solo quando l'agente parte davvero."""
    v = ag.get("skill") or {}
    casa = os.path.expanduser(v.get("casa") or os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")     # git non deve aprire richieste di accesso
    if v.get("casa"):
        env["CLAUDE_CONFIG_DIR"] = casa
    carica, mancano, mancanti = [], [], []
    for r in richieste(v.get("regole") or [], cart, testo, sola_lettura):
        nome, comando, copia = _stato(r["nome"], cart, casa)
        nota = ""
        if installare and comando.startswith(INSTALLA):
            motivo = _installa(r["nome"], cart, casa, env)
            nome, comando, copia = _stato(r["nome"], cart, casa)
            if nome:
                nota = ": installata adesso; se lo strumento Skill non la trova, leggi " + _percorso(r["nome"], casa)
            elif motivo:
                comando += " (installazione automatica non riuscita: %s)" % motivo
        if nome:
            carica.append("- %s (%s)%s" % (nome, r["perche"], nota))
        elif comando:
            mancanti.append("%s: %s" % (r["nome"], comando))
            mancano.append("- %s (%s): %s%s" % (r["nome"], r["perche"], comando,
                                               "; procedura: %s" % copia if copia else ""))
    righe = []
    if carica:
        righe += ["Skill da caricare adesso con lo strumento Skill, prima di ogni altra azione (se sono già caricate in "
                  "questa sessione non rifarlo):"] + carica
    if mancano:
        righe += ["Skill necessarie ma NON disponibili su questo PC. Dillo subito a %s con il comando da dare; non "
                  "installarle tu. Se nel frattempo servono, leggi la procedura nel file indicato:" % chi] + mancano
    return (righe + [""] if righe else []), mancanti
