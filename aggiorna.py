"""Un giro: mail Outlook + Teams -> sicurezza (link disattivati, sospette in quarantena) -> IA (raggruppa
per contesto) -> task.db. Pianificato ogni 10 minuti."""
import contextlib
import datetime as dt
import json
import logging
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import db
import ia
import raggruppa
import sicurezza
import statistiche
import timesheet

CARTELLA = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RE_CITAZIONE = re.compile(r"^(?:-{3,}.*|(?:Da|From):[^\n]*\r?\n(?:Inviato|Data|Sent|Date):.*)$", re.I | re.M)
MARGINE_INVIATE = 2                           # ore: Outlook puo' mostrare in ritardo una mail inviata; i doppioni si saltano
RE_CASE_SAP = re.compile(r"^\s*((r|re|i|fw|fwd)\s*:\s*)*case\s+\d+/\d{4}", re.I)


def _p(cartella, nome):
    return os.path.join(cartella, nome)


def escludi(e):
    """Scartati senza chiamare l'IA: ticket/case del supporto SAP."""
    email = (e.get("email") or "").lower()
    return email.endswith("@sap.com") or bool(RE_CASE_SAP.match(e.get("oggetto") or ""))


def estrai_mail(cartella, da, tmp, min_kb, cartelle=(), casella=""):
    out = os.path.join(tmp, "mail.json")
    r = subprocess.run(
        ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _p(cartella, "estrai_mail.ps1"),
         "-Da", da, "-Out", out, "-Allegati", os.path.join(tmp, "mail"), "-MinKB", str(min_kb),
         "-Me", ia.utente_di(cartella)["email"]] + (["-Cartelle", "|".join(cartelle)] if cartelle else [])
        + (["-Casella", casella] if casella else []),
        capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("estrazione mail fallita: " + (r.stderr or r.stdout)[-500:])
    for riga in r.stdout.splitlines():
        if riga.startswith("cartella non trovata"):
            logging.warning("Outlook%s: %s", " " + casella if casella else "", riga)
    with open(out, encoding="utf-8-sig") as f:
        mail = json.load(f) or []
    return [{"fonte": "mail", "rif": m["id"], "data": m["data_mail"], "data_iso": m["data_iso"],
             "mittente": m["mittente"], "email": m.get("mittente_email", ""), "oggetto": m["oggetto"],
             "testo": m.get("corpo") or "", "link": "", "allegati": m.get("allegati") or []} for m in mail]


def senza_citazione(testo):
    """Solo cio' che l'utente ha scritto: la conversazione sotto e' gia' nota. Un inoltro senza testo resta intero."""
    m = RE_CITAZIONE.search(testo)
    return (testo[:m.start()].strip() if m else "") or testo


def estrai_inviate(cartella, da, casella="", miei=()):
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        r = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _p(cartella, "estrai_inviate.ps1"),
                            "-Da", da, "-Out", out, "-Me", ia.utente_di(cartella)["email"]]
                           + (["-Casella", casella] if casella else []) + (["-Miei", "|".join(miei)] if len(miei) > 1 else []),
                           capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError("estrazione inviate fallita: " + (r.stderr or r.stdout)[-400:])
        with open(out, encoding="utf-8-sig") as f:
            mail = json.load(f) or []
    finally:
        os.remove(out)
    return [{"fonte": "mail-inviata", "rif": m["id"], "data": m["data_iso"][:16].replace("T", " "),
             "data_iso": m["data_iso"], "mittente": "%s a %s" % (m["mittente"], m["a"]), "email": "",
             "oggetto": m["oggetto"], "testo": senza_citazione(m["corpo"] or "")[:3000], "link": "",
             "allegati": []} for m in mail]


def estrai_teams(cartella, da, tmp, cfg_t, account=""):
    os.makedirs(tmp, exist_ok=True)
    out = os.path.join(tmp, "teams.json")
    cmd = ["node", _p(cartella, "teams.js"), "leggi", "--da", da, "--out", out,
           "--allegati", os.path.join(tmp, "teams"), "--max", str(cfg_t.get("max_conversazioni", 50))]
    if not cfg_t.get("riunioni", True):
        cmd.append("--no-riunioni")
    if account:
        cmd += ["--account", account]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=600,
                       cwd=cartella, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("Teams (exit %s): %s" % (r.returncode, (r.stderr or r.stdout)[-500:]))
    with open(out, encoding="utf-8") as f:
        d = json.load(f)
    return d["fino"], d["elementi"], d.get("chiamate") or []


def _cartelle_di(cartelle, casella, caselle):
    """Le cartelle in piu' di una casella: "indirizzo/percorso"; senza indirizzo sono della principale."""
    out = []
    for c in cartelle:
        primo, _, resto = c.partition("/")
        sua = primo.lower() if primo.lower() in caselle else ""
        if sua == casella:
            out.append(resto if sua else c)
    return out


def _senza_doppioni(elementi):
    """Via lo stesso messaggio arrivato a due caselle o letto da due account Teams."""
    rif, mail, out = set(), {}, []
    for e in elementi:
        casella = e.pop("casella", None)
        if e["rif"] in rif or (casella is not None and mail.setdefault((e["email"], e["oggetto"], e["testo"]), casella) != casella):
            continue
        rif.add(e["rif"])
        out.append(e)
    return out


def giro(cartella=CARTELLA, cfg=None, estrai_m=estrai_mail, estrai_t=estrai_teams, esegui=None,
         dbpath=None, valutatori=None, estrai_i=estrai_inviate):
    cfg = cfg or ia.config(cartella)
    dbpath = dbpath or db.percorso(cartella)
    tmp = tempfile.mkdtemp(prefix="taskmail_")
    try:
        with db.apri(dbpath) as con:
            da_mail = db.leggi_stato(con, "ultimo_mail", cfg["mail"].get("inizio", "2026-11-23T00:00:00"))
            da_inviate = db.leggi_stato(con, "ultimo_inviate", da_mail)
            primo_t = (dt.datetime.now() - dt.timedelta(days=cfg["teams"].get("giorni_primo_giro", 2))).strftime("%Y-%m-%dT%H:%M:%S")
            da_teams = db.leggi_stato(con, "ultimo_teams", primo_t)
            # "" = casella e account principali; ogni altro ha il suo punto di ripartenza
            caselle = [""] + [c.lower() for c in cfg["mail"].get("caselle") or []]
            account = [""] + [a.lower() for a in cfg["teams"].get("account") or []]
            da = {("mail", c): db.leggi_stato(con, "ultimo_mail:" + c, da_mail) for c in caselle[1:]}
            da.update({("inviate", c): db.leggi_stato(con, "ultimo_inviate:" + c, da_mail) for c in caselle[1:]})
            da.update({("teams", a): db.leggi_stato(con, "ultimo_teams:" + a, primo_t) for a in account[1:]})
            da.update({("mail", ""): da_mail, ("inviate", ""): da_inviate, ("teams", ""): da_teams})

        elementi, nuovo_stato, chiamate, miei = [], {}, [], ia.indirizzi(cfg)
        # caselle e account nuovi partono da qui anche se per ora sono vuoti o non si leggono
        nuovo_stato.update({"ultimo_%s:%s" % k: v for k, v in da.items() if k[1]})
        for c in caselle:
            chiave = ":" + c if c else ""
            if cfg["mail"].get("attivo", True):
                try:
                    altre = _cartelle_di(cfg["mail"].get("cartelle") or [], c, caselle[1:])
                    m = estrai_m(cartella, da["mail", c], tmp, cfg["mail"].get("immagini_min_kb", 20), *([altre, c] if altre or c else []))
                    elementi += [dict(e, casella=c) for e in m] if len(caselle) > 1 else m
                    if m:
                        nuovo_stato["ultimo_mail" + chiave] = max(e["data_iso"] for e in m)
                except Exception as e:
                    if not c:
                        raise
                    logging.warning("casella %s non letta: %s", c, str(e)[:400])      # le altre vanno avanti, qui si riprova
            if cfg["mail"].get("inviate", True):
                try:
                    inizio = dt.datetime.fromisoformat(da["inviate", c]) - dt.timedelta(
                        hours=cfg["mail"].get("margine_inviate_ore", MARGINE_INVIATE))
                    i = estrai_i(cartella, inizio.strftime("%Y-%m-%dT%H:%M:%S"), *([c, miei] if len(caselle) > 1 else []))
                    # niente valutatori (le ha scritte l'utente), ma i link si disattivano come nelle altre
                    elementi += [dict(e, testo=sicurezza.disattiva(e["testo"]), oggetto=sicurezza.disattiva(e["oggetto"]))
                                 for e in i]
                    nuovo_stato["ultimo_inviate" + chiave] = max([da["inviate", c]] + [e["data_iso"] for e in i])
                except Exception as e:                      # come Teams: si riprova al giro dopo
                    logging.warning("posta inviata non letta%s: %s", " (%s)" % c if c else "", str(e)[:400])
        for a in account if cfg["teams"].get("attivo", True) else []:
            try:
                fino, t, *resto = estrai_t(cartella, da["teams", a], os.path.join(tmp, "account_" + str(account.index(a))) if a else tmp,
                                           cfg["teams"], *([a] if a else []))
                chiamate += resto[0] if resto else []
                elementi += t
                nuovo_stato["ultimo_teams" + (":" + a if a else "")] = fino
            except Exception as e:                      # Teams giu' non ferma le mail
                logging.warning("Teams non letto%s: %s", " (%s)" % a if a else "", str(e)[:400])
        elementi = _senza_doppioni(elementi)

        try:
            with db.apri(dbpath) as con:
                timesheet.salva_chiamate(con, chiamate)
                timesheet.sincronizza(con, cartella)
        except Exception:                               # il timesheet non ferma mail e Teams
            logging.exception("timesheet non aggiornato")
        try:
            with db.apri(dbpath) as con:                # Claude Code cancella le trascrizioni vecchie: i token si copiano
                statistiche.sincronizza(con, cartella)
        except Exception:
            logging.exception("statistiche non aggiornate")
        with db.apri(dbpath) as con:
            gia = db.visti(con, [e["rif"] for e in elementi])
        nuovi = [e for e in elementi if e["rif"] not in gia and not escludi(e)]
        esclusi = [e for e in elementi if e["rif"] not in gia and escludi(e)]
        nuovi.sort(key=lambda e: e["data_iso"])
        nuovi, sospetti = sicurezza.filtra(nuovi, cfg, cartella, esegui, valutatori)
        logging.info("mail da %s, Teams da %s: %d elementi nuovi (%d esclusi, %d in quarantena)", da_mail,
                     da_teams, len(nuovi), len(esclusi), len(sospetti))
        for e in sospetti:
            logging.warning("quarantena: %s <%s> %s -- %s", e.get("mittente"), e.get("email"),
                            e.get("oggetto", "")[:80], "; ".join(e["motivi"])[:300])
            for a in e.get("allegati") or []:          # immagini di una mail sospetta: via subito
                try:
                    os.remove(a)
                except OSError:
                    pass

        tot = {"scartati": 0, "nuovi": 0, "aggiornati": 0, "riaperti": 0}
        lotto = cfg.get("lotto", 10)
        for i in range(0, len(nuovi), lotto):
            with db.apri(dbpath) as con:                # un lotto = una transazione
                st = raggruppa.elabora(con, nuovi[i:i + lotto], cfg, esegui, cartella)
            for k in tot:
                tot[k] += st[k]
            logging.info("lotto %d: %s", i // lotto + 1, st)
        with db.apri(dbpath) as con:
            db.segna_visti(con, esclusi)
            for e in sospetti:
                db.metti_in_quarantena(con, e)
            db.segna_visti(con, sospetti)
            for k, v in nuovo_stato.items():
                db.scrivi_stato(con, k, v)
        return tot
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- un giro alla volta ----------

@contextlib.contextmanager
def _turno(cartella, attesa=2):
    """True se il turno e' nostro. Il blocco e' del processo: se muore si libera da solo."""
    f = open(os.path.join(os.path.dirname(db.percorso(cartella)), "giro.lock"), "a+")
    fine, mio = time.monotonic() + attesa, False
    try:
        while not mio:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                mio = True
            except OSError:
                if time.monotonic() >= fine:
                    break
                time.sleep(0.2)
        yield mio
    finally:
        if mio:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()


def stato_giro(cartella=CARTELLA):
    with _turno(cartella, 0) as libero:
        in_corso = not libero
    with db.apri(db.percorso(cartella)) as con:
        u = json.loads(db.leggi_stato(con, "ultimo_giro", "{}"))
    return {"in_corso": in_corso, "fine": u.get("fine", ""), "ok": u.get("ok", True), "testo": u.get("testo", "")}


def _descrivi(st):
    parti = [(st["nuovi"], "nuovo", "nuovi"), (st["aggiornati"], "aggiornato", "aggiornati"),
             (st["riaperti"], "riaperto", "riaperti")]
    return ", ".join("%d %s" % (n, uno if n == 1 else tanti) for n, uno, tanti in parti if n) or "nessuna novità"


def _giro_registrato(cartella, cfg, esegui_giro):
    ok, testo = True, ""
    try:
        st = esegui_giro(cartella=cartella, cfg=cfg)
        testo = _descrivi(st)
        logging.info("fine giro: %s", st)
    except Exception:
        ok, testo = False, "non riuscito: dettagli in aggiorna.log"
        logging.exception("giro fallito")
    with db.apri(db.percorso(cartella)) as con:
        db.scrivi_stato(con, "ultimo_giro", json.dumps({"fine": db.adesso(), "ok": ok, "testo": testo},
                                                       ensure_ascii=False))
    return 0 if ok else 1


def main(cartella=CARTELLA, esegui_giro=giro, attesa=2):
    with _turno(cartella, attesa) as mio:
        if not mio:
            logging.info("un altro giro e' in corso: questo si ferma")
            return 0
        cfg = ia.config(cartella)
        try:
            db.copia_di_riserva(cartella)
        except Exception:
            logging.exception("copia di riserva fallita")
        try:
            with db.apri(db.percorso(cartella)) as con:
                a = db.elimina_vecchi(con, giorni=cfg.get("giorni_archivio", 60), cartella=cartella)
            if a:
                logging.info("eliminati %d contesti completati da oltre %d giorni", a, cfg.get("giorni_archivio", 60))
        except Exception:
            logging.exception("eliminazione dei contesti vecchi fallita")
        return _giro_registrato(cartella, cfg, esegui_giro)


if __name__ == "__main__":
    logging.basicConfig(filename=_p(CARTELLA, "aggiorna.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    sys.exit(main())
