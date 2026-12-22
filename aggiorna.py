"""Un giro: mail Outlook + Teams -> sicurezza (link disattivati, sospette in quarantena) -> IA (raggruppa
per contesto) -> task.db. Pianificato ogni 10 minuti."""
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile

import db
import ia
import raggruppa
import sicurezza

CARTELLA = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RE_CASE_SAP = re.compile(r"^\s*((r|re|i|fw|fwd)\s*:\s*)*case\s+\d+/\d{4}", re.I)


def _p(cartella, nome):
    return os.path.join(cartella, nome)


def escludi(e):
    """Scartati senza chiamare l'IA: ticket/case del supporto SAP."""
    email = (e.get("email") or "").lower()
    return email.endswith("@sap.com") or bool(RE_CASE_SAP.match(e.get("oggetto") or ""))


def estrai_mail(cartella, da, tmp, min_kb):
    out = os.path.join(tmp, "mail.json")
    r = subprocess.run(
        ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _p(cartella, "estrai_mail.ps1"),
         "-Da", da, "-Out", out, "-Allegati", os.path.join(tmp, "mail"), "-MinKB", str(min_kb),
         "-Me", ia.utente_di(cartella)["email"]],
        capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("estrazione mail fallita: " + (r.stderr or r.stdout)[-500:])
    with open(out, encoding="utf-8-sig") as f:
        mail = json.load(f) or []
    return [{"fonte": "mail", "rif": m["id"], "data": m["data_mail"], "data_iso": m["data_iso"],
             "mittente": m["mittente"], "email": m.get("mittente_email", ""), "oggetto": m["oggetto"],
             "testo": m.get("corpo") or "", "link": "", "allegati": m.get("allegati") or []} for m in mail]


def estrai_teams(cartella, da, tmp, cfg_t):
    out = os.path.join(tmp, "teams.json")
    cmd = ["node", _p(cartella, "teams.js"), "leggi", "--da", da, "--out", out,
           "--allegati", os.path.join(tmp, "teams"), "--max", str(cfg_t.get("max_conversazioni", 50))]
    if not cfg_t.get("riunioni", True):
        cmd.append("--no-riunioni")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=600,
                       cwd=cartella, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("Teams (exit %s): %s" % (r.returncode, (r.stderr or r.stdout)[-500:]))
    with open(out, encoding="utf-8") as f:
        d = json.load(f)
    return d["fino"], d["elementi"]


def giro(cartella=CARTELLA, cfg=None, estrai_m=estrai_mail, estrai_t=estrai_teams, esegui=None,
         dbpath=None, valutatori=None):
    cfg = cfg or ia.config(cartella)
    dbpath = dbpath or _p(cartella, "task.db")
    tmp = tempfile.mkdtemp(prefix="taskmail_")
    try:
        with db.apri(dbpath) as con:
            da_mail = db.leggi_stato(con, "ultimo_mail", cfg["mail"].get("inizio", "2026-11-23T00:00:00"))
            primo_t = (dt.datetime.now() - dt.timedelta(days=cfg["teams"].get("giorni_primo_giro", 2)))
            da_teams = db.leggi_stato(con, "ultimo_teams", primo_t.strftime("%Y-%m-%dT%H:%M:%S"))

        elementi, nuovo_stato = [], {}
        if cfg["mail"].get("attivo", True):
            m = estrai_m(cartella, da_mail, tmp, cfg["mail"].get("immagini_min_kb", 20))
            elementi += m
            if m:
                nuovo_stato["ultimo_mail"] = max(e["data_iso"] for e in m)
        if cfg["teams"].get("attivo", True):
            try:
                fino, t = estrai_t(cartella, da_teams, tmp, cfg["teams"])
                elementi += t
                nuovo_stato["ultimo_teams"] = fino
            except Exception as e:                      # Teams giu' non ferma le mail
                logging.warning("Teams non letto: %s", str(e)[:400])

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


def main():
    logging.basicConfig(filename=_p(CARTELLA, "aggiorna.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    cfg = ia.config(CARTELLA)
    try:
        with db.apri() as con:
            a = db.archivia(con, giorni=cfg.get("giorni_archivio", 60))
        if a:
            logging.info("archiviati %d contesti completati da oltre %d giorni", a, cfg.get("giorni_archivio", 60))
    except Exception:
        logging.exception("archiviazione fallita")
    try:
        logging.info("fine giro: %s", giro(cfg=cfg))
    except Exception:
        logging.exception("giro fallito")
        sys.exit(1)


if __name__ == "__main__":
    main()
