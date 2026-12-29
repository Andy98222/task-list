"""Riga di comando di Slopper (per l'utente e per qualsiasi agente IA). Istruzioni: AGENTI.md.

  python task.py lista [--stato aperto|attivo|completato|tutti] [--cliente X] [--cerca testo]
  python task.py mostra <rif>
  python task.py completa <rif> [--note "cosa e' stato fatto"]
  python task.py riapri <rif>
  python task.py nota <rif> "testo" [--sostituisci]
  python task.py decidi <rif> "decisione" [--sostituisci]    resta anche quando l'IA riscrive il prompt
  python task.py stato <rif> "com'e' la situazione adesso"      sostituisce il precedente; vale piu' di prompt e note vecchie
  python task.py avanza <rif> --fase <fase>|nessuna|auto --motivo "prova" [--fonte sap] [--attesa "chi deve provare"]
                                le fasi dipendono dal tipo del task: vedi task.py tipi
  python task.py tipo <rif> sviluppo|analisi|trasporto|promemoria        cambia il tipo (e le fasi)
  python task.py tipi                                                    tipi e fasi disponibili
  python task.py nato-da <rif> <rif padre>|nessuno                       collega il task a quello da cui e' nato
  python task.py verifica <rif> | --tutti            l'agente del cliente legge lo stato in SAP (sola lettura)
  python task.py priorita <rif> alta|media|bassa|auto
  python task.py valuta [<rif>]                       l'IA rilegge i testi: scadenza, urgenza, attesa, fase
  python task.py aggiungi --task "..." [--cliente X] [--prompt "..."] [--tipo T] [--priorita alta|media|bassa]
                          [--nato-da <rif>]                                 nuovo contesto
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
import atexit
import csv
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import uuid

import aggiorna
import attachments
import avanzamento
import db
import dispatcher
import ia
import organizza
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


def _tipo(con, testo):
    """Nome o id di un tipo -> id; se non esiste elenca quelli disponibili."""
    tipi = db.regole(con)["tipi"]
    k = avanzamento.cerca(tipi, testo)
    if not k:
        raise SystemExit("Tipo non valido: %s. Disponibili: %s" % (testo, ", ".join(t["id"] for t in tipi)))
    return k


def _percento(p):
    return "  - " if p is None else "%3d%%" % p


def stampa_breve(r, vivi):
    print("%s  %-5s %s  %s  %-12s %-10s %2d el. %s%s" % (
        r["codice"], r["priorita"] or "-", _percento(r["percentuale"]), (r["ultima"] or r["creato"])[:16], r["cliente"][:12],
        vivi.get(r["codice"], r["stato"]), r["n_elementi"], r["titolo"],
        "  [%s]" % r["priorita_motivo"] if r["priorita_motivo"] else ""))


def stampa_tutto(con, c, cartella):
    vivo = processi.stati(cartella).get(c["codice"])
    print("Codice: %s\ncliente: %s\nstato: %s %s%s\ntitolo: %s" % (
        c["codice"], c["cliente"], c["stato"], c["data_completamento"], "(agente %s)" % vivo if vivo else "",
        c["titolo"]))
    x = avanzamento.arricchisci(con.execute("SELECT * FROM contesti WHERE codice=?", (c["codice"],)).fetchone(), regole=db.regole(con))
    if x["percentuale"] is None:
        print("avanzamento: %s (%s: aperto o fatto)" % (x["stato"], x["tipo"]))
    else:
        print("avanzamento: %d%% (%s, fase conclusa: %s)%s%s%s" % (
            x["percentuale"], x["tipo"], x["fase"], " - " + x["fase_motivo"] if x["fase_motivo"] else "",
            " [%s %s]" % (x["fase_fonte"], x["fase_data"]) if x["fase_fonte"] else "",
            " FISSATA A MANO" if x["fase_manuale"] else ""))
    if x["in_attesa_di"]:
        print("in attesa di: %s" % x["in_attesa_di"])
    if x["priorita"]:
        print("priorita': %s%s" % (x["priorita"], " - " + x["priorita_motivo"] if x["priorita_motivo"] else ""))
    for riga in dispatcher.righe_collegati(db.parenti(con, c["codice"])):
        print(riga[0].lower() + riga[1:])
    print("\n--- STATO ATTUALE%s ---\n%s" % (
        " (%s; vale piu' di prompt e note precedenti)" % c["stato_attuale_data"] if c["stato_attuale"] else "",
        c["stato_attuale"] or '(non scritto: task.py stato %s "...")' % c["codice"]))
    if c["decisioni"]:
        print("\n--- DECISIONI (valgono piu' di prompt e note) ---\n%s" % c["decisioni"])
    print("\n--- PROMPT ---\n%s" % (c["prompt"] or "(assente)"))
    print("\n--- NOTE ---\n%s" % (c["note"] or "(nessuna)"))
    print("\n--- ELEMENTI ---")
    for e in db.elementi(con, c["codice"]):
        print("[%d] %s %-7s %s | %s" % (e["id"], e["data"], e["fonte"], e["mittente"], e["oggetto"]))
        for a in e["allegati"]:
            print("      allegato: %s" % os.path.join(cartella, a["file"]))


def _rigenera(con, cod, elementi_nuovi, cfg, cartella):
    """Riscrive il prompt del contesto integrando gli elementi indicati."""
    c = dict(db.contesto(con, cod))
    t = raggruppa.riscrivi({cod: elementi_nuovi}, {cod: c}, cfg["ia"], cartella=cartella)[cod]
    db.aggiorna_contesto(con, cod, prompt=t["prompt"], titolo=t["titolo"] or c["titolo"],
                         cliente=c["cliente"] or t["cliente"])
    db.applica_segnali(con, cod, t.get("segnali"))


def _rileggi(con, c, cartella):
    cfg = ia.config(cartella)
    with aggiorna._turno(cartella, 60) as mio:       # Teams usa un solo profilo: non insieme al giro
        if not mio:
            raise SystemExit("un giro e' in corso: riprova fra poco")
        nuovi = attachments.reread(con, c["codice"], cfg, cartella)
    if not nuovi:
        print("Nessun file nuovo per %s" % c["codice"])
        return
    con.commit()                                     # i file restano anche se l'IA non risponde
    for e, nomi in nuovi:
        print("Elemento %d: %s" % (e["id"], ", ".join(nomi)))
    ids = {e["id"] for e, _ in nuovi}
    _rigenera(con, c["codice"], [e for e in db.elementi(con, c["codice"]) if e["id"] in ids], cfg, cartella)
    print("Prompt aggiornato.")


def _organizza(args, cartella, dbpath):
    try:
        if args.cosa == "verifica":              # dura minuti: niente archivio aperto
            if not args.cliente:
                raise SystemExit("serve --cliente")
            return print(organizza.verifica(args.mese, args.cliente, args.domanda, cartella, dbpath))
        if args.cosa == "apri":
            r = organizza.apri(args.mese, args.domanda, cartella, dbpath)
            return print("Agente già aperto" if r.get("gia_aperto") else "Agente avviato: " + r["codice"])
        with db.apri(dbpath) as con:
            if args.cosa == "mostra":
                print(organizza.mostra(con, args.mese, cartella))
            elif args.cosa == "azzera":
                r = organizza.azzera(con, args.mese, args.prova)
                print("%s: %d righe, %g ore" % ("PROVA, niente è stato scritto" if args.prova else "Mese azzerato", r["righe"], r["ore"]))
                for x in r["inviate"]:
                    print("  resta in SAP: %(giorno)s %(cliente)s %(commessa)s %(ore)g ore" % x)
            elif args.cosa == "annulla":
                r = organizza.annulla(con, args.mese, cartella)
                print("Righe rimesse com'erano: %d; lasciate perché cambiate dopo: %d" % (r["annullate"], r["lasciate"]))
            else:
                if not args.file:
                    raise SystemExit("serve --file con l'elenco JSON delle modifiche")
                with open(args.file, encoding="utf-8-sig") as f:
                    r = organizza.applica(con, args.mese, json.load(f), cartella, args.prova, args.forza)
                print("PROVA, niente è stato scritto" if args.prova else "Modifiche scritte")
                for g, (prima, dopo) in r["giorni"].items():
                    print("  %s  %g -> %g ore" % (g, prima, dopo))
                print("Totale del mese: %g -> %g ore" % (r["prima"], r["dopo"]))
    except (ValueError, LookupError, OSError) as e:
        raise SystemExit("Errore: %s" % e)


def _copie(files, cfg):
    """Copie temporanee dei file da allegare: l'archivio sposta quello che riceve e l'originale deve restare dov'e'."""
    try:
        for f in files:
            attachments.check_own_file(f, cfg)
    except ValueError as e:
        raise SystemExit(str(e))
    tmp = tempfile.mkdtemp(prefix="taskfile_")
    atexit.register(shutil.rmtree, tmp, True)
    return [shutil.copy2(f, os.path.join(tmp, os.path.basename(f))) for f in files]


def main(argv=None, cartella=CARTELLA, dbpath=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    dbpath = dbpath or db.percorso(cartella)
    ap = argparse.ArgumentParser(description="Slopper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lista")
    p.add_argument("--stato", default="aperto", choices=["aperto", "attivo", "completato", "tutti"])
    p.add_argument("--cliente")
    p.add_argument("--cerca")
    sub.add_parser("mostra").add_argument("rif")
    sub.add_parser("rileggi", help="riscarica i file dei messaggi del task che mancano").add_argument("rif")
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
    p.add_argument("--fase", help="fase conclusa, secondo il tipo del task (vedi: tipi); oppure nessuna, auto")
    p.add_argument("--motivo", default="", help="la prova che la fase e' conclusa")
    p.add_argument("--attesa", metavar="CHI", help='chi deve ancora provare o rispondere: finche\' c\'e\' il task non arriva al 100%%; "" = nessuno')
    p.add_argument("--fonte", default="agente", choices=avanzamento.FONTI,
                   help="manuale = decisa dall'utente: l'IA non la cambia finche' non si passa --fase auto")
    p.add_argument("--tipo", help="cambia anche il tipo del task")
    p = sub.add_parser("stato", help="riassunto dello stato attuale: sostituisce il precedente")
    p.add_argument("rif")
    p.add_argument("testo", help="poche righe: com'e' la situazione adesso e che cosa resta da fare")
    p = sub.add_parser("tipo", help="cambia il tipo del task, quindi le sue fasi")
    p.add_argument("rif")
    p.add_argument("tipo", help="sviluppo, analisi, trasporto, promemoria o un altro tipo configurato")
    sub.add_parser("tipi", help="elenca tipi e fasi")
    p = sub.add_parser("nato-da", help="collega un task a quello da cui e' nato")
    p.add_argument("rif")
    p.add_argument("padre", help="codice o parole del task padre; nessuno = scollega")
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
    p.add_argument("--tipo", help="tipo del nuovo task (predefinito: sviluppo)")
    p.add_argument("--priorita", choices=avanzamento.LIVELLI)
    p.add_argument("--nato-da", metavar="RIF", help="task padre")
    p.add_argument("--allegato", action="append", default=[], metavar="FILE", help="file da allegare al testo (anche HTML); si puo' ripetere")
    p.add_argument("--senza-ia", action="store_true")
    sub.add_parser("rimuovi", help="toglie un elemento aggiunto a mano, con i suoi file").add_argument("elemento", type=int)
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
    p = sub.add_parser("organizza", help="ore del timesheet interno: usato dall'agente di «Organizza ore con IA»")
    p.add_argument("cosa", choices=["mostra", "applica", "azzera", "annulla", "verifica", "apri"])
    p.add_argument("mese", help="AAAA-MM")
    p.add_argument("--file", help="applica: JSON con le modifiche")
    p.add_argument("--prova", action="store_true", help="applica e azzera: controlla senza scrivere")
    p.add_argument("--forza", action="store_true", help="applica: ammette straordinari, festivi e giorni gia' inviati")
    p.add_argument("--cliente", help="verifica: cliente da interrogare in sola lettura")
    p.add_argument("--domanda", default="")
    p = sub.add_parser("pulisci")
    p.add_argument("--giorni", type=int, default=60)
    p = sub.add_parser("esporta")
    p.add_argument("--out", default=os.path.join(cartella, "contesti.csv"))
    args = ap.parse_args(argv)
    oggi = dt.date.today().isoformat()
    if args.cmd == "organizza":
        return _organizza(args, cartella, dbpath)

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
        elif args.cmd == "rileggi":
            _rileggi(con, trova(con, args.rif), cartella)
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
                      "(per annullare: task.py riapri %s)." % (processi.attesa(cartella) or 0, c["codice"]))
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
            if args.fase is None and args.attesa is None and not args.tipo:
                raise SystemExit("serve --fase, --attesa o --tipo")
            if args.fase not in (None, "auto", "nessuna") and not args.motivo:
                raise SystemExit("serve --motivo: la prova che la fase e' conclusa")
            r, scritta = db.contesto(con, c["codice"]), True
            if args.tipo:
                r = db.imposta_tipo(con, c["codice"], _tipo(con, args.tipo))
            if args.attesa is not None:
                r = db.aggiorna_contesto(con, c["codice"], in_attesa_di=" ".join(args.attesa.split())[:200])
            if args.fase is not None:
                fase = avanzamento.cerca(avanzamento.fasi_di(r["tipo"], db.regole(con)), args.fase) or args.fase
                try:
                    r, scritta = db.imposta_fase(con, c["codice"], fase, args.motivo, args.fonte)
                except ValueError as e:
                    raise SystemExit(str(e))
            r = avanzamento.arricchisci(r, regole=db.regole(con))
            print("%s: %s (fase conclusa: %s)%s" % (r["codice"], _percento(r["percentuale"]).strip(), r["fase"],
                                                   ", in attesa di " + r["in_attesa_di"] if r["in_attesa_di"] else "") if scritta else
                  "Non cambiata: la fase di %s e' fissata a mano su %s (per sbloccarla: --fase auto)"
                  % (r["codice"], r["fase"]))
        elif args.cmd == "stato":
            c = trova(con, args.rif)
            try:
                c = db.imposta_stato_attuale(con, c["codice"], args.testo)
            except ValueError as e:
                raise SystemExit(str(e))
            print("Stato attuale di %s (%s):\n%s" % (c["codice"], c["stato_attuale_data"], c["stato_attuale"]))
        elif args.cmd == "tipo":
            c = trova(con, args.rif)
            r = avanzamento.arricchisci(db.imposta_tipo(con, c["codice"], _tipo(con, args.tipo)), regole=db.regole(con))
            print("%s: tipo %s, %s" % (r["codice"], r["tipo"], "aperto o fatto" if r["percentuale"] is None else
                                       "%d%% (fase conclusa: %s)" % (r["percentuale"], r["fase"])))
        elif args.cmd == "tipi":
            for t in db.regole(con)["tipi"]:
                print("%s (%s)%s" % (t["id"], t["nome"], "" if t["fasi"] else ": senza fasi, aperto o fatto"))
                for f in t["fasi"]:
                    print("  %-12s %3d%%  %s%s" % (f["id"], f["percento"], f["prova"] or f["nome"],
                                                   " [attende la prova di qualcuno]" if f["attende_prova"] else ""))
        elif args.cmd == "nato-da":
            c = trova(con, args.rif)
            p = None if args.padre.strip().lower() == "nessuno" else trova(con, args.padre)
            try:
                db.imposta_padre(con, c["codice"], p["codice"] if p else "")
            except ValueError as e:
                raise SystemExit(str(e))
            print("%s nato da %s: %s" % (c["codice"], p["codice"], p["titolo"]) if p else "%s scollegato" % c["codice"])
        elif args.cmd == "priorita":
            c = trova(con, args.rif)
            r = avanzamento.arricchisci(db.imposta_priorita(con, c["codice"], args.livello), regole=db.regole(con))
            print("%s: priorita' %s (%s)" % (r["codice"], r["priorita"] or "-", r["priorita_motivo"] or "calcolata"))
        elif args.cmd == "valuta":
            sel = [trova(con, args.rif)] if args.rif else db.lista(con, "aperto")
            for i in range(0, len(sel), 12):
                raggruppa.valuta(con, sel[i:i + 12], ia.config(cartella), cartella=cartella)
            print("Valutati %d contesti: vedi task.py lista" % len(sel))
        elif args.cmd == "verifica":
            reg = db.regole(con)
            da_verificare = [trova(con, args.rif)] if args.rif else sorted(
                (r for r in db.lista(con, "aperto") if avanzamento.fasi_di(r["tipo"], reg)), key=avanzamento.chiave)
        elif args.cmd == "aggiungi":
            el = {"fonte": "manuale", "rif": "manuale-" + uuid.uuid4().hex, "data": db.adesso(),
                  "mittente": args.mittente or ia.utente_di(cartella)["nome"], "oggetto": args.oggetto or (args.task or args.testo or ", ".join(map(os.path.basename, args.allegato)))[:120],
                  "testo": args.testo or args.prompt or args.task or ""}
            if args.a and (args.tipo or args.priorita or args.nato_da):
                raise SystemExit("--tipo, --priorita e --nato-da valgono per un contesto nuovo; per uno esistente usa i "
                                 "comandi tipo, priorita e nato-da")
            if not args.a and not args.task:
                raise SystemExit("serve --task (nuovo contesto) oppure --a <rif> (contesto esistente)")
            el["allegati"] = _copie(args.allegato, ia.config(cartella)) if args.allegato else []
            if args.a:
                c = trova(con, args.a)
                db.aggiungi_elemento(con, c["codice"], el, cartella)
                if c["stato"] == "completato":
                    db.imposta_completato(con, c["codice"], False)
                if not args.senza_ia:
                    _rigenera(con, c["codice"], [el], ia.config(cartella), cartella)
                print("Aggiunto a %s: %s" % (c["codice"], c["titolo"]))
            else:
                tipo = _tipo(con, args.tipo) if args.tipo else ""
                padre = trova(con, args.nato_da)["codice"] if args.nato_da else ""
                c = db.nuovo_contesto(con, el["rif"], args.cliente, args.task[:300], args.prompt or args.task)
                db.aggiungi_elemento(con, c["codice"], el, cartella)
                if tipo:
                    db.imposta_tipo(con, c["codice"], tipo)
                if args.priorita:
                    db.imposta_priorita(con, c["codice"], args.priorita)
                if padre:
                    db.imposta_padre(con, c["codice"], padre)
                print("Aggiunto %s: %s" % (c["codice"], c["titolo"]))
        elif args.cmd == "rimuovi":
            try:
                print("Rimosso l'elemento %d: %s" % (args.elemento, db.rimuovi_elemento(con, args.elemento, cartella)))
            except ValueError as e:
                raise SystemExit(str(e))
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
                    "n_elementi", "n_allegati", "decisioni", "note", "prompt", "tipo", "padre", "stato_attuale", "stato_attuale_data"]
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
