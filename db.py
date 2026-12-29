"""Archivio di Slopper: contesti -> elementi -> allegati (SQLite, solo libreria standard)."""
import contextlib
import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time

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
-- statistiche: token e durate delle risposte degli agenti (vedi statistiche.py)
CREATE TABLE IF NOT EXISTS stat_uso (
  id TEXT PRIMARY KEY,              -- id della risposta o del turno: la stessa in due file conta una volta
  codice TEXT NOT NULL,
  quando TEXT NOT NULL,             -- AAAA-MM-GG HH:MM
  modello TEXT NOT NULL DEFAULT '',
  input INTEGER NOT NULL DEFAULT 0,
  cache_scritta INTEGER NOT NULL DEFAULT 0,
  cache_letta INTEGER NOT NULL DEFAULT 0,
  output INTEGER NOT NULL DEFAULT 0,
  durata_ms INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS stat_file (file TEXT PRIMARY KEY, segno TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stat_archivio (  -- task eliminati dalla pulizia: solo date e cliente, nessun testo
  codice TEXT PRIMARY KEY, cliente TEXT NOT NULL, creato TEXT NOT NULL, data_completamento TEXT NOT NULL
);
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


def copia_di_riserva(cartella=CARTELLA, oggi=None, tieni=None):
    """Una copia al giorno in backup/, solo quando l'archivio sta fuori dalla cartella dell'app."""
    p = percorso(cartella)
    if p != _nuovo(cartella) or not os.path.exists(p):
        return
    a = os.path.join(cartella, "backup", "task_copia_%s.db" % (oggi or dt.date.today().isoformat()).replace("-", ""))
    if not os.path.exists(a):
        _copia(p, a)
        tieni = tieni or max(1, int(ia.config(cartella).get("copie_db", 7)))
        for f in _copie(cartella)[:-tieni]:
            os.remove(f)


def adesso():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def codice(seme):
    """Codice breve e stabile (6 car.): per i contesti migrati e' lo stesso della v1."""
    return hashlib.sha1(seme.encode("utf-8")).hexdigest()[:6]


# decisioni: cio' che l'utente ha stabilito. Le scrive solo `decidi`: l'IA le legge e non le cambia
# stato_attuale: poche righe su come stanno le cose adesso; si sostituisce, non si accumula (comando `stato`)
# padre: codice del contesto da cui e' nato
COLONNE_AGGIUNTE = dict(avanzamento.COLONNE, decisioni="TEXT NOT NULL DEFAULT ''", padre="TEXT NOT NULL DEFAULT ''",
                        stato_attuale="TEXT NOT NULL DEFAULT ''", stato_attuale_data="TEXT NOT NULL DEFAULT ''")
STATO_MAX = 1200
REGOLE_CHIAVE = "regole_task"            # tabella stato: tipi, fasi e soglie della priorita' (JSON)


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


# ---------- regole: tipi di task, fasi, soglie della priorita' ----------

class Conflitto(ValueError):
    """Qualcun altro ha salvato nel frattempo."""


class InUso(ValueError):
    """Si toglie un tipo o una fase che dei task usano: serve una sostituzione."""
    def __init__(self, usi):
        self.usi = usi
        super().__init__("; ".join(u["testo"] for u in usi) + ". Scegli con che cosa sostituirli.")


def regole(con):
    """Quelle salvate dall'utente, altrimenti le predefinite."""
    t = leggi_stato(con, REGOLE_CHIAVE)
    if not t:
        return avanzamento.REGOLE
    try:
        return avanzamento.valida_regole(json.loads(t))
    except ValueError as e:                        # scritte male da altri: l'app continua con le predefinite
        logging.warning("regole dei task non valide, uso le predefinite: %s", e)
        return avanzamento.REGOLE


def versione_regole(con):
    return hashlib.sha1(leggi_stato(con, REGOLE_CHIAVE).encode("utf-8")).hexdigest()[:12]


def usi_regole(con):
    """{tipo: {fase: quanti task}}, compresi i completati."""
    r, out = regole(con), {}
    for c in con.execute("SELECT stato,tipo,fase,fase_tipo FROM contesti WHERE tipo<>?", (avanzamento.TECNICO,)):
        f = avanzamento.fase_di(dict(c), r)
        t = out.setdefault(c["tipo"], {})
        t[f] = t.get(f, 0) + 1
    return out


def salva_regole(con, nuove, versione=None, sostituzioni=None):
    """Un tipo o una fase usati si tolgono solo indicando la sostituzione: {"tipi": {id: id}, "fasi": {tipo: {id: id}}}.
    I nomi si cambiano liberamente: i task ricordano l'id."""
    if not con.in_transaction:
        con.execute("BEGIN IMMEDIATE")             # nessuno cambia i task fra il controllo e la scrittura
    if versione is not None and versione != versione_regole(con):
        raise Conflitto("i tipi di task sono stati modificati nel frattempo: ricarica la pagina e ripeti")
    vecchie, nuove = regole(con), avanzamento.valida_regole(nuove)
    s = sostituzioni or {}
    s_tipi, s_fasi = s.get("tipi") or {}, s.get("fasi") or {}
    tipi = {t["id"]: {f["id"] for f in t["fasi"]} for t in nuove["tipi"]}
    nomi = {t["id"]: (t["nome"], {f["id"]: f["nome"] for f in t["fasi"]}) for t in vecchie["tipi"]}
    mancano, da_cambiare = [], []
    for tipo, fasi in usi_regole(con).items():
        if tipo not in nomi:
            continue
        if tipo not in tipi:
            if s_tipi.get(tipo) and s_tipi[tipo] not in tipi:
                raise ValueError("il tipo scelto come sostituzione non esiste")
            if not s_tipi.get(tipo):
                n = sum(fasi.values())
                mancano.append({"tipo": tipo, "fase": "", "quanti": n, "testo": "il tipo «%s» è usato da %d task" % (nomi[tipo][0], n)})
            else:
                da_cambiare.append((tipo, None, s_tipi[tipo]))
            continue
        for fase, n in fasi.items():
            if fase == "nessuna" or fase in tipi[tipo]:
                continue
            nuova = (s_fasi.get(tipo) or {}).get(fase)
            if nuova and nuova != "nessuna" and nuova not in tipi[tipo]:
                raise ValueError("la fase scelta come sostituzione non esiste")
            if not nuova:
                mancano.append({"tipo": tipo, "fase": fase, "quanti": n, "testo": "la fase «%s» di «%s» è usata da %d task" % (
                    nomi[tipo][1].get(fase, fase), nomi[tipo][0], n)})
            else:
                da_cambiare.append((tipo, fase, nuova))
    if mancano:
        raise InUso(mancano)
    righe = [dict(c) for c in con.execute("SELECT * FROM contesti")]
    effettiva = {c["codice"]: avanzamento.fase_di(c, vecchie) for c in righe}
    for tipo, fase, nuova in da_cambiare:
        for c in righe:
            if c["tipo"] != tipo or (fase and effettiva[c["codice"]] != fase):
                continue
            if fase:
                con.execute("UPDATE contesti SET fase=?, fase_tipo=? WHERE codice=?", (nuova, tipo, c["codice"]))
            else:
                campi = _cambio_tipo(c, nuova, vecchie, nuove)
                con.execute("UPDATE contesti SET %s WHERE codice=?" % ",".join(k + "=?" for k in campi),
                            list(campi.values()) + [c["codice"]])
    scrivi_stato(con, REGOLE_CHIAVE, json.dumps(nuove, ensure_ascii=False))
    return nuove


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


def _cambio_tipo(c, tipo, vecchie, nuove=None):
    """Colonne da scrivere quando un contesto passa a un altro tipo: la fase resta se c'e' anche li', altrimenti prende
    quella corrispondente o riparte da capo."""
    nuove = nuove or vecchie
    prima = avanzamento.fase_di(c, vecchie)
    fasi = {f["id"]: f for f in avanzamento.fasi_di(tipo, nuove)}
    dopo = avanzamento.EQUIVALENTI.get((c["tipo"], tipo), {}).get(prima, prima)
    dopo = dopo if dopo in fasi else "nessuna"
    campi = {"tipo": tipo, "fase": dopo, "fase_tipo": tipo}
    if dopo == "nessuna":
        campi["fase_manuale"] = 0
    if dopo != prima:
        campi["fase_data"] = adesso()
        campi["fase_motivo"] = ("cambio di tipo, prima %s/%s%s" % (c["tipo"], prima, ": " + c["fase_motivo"]
                                                                   if c["fase_motivo"] else ""))[:300]
    era = next((f for f in avanzamento.fasi_di(c["tipo"], vecchie) if f["id"] == prima), None)
    if era and era["attende_prova"] and dopo in fasi and fasi[dopo]["percento"] == 100 and not c["in_attesa_di"]:
        campi["in_attesa_di"] = "prova da fare"
    return campi


def imposta_tipo(con, cod, tipo, manuale=True):
    """manuale=False: lo propone l'IA, che non cambia un tipo scelto dall'utente ne' una fase fissata a mano."""
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    r = regole(con)
    if not avanzamento.tipo_di(tipo, r):
        raise ValueError("tipo non valido: %s (disponibili: %s)" % (tipo, ", ".join(t["id"] for t in r["tipi"])))
    if not manuale and (c["tipo_manuale"] or c["fase_manuale"] or c["tipo"] == tipo):
        return c
    campi = _cambio_tipo(dict(c), tipo, r) if tipo != c["tipo"] else {}
    return aggiorna_contesto(con, cod, tipo_manuale=int(manuale), **campi)


def imposta_padre(con, cod, padre):
    """padre: codice del contesto da cui e' nato, '' per scollegarlo."""
    if not contesto(con, cod):
        raise KeyError(cod)
    if padre and not contesto(con, padre):
        raise KeyError(padre)
    visto, p = set(), padre
    while p and p not in visto:
        if p == cod:
            raise ValueError("un task non può nascere da se stesso o da un suo discendente")
        visto.add(p)
        x = contesto(con, p)
        p = x["padre"] if x else ""
    return aggiorna_contesto(con, cod, padre=padre)


def parenti(con, cod):
    """-> {"padre": {codice, titolo, stato, percentuale} | None, "figli": [...]}; titolo vuoto = non c'e' piu'."""
    c, r = contesto(con, cod), regole(con)

    def breve(x):
        return {"codice": x["codice"], "titolo": x["titolo"], "stato": x["stato"], "percentuale": avanzamento.percentuale(dict(x), r)}
    p = contesto(con, c["padre"]) if c["padre"] else None
    return {"padre": breve(p) if p else {"codice": c["padre"], "titolo": "", "stato": "", "percentuale": None} if c["padre"] else None,
            "figli": [breve(x) for x in con.execute("SELECT * FROM contesti WHERE padre=? ORDER BY creato, id", (cod,))]}


def imposta_stato_attuale(con, cod, testo):
    """Sostituisce il riassunto dello stato attuale."""
    testo = str(testo).strip()
    if not testo:
        raise ValueError("serve il testo dello stato attuale")
    if len(testo) > STATO_MAX:
        raise ValueError("lo stato attuale deve essere breve: %d caratteri, massimo %d. I dettagli vanno in una nota"
                         % (len(testo), STATO_MAX))
    return aggiorna_contesto(con, cod, stato_attuale=testo, stato_attuale_data=adesso())


def imposta_fase(con, cod, fase, motivo="", fonte="agente"):
    """fonte 'manuale' fissa la fase: gli aggiornamenti dell'IA non la cambiano finche' non si passa 'auto'.
    -> (contesto, True se la fase e' stata scritta)"""
    c = contesto(con, cod)
    if not c:
        raise KeyError(cod)
    if fase == "auto":
        return aggiorna_contesto(con, cod, fase_manuale=0), True
    fasi = [f["id"] for f in avanzamento.fasi_di(c["tipo"], regole(con))]
    if fase != "nessuna" and fase not in fasi:
        raise ValueError("fase non valida: %s. %s" % (fase, "Fasi del tipo %s: nessuna, %s" % (c["tipo"], ", ".join(fasi))
                         if fasi else "Il tipo %s non ha fasi: il task è aperto o fatto" % c["tipo"]))
    if fonte not in avanzamento.FONTI:
        raise ValueError("fonte non valida: %s" % fonte)
    if c["fase_manuale"] and fonte != "manuale":
        return c, False
    return aggiorna_contesto(con, cod, fase=fase, fase_motivo=motivo, fase_fonte=fonte, fase_data=adesso(),
                             fase_manuale=int(fonte == "manuale"), fase_tipo=c["tipo"]), True


def imposta_priorita(con, cod, livello):
    if livello not in avanzamento.LIVELLI + ("auto",):
        raise ValueError("priorita' non valida: %s" % livello)
    return aggiorna_contesto(con, cod, priorita_manuale="" if livello == "auto" else livello)


def applica_segnali(con, cod, segnali):
    """Fatti rilevati dall'IA nei messaggi (vedi avanzamento.leggi_segnali)."""
    s = dict(segnali or {})
    fase, motivo, tipo = s.pop("fase", None), s.pop("fase_motivo", ""), s.pop("tipo", None)
    if s:
        aggiorna_contesto(con, cod, **s)
    if tipo:
        imposta_tipo(con, cod, tipo, manuale=False)
    c, r = dict(contesto(con, cod)), regole(con)
    if fase and fase != avanzamento.fase_di(c, r) and fase in ["nessuna"] + [f["id"] for f in avanzamento.fasi_di(c["tipo"], r)]:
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
         " WHERE e.contesto_id=c.id) AS n_allegati FROM contesti c WHERE c.tipo<>?")
    par = [avanzamento.TECNICO]
    if stato in ("aperto", "completato"):
        q += " AND c.stato=?"
        par.append(stato)
    if cliente:
        q += " AND lower(c.cliente)=lower(?)"
        par.append(cliente)
    reg = regole(con)
    righe = [avanzamento.arricchisci(r, regole=reg) for r in con.execute(q + " ORDER BY ultima DESC", par)]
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
        "SELECT * FROM contesti WHERE tipo<>? AND (stato='aperto' OR data_completamento>=?) ORDER BY aggiornato DESC",
        (avanzamento.TECNICO, limite))]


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
    aggiungi_file(con, cod, eid, el.get("allegati") or [], cartella)
    return eid


def aggiungi_file(con, cod, eid, sorgenti, cartella=CARTELLA):
    """Sposta i file in allegati/<codice>/ e li lega all'elemento; quelli che ha gia' (stesso nome e misura) si saltano. -> nomi aggiunti"""
    def firma(nome, percorso):
        return re.sub(r"^\d+_", "", nome), os.path.getsize(percorso)
    ci_sono = {firma(r["nome"], p) for r in con.execute("SELECT nome,file FROM allegati WHERE elemento_id=?", (eid,)).fetchall()
               if os.path.exists(p := os.path.join(cartella, r["file"]))}
    dest, aggiunti = os.path.join(cartella, "allegati", cod), []
    for src in sorgenti:
        if not os.path.exists(src) or firma(os.path.basename(src), src) in ci_sono:
            continue
        os.makedirs(dest, exist_ok=True)
        nome = os.path.basename(src)
        finale, n = os.path.join(dest, "%d_%s" % (eid, nome)), 1
        while os.path.exists(finale):
            n += 1
            finale = os.path.join(dest, "%d_%d_%s" % (eid, n, nome))
        shutil.move(src, finale)
        con.execute("INSERT INTO allegati(elemento_id,file,nome) VALUES(?,?,?)",
                    (eid, os.path.relpath(finale, cartella).replace("\\", "/"), nome))
        aggiunti.append(nome)
    return aggiunti


def rimuovi_elemento(con, eid, cartella=CARTELLA):
    """Toglie un elemento aggiunto con task.py e i suoi file. I messaggi ricevuti non si toccano."""
    e = con.execute("SELECT fonte,oggetto FROM elementi WHERE id=?", (eid,)).fetchone()
    if not e:
        raise ValueError("l'elemento %d non esiste" % eid)
    if e["fonte"] != "manuale":
        raise ValueError("si rimuovono solo gli elementi aggiunti a mano: %d viene da %s" % (eid, e["fonte"]))
    files = [r["file"] for r in con.execute("SELECT file FROM allegati WHERE elemento_id=?", (eid,))]
    con.execute("DELETE FROM elementi WHERE id=?", (eid,))
    for f in files:
        if os.path.exists(p := os.path.join(cartella, f)):
            os.remove(p)
    return e["oggetto"]


def allegato_manuale(con, file):
    """Vero se il file l'ha aggiunto l'utente o l'agente con task.py, falso se e' arrivato in una mail o in una chat."""
    return con.execute("SELECT 1 FROM allegati a JOIN elementi e ON e.id=a.elemento_id WHERE a.file=? AND e.fonte='manuale'",
                       (file,)).fetchone() is not None


def precedenti(con, rif, quanti=3, testo_max=500):
    """Gli ultimi blocchi della stessa chat Teams, dal piu' recente (rif = teams:<chat>:<messaggio>[#parte])."""
    chat = rif.rsplit(":", 1)[0] + ":"
    return [{"contesto": r["codice"], "titolo": r["titolo"][:120], "testo": r["testo"][-testo_max:]} for r in con.execute(
        "SELECT e.testo,c.codice,c.titolo FROM elementi e JOIN contesti c ON c.id=e.contesto_id "
        "WHERE substr(e.rif,1,?)=? ORDER BY e.data DESC, e.id DESC LIMIT ?", (len(chat), chat, quanti))]


def stacca_messaggi(con, eid, da):
    """Divide una chat gia' archiviata: i messaggi dall'ora `da` (HH:MM o GG/MM HH:MM) in poi diventano un elemento
    nuovo nello stesso contesto. Immagini e file seguono i segnaposto [immagine] e [file: nome] se i conti tornano. -> id nuovo."""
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
    segni = re.compile(r"\[immagine\]|\[file: ")             # nel testo, nello stesso ordine degli allegati
    if len(foto) == len(segni.findall(e["testo"])):
        for a in foto[len(segni.findall(prima)):]:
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
    """Sposta tutti gli elementi di cod_da in cod_in, unisce note, decisioni, stato attuale e collegamenti e cancella cod_da."""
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
    if a["stato_attuale"] and b["stato_attuale"]:
        aggiungi_nota(con, cod_in, "[da %s] stato attuale del %s: %s" % (cod_da, a["stato_attuale_data"], a["stato_attuale"]))
    elif a["stato_attuale"]:
        aggiorna_contesto(con, cod_in, stato_attuale=a["stato_attuale"], stato_attuale_data=a["stato_attuale_data"])
    con.execute("UPDATE contesti SET padre=? WHERE padre=? AND codice<>?", (cod_in, cod_da, cod_in))
    if b["padre"] in ("", cod_da):                 # eredita il padre, se non e' lui stesso o un suo discendente
        aggiorna_contesto(con, cod_in, padre="")
        with contextlib.suppress(KeyError, ValueError):
            imposta_padre(con, cod_in, a["padre"])
    con.execute("UPDATE stat_uso SET codice=? WHERE codice=?", (cod_in, cod_da))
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

def elimina_vecchi(con, oggi=None, giorni=60, cartella=CARTELLA):
    """Contesti completati da piu' di `giorni` giorni: cancellati con messaggi, foto e istruzioni degli agenti, senza
    copia (scelta dell'utente: occupavano disco). Restano le righe del timesheet e, per le statistiche, date e cliente."""
    oggi = oggi or dt.date.today().isoformat()
    limite = (dt.date.fromisoformat(oggi) - dt.timedelta(days=giorni)).isoformat()
    vecchi = con.execute("SELECT id,codice FROM contesti WHERE stato='completato' AND data_completamento<>'' "
                         "AND data_completamento<?", (limite,)).fetchall()
    con_sessioni = con.execute("SELECT 1 FROM sqlite_master WHERE name='sessioni'").fetchone()
    for c in vecchi:
        con.execute("INSERT OR REPLACE INTO stat_archivio SELECT codice,cliente,substr(creato,1,10),data_completamento "
                    "FROM contesti WHERE id=?", (c["id"],))
        con.execute("DELETE FROM contesti WHERE id=?", (c["id"],))
        if con_sessioni:
            con.execute("DELETE FROM sessioni WHERE codice=?", (c["codice"],))
        for d in ("allegati", "sessioni"):
            shutil.rmtree(os.path.join(cartella, d, c["codice"]), ignore_errors=True)
    return len(vecchi)
