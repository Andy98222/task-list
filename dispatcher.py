"""Dispatcher: apre (o riprende) l'agente IA di un contesto nella cartella del suo cliente.

- Una sessione per contesto (tabella `sessioni` in task.db): la prima volta sessione nuova, poi sempre
  la stessa, quindi l'agente mantiene la conversazione anche dopo giorni o a finestra chiusa.
- Comandi per fornitore in config.json -> "agenti" (claude, codex, gemini, ...).
- Memoria degli accessi in accessi.json: per cliente cartella, modo di avvio (bat del cliente o
  diretto), sistemi SAP, ultimo avvio/errore. Si scopre una volta e poi si riusa; si riscopre se la
  cartella sparisce o se l'avvio fallisce. Ordine: config.json "clienti" > accessi.json > ricerca.
- Il mandante SAP lo sceglie l'agente: nella cartella del cliente vede solo i sistemi del suo .mcp.json.
"""
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import uuid

import db
import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
BAT_DEFAULT = "start-claude.bat"

SCHEMA_SESSIONI = """
CREATE TABLE IF NOT EXISTS sessioni (
  codice TEXT PRIMARY KEY,          -- codice del contesto
  agente TEXT NOT NULL,
  sessione TEXT NOT NULL,
  cartella TEXT NOT NULL,
  creata TEXT NOT NULL,
  ultima TEXT NOT NULL
);
"""


# ---------- memoria degli accessi ----------

def _file_accessi(cartella):
    return os.path.join(cartella, "accessi.json")


def leggi_accessi(cartella=CARTELLA):
    try:
        with open(_file_accessi(cartella), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def scrivi_accessi(acc, cartella=CARTELLA):
    tmp = _file_accessi(cartella) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(acc, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, _file_accessi(cartella))


def _radice(cfg, cartella):
    return os.path.normpath(os.path.join(cartella, cfg.get("clienti_radice", "..")))


def server_sap(cartella_cli):
    try:
        with open(os.path.join(cartella_cli, ".mcp.json"), encoding="utf-8") as f:
            return list(json.load(f).get("mcpServers", {}).keys())
    except (OSError, ValueError):
        return []


def _cerca_cartella(cliente, cfg, cartella):
    radice = _radice(cfg, cartella)
    forzate = {k.lower(): v for k, v in (cfg.get("clienti") or {}).items()}
    if cliente.lower() in forzate:
        v = forzate[cliente.lower()]
        p = os.path.normpath(os.path.join(radice, v if isinstance(v, str) else v.get("cartella", "")))
        if os.path.isdir(p):
            return p
        raise LookupError("cartella del cliente %s indicata in config.json non trovata: %s" % (cliente, p))
    base = next((os.path.join(radice, d) for d in os.listdir(radice)
                 if d.lower() == cliente.lower() and os.path.isdir(os.path.join(radice, d))), None)
    if not base:
        raise LookupError("nessuna cartella per il cliente %s sotto %s: indicala in config.json -> clienti"
                          % (cliente, radice))
    trovate = []
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
        if dirpath[len(base):].count(os.sep) >= 2:
            dirs[:] = []
        if ".mcp.json" in files:
            trovate.append(dirpath)
    if not trovate:
        return base
    trovate.sort(key=lambda p: (not p.endswith("project-template-claude-code-cli"), p.count(os.sep), p))
    return trovate[0]


def _modo_avvio(cliente, cart, cfg):
    """'bat' se la cartella ha il bat di avvio con l'aggancio della Task list (o se config lo impone)."""
    voce = {k.lower(): v for k, v in (cfg.get("clienti") or {}).items()}.get(cliente.lower())
    voce = voce if isinstance(voce, dict) else {}
    bat = os.path.join(cart, voce.get("bat", BAT_DEFAULT))
    if voce.get("avvio") == "diretto":
        return "diretto", ""
    if os.path.exists(bat):
        with open(bat, encoding="utf-8", errors="replace") as f:
            if "TASKLIST_AGENTE" in f.read() or voce.get("avvio") == "bat":
                return "bat", bat
    return "diretto", ""


def accesso(cliente, cfg, cartella=CARTELLA, riscopri=False):
    """Come si lavora per quel cliente (dalla memoria, oppure scoperto e memorizzato)."""
    if not cliente:
        raise LookupError("il contesto non ha un cliente: indicalo (task.py lavora <rif> --cliente X)")
    acc = leggi_accessi(cartella)
    v = acc.get(cliente)
    forzato = cliente.lower() in {k.lower() for k in (cfg.get("clienti") or {})}
    if v and not riscopri and not forzato and os.path.isdir(v["cartella"]):
        return v
    cart = _cerca_cartella(cliente, cfg, cartella)
    modo, bat = _modo_avvio(cliente, cart, cfg)
    nuovo = {"cartella": cart, "avvio": modo, "bat": bat, "server_sap": server_sap(cart),
             "agente": (v or {}).get("agente", cfg.get("agente_default", "claude")),
             "scoperto_il": db.adesso(), "ultimo_avvio": (v or {}).get("ultimo_avvio", ""),
             "ultimo_errore": ""}
    acc[cliente] = nuovo
    scrivi_accessi(acc, cartella)
    return nuovo


def _annota(cliente, cartella, **campi):
    acc = leggi_accessi(cartella)
    if cliente in acc:
        acc[cliente].update(campi)
        scrivi_accessi(acc, cartella)


def approva_mcp(cart):
    """Claude Code: approva i server del .mcp.json della cartella (enabledMcpjsonServers in
    .claude/settings.local.json), cosi' l'agente parte senza chiedere. Ritorna i server aggiunti."""
    server = [s for s in server_sap(cart)]
    if not server:
        return []
    f = os.path.join(cart, ".claude", "settings.local.json")
    try:
        with open(f, encoding="utf-8") as fh:
            s = json.load(fh)
    except FileNotFoundError:
        s = {}
    gia = list(s.get("enabledMcpjsonServers") or [])
    nuovi = [x for x in server if x not in gia]
    if not nuovi:
        return []
    s["enabledMcpjsonServers"] = gia + nuovi
    s["disabledMcpjsonServers"] = [x for x in (s.get("disabledMcpjsonServers") or []) if x not in nuovi]
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(s, fh, ensure_ascii=False, indent=2)
    os.replace(f + ".tmp", f)
    return nuovi


# ---------- istruzioni e lanciatore ----------

def scrivi_istruzioni(con, cod, acc, richiesta, cartella=CARTELLA):
    """File markdown con tutto il contesto: l'agente lo legge (niente prompt lunghi sulla riga di comando)."""
    c = db.contesto(con, cod)
    dest = os.path.join(cartella, "sessioni", cod)
    os.makedirs(dest, exist_ok=True)
    f = os.path.join(dest, dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".md")
    tp = os.path.join(cartella, "task.py")
    chi = ia.utente_di(cartella)["nome"]
    righe = ["# Contesto %s: %s" % (cod, c["titolo"]), "",
             "Cliente: %s. Ti ha avviato la Task list di %s nella cartella di lavoro del cliente (%s)."
             % (c["cliente"] or "(da capire)", chi, acc["cartella"]),
             "Sistemi configurati in questa cartella (.mcp.json): %s." % (", ".join(acc["server_sap"]) or "nessuno"),
             "Scegli tu il server e il mandante SAP corretti in base alla richiesta: sviluppo per modifiche e prove, "
             "qualità per verifiche, produzione solo in lettura salvo richiesta esplicita di " + chi + ". Se non è chiaro "
             "quale sistema usare, chiedilo. Segui le regole e le skill di questa cartella.",
             "Questo file è una fotografia: il contesto vivo sta nella Task list. Se ti serve la versione "
             "aggiornata (nuove mail o chat arrivate mentre lavori) rileggila con:",
             '  python "%s" mostra %s' % (tp, cod),
             "Quando finisci, o se ti fermi, registra l'esito nella Task list:",
             '  python "%s" nota %s "cosa è stato fatto / cosa manca"' % (tp, cod),
             '  python "%s" completa %s --note "..."   (solo se %s conferma che è chiuso)' % (tp, cod, chi), ""]
    if richiesta:
        righe += ["## Richiesta di adesso", richiesta, ""]
    righe += ["## Prompt del contesto", c["prompt"] or "(vuoto)", ""]
    if c["note"]:
        righe += ["## Note", c["note"], ""]
    righe.append("## Elementi (fonti)")
    for e in db.elementi(con, cod):
        righe.append("- [%s] %s · %s · %s" % (e["fonte"], e["data"], e["mittente"], e["oggetto"]))
        for a in e["allegati"]:
            righe.append("  - immagine: %s" % os.path.join(cartella, a["file"]))
    with open(f, "w", encoding="utf-8") as fh:
        fh.write("\n".join(righe) + "\n")
    return f


def _riempi(modello, valori):
    return [x.format(**valori) for x in modello]


def _ps(cmd):
    """Riga PowerShell con argomenti tra apici singoli (niente doppi apici: passa anche da cmd)."""
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    return "& " + " ".join(q(x) for x in cmd)


def git_bash():
    """bash.exe di Git for Windows (serve agli hook di Claude Code). Vuoto se non trovato."""
    if os.environ.get("CLAUDE_CODE_GIT_BASH_PATH") and os.path.exists(os.environ["CLAUDE_CODE_GIT_BASH_PATH"]):
        return os.environ["CLAUDE_CODE_GIT_BASH_PATH"]
    radici = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git"),
              os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git")]
    g = shutil.which("git")
    if g:      # ...\Git\cmd\git.exe o ...\Git\mingw64\bin\git.exe
        d = os.path.dirname(g)
        radici.insert(0, os.path.dirname(os.path.dirname(d)) if d.lower().endswith("bin") else os.path.dirname(d))
    for r in radici:
        b = os.path.join(r, "bin", "bash.exe")
        if os.path.exists(b):
            return b
    return ""


def scrivi_lanciatore(cod, acc, cmd, fondo, cartella=CARTELLA, env=None):
    """sessioni/<cod>/avvia[_fondo].cmd: passa dal bat del cliente (tunnel, bridge...) o lancia diretto."""
    riga = _ps(cmd).replace("%", "%%")
    f = os.path.join(cartella, "sessioni", cod, "avvia_fondo.cmd" if fondo else "avvia.cmd")
    os.makedirs(os.path.dirname(f), exist_ok=True)
    corpo = ["@echo off", "chcp 65001 >nul", 'cd /d "%s"' % acc["cartella"]]
    for k, v in (env or {}).items():
        v = v.replace("{git_bash}", git_bash())
        if v:
            corpo.append('set "%s=%s"' % (k, v.replace("%", "%%")))
    if acc["avvio"] == "bat":
        corpo.append('set "TASKLIST_AGENTE=%s"' % riga)
        if fondo:
            corpo.append('set "TASKLIST_FONDO=1"')
        corpo.append('call "%s"' % acc["bat"])
    else:
        corpo.append('pwsh %s-NoProfile -Command "%s"' % ("" if fondo else "-NoExit ", riga))
    with open(f, "w", encoding="utf-8") as fh:
        fh.write("\r\n".join(corpo) + "\r\n")
    return f


# ---------- avvio ----------

def lavora(cod, richiesta="", fondo=False, cliente=None, agente=None, cfg=None, cartella=CARTELLA,
           dbpath=None, avvia=None):
    """Apre/riprende l'agente del contesto. fondo=True: esegue senza finestra e salva la risposta come
    elemento del contesto. Ritorna un dict con quello che e' stato fatto."""
    cfg = cfg or ia.config(cartella)
    dbpath = dbpath or os.path.join(cartella, "task.db")
    avvia = avvia or _avvia
    with db.apri(dbpath) as con:
        con.executescript(SCHEMA_SESSIONI)
        c = db.contesto(con, cod)
        if not c:
            raise KeyError(cod)
        if cliente and cliente != c["cliente"]:
            db.aggiorna_contesto(con, cod, cliente=cliente)
            c = db.contesto(con, cod)
        acc = accesso(c["cliente"], cfg, cartella)
        s = con.execute("SELECT * FROM sessioni WHERE codice=?", (cod,)).fetchone()
        nome_ag = agente or (s["agente"] if s else acc.get("agente") or cfg.get("agente_default", "claude"))
        ag = cfg["agenti"][nome_ag]
        nuova = s is None or s["agente"] != nome_ag or os.path.normcase(s["cartella"]) != os.path.normcase(acc["cartella"])
        sess = (str(uuid.uuid4()) if ag.get("id_sessione", "uuid") == "uuid" else "") if nuova else s["sessione"]
        if not nuova and sess and ag.get("file_sessione") and not glob.glob(
                os.path.expanduser(ag["file_sessione"].format(sessione=sess))):
            nuova = True          # sessione mai partita (finestra chiusa subito): si ricrea con lo stesso id
        istr = scrivi_istruzioni(con, cod, acc, richiesta, cartella)
        valori = {"sessione": sess, "nome": re.sub(r"[^\w ]", " ", "%s %s" % (cod, c["titolo"][:40])).strip(),
                  "istruzione": "Leggi ed esegui le istruzioni nel file %s" % istr, "file": istr,
                  "dir_tasklist": cartella, "cartella": acc["cartella"], "codice": cod}
        chiave = ("fondo_nuovo" if nuova else "fondo") if fondo else ("nuovo" if nuova else "riprendi")
        cmd = _riempi(ag[chiave], valori)
        ora = db.adesso()
        con.execute("INSERT INTO sessioni(codice,agente,sessione,cartella,creata,ultima) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(codice) DO UPDATE SET agente=excluded.agente, sessione=excluded.sessione, "
                    "cartella=excluded.cartella, creata=excluded.creata, ultima=excluded.ultima",
                    (cod, nome_ag, sess, acc["cartella"], ora if nuova else s["creata"], ora))
    if ag.get("approva_mcp_progetto"):
        ris_mcp = approva_mcp(acc["cartella"])
        if ris_mcp:
            _annota(c["cliente"], cartella, mcp_approvati_il=db.adesso(), mcp_approvati=ris_mcp)
    lanc = scrivi_lanciatore(cod, acc, cmd, fondo, cartella, ag.get("env"))
    ris = {"codice": cod, "cliente": c["cliente"], "agente": nome_ag, "sessione": sess,
           "cartella": acc["cartella"], "modo": chiave, "avvio": acc["avvio"], "istruzioni": istr,
           "lanciatore": lanc}
    try:
        if fondo:
            ris["risposta"] = avvia(["cmd", "/c", lanc], acc["cartella"], cfg, fondo=True)
            with db.apri(dbpath) as con:
                db.aggiungi_elemento(con, cod, {"fonte": "agente", "rif": "agente-" + uuid.uuid4().hex,
                                                "data": db.adesso(), "mittente": nome_ag,
                                                "oggetto": (richiesta or "esecuzione")[:120],
                                                "testo": ris["risposta"]}, cartella)
        else:
            avvia(_riempi(cfg["terminale"], {"titolo": cod, "cartella": acc["cartella"], "lanciatore": lanc}),
                  acc["cartella"], cfg, fondo=False)
        _annota(c["cliente"], cartella, ultimo_avvio=db.adesso(), ultimo_errore="")
    except Exception as e:
        _annota(c["cliente"], cartella, ultimo_errore="%s %s" % (db.adesso(), str(e)[:300]))
        accesso(c["cliente"], cfg, cartella, riscopri=True)    # al prossimo avvio parte da dati freschi
        raise
    return ris


def _comando(cmd):
    return [shutil.which(cmd[0]) or cmd[0]] + cmd[1:]


def _avvia(cmd, cart, cfg, fondo):
    if fondo:
        r = subprocess.run(_comando(cmd), cwd=cart, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=cfg.get("fondo_timeout_s", 3600), creationflags=NO_WINDOW)
        testo = (r.stdout or "") + (("\n[stderr]\n" + r.stderr[-2000:]) if r.returncode else "")
        if r.returncode:
            raise RuntimeError("agente in errore (exit %s): %s" % (r.returncode, testo[-500:]))
        return testo.strip()
    subprocess.Popen(_comando(cmd), cwd=cart, creationflags=NO_WINDOW)
    return ""


def mappa_clienti(cfg=None, cartella=CARTELLA, riscopri=False):
    """Scopre/aggiorna la memoria per tutte le cartelle cliente sotto la radice."""
    cfg = cfg or ia.config(cartella)
    radice = _radice(cfg, cartella)
    out = {}
    nomi = [d for d in os.listdir(radice) if os.path.isdir(os.path.join(radice, d))
            and not d.startswith(("_", ".")) and os.path.normcase(os.path.join(radice, d)) != os.path.normcase(cartella)]
    for n in sorted(set(nomi) | {k for k in (cfg.get("clienti") or {}) if not k.startswith("_")}):
        try:
            out[n] = accesso(n, cfg, cartella, riscopri)
        except LookupError as e:
            out[n] = {"errore": str(e)}
    return out
