"""Chiamata all'IA indipendente dal fornitore (config.json -> "ia").

tipo "cli":    il comando legge il prompt da stdin e scrive la risposta su stdout (claude -p, codex exec,
               gemini, ollama run, ...). Se stdout e' l'involucro JSON di claude -p si prende "result".
tipo "openai": POST <url>/chat/completions (OpenAI, Azure compatibile, Ollama, LM Studio, vLLM...);
               chiave nella variabile d'ambiente indicata da "chiave_env" (facoltativa).
In ogni caso la risposta deve contenere un oggetto JSON: viene estratto anche se ha testo attorno o
un blocco ```json, e poi validato da chi chiama.
"""
import json
import os
import re
import shutil
import subprocess
import urllib.request

CARTELLA = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def nome_da_email(email):
    """mario.rossi@example.com -> Mario Rossi (stessa regola in teams.js)"""
    parti = re.split(r"[._-]+", re.sub(r"\d+", "", (email or "").partition("@")[0]))
    return " ".join(p.capitalize() for p in parti if p)


def indirizzi(cfg):
    """Tutti gli indirizzi dell'utente: email aziendale, altre caselle di Outlook, altri account Teams."""
    tutti = [utente(cfg)["email"]] + list((cfg.get("mail") or {}).get("caselle") or []) + list((cfg.get("teams") or {}).get("account") or [])
    return list(dict.fromkeys(x.lower() for x in tutti if x))


def utente(cfg):
    """Profilo dell'utente (config.json > "utente"), con valori neutri se manca. Il nome, se non e' indicato, si ricava
    dall'email aziendale."""
    u = dict(cfg.get("utente") or {})
    u.setdefault("email", "")
    u["nome"] = u.get("nome") or nome_da_email(u["email"]) or "l'utente"
    u.setdefault("ruolo", "consulente/sviluppatore SAP")
    u.setdefault("azienda", "")
    u.setdefault("clienti_extra", [])
    return u


def utente_di(cartella):
    """Profilo utente letto dal config.json della cartella; neutro se il config manca."""
    try:
        return utente(config(cartella))
    except OSError:
        return utente({})


def config(cartella=CARTELLA):
    with open(os.path.join(cartella, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def _eseguibile(nome):
    trovato = shutil.which(nome)
    if trovato:
        return trovato
    if nome == "claude":   # installazione npm di Claude Code, non sempre nel PATH del pianificatore
        p = os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules", "@anthropic-ai",
                         "claude-code", "bin", "claude.exe")
        if os.path.exists(p):
            return p
    return nome


def _cli(cfg, prompt):
    cmd = list(cfg["comando"])
    cmd[0] = _eseguibile(cmd[0])
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                       timeout=cfg.get("timeout_s", 600), cwd=CARTELLA, creationflags=NO_WINDOW)
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()
        # inizio e fine: la causa sta spesso nelle prime righe
        raise RuntimeError("IA exit %s: %s ... %s" % (r.returncode, err[:400], err[-300:]))
    out = r.stdout
    try:                                   # involucro JSON di claude -p
        env = json.loads(out)
        if isinstance(env, dict) and "result" in env and "type" in env:
            if env.get("is_error"):
                raise RuntimeError("IA errore: %s" % str(env.get("result"))[:500])
            if isinstance(env.get("structured_output"), (dict, list)):
                return json.dumps(env["structured_output"], ensure_ascii=False)
            return str(env["result"])
    except ValueError:
        pass
    return out


def _openai(cfg, prompt):
    corpo = {"model": cfg["modello"], "messages": [{"role": "user", "content": prompt}],
             "temperature": 0}
    if cfg.get("json_mode", True):
        corpo["response_format"] = {"type": "json_object"}
    h = {"Content-Type": "application/json"}
    if cfg.get("chiave_env") and os.environ.get(cfg["chiave_env"]):
        h["Authorization"] = "Bearer " + os.environ[cfg["chiave_env"]]
    req = urllib.request.Request(cfg["url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(corpo).encode("utf-8"), headers=h)
    with urllib.request.urlopen(req, timeout=cfg.get("timeout_s", 600)) as r:
        dati = json.loads(r.read().decode("utf-8"))
    return dati["choices"][0]["message"]["content"]


def estrai_json(testo):
    """Primo oggetto JSON nella risposta (tollera testo attorno e blocchi ```json)."""
    testo = testo.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", testo, re.S)
    if m:
        testo = m.group(1)
    inizio = testo.find("{")
    if inizio < 0:
        raise ValueError("nessun oggetto JSON nella risposta: " + testo[:300])
    dec = json.JSONDecoder(strict=False)
    for i in range(inizio, len(testo)):
        if testo[i] != "{":
            continue
        try:
            obj, _ = dec.raw_decode(testo[i:])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    raise ValueError("JSON non valido nella risposta: " + testo[:300])


def chiedi(prompt, valida, cfg=None, esegui=None):
    """Chiama l'IA, estrae il JSON e lo passa a `valida` (solleva ValueError se non va).
    Un secondo tentativo, con l'errore in coda al prompt."""
    cfg = cfg or config()["ia"]
    esegui = esegui or (_openai if cfg.get("tipo") == "openai" else _cli)
    ultimo = None
    for tentativo in range(2):
        p = prompt if not ultimo else (
            prompt + "\n\nLa risposta precedente non era valida (%s). Rispondi SOLO con l'oggetto JSON "
            "richiesto." % str(ultimo)[:200])
        try:
            return valida(estrai_json(esegui(cfg, p)))
        except (ValueError, KeyError, TypeError) as e:
            ultimo = e
    raise ValueError("risposta IA non valida dopo 2 tentativi: %s" % ultimo)
