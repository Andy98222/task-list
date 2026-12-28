"""Invio di ore e rimborso spese al sistema aziendale.

La pagina e i calcoli conoscono solo l'interfaccia `SendTarget`. Oggi c'e' SAP GUI (`sapgui.py`); per un altro metodo, per
esempio un'API, basta una classe con `send_hours` e `send_expenses` registrata in `METHODS`. Si sceglie con `invio.metodo`.

  python invio.py ispeziona      descrive la schermata SAP aperta sul collegamento configurato (campi e colonne, sola lettura)
"""
import calendar
import datetime as dt
import json
import os
import subprocess
import sys
from abc import ABC, abstractmethod

import timesheet

CARTELLA = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = 300
LABELS = {"sapgui": "SAP GUI (CAT2 e PR05)"}


class SendTarget(ABC):
    """Esito di entrambi i metodi: {scritte: n, saltate: [testi], salvato: bool, messaggio: testo}; per le ore anche
    id_scritte e id_presenti (righe che il sistema aveva gia' con le stesse ore).
    save=False: compila e lascia all'utente il salvataggio. Se qualcosa non torna solleva, senza salvare."""

    @abstractmethod
    def send_hours(self, week, save):
        """week: esito di `prepara_ore`."""

    @abstractmethod
    def send_expenses(self, trip, save):
        """trip: esito di `trasferta`."""


def _sapgui(cfg):
    import sapgui
    return sapgui.SapGuiTarget(cfg)


METHODS = {"sapgui": _sapgui}


def crea(cfg):
    m = (cfg.get("invio") or {}).get("metodo") or "sapgui"
    if m not in METHODS:
        raise ValueError("metodo di invio sconosciuto: %s (disponibili: %s)" % (m, ", ".join(METHODS)))
    return METHODS[m](cfg)


# ---------- cosa si invia ----------

def _it(giorno):
    return "/".join(reversed(giorno.split("-")[1:]))


def prepara_ore(con, giorno, cfg):
    """La settimana che contiene `giorno`: righe con ore e commessa, piu' gli avvisi."""
    try:
        g = dt.date.fromisoformat(giorno)
    except (TypeError, ValueError):
        raise ValueError("data non valida: %s" % giorno) from None
    c, lun = cfg.get("invio") or {}, g - dt.timedelta(days=g.weekday())
    giorni = [(lun + dt.timedelta(days=i)).isoformat() for i in range(7)]
    dal = (cfg.get("timesheet") or {}).get("dal") or ""
    timesheet.prepara(con)
    righe, avvisi, totali, inviate = [], [], dict.fromkeys(giorni, 0), 0
    for r in con.execute("SELECT * FROM timesheet WHERE workdate BETWEEN ? AND ? AND catshours>0 ORDER BY posid, workdate", (max(giorni[0], dal), giorni[6])):
        r = dict(r)
        if c.get("solo_confermate") and r["stato"] != "Confermato":
            continue
        totali[r["workdate"]] += r["catshours"]
        if r["inviata"]:
            inviate += 1
            continue
        if not r["posid"]:
            avvisi.append("%s %s: %s ore senza commessa, non inviate" % (_it(r["workdate"]), r["cliente"], timesheet.testo_ore(r["catshours"])))
            continue
        for k in ("lstar", "awart"):
            r[k] = r[k] or c.get(k) or ""
        if not r["ltxa1"]:
            avvisi.append("%s %s: manca la descrizione" % (_it(r["workdate"]), r["cliente"]))
        righe.append(r)
    attese = (cfg.get("timesheet") or {}).get("ore_giorno", 8)
    for g, t in totali.items():
        if g < dal:
            continue
        feriale = timesheet.feriale(g, (cfg.get("timesheet") or {}).get("festivi") or [])
        if (t != attese if feriale else t > 0) and g <= dt.date.today().isoformat():
            avvisi.append("%s: %s ore%s" % (_it(g), timesheet.testo_ore(t), " su %s" % timesheet.testo_ore(attese) if feriale else " in un giorno non lavorativo"))
    return {"lunedi": giorni[0], "domenica": giorni[6], "righe": righe, "avvisi": avvisi, "gia_inviate": inviate}


def _rimborso(cfg):
    base = {"pasto_codice": "BPAS", "pasto_importo": 0, "indennita_codice": "INTQ", "indennita_importo": 0, "max_indennita": 0,
            "fine_settimana": False, "ore_minime": 0, "divisa": "EUR", "motivo": "", "wbs": "", "localita": "", "paese": "IT", "tipo": "", "struttura": "", "presso_cliente": False}
    return dict(base, **(cfg.get("rimborso") or {}))


def prepara_spese(con, mese, cfg):
    """Giorni lavorati del mese, da confermare: pasto in tutti, indennita' nei primi `max_indennita` (0 = nessuna)."""
    c, ore, clienti = _rimborso(cfg), {}, {}
    for r in timesheet.righe(con, mese):
        if r["cliente"] != timesheet.ASSENZE:
            ore[r["workdate"]] = ore.get(r["workdate"], 0) + r["catshours"]
            if r["posid"]:
                k = (r["cliente"], r["posid"])
                clienti[k] = clienti.get(k, 0) + r["catshours"]
    giorni = [g for g, h in sorted(ore.items()) if h > 0 and h >= c["ore_minime"]
              and (c["fine_settimana"] or timesheet.feriale(g, (cfg.get("timesheet") or {}).get("festivi") or []))]
    primo = max(clienti, key=clienti.get) if clienti else ("", "")
    return {"mese": mese, "motivo": c["motivo"] or primo[0], "wbs": c["wbs"] or primo[1], "max_indennita": c["max_indennita"],
            "pasto_codice": c["pasto_codice"], "indennita_codice": c["indennita_codice"], "indennita_importo": c["indennita_importo"], "divisa": c["divisa"],
            "giorni": [{"data": g, "ore": ore[g], "pasto": True, "indennita": i < c["max_indennita"]} for i, g in enumerate(giorni)]}


def trasferta(scelta, cfg):
    """Dai giorni scelti nella pagina alla trasferta mensile da creare."""
    c = _rimborso(cfg)
    a, m = (int(x) for x in str(scelta["mese"]).split("-"))
    inizio, fine = dt.date(a, m, 1), dt.date(a, m, calendar.monthrange(a, m)[1])
    righe = []
    for k in ("pasto", "indennita"):
        for g in sorted(set(scelta.get(k) or [])):
            if not inizio <= dt.date.fromisoformat(g) <= fine:
                raise ValueError("%s non è nel mese %s" % (g, scelta["mese"]))
            righe.append({"codice": c[k + "_codice"], "data": g, "importo": c[k + "_importo"], "divisa": c["divisa"]})
    if not righe:
        raise ValueError("nessun giorno scelto")
    t = {k: " ".join(str(scelta.get(k) or c[k]).split()) for k in ("motivo", "wbs")}
    if not all(t.values()):
        raise ValueError("servono motivo e commessa")
    return dict(t, inizio=inizio.isoformat(), fine=fine.isoformat(), localita=c["localita"], paese=c["paese"], tipo=c["tipo"], struttura=c["struttura"], presso_cliente=bool(c["presso_cliente"]), righe=righe)


# ---------- esecuzione in un processo a parte: se SAP GUI si blocca il server resta su ----------

def salva_da_solo(cosa, cfg):
    """Ore e rimborso spese si decidono separatamente."""
    return bool((cfg.get("invio" if cosa == "ore" else "rimborso") or {}).get("salva", False))


def esegui(cosa, dati, cfg, cartella=CARTELLA):
    r = subprocess.run([sys.executable, os.path.join(CARTELLA, "invio.py"), "esegui"], capture_output=True, cwd=cartella, timeout=TIMEOUT,
                       input=json.dumps({"cosa": cosa, "dati": dati, "cfg": {k: cfg.get(k) for k in ("invio", "rimborso", "timesheet", "cartella_dati")}}).encode(),
                       creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        out = json.loads(r.stdout.decode("utf-8"))
    except ValueError:
        raise ValueError("invio interrotto: " + r.stderr.decode("utf-8", "replace")[-300:]) from None
    if "errore" in out:
        raise ValueError(out["errore"])
    return out


def _figlio():
    e = json.loads(sys.stdin.buffer.read())
    cfg = {k: v or {} for k, v in e["cfg"].items()}
    salva = salva_da_solo(e["cosa"], cfg)
    try:
        t = crea(cfg)
        out = (t.send_hours if e["cosa"] == "ore" else t.send_expenses)(e["dati"], salva)
    except Exception as x:
        out = {"errore": str(x) or type(x).__name__}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    if sys.argv[1:] == ["esegui"]:
        _figlio()
    elif sys.argv[1:] == ["ispeziona"]:
        import ia
        sys.stdout.reconfigure(encoding="utf-8")
        print(crea(ia.config(CARTELLA)).inspect())
    else:
        sys.exit(__doc__)
