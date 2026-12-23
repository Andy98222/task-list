"""Archivio della Task list: contesti -> elementi -> allegati (SQLite, solo libreria standard)."""
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
import zipfile

import avanzamento
import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))

SCHEMA = """
CREATE TABLE IF NOT EXISTS contesti (
  id INTEGER PRIMARY KEY,
  codice TEXT NOT NULL UNIQUE,
  cliente TEXT NOT NULL DEFAULT '',
  titolo TEXT NOT NULL DEFAULT '',
  prompt TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  stato TEXT NOT NULL DEFAULT 'aperto' CHECK (stato IN ('aperto','completato')),
  creato TEXT NOT NULL,
  aggiornato TEXT NOT NULL,
  data_completamento TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS elementi (
  id INTEGER PRIMARY KEY,
  contesto_id INTEGER NOT NULL REFERENCES contesti(id) ON DELETE CASCADE,
  fonte TEXT NOT NULL,              -- mail | teams | manuale
  rif TEXT NOT NULL UNIQUE,         -- EntryID Outlook, id Teams, manuale-<uuid>
  data TEXT NOT NULL,               -- AAAA-MM-GG HH:MM
  mittente TEXT NOT NULL DEFAULT '',
  oggetto TEXT NOT NULL DEFAULT '', -- oggetto mail o nome della chat
  testo TEXT NOT NULL DEFAULT '',
  link TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS allegati (
  id INTEGER PRIMARY KEY,
  elemento_id INTEGER NOT NULL REFERENCES elementi(id) ON DELETE CASCADE,
  file TEXT NOT NULL,               -- percorso relativo alla cartella, es. allegati/abc123/x.png
  nome TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS quarantena (
  id INTEGER PRIMARY KEY,
  rif TEXT NOT NULL UNIQUE,
  fonte TEXT NOT NULL,
  data TEXT NOT NULL,
  data_iso TEXT NOT NULL DEFAULT '',
  mittente TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  oggetto TEXT NOT NULL DEFAULT '',
  testo TEXT NOT NULL DEFAULT '',   -- con i link gia' disattivati
  motivi TEXT NOT NULL DEFAULT '[]',-- JSON: ["valutatore: motivo", ...]
  creato TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS visti (rif TEXT PRIMARY KEY, fonte TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stato (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_el_ctx ON elementi(contesto_id);
"""


# ---------- dove sta l'archivio ----------

def _nuovo(cartella):
    """task.db in config.json > cartella_dati (fuori da OneDrive: la sincronizzazione puo' bloccarlo); None se manca."""
    try:
        d = ia.config(cartella).get("cartella_dati")
    except FileNotFoundError:
        return None
    return os.path.join(os.path.expandvars(d), "task.db") if d else None


def percorso(cartella=CARTELLA):
    vecchio, nuovo = os.path.join(cartella, "task.db"), _nuovo(cartella)
    if not nuovo or (os.path.exists(vecchio) and not os.path.exists(nuovo)):
        return vecchio                             # non configurato, o non ancora spostato
    if not os.path.exists(nuovo) and _copie(cartella):
        raise RuntimeError("manca %s: ripristinalo dalla copia %s" % (nuovo, _copie(cartella)[-1]))
    os.makedirs(os.path.dirname(nuovo), exist_ok=True)
    return nuovo


def _copie(cartella):
    b = os.path.join(cartella, "backup")
    return sorted(os.path.join(b, f) for f in (os.listdir(b) if os.path.isdir(b) else [])
                  if re.fullmatch(r"task_copia_\d{8}\.db", f))


def _copia(da, a):
    """Copia coerente anche se qualcuno sta scrivendo; il file finale compare solo se e' integro."""
    os.makedirs(os.path.dirname(a), exist_ok=True)
    tmp = a + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    with contextlib.closing(sqlite3.connect(da, timeout=30)) as s, contextlib.closing(sqlite3.connect(tmp)) as d:
        s.backup(d)
        if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("copia di %s non integra" % da)
    os.replace(tmp, a)


def sposta(cartella=CARTELLA, attesa=10):
    """Porta task.db nella cartella configurata. -> nuovo percorso, None se non c'e' niente da spostare.
    Chi aveva gia' aperto il vecchio riceve un errore invece di scrivere in un file abbandonato."""
    vecchio, nuovo = os.path.join(cartella, "task.db"), _nuovo(cartella)
    if not nuovo or os.path.exists(nuovo) or not os.path.exists(vecchio):
        return None
    with contextlib.closing(sqlite3.connect(vecchio, timeout=30, isolation_level=None)) as con:
        con.execute("BEGIN IMMEDIATE")                 # da qui nessun altro scrive
        try:
            if os.path.exists(nuovo):                  # spostato mentre si aspettava
                con.execute("ROLLBACK")
                return None
            _copia(vecchio, os.path.join(cartella, "backup", "task_prima_dello_spostamento.db"))
            _copia(vecchio, nuovo)
            con.execute("ALTER TABLE contesti RENAME TO contesti_spostati")
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
    fine = time.monotonic() + attesa
    for f in (vecchio, vecchio + "-wal", vecchio + "-shm"):
        while os.path.exists(f):
            try:
                os.remove(f)
            except OSError:                            # ancora aperto da qualcuno: resta li', non e' piu' usato
                if time.monotonic() > fine:
                    break
                time.sleep(0.5)
    return nuovo


def copia_di_riserva(cartella=CARTELLA, oggi=None, tieni=7):
    """Una copia al giorno in backup/, solo quando l'archivio sta fuori dalla cartella dell'app."""
    p = percorso(cartella)
    if p != _nuovo(cartella) or not os.path.exists(p):
        return
    a = os.path.join(cartella, "backup", "task_copia_%s.db" % (oggi or dt.date.today().isoformat()).replace("-", ""))
    if not os.path.exists(a):
        _copia(p, a)
        for f in _copie(cartella)[:-tieni]:
            os.remove(f)


def adesso():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def codice(seme):
    """Codice breve e stabile (6 car.): per i contesti migrati e' lo stesso della v1."""
    return hashlib.sha1(seme.encode("utf-8")).hexdigest()[:6]


# decisioni: cio' che l'utente ha stabilito. Le scrive solo `decidi`: l'IA le legge e non le cambia
COLONNE_AGGIUNTE = dict(avanzamento.COLONNE, decisioni="TEXT NOT NULL DEFAULT ''")


def _migra(con):
    """Aggiunge a contesti le colonne nate dopo la prima versione."""
    ci_sono = {r["name"] for r in con.execute("PRAGMA table_info(contesti)")}
    for nome, tipo in COLONNE_AGGIUNTE.items():
        if nome not in ci_sono:
            try:
                con.execute("ALTER TABLE contesti ADD COLUMN %s %s" % (nome, tipo))
            except sqlite3.OperationalError as e:      # aggiunta nel frattempo da un altro processo
                if "duplicate column" not in str(e):
                    raise


@contextlib.contextmanager
def apri(path=None):
    con = sqlite3.connect(path or percorso(), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    _migra(con)
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------- stato del giro ----------

def leggi_stato(con, chiave, default=""):
    r = con.execute("SELECT valore FROM stato WHERE chiave=?", (chiave,)).fetchone()
    return r["valore"] if r else default


def scrivi_stato(con, chiave, valore):
    con.execute("INSERT INTO stato(chiave,valore) VALUES(?,?) "
                "ON CONFLICT(chiave) DO UPDATE SET valore=excluded.valore", (chiave, valore))


def visti(con, rifs):
    rifs = list(rifs)
    out = set()
    for i in range(0, len(rifs), 500):
        parte = rifs[i:i + 500]
        q = "SELECT rif FROM visti WHERE rif IN (%s)" % ",".join("?" * len(parte))
        out.update(r["rif"] for r in con.execute(q, parte))
    return out


def segna_visti(con, elementi):
    oggi = adesso()
    con.executemany("INSERT OR IGNORE INTO visti(rif,fonte,data) VALUES(?,?,?)",
                    [(e["rif"], e["fonte"], oggi) for e in elementi])


# ---------- quarantena (elementi sospetti: niente IA, niente agenti, niente immagini) ----------

def metti_in_quarantena(con, e):
    con.execute("INSERT OR IGNORE INTO quarantena(rif,fonte,data,data_iso,mittente,email,oggetto,testo,motivi,creato) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (e["rif"], e["fonte"], e["data"], e.get("data_iso", ""), e.get("mittente", ""), e.get("email", ""),
                 e.get("oggetto", ""), e.get("testo", ""), json.dumps(e.get("motivi") or [], ensure_ascii=False),
                 adesso()))


def quarantena(con):
    return [dict(r, motivi=json.loads(r["motivi"])) for r in
            con.execute("SELECT * FROM quarantena ORDER BY data DESC, id DESC")]


def togli_da_quarantena(con, qid):
    """-> l'elemento (senza immagini), pronto per il giro normale; None se non c'e'."""
    r = con.execute("SELECT * FROM quarantena WHERE id=?", (qid,)).fetchone()
    if not r:
        return None
    con.execute("DELETE FROM quarantena WHERE id=?", (qid,))
    e = {k: r[k] for k in ("rif", "fonte", "data", "data_iso", "mittente", "email", "oggetto", "testo")}
    return dict(e, link="", allegati=[])


# ---------- contesti ----------

def contesto(con, cod):
    return con.execute("SELECT * FROM contesti WHERE codice=?", (cod,)).fetchone()


def nuovo_contesto(con, seme, cliente="", titolo="", prompt="", quando=None):
    quando = quando or adesso()
    cod = codice(seme)
    while contesto(con, cod):                      # collisione: rimescola
        seme += "+"
        cod = codice(seme)
    con.execute("INSERT INTO contesti(codice,cliente,titolo,prompt,creato,aggiornato) "
                "VALUES(?,?,?,?,?,?)", (cod, cliente, titolo, prompt, quando, quando))
    return contesto(con, cod)


def aggiorna_contesto(con, cod, **campi):
    ammessi = {"cliente", "titolo", "prompt", "note", "stato", "data_completamento"} | set(COLONNE_AGGIUNTE)
    campi = {k: v for k, v in campi.items() if k in ammessi}
    campi["aggiornato"] = adesso()
    sets = ",".join("%s=?" % k for k in campi)
    n = con.execute("UPDATE contesti SET %s WHERE codice=?" % sets, list(campi.values()) + [cod]).rowcount
    if not n:
        raise KeyError(cod)
    return contesto(con, cod)


def imposta_completato(con, cod, completato, oggi=None):
    oggi = oggi or dt.date.today().isoformat()
    return aggiorna_contesto(con, cod, stato="completato" if completato else "aperto",
                             data_completamento=oggi if completato else "")


def imposta_fase(con, cod, fase, motivo="", fonte="agente", tipo=None):
    """fonte 'manuale' fissa la fase: gli aggiornamenti dell'IA non la cambiano finche' non si passa 'auto'.
    -> (contesto, True se la fase e' stata scritta)"""
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    if fase == "auto":
        return aggiorna_contesto(con, cod, fase_manuale=0), True
    if fase not in avanzamento.FASI:
        raise ValueError("fase non valida: %s" % fase)
    if fonte not in avanzamento.FONTI:
        raise ValueError("fonte non valida: %s" % fonte)
    if c["fase_manuale"] and fonte != "manuale":
        return c, False
    campi = {"fase": fase, "fase_motivo": motivo, "fase_fonte": fonte, "fase_data": adesso(),
             "fase_manuale": int(fonte == "manuale")}
    if tipo:
        if tipo not in avanzamento.TIPI:
            raise ValueError("tipo non valido: %s" % tipo)
        campi["tipo"] = tipo
    return aggiorna_contesto(con, cod, **campi), True


def imposta_priorita(con, cod, livello):
    if livello not in avanzamento.LIVELLI + ("auto",):
        raise ValueError("priorita' non valida: %s" % livello)
    return aggiorna_contesto(con, cod, priorita_manuale="" if livello == "auto" else livello)


def applica_segnali(con, cod, segnali):
    """Fatti rilevati dall'IA nei messaggi (vedi avanzamento.leggi_segnali)."""
    s = dict(segnali or {})
    fase, motivo = s.pop("fase", None), s.pop("fase_motivo", "")
    if s:
        aggiorna_contesto(con, cod, **s)
    if fase and fase != contesto(con, cod)["fase"]:
        imposta_fase(con, cod, fase, motivo, "messaggi")


def aggiungi_nota(con, cod, testo, sostituisci=False, oggi=None):
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    oggi = oggi or dt.date.today().isoformat()
    note = testo if sostituisci or not c["note"] else c["note"].rstrip() + "\n[" + oggi + "] " + testo
    return aggiorna_contesto(con, cod, note=note)


def aggiungi_decisione(con, cod, testo, sostituisci=False, oggi=None):
    """Una riga datata per decisione; sostituisci: riparte da questa sola (le vecchie non valgono piu')."""
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    riga = "- [%s] %s" % (oggi or dt.date.today().isoformat(), " ".join(testo.split()))
    prima = "" if sostituisci else c["decisioni"]
    return aggiorna_contesto(con, cod, decisioni=prima + "\n" + riga if prima else riga)


def lista(con, stato="aperto", cliente=None, cerca=None):
    q = ("SELECT c.*, (SELECT COUNT(*) FROM elementi e WHERE e.contesto_id=c.id) AS n_elementi, "
         "(SELECT MAX(e.data) FROM elementi e WHERE e.contesto_id=c.id) AS ultima, "
         "(SELECT COUNT(*) FROM allegati a JOIN elementi e ON a.elemento_id=e.id "
         " WHERE e.contesto_id=c.id) AS n_allegati FROM contesti c WHERE 1=1")
    par = []
    if stato in ("aperto", "completato"):
        q += " AND c.stato=?"
        par.append(stato)
    if cliente:
        q += " AND lower(c.cliente)=lower(?)"
        par.append(cliente)
    righe = [avanzamento.arricchisci(r) for r in con.execute(q + " ORDER BY ultima DESC", par)]
    if cerca:
        parole = cerca.lower().split()
        righe = [r for r in righe if all(p in testo_ricerca(con, r) for p in parole)]
    return righe


def testo_ricerca(con, c):
    el = con.execute("SELECT mittente,oggetto FROM elementi WHERE contesto_id=?", (c["id"],)).fetchall()
    return " ".join([c["codice"], c["cliente"], c["titolo"]] +
                    [e["mittente"] + " " + e["oggetto"] for e in el]).lower()


def elementi(con, cod):
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    out = []
    for e in con.execute("SELECT * FROM elementi WHERE contesto_id=? ORDER BY data", (c["id"],)):
        d = dict(e)
        d["allegati"] = [dict(a) for a in con.execute(
            "SELECT file,nome FROM allegati WHERE elemento_id=?", (e["id"],))]
        out.append(d)
    return out


def candidati(con, giorni_chiusi=30, oggi=None):
    """Contesti a cui l'IA puo' agganciare elementi nuovi: aperti + chiusi di recente."""
    oggi = oggi or dt.date.today().isoformat()
    limite = (dt.date.fromisoformat(oggi) - dt.timedelta(days=giorni_chiusi)).isoformat()
    return [dict(r) for r in con.execute(
        "SELECT * FROM contesti WHERE stato='aperto' OR data_completamento>=? ORDER BY aggiornato DESC",
        (limite,))]


# ---------- elementi e allegati ----------

def aggiungi_elemento(con, cod, el, cartella=CARTELLA):
    """el: fonte, rif, data, mittente, oggetto, testo, link, allegati=[percorsi temporanei].
    Sposta gli allegati in allegati/<codice>/. Ritorna l'id, None se il rif esiste gia'."""
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    if con.execute("SELECT 1 FROM elementi WHERE rif=?", (el["rif"],)).fetchone():
        return None
    cur = con.execute(
        "INSERT INTO elementi(contesto_id,fonte,rif,data,mittente,oggetto,testo,link) VALUES(?,?,?,?,?,?,?,?)",
        (c["id"], el["fonte"], el["rif"], el["data"], el.get("mittente", ""), el.get("oggetto", ""),
         el.get("testo", ""), el.get("link", "")))
    eid = cur.lastrowid
    dest = os.path.join(cartella, "allegati", cod)
    for src in el.get("allegati") or []:
        if not os.path.exists(src):
            continue
        os.makedirs(dest, exist_ok=True)
        nome = os.path.basename(src)
        finale = os.path.join(dest, "%d_%s" % (eid, nome))
        shutil.move(src, finale)
        con.execute("INSERT INTO allegati(elemento_id,file,nome) VALUES(?,?,?)",
                    (eid, os.path.relpath(finale, cartella).replace("\\", "/"), nome))
    return eid


def precedenti(con, rif, quanti=3, testo_max=500):
    """Gli ultimi blocchi della stessa chat Teams, dal piu' recente (rif = teams:<chat>:<messaggio>[#parte])."""
    chat = rif.rsplit(":", 1)[0] + ":"
    return [{"contesto": r["codice"], "titolo": r["titolo"][:120], "testo": r["testo"][-testo_max:]} for r in con.execute(
        "SELECT e.testo,c.codice,c.titolo FROM elementi e JOIN contesti c ON c.id=e.contesto_id "
        "WHERE substr(e.rif,1,?)=? ORDER BY e.data DESC, e.id DESC LIMIT ?", (len(chat), chat, quanti))]


def stacca_messaggi(con, eid, da):
    """Divide una chat gia' archiviata: i messaggi dall'ora `da` (HH:MM o GG/MM HH:MM) in poi diventano un elemento
    nuovo nello stesso contesto. Le immagini seguono i segnaposto [immagine] se i conti tornano. -> id nuovo."""
    e = con.execute("SELECT * FROM elementi WHERE id=?", (eid,)).fetchone()
    if not e:
        raise KeyError(eid)
    msgs = re.split(r"\n(?=\[\d\d/\d\d \d\d:\d\d\] )", e["testo"])
    k = next((i for i, m in enumerate(msgs) if re.match(r"\[(\d\d/\d\d )?%s\] " % re.escape(da), m)
              or m.startswith("[%s] " % da)), 0)
    if not k:
        raise ValueError("nessun messaggio delle %s dopo il primo nell'elemento %d" % (da, eid))
    prima, dopo = "\n".join(msgs[:k]), "\n".join(msgs[k:])
    n = con.execute("SELECT COUNT(*) FROM elementi WHERE rif LIKE ? ESCAPE '!'",
                    (re.sub(r"([!%_])", r"!\1", e["rif"]) + "#%",)).fetchone()[0]
    gg, mm, ora = re.match(r"\[(\d\d)/(\d\d) (\d\d:\d\d)\]", msgs[k]).groups()
    nuovo = con.execute(
        "INSERT INTO elementi(contesto_id,fonte,rif,data,mittente,oggetto,testo,link) VALUES(?,?,?,?,?,?,?,?)",
        (e["contesto_id"], e["fonte"], "%s#%d" % (e["rif"], n + 2), "%s-%s-%s %s" % (e["data"][:4], mm, gg, ora),
         e["mittente"], e["oggetto"], dopo, e["link"])).lastrowid
    con.execute("UPDATE elementi SET testo=? WHERE id=?", (prima, eid))
    foto = [r["id"] for r in con.execute("SELECT id FROM allegati WHERE elemento_id=? ORDER BY id", (eid,))]
    if len(foto) == e["testo"].count("[immagine]"):
        for a in foto[prima.count("[immagine]"):]:
            con.execute("UPDATE allegati SET elemento_id=? WHERE id=?", (nuovo, a))
    return nuovo


def sposta_elemento(con, eid, cod_dest, cartella=CARTELLA):
    d = contesto(con, cod_dest)
    if not d:
        raise KeyError(cod_dest)
    if not con.execute("SELECT 1 FROM elementi WHERE id=?", (eid,)).fetchone():
        raise KeyError(eid)
    con.execute("UPDATE elementi SET contesto_id=? WHERE id=?", (d["id"], eid))
    _sposta_file(con, "elemento_id=?", (eid,), cod_dest, cartella)


def unisci(con, cod_da, cod_in, cartella=CARTELLA):
    """Sposta tutti gli elementi di cod_da in cod_in, unisce note e decisioni e cancella cod_da."""
    a, b = contesto(con, cod_da), contesto(con, cod_in)
    if not a or not b:
        raise KeyError(cod_da if not a else cod_in)
    ids = [r["id"] for r in con.execute("SELECT id FROM elementi WHERE contesto_id=?", (a["id"],))]
    for eid in ids:
        sposta_elemento(con, eid, cod_in, cartella)
    if a["note"]:
        aggiorna_contesto(con, cod_in, note=(b["note"] + "\n" if b["note"] else "") +
                          "[da %s] %s" % (cod_da, a["note"]))
    if a["decisioni"]:
        aggiorna_contesto(con, cod_in, decisioni="\n".join(x for x in (b["decisioni"], a["decisioni"]) if x))
    con.execute("DELETE FROM contesti WHERE id=?", (a["id"],))
    vecchia = os.path.join(cartella, "allegati", cod_da)
    if os.path.isdir(vecchia) and not os.listdir(vecchia):
        os.rmdir(vecchia)
    return contesto(con, cod_in)


def _sposta_file(con, where, par, cod_dest, cartella):
    dest = os.path.join(cartella, "allegati", cod_dest)
    for a in con.execute("SELECT a.id,a.file FROM allegati a WHERE " + where, par).fetchall():
        src = os.path.join(cartella, a["file"])
        if not os.path.exists(src):
            continue
        os.makedirs(dest, exist_ok=True)
        finale = os.path.join(dest, os.path.basename(src))
        shutil.move(src, finale)
        con.execute("UPDATE allegati SET file=? WHERE id=?",
                    (os.path.relpath(finale, cartella).replace("\\", "/"), a["id"]))


# ---------- pulizia ----------

def archivia(con, oggi=None, giorni=60, cartella=CARTELLA):
    """Contesti completati da piu' di `giorni` giorni: zip (dati + foto) in archivio/, poi cancellati."""
    oggi = oggi or dt.date.today().isoformat()
    limite = (dt.date.fromisoformat(oggi) - dt.timedelta(days=giorni)).isoformat()
    vecchi = con.execute("SELECT * FROM contesti WHERE stato='completato' AND data_completamento<>'' "
                         "AND data_completamento<?", (limite,)).fetchall()
    if not vecchi:
        return 0
    arch = os.path.join(cartella, "archivio")
    os.makedirs(arch, exist_ok=True)
    zpath = os.path.join(arch, "archivio_%s.zip" % oggi[:7].replace("-", ""))
    with zipfile.ZipFile(zpath, "a", zipfile.ZIP_DEFLATED) as z:
        presenti = set(z.namelist())
        for c in vecchi:
            dati = dict(c)
            dati["elementi"] = elementi(con, c["codice"])
            nome = "%s/contesto.json" % c["codice"]
            if nome in presenti:
                nome = "%s/contesto_%s.json" % (c["codice"], dt.datetime.now().strftime("%H%M%S"))
            z.writestr(nome, json.dumps(dati, ensure_ascii=False, indent=1))
            for e in dati["elementi"]:
                for a in e["allegati"]:
                    p = os.path.join(cartella, a["file"])
                    if os.path.exists(p) and "%s/%s" % (c["codice"], os.path.basename(p)) not in presenti:
                        z.write(p, "%s/%s" % (c["codice"], os.path.basename(p)))
    for c in vecchi:
        con.execute("DELETE FROM contesti WHERE id=?", (c["id"],))
        shutil.rmtree(os.path.join(cartella, "allegati", c["codice"]), ignore_errors=True)
    return len(vecchi)
