"""Filtri in ingresso: domini ammessi e parole bloccate (config.json -> "sicurezza").

Li applica solo questo codice, prima di qualunque chiamata all'IA e prima dell'archivio: cio' che viene bloccato non va
all'IA, non va in task.db e non va in quarantena. Restano il suo identificativo (per non rileggerlo) e un conteggio.

- domini_ammessi: ["*"] = tutti (predefinito). Altrimenti passano i messaggi ricevuti da quei domini (e sottodomini), le mail
  inviate in cui ogni destinatario e' ammesso, e i messaggi Teams il cui mittente ha un indirizzo ammesso. Gli indirizzi
  dell'utente passano sempre. Un indirizzo che non si riesce a sapere non e' ammesso.
- parole_bloccate: * vale per qualunque seguito di lettere e cifre; maiuscole e minuscole sono uguali. "password*" blocca
  password, Password123, passwords. In una chat si toglie il singolo messaggio, il resto passa.
"""
import collections
import os
import re
import unicodedata

import ia

DOMINI_AMMESSI = ["*"]
PAROLE_BLOCCATE = ["password*", "passwd*", "pwd*"]


def _semplice(testo):
    """Senza caratteri invisibili e con le varianti grafiche ricondotte alla lettera normale."""
    return "".join(c for c in unicodedata.normalize("NFKC", testo or "") if unicodedata.category(c) != "Cf")


def compila(parole):
    """-> [(parola come scritta, espressione)]"""
    out = []
    for p in parole:
        pezzi = [r"\s+".join(re.escape(x) for x in re.split(r"\s+", pezzo)) for pezzo in _semplice(p).strip().split("*")]
        out.append((p, re.compile(r"(?<!\w)" + r"\w*".join(pezzi) + r"(?!\w)", re.I)))
    return out


def parola_bloccata(testo, regole):
    """-> la prima parola dell'elenco presente nel testo, oppure ''"""
    t = _semplice(testo)
    return next((p for p, r in regole if r.search(t)), "")


def regole_parole(cfg):
    return compila((cfg.get("sicurezza") or {}).get("parole_bloccate", PAROLE_BLOCCATE))


def file_ammessi(percorsi, regole):
    """Senza i file con una parola bloccata nel nome: del contenuto non si sa nulla, il nome basta."""
    return [p for p in percorsi if not parola_bloccata(re.sub(r"[\W_]+", " ", os.path.basename(p)), regole)]


def _senza_file_bloccati(e, regole, conta):
    tenuti = file_ammessi(e.get("allegati") or [], regole)
    tolti = len(e.get("allegati") or []) - len(tenuti)
    if not tolti:
        return e
    conta["nome di file"] += tolti
    pulito = dict(e, allegati=tenuti)
    if e.get("messaggi"):
        pulito["messaggi"] = [dict(m, allegati=file_ammessi(m.get("allegati") or [], regole)) for m in e["messaggi"]]
    return pulito


def _domini(cfg):
    return [d.strip().lower() for d in (cfg.get("sicurezza") or {}).get("domini_ammessi", DOMINI_AMMESSI)]


def tutti_i_domini(cfg):
    return "*" in _domini(cfg)


def _dominio_escluso(indirizzi, domini, miei):
    """-> '' se passano tutti, altrimenti il primo dominio non ammesso ('sconosciuto' se manca l'indirizzo)."""
    if "*" in domini:
        return ""
    for a in indirizzi or [""]:
        a = (a or "").strip().lower()
        dom = a.rpartition("@")[2] if "@" in a else ""
        if a not in miei and not any(dom == d or dom.endswith("." + d) for d in domini):
            return dom or "sconosciuto"
    return ""


def filtra(elementi, cfg):
    """-> (puliti, bloccati, conteggio per motivo). Gli elementi ricevuti non vengono modificati."""
    domini, miei = _domini(cfg), set(ia.indirizzi(cfg))
    regole = regole_parole(cfg)
    puliti, bloccati, conta = [], [], collections.Counter()

    def motivo(indirizzi, testo, mio=False):
        dom = "" if mio else _dominio_escluso(indirizzi, domini, miei)
        parola = "" if dom else parola_bloccata(testo, regole)
        return "dominio " + dom if dom else "parola " + parola if parola else ""

    for e in elementi:
        if e.get("messaggi"):
            m = "parola " + p if (p := parola_bloccata(e.get("oggetto"), regole)) else ""
            tenuti = [] if m else _messaggi_ammessi(e["messaggi"], motivo, conta)
            if m:
                conta[m] += 1
            if not any(not x.get("mio") for x in tenuti):      # vuota, o restano solo messaggi dell'utente
                bloccati.append(e)
            else:
                puliti.append(e if len(tenuti) == len(e["messaggi"]) else _chat_ridotta(e, tenuti))
            continue
        indirizzi = e.get("destinatari") if e.get("fonte") == "mail-inviata" else [e.get("email")]
        m = motivo(indirizzi, "%s\n%s" % (e.get("oggetto") or "", e.get("testo") or ""))
        if m:
            conta[m] += 1
        (bloccati if m else puliti).append(e)
    return [_senza_file_bloccati(e, regole, conta) for e in puliti], bloccati, conta


def nascondi_titoli(chiamate, cfg):
    """Chiamate e riunioni servono al timesheet: restano con le loro ore, ma senza il titolo che contiene una parola bloccata.
    Il titolo nuovo e' diverso per ognuna, perche' a titolo uguale il timesheet riusa il cliente scelto."""
    regole = regole_parole(cfg)
    return [dict(c, titolo="Titolo nascosto dai filtri (%s)" % c["inizio"]) if parola_bloccata(c.get("titolo"), regole) else c for c in chiamate]


def _messaggi_ammessi(messaggi, motivo, conta):
    tenuti = []
    for x in messaggi:
        m = motivo([x.get("email")], x["testo"], x.get("mio"))
        if m:
            conta[m] += 1
        else:
            tenuti.append(x)
    return tenuti


def _chat_ridotta(e, tenuti):
    nomi = list(dict.fromkeys(x["nome"] for x in tenuti if x.get("nome") and not x.get("mio")))
    return dict(e, messaggi=tenuti, testo="\n".join(x["testo"] for x in tenuti), allegati=[a for x in tenuti for a in x.get("allegati") or []],
                mittente=", ".join(nomi) or e.get("mittente", ""))
