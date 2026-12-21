"""Riga di comando della Task list (per l'utente e per qualsiasi agente IA). Istruzioni: AGENTI.md.

  python task.py lista [--stato aperto|completato|tutti] [--cliente X] [--cerca testo]
  python task.py mostra <rif>
  python task.py completa <rif> [--note "cosa e' stato fatto"]
  python task.py riapri <rif>
  python task.py nota <rif> "testo" [--sostituisci]
  python task.py aggiungi --task "..." [--cliente X] [--prompt "..."]       nuovo contesto
  python task.py aggiungi --a <rif> --testo "..." [--senza-ia]             elemento in un contesto esistente
  python task.py sposta <id elemento> <rif contesto> [--senza-ia]
  python task.py unisci <rif da> <rif in> [--senza-ia]
  python task.py proponi-unioni                                          (solo proposta, non scrive)
  python task.py lavora <rif> [--richiesta "..."] [--fondo] [--cliente X] [--agente claude|codex|...]
                                apre (o riprende) l'agente del contesto nella cartella del cliente
  python task.py invia "richiesta" [--lancia | --fondo]
                                il dispatcher: l'IA trova o crea il contesto giusto, poi apre l'agente
  python task.py clienti [--riscopri]                                    memoria degli accessi (accessi.json)
  python task.py archivia [--giorni 60]
  python task.py esporta [--out contesti.csv]

<rif> = codice di 6 caratteri, oppure parole che individuano un solo contesto.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import uuid

import db
import dispatcher
import ia
import raggruppa

CARTELLA = os.path.dirname(os.path.abspath(__file__))


def trova(con, rif, stato="tutti"):
    rif = rif.strip()
    c = db.contesto(con, rif.lower())
    if c:
        return dict(c)
    trovati = db.lista(con, stato, cerca=rif)
    if len(trovati) == 1:
        return trovati[0]
    if not trovati:
        raise SystemExit("Nessun contesto corrisponde a: %s" % rif)
    elenco = "\n".join("  %s  %-12s %s" % (r["codice"], r["cliente"][:12], r["titolo"][:90]) for r in trovati)
    raise SystemExit("Piu' contesti corrispondono a '%s', indica il codice:\n%s" % (rif, elenco))


def stampa_breve(r):
    print("%s  %s  %-12s %-10s %2d el. %s" % (r["codice"], (r["ultima"] or r["creato"])[:16], r["cliente"][:12],
                                              r["stato"], r["n_elementi"], r["titolo"]))


def stampa_tutto(con, c, cartella):
    print("Codice: %s\ncliente: %s\nstato: %s %s\ntitolo: %s" % (
        c["codice"], c["cliente"], c["stato"], c["data_completamento"], c["titolo"]))
    print("\n--- PROMPT ---\n%s" % (c["prompt"] or "(assente)"))
    print("\n--- NOTE ---\n%s" % (c["note"] or "(nessuna)"))
    print("\n--- ELEMENTI ---")
    for e in db.elementi(con, c["codice"]):
        print("[%d] %s %-7s %s | %s" % (e["id"], e["data"], e["fonte"], e["mittente"], e["oggetto"]))
        for a in e["allegati"]:
            print("      immagine: %s" % os.path.join(cartella, a["file"]))


def _rigenera(con, cod, elementi_nuovi, cfg, cartella):
    """Riscrive il prompt del contesto integrando gli elementi indicati."""
    c = dict(db.contesto(con, cod))
    t = raggruppa.riscrivi({cod: elementi_nuovi}, {cod: c}, cfg["ia"], cartella=cartella)[cod]
    db.aggiorna_contesto(con, cod, prompt=t["prompt"], titolo=t["titolo"] or c["titolo"],
                         cliente=c["cliente"] or t["cliente"])


def main(argv=None, cartella=CARTELLA, dbpath=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    dbpath = dbpath or os.path.join(cartella, "task.db")
    ap = argparse.ArgumentParser(description="Task list")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lista")
    p.add_argument("--stato", default="aperto", choices=["aperto", "completato", "tutti"])
    p.add_argument("--cliente")
    p.add_argument("--cerca")
    sub.add_parser("mostra").add_argument("rif")
    p = sub.add_parser("completa")
    p.add_argument("rif")
    p.add_argument("--note")
    sub.add_parser("riapri").add_argument("rif")
    p = sub.add_parser("nota")
    p.add_argument("rif")
    p.add_argument("testo")
    p.add_argument("--sostituisci", action="store_true")
    p = sub.add_parser("aggiungi")
    p.add_argument("--task", help="titolo del nuovo contesto")
    p.add_argument("--a", help="contesto esistente a cui aggiungere l'elemento")
    p.add_argument("--testo", default="", help="testo dell'elemento (richiesta, promemoria, dettagli)")
    p.add_argument("--cliente", default="")
    p.add_argument("--prompt", default="")
    p.add_argument("--oggetto", default="")
    p.add_argument("--mittente", default="")
    p.add_argument("--senza-ia", action="store_true")
    p = sub.add_parser("sposta")
    p.add_argument("elemento", type=int)
    p.add_argument("rif")
    p.add_argument("--senza-ia", action="store_true")
    p = sub.add_parser("unisci")
    p.add_argument("da")
    p.add_argument("in_", metavar="in")
    p.add_argument("--senza-ia", action="store_true")
    sub.add_parser("proponi-unioni")
    p = sub.add_parser("lavora")
    p.add_argument("rif")
    p.add_argument("--richiesta", default="")
    p.add_argument("--fondo", action="store_true", help="senza finestra: la risposta finisce nel contesto")
    p.add_argument("--cliente")
    p.add_argument("--agente")
    p = sub.add_parser("invia")
    p.add_argument("testo")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--lancia", action="store_true")
    g.add_argument("--fondo", action="store_true")
    p = sub.add_parser("clienti")
    p.add_argument("--riscopri", action="store_true")
    p = sub.add_parser("archivia")
    p.add_argument("--giorni", type=int, default=60)
    p = sub.add_parser("esporta")
    p.add_argument("--out", default=os.path.join(cartella, "contesti.csv"))
    args = ap.parse_args(argv)
    oggi = dt.date.today().isoformat()

    with db.apri(dbpath) as con:
        if args.cmd == "lista":
            sel = db.lista(con, args.stato, args.cliente, args.cerca)
            for r in sel:
                stampa_breve(r)
            print("(%d contesti)" % len(sel))
        elif args.cmd == "mostra":
            stampa_tutto(con, trova(con, args.rif), cartella)
        elif args.cmd == "completa":
            c = trova(con, args.rif)
            db.imposta_completato(con, c["codice"], True, oggi)
            if args.note:
                db.aggiungi_nota(con, c["codice"], args.note, oggi=oggi)
            print("Completato %s il %s: %s" % (c["codice"], oggi, c["titolo"]))
        elif args.cmd == "riapri":
            c = trova(con, args.rif)
            db.imposta_completato(con, c["codice"], False)
            print("Riaperto %s: %s" % (c["codice"], c["titolo"]))
        elif args.cmd == "nota":
            c = trova(con, args.rif)
            c = db.aggiungi_nota(con, c["codice"], args.testo, args.sostituisci, oggi)
            print("Nota salvata su %s:\n%s" % (c["codice"], c["note"]))
        elif args.cmd == "aggiungi":
            el = {"fonte": "manuale", "rif": "manuale-" + uuid.uuid4().hex, "data": db.adesso(),
                  "mittente": args.mittente or ia.utente_di(cartella)["nome"], "oggetto": args.oggetto or (args.task or args.testo)[:120],
                  "testo": args.testo or args.prompt or args.task or ""}
            if args.a:
                c = trova(con, args.a)
                db.aggiungi_elemento(con, c["codice"], el, cartella)
                if c["stato"] == "completato":
                    db.imposta_completato(con, c["codice"], False)
                if not args.senza_ia:
                    _rigenera(con, c["codice"], [el], ia.config(cartella), cartella)
                print("Aggiunto a %s: %s" % (c["codice"], c["titolo"]))
            else:
                if not args.task:
                    raise SystemExit("serve --task (nuovo contesto) oppure --a <rif> (contesto esistente)")
                c = db.nuovo_contesto(con, el["rif"], args.cliente, args.task[:300], args.prompt or args.task)
                db.aggiungi_elemento(con, c["codice"], el, cartella)
                print("Aggiunto %s: %s" % (c["codice"], c["titolo"]))
        elif args.cmd == "sposta":
            c = trova(con, args.rif)
            db.sposta_elemento(con, args.elemento, c["codice"], cartella)
            if not args.senza_ia:
                el = dict(con.execute("SELECT * FROM elementi WHERE id=?", (args.elemento,)).fetchone())
                _rigenera(con, c["codice"], [el], ia.config(cartella), cartella)
            print("Elemento %d spostato in %s" % (args.elemento, c["codice"]))
        elif args.cmd == "unisci":
            a, b = trova(con, args.da), trova(con, args.in_)
            if a["codice"] == b["codice"]:
                raise SystemExit("stesso contesto")
            db.unisci(con, a["codice"], b["codice"], cartella)
            if not args.senza_ia and a["prompt"]:
                _rigenera(con, b["codice"], [{"fonte": "contesto unito", "data": db.adesso(),
                                              "mittente": "", "oggetto": a["titolo"], "testo": a["prompt"]}],
                          ia.config(cartella), cartella)
            print("Unito %s in %s" % (a["codice"], b["codice"]))
        elif args.cmd == "proponi-unioni":
            aperti = db.lista(con, "aperto")
            vista = [{"codice": r["codice"], "cliente": r["cliente"], "titolo": r["titolo"],
                      "sintesi": r["prompt"][:400]} for r in aperti]
            prompt = ("Questi sono contesti di lavoro aperti. Individua i gruppi che riguardano LO STESSO "
                      "argomento (stesso cliente e stesso sviluppo/problema/CR) e andrebbero uniti. Non unire "
                      "argomenti diversi dello stesso cliente. Rispondi SOLO con JSON: "
                      '{"gruppi": [{"codici": ["..",".."], "motivo": ".."}]}\n\n'
                      + json.dumps(vista, ensure_ascii=False, indent=0))
            codici = {r["codice"] for r in aperti}

            def valida(r):
                return [g for g in r["gruppi"] if len(set(g["codici"]) & codici) > 1]
            gruppi = ia.chiedi(prompt, valida, ia.config(cartella)["ia"])
            for g in gruppi:
                print("- %s: %s" % (", ".join(g["codici"]), g.get("motivo", "")))
            print("(%d proposte; per applicarle: task.py unisci <da> <in>)" % len(gruppi))
        elif args.cmd == "lavora":
            c = trova(con, args.rif)
        elif args.cmd == "invia":
            el = {"fonte": "manuale", "rif": "manuale-" + uuid.uuid4().hex, "data": db.adesso(),
                  "data_iso": db.adesso().replace(" ", "T") + ":00", "mittente": ia.utente_di(cartella)["nome"],
                  "email": ia.utente_di(cartella)["email"], "oggetto": args.testo[:120], "testo": args.testo}
            st = raggruppa.elabora(con, [el], ia.config(cartella), cartella=cartella)
            r = con.execute("SELECT c.codice,c.titolo,c.cliente FROM elementi e JOIN contesti c ON c.id=e.contesto_id "
                            "WHERE e.rif=?", (el["rif"],)).fetchone()
            if not r:
                raise SystemExit("L'IA non ha assegnato la richiesta a un contesto: %s" % st)
            c = dict(r)
            print("%s %s (%s): %s" % ("Nuovo contesto" if st["nuovi"] else "Contesto", c["codice"],
                                      c["cliente"] or "cliente da indicare", c["titolo"]))
        elif args.cmd == "clienti":
            for n, v in dispatcher.mappa_clienti(ia.config(cartella), cartella, args.riscopri).items():
                if "errore" in v:
                    print("%-15s -- %s" % (n, v["errore"]))
                else:
                    print("%-15s %-7s %s\n%15s server: %s" % (n, v["avvio"], v["cartella"], "",
                                                             ", ".join(v["server_sap"]) or "nessuno"))
        elif args.cmd == "archivia":
            print("Archiviati %d contesti" % db.archivia(con, oggi, args.giorni, cartella))
        elif args.cmd == "esporta":
            righe = db.lista(con, "tutti")
            cols = ["codice", "cliente", "titolo", "stato", "data_completamento", "creato", "ultima",
                    "n_elementi", "n_allegati", "note", "prompt"]
            with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                w.writeheader()
                w.writerows(righe)
            print("Esportati %d contesti in %s" % (len(righe), args.out))

    if args.cmd == "lavora" or (args.cmd == "invia" and (args.lancia or args.fondo)):
        ris = dispatcher.lavora(c["codice"], richiesta=getattr(args, "richiesta", "") or
                                (args.testo if args.cmd == "invia" else ""), fondo=args.fondo,
                                cliente=getattr(args, "cliente", None), agente=getattr(args, "agente", None),
                                cartella=cartella, dbpath=dbpath)
        print("%s %s: agente %s, sessione %s, cartella %s (avvio %s)" % (
            "Ripreso" if ris["modo"] in ("riprendi", "fondo") else "Avviato", ris["codice"], ris["agente"],
            ris["sessione"] or "-", ris["cartella"], ris["avvio"]))
        if ris.get("risposta") is not None:
            print("\n--- RISPOSTA ---\n" + ris["risposta"])


if __name__ == "__main__":
    main()
