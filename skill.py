"""Skill da far caricare all'agente all'inizio della sessione.

Le regole stanno in config.json -> agenti.<nome>.skill.regole. Ogni voce: nome, perche, quando, verifica.
"quando" (valgono tutte le condizioni indicate, {} = sempre):
- mcp_env: un server del .mcp.json della cartella ha quella variabile (si guarda solo il nome, mai il valore);
- mcp_server: espressione regolare sul nome di un server;
- testo: espressione regolare su titolo e richiesta del contesto.
"verifica": true = serve anche quando l'agente controlla solo lo stato in SAP.
Le skill non si installano da sole: se una manca ma sta in un marketplace, si dice il comando.
"""
import glob
import json
import os
import re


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
            return "", "/plugin install %s@%s" % (plugin, os.path.basename(radice)), md
    return "", "", ""


def per_sessione(ag, cart, testo, sola_lettura, chi):
    """-> (righe per le istruzioni, ["nome: comando" delle skill necessarie che mancano])"""
    v = ag.get("skill") or {}
    casa = os.path.expanduser(v.get("casa") or os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    carica, mancano, mancanti = [], [], []
    for r in richieste(v.get("regole") or [], cart, testo, sola_lettura):
        nome, comando, copia = _stato(r["nome"], cart, casa)
        if nome:
            carica.append("- %s (%s)" % (nome, r["perche"]))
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
