"""Avanzamento e priorita' dei contesti: l'IA e gli agenti rilevano i fatti, qui si calcolano i valori."""
import datetime as dt
import re

# fase conclusa -> percentuale
FASI = {"nessuna": 0, "analisi": 25, "sviluppo": 60, "test": 85, "quality": 100}
TIPI = ("sviluppo", "analisi")          # analisi = solo analisi/risposta: 0 oppure 100
LIVELLI = ("alta", "media", "bassa")
FONTI = ("sap", "messaggi", "agente", "manuale")
GIORNI_MEDIA = 5

COLONNE = {
    "tipo": "TEXT NOT NULL DEFAULT 'sviluppo'",
    "fase": "TEXT NOT NULL DEFAULT 'nessuna'",
    "fase_motivo": "TEXT NOT NULL DEFAULT ''",
    "fase_fonte": "TEXT NOT NULL DEFAULT ''",
    "fase_data": "TEXT NOT NULL DEFAULT ''",
    "fase_manuale": "INTEGER NOT NULL DEFAULT 0",       # 1 = fissata dall'utente, l'IA non la tocca
    "scadenza": "TEXT NOT NULL DEFAULT ''",             # AAAA-MM-GG
    "urgenza": "TEXT NOT NULL DEFAULT ''",              # rilevata dall'IA
    "in_attesa_di": "TEXT NOT NULL DEFAULT ''",
    "urgenza_motivo": "TEXT NOT NULL DEFAULT ''",
    "priorita_manuale": "TEXT NOT NULL DEFAULT ''",
}


def data_valida(s):
    s = str(s or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return ""
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def percentuale(c):
    if c["stato"] == "completato":
        return 100
    if c["tipo"] == "analisi":
        return 0 if c["fase"] == "nessuna" else 100
    return FASI.get(c["fase"], 0)


def priorita(c, oggi=None):
    """-> (livello, motivo). Vale la prima regola che si applica."""
    if c["stato"] == "completato":
        return "", ""
    oggi = dt.date.fromisoformat(oggi) if oggi else dt.date.today()
    if c["priorita_manuale"] in LIVELLI:
        return c["priorita_manuale"], "impostata a mano"
    perche = c["urgenza_motivo"]
    giorni = None
    if data_valida(c["scadenza"]):
        giorni = (dt.date.fromisoformat(c["scadenza"]) - oggi).days
        g = dt.date.fromisoformat(c["scadenza"]).strftime("%d/%m")
        testo = ("scaduto il " + g if giorni < 0 else "scade oggi" if giorni == 0 else
                 "scade domani" if giorni == 1 else "scade il " + g)
        perche = testo + (" · " + perche if perche else "")
    if giorni is not None and giorni <= 1:
        return "alta", perche
    if c["in_attesa_di"]:
        return "bassa", "in attesa di " + c["in_attesa_di"] + (" · " + perche if perche else "")
    if percentuale(c) == 100:
        return "bassa", "lavoro concluso, da chiudere"
    if c["urgenza"] == "alta":
        return "alta", perche
    if c["urgenza"] == "media" or (giorni is not None and giorni <= GIORNI_MEDIA):
        return "media", perche
    return "bassa", perche


def arricchisci(c, oggi=None):
    """Riga del contesto + percentuale, priorita, priorita_motivo."""
    c = dict(c)
    c["percentuale"] = percentuale(c)
    c["priorita"], c["priorita_motivo"] = priorita(c, oggi)
    return c


def chiave(c):
    """Ordine della lista: priorita', poi scadenza piu' vicina (a parita' resta l'ordine di partenza)."""
    return (LIVELLI.index(c["priorita"]) if c["priorita"] in LIVELLI else len(LIVELLI), c["scadenza"] or "9999")


def leggi_segnali(x):
    """Campi dell'IA -> solo quelli validi. Un campo assente o non valido si ignora (resta il valore di
    prima); una stringa vuota in scadenza/in_attesa_di lo azzera."""
    out = {}
    if not isinstance(x, dict):
        return out
    if x.get("tipo") in TIPI:
        out["tipo"] = x["tipo"]
    if x.get("urgenza") in LIVELLI:
        out["urgenza"] = x["urgenza"]
    if isinstance(x.get("scadenza"), str):
        d = data_valida(x["scadenza"])
        if d or not x["scadenza"].strip():
            out["scadenza"] = d
    for k in ("in_attesa_di", "urgenza_motivo"):
        if isinstance(x.get(k), str):
            out[k] = " ".join(x[k].split())[:200]
    if x.get("fase") in FASI:
        out["fase"] = x["fase"]
        out["fase_motivo"] = " ".join(str(x.get("fase_motivo") or "").split())[:300]
    return out
