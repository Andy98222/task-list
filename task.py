"""Riga di comando della Task list (per l'utente e per qualsiasi agente IA). Istruzioni: AGENTI.md.

  python task.py lista [--stato aperto|attivo|completato|tutti] [--cliente X] [--cerca testo]
  python task.py mostra <rif>
  python task.py completa <rif> [--note "cosa e' stato fatto"]
  python task.py riapri <rif>
  python task.py nota <rif> "testo" [--sostituisci]
  python task.py decidi <rif> "decisione" [--sostituisci]    resta anche quando l'IA riscrive il prompt
  python task.py avanza <rif> --fase nessuna|analisi|sviluppo|test|quality|auto --motivo "prova" [--fonte sap]
  python task.py verifica <rif> | --tutti            l'agente del cliente legge lo stato in SAP (sola lettura)
  python task.py priorita <rif> alta|media|bassa|auto
  python task.py valuta [<rif>]                       l'IA rilegge i testi: scadenza, urgenza, attesa, fase
  python task.py aggiungi --task "..." [--cliente X] [--prompt "..."]       nuovo contesto
  python task.py aggiungi --a <rif> --testo "..." [--senza-ia]             elemento in un contesto esistente
  python task.py sposta <id elemento> <rif contesto> [--da HH:MM] [--senza-ia]     --da: solo i messaggi da quell'ora
  python task.py unisci <rif da> <rif in> [--senza-ia]
  python task.py proponi-unioni                                          (solo proposta, non scrive)
  python task.py lavora <rif> [--richiesta "..."] [--fondo] [--cliente X] [--agente claude|codex|...]
                                apre (o riprende) l'agente del contesto nella cartella del cliente
  python task.py invia "richiesta" [--lancia | --fondo]
                                il dispatcher: l'IA trova o crea il contesto giusto, poi apre l'agente
  python task.py clienti [--riscopri]                                    memoria degli accessi (accessi.json)
  python task.py quarantena [--rilascia <id> | --elimina <id>]       mail sospette (link disattivati)
  python task.py pulisci [--giorni 60]          ELIMINA i contesti completati da oltre N giorni, senza copia
  python task.py timesheet [--recupera AAAA-MM-GG AAAA-MM-GG]     aggiorna le ore; --recupera: dalle trascrizioni di Claude Code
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

import avanzamento
import db
import dispatcher
import ia
import processi
import raggruppa
import timesheet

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


def stampa_breve(r, vivi):
    print("%s  %-5s %3d%%  %s  %-12s %-10s %2d el. %s%s" % (
        r["codice"], r["priorita"] or "-", r["percentuale"], (r["ultima"] or r["creato"])[:16], r["cliente"][:12],
        vivi.get(r["codice"], r["stato"]), r["n_elementi"], r["titolo"],
        "  [%s]" % r["priorita_motivo"] if r["priorita_motivo"] else ""))


def stampa_tutto(con, c, cartella):
    vivo = processi.stati(cartella).get(c["codice"])
    print("Codice: %s\ncliente: %s\nstato: %s %s%s\ntitolo: %s" % (
        c["codice"], c["cliente"], c["stato"], c["data_completamento"], "(agente %s)" % vivo if vivo else "",
        c["titolo"]))
    x = avanzamento.arricchisci(c)
    print("avanzamento: %d%% (%s, fase conclusa: %s)%s%s%s" % (
        x["percentuale"], x["tipo"], x["fase"], " - " + x["fase_motivo"] if x["fase_motivo"] else "",
        " [%s %s]" % (x["fase_fonte"], x["fase_data"]) if x["fase_fonte"] else "",
        " FISSATA A MANO" if x["fase_manuale"] else ""))
    if x["priorita"]:
        print("priorita': %s%s" % (x["priorita"], " - " + x["priorita_motivo"] if x["priorita_motivo"] else ""))
    if c["decisioni"]:
        print("\n--- DECISIONI (valgono piu' di prompt e note) ---\n%s" % c["decisioni"])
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
    db.applica_segnali(con, cod, t.get("segnali"))


def main(argv=None, cartella=CARTELLA, dbpath=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    dbpath = dbpath or db.percorso(cartella)
    ap = argparse.ArgumentParser(description="Task list")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lista")
    p.add_argument("--stato", default="aperto", choices=["aperto", "attivo", "completato", "tutti"])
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
    p = sub.add_parser("decidi")
    p.add_argument("rif")
    p.add_argument("testo")
    p.add_argument("--sostituisci", action="store_true", help="cancella le decisioni precedenti")
    p = sub.add_parser("avanza")
    p.add_argument("rif")
    p.add_argument("--fase", required=True, choices=list(avanzamento.FASI) + ["auto"])
    p.add_argument("--motivo", default="")
    p.add_argument("--fonte", default="agente", choices=avanzamento.FONTI,
                   help="manuale = decisa dall'utente: l'IA non la cambia finche' non si passa --fase auto")
    p.add_argument("--tipo", choices=avanzamento.TIPI)
    p = sub.add_parser("verifica")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("rif", nargs="?")
    g.add_argument("--tutti", action="store_true")
    p = sub.add_parser("priorita")
    p.add_argument("rif")
    p.add_argument("livello", choices=avanzamento.LIVELLI + ("auto",))
    sub.add_parser("valuta").add_argument("rif", nargs="?")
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
    p.add_argument("--da", help="chat con piu' argomenti: sposta solo i messaggi da quest'ora in poi")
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
    p = sub.add_parser("quarantena")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--rilascia", type=int, metavar="ID", help="non era sospetta: passa al giro normale (IA)")
    g.add_argument("--elimina", type=int, metavar="ID")
    p = sub.add_parser("timesheet")
    p.add_argument("--recupera", nargs=2, metavar=("DAL", "AL"))
    p = sub.add_parser("pulisci")
    p.add_argument("--giorni", type=int, default=60)
    p = sub.add_parser("esporta")
    p.add_argument("--out", default=os.path.join(cartella, "contesti.csv"))
    args = ap.parse_args(argv)
    oggi = dt.date.today().isoformat()

    with db.apri(dbpath) as con:
        if args.cmd == "lista":
            vivi = processi.stati(cartella)
            sel = db.lista(con, args.stato, args.cliente, args.cerca)
            if args.stato == "attivo":
                sel = [r for r in sel if r["codice"] in vivi]
            for r in sorted(sel, key=avanzamento.chiave):
                stampa_breve(r, vivi)
            print("(%d contesti)" % len(sel))
        elif args.cmd == "mostra":
            stampa_tutto(con, trova(con, args.rif), cartella)
        elif args.cmd == "completa":
            c = trova(con, args.rif)
            db.imposta_completato(con, c["codice"], True, oggi)
            if args.note:
                db.aggiungi_nota(con, c["codice"], args.note, oggi=oggi)
            con.commit()
            print("Completato %s il %s: %s" % (c["codice"], oggi, c["titolo"]), flush=True)
            esito = processi.chiudi(c["codice"], cartella)
            if esito:
                print("Agente chiuso." if esito == "chiuso" else
                      "Questa sessione si chiude da sola circa %d secondi dopo la fine della risposta "
                      "(per annullare: task.py riapri %s)." % (processi.ATTESA_S, c["codice"]))
        elif args.cmd == "riapri":
            c = trova(con, args.rif)
            db.imposta_completato(con, c["codice"], False)
            print("Riaperto %s: %s" % (c["codice"], c["titolo"]))
        elif args.cmd == "nota":
            c = trova(con, args.rif)
            c = db.aggiungi_nota(con, c["codice"], args.testo, args.sostituisci, oggi)
            print("Nota salvata su %s:\n%s" % (c["codice"], c["note"]))
        elif args.cmd == "decidi":
            if not args.testo.strip():
                raise SystemExit("serve il testo della decisione")
            c = trova(con, args.rif)
            c = db.aggiungi_decisione(con, c["codice"], args.testo, args.sostituisci, oggi)
            print("Decisioni di %s:\n%s" % (c["codice"], c["decisioni"]))
        elif args.cmd == "avanza":
            c = trova(con, args.rif)
            if args.fase not in ("auto", "nessuna") and not args.motivo:
                raise SystemExit("serve --motivo: la prova che la fase e' conclusa")
            r, scritta = db.imposta_fase(con, c["codice"], args.fase, args.motivo, args.fonte, args.tipo)
            r = avanzamento.arricchisci(r)
            print("%s: %d%% (fase conclusa: %s)" % (r["codice"], r["percentuale"], r["fase"]) if scritta else
                  "Non cambiata: la fase di %s e' fissata a mano su %s (per sbloccarla: --fase auto)"
                  % (r["codice"], r["fase"]))
        elif args.cmd == "priorita":
            c = trova(con, args.rif)
            r = avanzamento.arricchisci(db.imposta_priorita(con, c["codice"], args.livello))
            print("%s: priorita' %s (%s)" % (r["codice"], r["priorita"] or "-", r["priorita_motivo"] or "calcolata"))
        elif args.cmd == "valuta":
            sel = [trova(con, args.rif)] if args.rif else db.lista(con, "aperto")
            for i in range(0, len(sel), 12):
                raggruppa.valuta(con, sel[i:i + 12], ia.config(cartella), cartella=cartella)
            print("Valutati %d contesti: vedi task.py lista" % len(sel))
        elif args.cmd == "verifica":
            da_verificare = [trova(con, args.rif)] if args.rif else sorted(db.lista(con, "aperto"), key=avanzamento.chiave)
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
            eid = args.elemento
            origine = con.execute("SELECT c.codice FROM elementi e JOIN contesti c ON c.id=e.contesto_id WHERE e.id=?",
                                  (eid,)).fetchone()
            if args.da:
                try:
                    eid = db.stacca_messaggi(con, eid, args.da)
                except ValueError as e:
                    raise SystemExit(str(e))
            db.sposta_elemento(con, eid, c["codice"], cartella)
            if not args.senza_ia:
                cfg = ia.config(cartella)
                el = next(e for e in db.elementi(con, c["codice"]) if e["id"] == eid)
                _rigenera(con, c["codice"], [el], cfg, cartella)
                if origine["codice"] != c["codice"]:
                    _rigenera(con, origine["codice"], [dict(el, fonte="messaggi spostati", allegati=[], oggetto=(
                        "Spostati nel contesto %s (%s): qui non servono piu'" % (c["codice"], c["titolo"][:120])))],
                        cfg, cartella)
            print("Elemento %d spostato in %s" % (eid, c["codice"]))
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
        elif args.cmd == "quarantena":
            if args.rilascia or args.elimina:
                e = db.togli_da_quarantena(con, args.rilascia or args.elimina)
                if not e:
                    raise SystemExit("Nessun elemento in quarantena con id %s" % (args.rilascia or args.elimina))
                if args.elimina:
                    print("Eliminato dalla quarantena: %s" % e["oggetto"])
                else:
                    st = raggruppa.elabora(con, [e], ia.config(cartella), cartella=cartella)
                    print("Rilasciato (link sempre disattivati, immagini non recuperate): %s -> %s" % (e["oggetto"], st))
            else:
                q = db.quarantena(con)
                for r in q:
                    print("[%d] %s %s <%s> | %s" % (r["id"], r["data"], r["mittente"], r["email"], r["oggetto"]))
                    for m in r["motivi"]:
                        print("      - %s" % m)
                print("(%d in quarantena; task.py quarantena --rilascia <id> | --elimina <id>)" % len(q))
        elif args.cmd == "timesheet":
            if args.recupera:
                print("Recuperati %d eventi" % timesheet.recupera_eventi(con, *args.recupera, cartella=cartella))
            print("Righe create o aggiornate: %d" % timesheet.sincronizza(con, cartella))
        elif args.cmd == "pulisci":
            print("Eliminati %d contesti" % db.elimina_vecchi(con, oggi, args.giorni, cartella))
        elif args.cmd == "esporta":
            righe = db.lista(con, "tutti")
            cols = ["codice", "cliente", "titolo", "stato", "data_completamento", "creato", "ultima",
                    "priorita", "priorita_motivo", "percentuale", "fase", "fase_motivo", "scadenza",
                    "n_elementi", "n_allegati", "decisioni", "note", "prompt"]
            with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                w.writeheader()
                w.writerows(righe)
            print("Esportati %d contesti in %s" % (len(righe), args.out))

    if args.cmd == "verifica":
        vivi = processi.stati(cartella)
        for c in da_verificare:
            if c["codice"] in vivi:
                print("%s  saltato: agente aperto, la fase la registra lui" % c["codice"], flush=True)
                continue
            try:
                e = dispatcher.verifica(c["codice"], cartella=cartella, dbpath=dbpath)
                print("%s  %s %s: %s" % (c["codice"], {"scritta": "fase", "fissata": "fissata a mano, SAP dice"}.get(
                    e["esito"], e["esito"]), e["fase"], e["motivo"]), flush=True)
            except Exception as e:       # cliente non raggiungibile: la fase resta quella di prima
                print("%s  non verificato: %s" % (c["codice"], str(e)[:300]), flush=True)

    if args.cmd == "lavora" or (args.cmd == "invia" and (args.lancia or args.fondo)):
        ris = dispatcher.lavora(c["codice"], richiesta=getattr(args, "richiesta", "") or
                                (args.testo if args.cmd == "invia" else ""), fondo=args.fondo,
                                cliente=getattr(args, "cliente", None), agente=getattr(args, "agente", None),
                                cartella=cartella, dbpath=dbpath)
        print("%s %s: agente %s, sessione %s, cartella %s (avvio %s)" % (
            "Ripreso" if ris["modo"] in ("riprendi", "fondo") else "Avviato", ris["codice"], ris["agente"],
            ris["sessione"] or "-", ris["cartella"], ris["avvio"]))
        for s in ris["skill_mancanti"]:
            print("Skill da installare in Claude Code: " + s)
        if ris.get("risposta") is not None:
            print("\n--- RISPOSTA ---\n" + ris["risposta"])


if __name__ == "__main__":
    main()
