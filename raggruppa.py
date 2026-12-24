"""Elementi nuovi -> contesti (IA in due passi: assegna, poi riscrive i prompt dei contesti toccati)."""
import datetime as dt
import json
import logging
import os
import shutil

import avanzamento
import db
import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))
AZIONI = {"scarta", "esistente", "nuovo"}
MESSAGGIO_MAX = 800         # di ogni messaggio di chat, quando si sceglie il contesto
NOTE_RECENTI = 800          # delle note, quando si sceglie il contesto: li' c'e' il problema del momento
NOTE_MAX = 8000             # delle note lunghe l'IA riceve la parte finale, la piu' recente


def clienti_noti(cfg, cartella=CARTELLA):
    """Nomi delle sottocartelle cliente (radice = clienti_radice) + clienti_extra del profilo."""
    radice = os.path.normpath(os.path.join(cartella, cfg.get("clienti_radice", "..")))
    try:
        nomi = [d for d in os.listdir(radice) if os.path.isdir(os.path.join(radice, d))
                and not d.startswith(("_", ".")) and os.path.normcase(os.path.join(radice, d)) != os.path.normcase(cartella)]
    except OSError:
        nomi = []
    return sorted(set(nomi) | set(ia.utente(cfg)["clienti_extra"]), key=str.lower)


def _leggi(nome, cartella, cfg=None, regole=None):
    """Prompt con i segnaposto {utente} {email} {ruolo} {azienda} {clienti} risolti dal config."""
    with open(os.path.join(cartella, nome), encoding="utf-8") as f:
        t = f.read()
    if cfg is None:
        try:
            cfg = ia.config(cartella)
        except Exception:
            cfg = {}
    if "{segnali}" in t:
        with open(os.path.join(cartella, "prompt_segnali.md"), encoding="utf-8") as f:
            t = t.replace("{segnali}", f.read().strip().replace("{fasi}", avanzamento.testo_fasi(regole)))
    u = ia.utente(cfg)
    for k, v in (("{oggi}", dt.date.today().isoformat()), ("{utente}", u["nome"]), ("{email}", ", ".join(ia.indirizzi(cfg)) or "(email non configurata)"),
                 ("{ruolo}", u["ruolo"]), ("{azienda}", (" in " + u["azienda"]) if u["azienda"] else ""),
                 ("{clienti}", ", ".join(clienti_noti(cfg, cartella)) or "(nessuno)")):
        t = t.replace(k, v)
    return t


def _vista_elemento(i, e, testo_max):
    return {"n": i, "fonte": e["fonte"], "data": e["data"], "mittente": e.get("mittente", ""),
            "email": e.get("email", ""), "oggetto": e.get("oggetto", ""),
            "testo": (e.get("testo") or "")[:testo_max],
            "allegati": [os.path.basename(a["file"] if isinstance(a, dict) else a) for a in e.get("allegati") or []]}


def _vista_da_assegnare(i, e, testo_max, precedenti):
    """Come _vista_elemento, ma una chat arriva a messaggi numerati e con cio' che si diceva prima."""
    v = _vista_elemento(i, e, testo_max)
    if len(e.get("messaggi") or []) > 1:
        del v["testo"]
        v["messaggi"] = [{"m": k, "testo": m["testo"][:MESSAGGIO_MAX]} for k, m in enumerate(e["messaggi"], 1)]
    if precedenti.get(e["rif"]):
        v["precedenti"] = precedenti[e["rif"]]
    return v


def dividi(e, righe):
    """righe: [(azione, chiave, [numeri dei messaggi])]. -> [(azione, chiave, elemento con i soli suoi messaggi)].
    Un messaggio dimenticato dall'IA segue quello prima; uno in piu' contesti ci va in copia."""
    msgs = e["messaggi"]
    dove = [[] for _ in msgs]
    for az, ch, nn in righe:
        for k in nn:
            if (az, ch) not in dove[k - 1]:
                dove[k - 1].append((az, ch))
    dove = [[d for d in ds if d[0] != "scarta"] or ds for ds in dove]
    ultimo = next(ds for ds in dove if ds)
    for k, ds in enumerate(dove):
        dove[k] = ultimo = ds or ultimo
    destinazioni = list(dict.fromkeys(d for ds in dove for d in ds))
    if len(destinazioni) == 1:
        return [destinazioni[0] + (e,)]
    out, usati = [], set()
    for p, d in enumerate(destinazioni):
        miei = [m for m, ds in zip(msgs, dove) if d in ds]
        allegati = []
        for a in (a for m in miei for a in m.get("allegati") or []):
            if a in usati and os.path.exists(a):
                copia = os.path.join(os.path.dirname(a) + "_%d" % (p + 1), os.path.basename(a))
                os.makedirs(os.path.dirname(copia), exist_ok=True)
                shutil.copy2(a, copia)
                a = copia
            usati.add(a)
            allegati.append(a)
        out.append(d + (dict(e, rif=e["rif"] + ("#%d" % (p + 1) if p else ""), data=miei[0].get("data") or e["data"],
                             testo="\n".join(m["testo"] for m in miei), allegati=allegati, messaggi=miei),))
    return out


def assegna(elementi, candidati, cfg_ia=None, esegui=None, cartella=CARTELLA, testo_max=3000, cfg=None,
            precedenti=None):
    """-> [(azione, chiave, elemento)]: una chat che tocca piu' argomenti da' piu' elementi."""
    codici = {c["codice"] for c in candidati}
    vista_c = [{"codice": c["codice"], "cliente": c["cliente"], "titolo": c["titolo"], "stato": c["stato"],
                "sintesi": (c["prompt"] or "")[:500], "note_recenti": (c["note"] or "")[-NOTE_RECENTI:]}
               for c in candidati]
    prompt = (_leggi("prompt_assegna.md", cartella, cfg) + json.dumps(vista_c, ensure_ascii=False, indent=0)
              + "\n\nELEMENTI:\n" + json.dumps([_vista_da_assegnare(i, e, testo_max, precedenti or {})
                                                for i, e in enumerate(elementi)],
                                               ensure_ascii=False, indent=0))

    def valida(r):
        out = {}
        for x in r["elementi"]:
            n, az, ch = int(x["n"]), str(x.get("azione", "")).lower(), str(x.get("contesto") or "").strip()
            if not 0 <= n < len(elementi) or az not in AZIONI:
                raise ValueError("elemento %r non valido" % x)
            if az == "esistente" and ch not in codici:
                az, ch = "nuovo", "X" + (ch or str(n))     # codice inventato: nuovo contesto
            if az == "nuovo" and not ch:
                ch = "X%d" % n
            quanti = len(elementi[n].get("messaggi") or [])
            if quanti < 2:
                out[n] = [(az, ch, [])]
                continue
            nn = [int(m) for m in x.get("messaggi") or []]
            if any(not 1 <= m <= quanti for m in nn) or (out.get(n) and not (nn and out[n][0][2])):
                raise ValueError("elemento %d diviso senza indicare i messaggi giusti" % n)
            out.setdefault(n, []).append((az, ch, nn))
        # una mail inviata dall'utente aggiorna un lavoro, da sola non ne apre uno
        aperti = {ch for n, rr in out.items() for az, ch, _ in rr
                  if az == "nuovo" and elementi[n]["fonte"] != "mail-inviata"}
        for n, rr in out.items():
            if elementi[n]["fonte"] == "mail-inviata" and rr[0][0] == "nuovo" and rr[0][1] not in aperti:
                out[n] = [("scarta", "", [])]
        mancanti = set(range(len(elementi))) - set(out)
        if mancanti:
            raise ValueError("elementi senza decisione: %s" % sorted(mancanti))
        return out

    parti = []
    for n, rr in sorted(ia.chiedi(prompt, valida, cfg_ia, esegui).items()):
        parti += [rr[0][:2] + (elementi[n],)] if len(rr) == 1 else dividi(elementi[n], rr)
    return parti


def _valori(c, regole=None):
    if not c:
        return {}
    c = dict(c, fase=avanzamento.fase_di(dict(c), regole))
    return {k: c[k] for k in ("tipo", "scadenza", "urgenza", "urgenza_motivo", "in_attesa_di", "fase",
                              "fase_motivo") if k in c}


def _stato_attuale(c):
    return "[%s] %s" % (c["stato_attuale_data"], c["stato_attuale"]) if c and c["stato_attuale"] else ""


def valuta(con, contesti, cfg, esegui=None, cartella=CARTELLA):
    """Rileva i segnali di avanzamento e priorita' da prompt, note ed elementi gia' presenti, e li scrive."""
    chiavi, regole = {c["codice"] for c in contesti}, db.regole(con)
    vista = []
    for c in contesti:
        els = [e for e in db.elementi(con, c["codice"])][-8:]
        vista.append({"chiave": c["codice"], "titolo": c["titolo"], "prompt": c["prompt"], "note": c["note"],
                      "stato_attuale": _stato_attuale(c), "valori_attuali": _valori(c, regole), "elementi": [_vista_elemento(i, e, 1500) for i, e in enumerate(els)]})
    prompt = _leggi("prompt_valuta.md", cartella, cfg, regole) + json.dumps(vista, ensure_ascii=False, indent=0)

    def valida(r):
        out = {str(x["chiave"]).strip(): avanzamento.leggi_segnali(x, regole) for x in r["contesti"]}
        if chiavi - set(out):
            raise ValueError("contesti senza valutazione: %s" % sorted(chiavi - set(out)))
        return {k: v for k, v in out.items() if k in chiavi}

    segnali = ia.chiedi(prompt, valida, cfg["ia"], esegui)
    for cod, s in segnali.items():
        db.applica_segnali(con, cod, s)
    return segnali


def riscrivi(gruppi, attuali, cfg_ia=None, esegui=None, cartella=CARTELLA, testo_max=3000, cfg=None, regole=None):
    """gruppi: {chiave: [elementi]}; attuali: {codice: riga contesto}. -> {chiave: {cliente,titolo,prompt}}"""
    blocchi = []
    for ch, els in gruppi.items():
        c = attuali.get(ch)
        blocchi.append({"chiave": ch, "cliente": c["cliente"] if c else "",
                        "titolo": c["titolo"] if c else "", "prompt_attuale": c["prompt"] if c else "",
                        "decisioni": c["decisioni"] if c else "", "note": c["note"][-NOTE_MAX:] if c else "",
                        "stato_attuale": _stato_attuale(c), "valori_attuali": _valori(c, regole),
                        "elementi_nuovi": [_vista_elemento(i, e, testo_max) for i, e in enumerate(els)]})
    prompt = _leggi("prompt_contesto.md", cartella, cfg, regole) + json.dumps(blocchi, ensure_ascii=False, indent=0)

    def valida(r):
        out = {}
        for x in r["contesti"]:
            ch = str(x["chiave"]).strip()
            if ch in gruppi and str(x.get("prompt") or "").strip():
                out[ch] = {"cliente": str(x.get("cliente") or ""), "titolo": str(x.get("titolo") or "")[:300],
                           "prompt": str(x["prompt"]), "segnali": avanzamento.leggi_segnali(x, regole)}
        mancanti = set(gruppi) - set(out)
        if mancanti:
            raise ValueError("contesti senza prompt: %s" % sorted(mancanti))
        return out

    return ia.chiedi(prompt, valida, cfg_ia, esegui)


def elabora(con, elementi, cfg, esegui=None, cartella=CARTELLA):
    """Assegna e scrive. Solleva se l'IA fallisce (niente scritto: chi chiama fa rollback).
    -> dict con i conteggi."""
    if not elementi:
        return {"scartati": 0, "nuovi": 0, "aggiornati": 0, "riaperti": 0}
    testo_max = cfg.get("testo_max", 3000)
    cand = db.candidati(con, cfg.get("giorni_contesti_chiusi", 30))
    precedenti = {e["rif"]: db.precedenti(con, e["rif"]) for e in elementi if e["fonte"] == "teams"}
    parti = assegna(elementi, cand, cfg["ia"], esegui, cartella, testo_max, cfg, precedenti)
    gruppi = {}
    for az, ch, e in parti:
        if az != "scarta":
            gruppi.setdefault(ch, []).append(e)
    attuali = {c["codice"]: c for c in cand}
    testi = riscrivi(gruppi, attuali, cfg["ia"], esegui, cartella, testo_max, cfg, db.regole(con)) if gruppi else {}

    st = {"scartati": 0, "nuovi": 0, "aggiornati": 0, "riaperti": 0}
    for ch, els in gruppi.items():
        t = dict(testi[ch])
        segnali = t.pop("segnali", {})
        if ch in attuali:
            cod = ch
            campi = dict(t)
            if attuali[ch]["cliente"] and not t["cliente"]:
                campi["cliente"] = attuali[ch]["cliente"]
            if attuali[ch]["stato"] == "completato" and any(e["fonte"] != "mail-inviata" for e in els):
                campi.update(stato="aperto", data_completamento="")
                segnali = {"fase": "nessuna", "fase_motivo": "riaperto da un messaggio nuovo", **segnali}
                st["riaperti"] += 1
            db.aggiorna_contesto(con, cod, **campi)
            st["aggiornati"] += 1
        else:
            cod = db.nuovo_contesto(con, els[0]["rif"], t["cliente"], t["titolo"], t["prompt"],
                                    min(e["data"] for e in els))["codice"]
            st["nuovi"] += 1
        db.applica_segnali(con, cod, segnali)
        for e in els:
            db.aggiungi_elemento(con, cod, e, cartella)
        logging.info("contesto %s: +%d elementi (%s)", cod, len(els), t["titolo"][:80])
    for az, _, e in parti:
        if az == "scarta":
            st["scartati"] += 1
            for a in e.get("allegati") or []:
                try:
                    os.remove(a)
                except OSError:
                    pass
    db.segna_visti(con, elementi)
    return st
