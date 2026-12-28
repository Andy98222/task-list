"""Avanzamento e priorita' dei contesti: l'IA e gli agenti rilevano i fatti, qui si calcolano i valori."""
import datetime as dt
import json
import re
import unicodedata

# fasi concluse di uno sviluppo -> percentuale
FASI = {"nessuna": 0, "analisi": 25, "sviluppo": 60, "test": 85, "quality": 100}
LIVELLI = ("alta", "media", "bassa")
FONTI = ("sap", "messaggi", "agente", "manuale")
TIPI_IA = ("sviluppo", "analisi")       # i soli che l'IA del giro assegna da sola: non si possono eliminare
TECNICO = "tecnico"                      # task di servizio (organizza.py): mai in lista, nelle statistiche o all'IA del giro
TETTO_ATTESA = 90                       # percentuale massima finche' si aspetta la prova di qualcuno


def _fase(id_, nome, percento, prova, attende_prova=False):
    return {"id": id_, "nome": nome, "percento": percento, "prova": prova, "attende_prova": attende_prova}


# Regole di partenza; quelle dell'utente stanno nel database (db.regole) e si cambiano dalla pagina Impostazioni.
# "id" resta quello anche se il nome cambia; "prova" = che cosa serve per dichiarare conclusa la fase;
# "attende_prova": conclusa questa fase tocca a qualcuno provare, quindi non puo' valere 100.
REGOLE = {
    "tipi": [
        {"id": "sviluppo", "nome": "Sviluppo", "fasi": [
            _fase("analisi", "analisi fatta", FASI["analisi"], "soluzione definita"),
            _fase("sviluppo", "sviluppo fatto", FASI["sviluppo"], "oggetti attivi, senza errori, in una CR"),
            _fase("test", "test ok", FASI["test"], "prova riuscita"),
            _fase("quality", "in quality", FASI["quality"], "CR rilasciata e importata in quality")]},
        {"id": "analisi", "nome": "Analisi", "fasi": [
            _fase("raccolta", "raccolta fatta", 30, "informazioni e dati necessari raccolti"),
            _fase("analisi", "analisi fatta", 70, "causa o risposta definita"),
            _fase("consegna", "consegnata", 100, "esito dato a chi l'ha chiesto, non resta nulla da fare")]},
        {"id": "trasporto", "nome": "Trasporto", "fasi": [
            _fase("rilascio", "rilasciato", 20, "CR rilasciata"),
            _fase("quality", "in quality", 40, "CR importata in quality senza errori", True),
            _fase("prova", "prova ok", 60, "prova in quality riuscita, fatta da chi deve"),
            _fase("produzione", "in produzione", 80, "CR importata in produzione senza errori", True),
            _fase("verifica", "verificato", 100, "funzionamento in produzione confermato")]},
        {"id": "promemoria", "nome": "Promemoria", "fasi": []},      # niente percentuale: aperto o fatto
    ],
    "giorni_alta": 1,           # scadenza entro N giorni -> priorita' alta
    "giorni_media": 5,
}
# cambio di tipo: fase corrispondente quando non esiste con lo stesso nome (altrimenti si riparte da "nessuna")
EQUIVALENTI = {
    ("sviluppo", "analisi"): {"sviluppo": "analisi", "test": "analisi", "quality": "analisi"},
    ("analisi", "sviluppo"): {"consegna": "analisi"},
    ("trasporto", "sviluppo"): {"prova": "quality", "produzione": "quality", "verifica": "quality"},
}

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
    "tipo_manuale": "INTEGER NOT NULL DEFAULT 0",       # 1 = scelto dall'utente, l'IA non lo tocca
    "fase_tipo": "TEXT NOT NULL DEFAULT ''",            # tipo con cui e' stata registrata la fase ('' = prima dei tipi)
}


def copia(regole):
    return json.loads(json.dumps(regole))


def _slug(nome, usati):
    base = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:30] or "voce"
    k, n = base, 2
    while k in usati:
        k, n = "%s-%d" % (base, n), n + 1
    return k


def _nome(x, cosa):
    n = " ".join(str(x.get("nome") or "").split())
    if not n or len(n) > 60:
        raise ValueError("%s: serve un nome, al massimo 60 caratteri" % cosa)
    return n


def _identifica(voci, cosa, riservati=()):
    """Controlla nomi e id; a chi non ha id ne assegna uno dal nome. -> [(id, nome, voce)]"""
    out, nomi = [], set()
    usati = {str(v.get("id") or "") for v in voci} | set(riservati)
    for v in voci:
        nome, k = _nome(v, cosa), str(v.get("id") or "")
        if nome.casefold() in nomi:
            raise ValueError("%s: il nome «%s» è usato due volte" % (cosa, nome))
        nomi.add(nome.casefold())
        if not k:
            k = _slug(nome, usati)
            usati.add(k)
        elif not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", k) or k in riservati or k in [o[0] for o in out]:
            raise ValueError("%s: identificativo non valido o ripetuto: %s" % (cosa, k))
        out.append((k, nome, v))
    return out


def _intero(v, minimo, massimo, cosa):
    if isinstance(v, bool) or not isinstance(v, int) or not minimo <= v <= massimo:
        raise ValueError("%s: serve un numero intero fra %d e %d" % (cosa, minimo, massimo))
    return v


def valida_regole(r):
    """-> regole complete e pulite; ValueError con la spiegazione se qualcosa non va."""
    if not isinstance(r, dict) or not isinstance(r.get("tipi"), list) or not r["tipi"]:
        raise ValueError("serve almeno un tipo di task")
    tipi = []
    for tid, tnome, t in _identifica(r["tipi"], "Tipo di task", (TECNICO,)):
        fasi, prima = [], 0
        if not isinstance(t.get("fasi", []), list):
            raise ValueError("%s: elenco delle fasi non valido" % tnome)
        for fid, fnome, f in _identifica(t.get("fasi", []), "Fasi di " + tnome, ("nessuna", "auto")):
            p = _intero(f.get("percento"), 1, 100, "%s, fase «%s», percentuale" % (tnome, fnome))
            if p <= prima:
                raise ValueError("%s: le percentuali devono crescere da una fase alla successiva («%s» ha %d%%)" % (tnome, fnome, p))
            prima, attende = p, bool(f.get("attende_prova"))
            if attende and p == 100:
                raise ValueError("%s: «%s» attende la prova di qualcuno, quindi non può valere 100%%" % (tnome, fnome))
            fasi.append(_fase(fid, fnome, p, " ".join(str(f.get("prova") or "").split())[:200], attende))
        tipi.append({"id": tid, "nome": tnome, "fasi": fasi})
    mancano = [k for k in TIPI_IA if k not in {t["id"] for t in tipi}]
    if mancano:
        raise ValueError("il tipo «%s» serve al giro automatico: si può rinominare ma non eliminare" % mancano[0])
    alta = _intero(r.get("giorni_alta", REGOLE["giorni_alta"]), 0, 60, "Giorni per la priorità alta")
    media = _intero(r.get("giorni_media", REGOLE["giorni_media"]), 0, 365, "Giorni per la priorità media")
    if media < alta:
        raise ValueError("i giorni della priorità media non possono essere meno di quelli della priorità alta")
    return {"tipi": tipi, "giorni_alta": alta, "giorni_media": media}


def tipo_di(tipo, regole=None):
    return next((t for t in (regole or REGOLE)["tipi"] if t["id"] == tipo), None)


def fasi_di(tipo, regole=None):
    return (tipo_di(tipo, regole) or {"fasi": []})["fasi"]


def cerca(voci, testo):
    """id o nome, senza badare alle maiuscole -> id; None se non c'e'."""
    k = str(testo).strip().casefold()
    return next((v["id"] for v in voci if k in (v["id"], v["nome"].casefold())), None)


def fase_di(c, regole=None):
    """Fase valida per il tipo del contesto. Prima dei tipi, in un'analisi qualunque fase voleva dire risposta data."""
    fasi = [f["id"] for f in fasi_di(c["tipo"], regole)]
    if c["tipo"] == "analisi" and c["fase"] != "nessuna" and not c.get("fase_tipo") and fasi:
        return "consegna" if "consegna" in fasi else fasi[-1]
    return c["fase"] if c["fase"] in fasi else "nessuna"


def data_valida(s):
    s = str(s or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return ""
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def percentuale(c, regole=None):
    """None per i tipi senza fasi (promemoria). Chi aspetta la prova di qualcuno non arriva a 100."""
    fasi = fasi_di(c["tipo"], regole)
    if not fasi and tipo_di(c["tipo"], regole):
        return None
    if c["stato"] == "completato":
        return 100
    k = fase_di(c, regole)
    p = next((f["percento"] for f in fasi if f["id"] == k), 0)
    if p == 100 and c.get("in_attesa_di"):
        return min(99, max([TETTO_ATTESA] + [f["percento"] for f in fasi if f["percento"] < 100]))
    return p


def priorita(c, oggi=None, regole=None):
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
    r = regole or REGOLE
    if giorni is not None and giorni <= r["giorni_alta"]:
        return "alta", perche
    if c["in_attesa_di"]:
        return "bassa", "in attesa di " + c["in_attesa_di"] + (" · " + perche if perche else "")
    if percentuale(c, regole) == 100:
        return "bassa", "lavoro concluso, da chiudere"
    if c["urgenza"] == "alta":
        return "alta", perche
    if c["urgenza"] == "media" or (giorni is not None and giorni <= r["giorni_media"]):
        return "media", perche
    return "bassa", perche


def arricchisci(c, oggi=None, regole=None):
    """Riga del contesto + percentuale, priorita, priorita_motivo, nomi di tipo e fase."""
    c = dict(c)
    c["percentuale"] = percentuale(c, regole)
    c["priorita"], c["priorita_motivo"] = priorita(c, oggi, regole)
    c["fase"], c["fase_tipo"] = fase_di(c, regole), c["tipo"]
    f = next((f for f in fasi_di(c["tipo"], regole) if f["id"] == c["fase"]), None)
    c["fase_nome"] = f["nome"] if f else "da iniziare"
    c["attende_prova"] = bool(f and f["attende_prova"])
    c["tipo_nome"] = (tipo_di(c["tipo"], regole) or {"nome": c["tipo"]})["nome"]
    return c


def chiave(c):
    """Ordine della lista: priorita', poi scadenza piu' vicina (a parita' resta l'ordine di partenza)."""
    return (LIVELLI.index(c["priorita"]) if c["priorita"] in LIVELLI else len(LIVELLI), c["scadenza"] or "9999")


def leggi_segnali(x, regole=None):
    """Campi dell'IA -> solo quelli validi. Un campo assente o non valido si ignora (resta il valore di
    prima); una stringa vuota in scadenza/in_attesa_di lo azzera."""
    out = {}
    if not isinstance(x, dict):
        return out
    if x.get("tipo") in TIPI_IA:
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
    if x.get("fase") == "nessuna" or x.get("fase") in {f["id"] for t in (regole or REGOLE)["tipi"] for f in t["fasi"]}:
        out["fase"] = x["fase"]
        out["fase_motivo"] = " ".join(str(x.get("fase_motivo") or "").split())[:300]
    return out


def testo_fasi(regole=None, tipi=None):
    """Elenco delle fasi per i prompt dell'IA, dalle regole in uso."""
    return "\n".join('  - tipo "%s": %s;' % (t["id"], ", ".join('"%s" (%s)' % (f["id"], f["prova"] or f["nome"]) for f in t["fasi"])
                     or "non ha fasi, sempre null") for t in (regole or REGOLE)["tipi"] if tipi is None or t["id"] in tipi)
