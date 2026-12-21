"""Archivio della Task list: contesti -> elementi -> allegati (SQLite, solo libreria standard)."""
import contextlib
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import zipfile

CARTELLA = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(CARTELLA, "task.db")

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
CREATE TABLE IF NOT EXISTS visti (rif TEXT PRIMARY KEY, fonte TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stato (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_el_ctx ON elementi(contesto_id);
"""


def adesso():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def codice(seme):
    """Codice breve e stabile (6 car.): per i contesti migrati e' lo stesso della v1."""
    return hashlib.sha1(seme.encode("utf-8")).hexdigest()[:6]


@contextlib.contextmanager
def apri(path=DB):
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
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
    ammessi = {"cliente", "titolo", "prompt", "note", "stato", "data_completamento"}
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


def aggiungi_nota(con, cod, testo, sostituisci=False, oggi=None):
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    oggi = oggi or dt.date.today().isoformat()
    note = testo if sostituisci or not c["note"] else c["note"].rstrip() + "\n[" + oggi + "] " + testo
    return aggiorna_contesto(con, cod, note=note)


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
    righe = [dict(r) for r in con.execute(q + " ORDER BY ultima DESC", par)]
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


def sposta_elemento(con, eid, cod_dest, cartella=CARTELLA):
    d = contesto(con, cod_dest)
    if not d:
        raise KeyError(cod_dest)
    if not con.execute("SELECT 1 FROM elementi WHERE id=?", (eid,)).fetchone():
        raise KeyError(eid)
    con.execute("UPDATE elementi SET contesto_id=? WHERE id=?", (d["id"], eid))
    _sposta_file(con, "elemento_id=?", (eid,), cod_dest, cartella)


def unisci(con, cod_da, cod_in, cartella=CARTELLA):
    """Sposta tutti gli elementi di cod_da in cod_in, unisce le note e cancella cod_da."""
    a, b = contesto(con, cod_da), contesto(con, cod_in)
    if not a or not b:
        raise KeyError(cod_da if not a else cod_in)
    ids = [r["id"] for r in con.execute("SELECT id FROM elementi WHERE contesto_id=?", (a["id"],))]
    for eid in ids:
        sposta_elemento(con, eid, cod_in, cartella)
    if a["note"]:
        aggiorna_contesto(con, cod_in, note=(b["note"] + "\n" if b["note"] else "") +
                          "[da %s] %s" % (cod_da, a["note"]))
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
