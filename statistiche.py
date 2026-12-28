"""Statistiche dell'app: tempi di chiusura dei task e token spesi dai loro agenti (pagina /statistiche).

I token si leggono dalle trascrizioni di Claude Code delle sessioni aperte da Slopper (tabella `sessioni`) e si
copiano in `stat_uso`, perche' Claude Code dopo un po' cancella le trascrizioni. Il lavoro fatto fuori da Slopper
non ha un task e non si conta."""
import datetime as dt
import glob
import json
import os
import statistics

import avanzamento
import db
import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))
TRASCRIZIONI = "~/.claude/projects/*/{sessione}.jsonl"
GIORNI_SINGOLI = 31                    # oltre, la serie va a settimane
DURATE = (("Stesso giorno", 0), ("1 giorno", 1), ("2-3 giorni", 3), ("4-7 giorni", 7), ("Oltre 7 giorni", None))


# ---------- lettura delle trascrizioni ----------

def _file_di(modello, sessione):
    """Trascrizione della sessione e dei suoi sottoagenti."""
    f = os.path.expanduser(modello.format(sessione=sessione))
    return glob.glob(f) + glob.glob(os.path.join(os.path.splitext(f)[0], "**", "*.jsonl"), recursive=True)


def _quando(d):
    return dt.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")


def _leggi(percorso):
    """-> righe per stat_uso, senza codice. Una risposta occupa piu' righe con lo stesso id e gli stessi token."""
    out = {}
    with open(percorso, encoding="utf-8", errors="replace") as f:
        for riga in f:
            if '"usage"' not in riga and '"turn_duration"' not in riga:
                continue
            try:
                d = json.loads(riga)
                if d.get("subtype") == "turn_duration":
                    out[d["uuid"]] = (d["uuid"], _quando(d), "", 0, 0, 0, 0, int(d["durationMs"]))
                elif d.get("type") == "assistant" and d["message"].get("model") != "<synthetic>":
                    m = d["message"]
                    u = m["usage"]
                    out[m["id"]] = (m["id"], _quando(d), m.get("model") or "", u.get("input_tokens") or 0,
                                    u.get("cache_creation_input_tokens") or 0, u.get("cache_read_input_tokens") or 0,
                                    u.get("output_tokens") or 0, 0)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue                   # riga scritta a meta' o di un formato diverso
    return list(out.values())


def sincronizza(con, cartella=CARTELLA):
    """Copia nell'archivio i token nuovi delle sessioni dei task. Rilegge solo i file cambiati. -> righe aggiunte"""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='sessioni'").fetchone():
        return 0
    try:
        agenti = ia.config(cartella).get("agenti") or {}
    except OSError:
        agenti = {}
    prima = con.execute("SELECT COUNT(*) FROM stat_uso").fetchone()[0]
    letti = {r["file"]: r["segno"] for r in con.execute("SELECT * FROM stat_file")}
    for s in con.execute("SELECT codice,agente,sessione FROM sessioni WHERE sessione<>''").fetchall():
        modello = (agenti.get(s["agente"]) or {}).get("file_sessione") or TRASCRIZIONI
        for f in _file_di(modello, s["sessione"]):
            i = os.stat(f)
            segno = "%d-%d" % (i.st_size, i.st_mtime_ns)
            if letti.get(f) == segno:
                continue
            con.executemany("INSERT OR IGNORE INTO stat_uso(codice,id,quando,modello,input,cache_scritta,cache_letta,"
                            "output,durata_ms) VALUES(?,?,?,?,?,?,?,?,?)", [(s["codice"],) + r for r in _leggi(f)])
            con.execute("INSERT OR REPLACE INTO stat_file(file,segno) VALUES(?,?)", (f, segno))
    return con.execute("SELECT COUNT(*) FROM stat_uso").fetchone()[0] - prima


# ---------- calcolo ----------

def _data(s, nome):
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise ValueError("data '%s' non valida: %s" % (nome, s))


def _media(valori):
    return round(statistics.mean(valori), 1) if valori else None


def _mediana(valori):
    return round(statistics.median(valori), 1) if valori else None


def _giorni(t):
    """Giorni tra l'arrivo e la spunta."""
    return max(0, (dt.date.fromisoformat(t["chiuso"]) - dt.date.fromisoformat(t["creato"])).days)


def _task(con):
    """Task presenti e, senza testi, quelli gia' eliminati dalla pulizia."""
    return [dict(r) for r in con.execute(
        "SELECT codice, cliente, titolo, substr(creato,1,10) AS creato, data_completamento AS chiuso FROM contesti WHERE tipo<>? "
        "UNION ALL SELECT codice, cliente, '', creato, data_completamento FROM stat_archivio "
        "WHERE codice NOT IN (SELECT codice FROM contesti)", (avanzamento.TECNICO,))]


def _serie(dal, al):
    """Intervalli consecutivi: giorni, oppure settimane da lunedi' (la prima e l'ultima possono essere parziali)."""
    if (al - dal).days < GIORNI_SINGOLI:
        return "giorno", [(dal + dt.timedelta(n),) * 2 for n in range((al - dal).days + 1)]
    out = []
    while dal <= al:
        fine = min(al, dal + dt.timedelta(6 - dal.weekday()))
        out.append((dal, fine))
        dal = fine + dt.timedelta(1)
    return "settimana", out


def _durate(giorni):
    out, da = [], 0
    for nome, a in DURATE:
        out.append({"nome": nome, "n": sum(1 for g in giorni if g >= da and (a is None or g <= a))})
        da = (a or 0) + 1
    return out


def _uso_per_task(con, dal, al, codici):
    out = []
    for r in con.execute(
            "SELECT codice, SUM(input+cache_scritta+output) AS nuovi, SUM(output) AS output, SUM(cache_letta) AS cache, "
            "SUM(durata_ms)/1000 AS secondi, SUM(durata_ms>0) AS turni FROM stat_uso WHERE substr(quando,1,10) BETWEEN ? AND ? "
            "GROUP BY codice HAVING nuovi>0 ORDER BY nuovi DESC", (dal, al)):
        if r["codice"] in codici:
            out.append(dict(r))
    return out


def _per_cliente(completati, uso):
    out = []
    for c in sorted({t["cliente"] for t in completati} | {u["cliente"] for u in uso}):
        chiusi = [_giorni(t) for t in completati if t["cliente"] == c]
        suoi = [u["nuovi"] for u in uso if u["cliente"] == c]
        out.append({"cliente": c, "completati": len(chiusi), "giorni_medi": _media(chiusi), "task_agente": len(suoi),
                    "token_medi": _media(suoi), "token": sum(suoi)})
    return sorted(out, key=lambda x: (-x["completati"], -x["token"]))


def calcola(con, dal="", al="", cliente="", oggi=None):
    """Tutto quello che serve alla pagina. Senza `dal` si parte dal primo task; `al` non supera oggi."""
    tutti = _task(con)
    oggi = _data(oggi or dt.date.today().isoformat(), "oggi")
    a = min(_data(al, "al"), oggi) if al else oggi
    primo = min([t["creato"] for t in tutti], default=a.isoformat())
    da = _data(dal or min(primo, a.isoformat()), "dal")
    if da > a:
        raise ValueError("il periodo finisce prima di iniziare")
    dal, al = da.isoformat(), a.isoformat()
    task = {t["codice"]: t for t in tutti if not cliente or t["cliente"] == cliente}

    arrivati = [t for t in task.values() if dal <= t["creato"] <= al]
    completati = [t for t in task.values() if t["chiuso"] and dal <= t["chiuso"] <= al]
    giorni = [_giorni(t) for t in completati]
    uso = [dict(u, cliente=task[u["codice"]]["cliente"], titolo=task[u["codice"]]["titolo"])
           for u in _uso_per_task(con, dal, al, task)]
    token_giorno = {}
    for r in con.execute("SELECT codice, substr(quando,1,10) AS g, SUM(input+cache_scritta+output) AS n FROM stat_uso "
                         "WHERE substr(quando,1,10) BETWEEN ? AND ? GROUP BY codice, g", (dal, al)):
        if r["codice"] in task:
            token_giorno[r["g"]] = token_giorno.get(r["g"], 0) + r["n"]
    passo, intervalli = _serie(da, a)
    serie = []
    for x, y in intervalli:
        x, y = x.isoformat(), y.isoformat()
        serie.append({"dal": x, "al": y, "arrivati": sum(1 for t in arrivati if x <= t["creato"] <= y),
                      "completati": sum(1 for t in completati if x <= t["chiuso"] <= y),
                      "token": sum(n for g, n in token_giorno.items() if x <= g <= y)})
    primo_uso = con.execute("SELECT MIN(substr(quando,1,10)) FROM stat_uso").fetchone()[0] or ""
    return {
        "dal": dal, "al": al, "passo": passo, "serie": serie, "durate": _durate(giorni),
        "clienti": sorted({t["cliente"] for t in tutti if t["cliente"]}),
        "riepilogo": {"arrivati": len(arrivati), "completati": len(completati),
                      "aperti": sum(1 for t in task.values() if t["creato"] <= al and (not t["chiuso"] or t["chiuso"] > al)),
                      "giorni_medi": _media(giorni), "giorni_mediana": _mediana(giorni),
                      "entro_un_giorno": sum(1 for g in giorni if g <= 1)},
        "token": {"primo_giorno": primo_uso, "task": len(uso), "totale": sum(u["nuovi"] for u in uso),
                  "media": _media([u["nuovi"] for u in uso]), "mediana": _mediana([u["nuovi"] for u in uso]),
                  "media_output": _media([u["output"] for u in uso]), "media_cache": _media([u["cache"] for u in uso]),
                  "media_secondi": _media([u["secondi"] for u in uso]), "media_turni": _media([u["turni"] for u in uso])},
        "per_cliente": _per_cliente(completati, uso), "task": uso}
