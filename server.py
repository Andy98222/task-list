"""Server locale per le pagine di Slopper: http://127.0.0.1:8765/ (la porta e' in config.json > porta).

Risponde solo a questo PC e solo alle proprie pagine: un sito aperto nel browser non puo' ne' leggere ne' scrivere. Le
scritture che cambiano comandi, regole e pianificazione chiedono anche il token che sta nella pagina Impostazioni."""
import datetime as dt
import hmac
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import aggiorna
import attachments
import avanzamento
import db
import dispatcher
import fonti
import ia
import impostazioni
import invio
import organizza
import processi
import statistiche
import timesheet

CARTELLA = os.path.dirname(os.path.abspath(__file__))
PORTA = impostazioni.PORTA               # predefinita
PAGINE = {(): "index.html", ("index.html",): "index.html", ("timesheet",): "timesheet.html", ("statistiche",): "statistiche.html",
          ("impostazioni",): "impostazioni.html"}
RISORSE = {"stile.css": "text/css; charset=utf-8", "comune.js": "text/javascript; charset=utf-8"}
PROTETTE = ("/api/impostazioni", "/api/regole", "/api/pianificazione", "/api/accesso-teams", "/api/invio/ore", "/api/invio/spese")
MAX_CORPO = 5_000_000


class Rifiutata(Exception):
    """Richiesta non partita dalle pagine di Slopper."""


def porta(cartella=CARTELLA):
    try:
        p = ia.config(cartella).get("porta", PORTA)
    except (OSError, ValueError):
        return PORTA
    return p if isinstance(p, int) and not isinstance(p, bool) and 1024 <= p <= 65535 else PORTA


def _versione():
    """Impronta dei file .py: cambia quando l'app viene aggiornata."""
    return str(max(os.stat(os.path.join(CARTELLA, f)).st_mtime_ns for f in os.listdir(CARTELLA) if f.endswith(".py")))


VERSIONE = _versione()       # letta all'avvio: e' quella del codice in esecuzione


# un report HTML allegato da task.py: i suoi script girano, ma senza rete e senza i permessi delle pagine di Slopper
CSP_REPORT = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
              "frame-ancestors 'none'")


def pagina(cartella, nome="index.html", token=""):
    """La pagina con il tema predefinito dell'utente (config.json > utente.tema: scuro, chiaro, sistema)."""
    try:
        tema = ia.utente_di(cartella).get("tema")
    except ValueError:       # config.json non leggibile: la pagina si apre lo stesso
        tema = None
    with open(os.path.join(CARTELLA, "web", nome), "rb") as f:
        return f.read().replace(b"{tema}", (tema if tema in ("scuro", "chiaro", "sistema") else "sistema").encode()) \
            .replace(b"{token}", token.encode())


def _avvia_giro():
    """Lo stesso giro dell'attivita' pianificata, in un processo a parte."""
    return subprocess.Popen([sys.executable, os.path.join(CARTELLA, "aggiorna.py")], cwd=CARTELLA,
                            creationflags=ia.NO_WINDOW)


def _accedi_teams(account=""):
    """Edge visibile sul profilo di Slopper: l'accesso lo completa l'utente."""
    node = shutil.which("node")
    if not node:
        raise ValueError("manca Node.js: rilancia l'installazione")
    return subprocess.Popen([node, os.path.join(CARTELLA, "teams.js"), "login"] + (["--account", account] if account else []),
                            cwd=CARTELLA, creationflags=ia.NO_WINDOW)


def crea_server(dbpath=None, porta=PORTA, cartella=CARTELLA, avvia_giro=_avvia_giro, pianificazione=None, manda=invio.esegui,
                organizza_ore=organizza.apri, accedi_teams=_accedi_teams):
    """pianificazione: (leggi, imposta) dell'attivita' di Windows; i test ne passano una finta, come `manda` che scrive in SAP
    e `organizza_ore` che apre l'agente del timesheet."""
    leggi_pian, imposta_pian = pianificazione or (impostazioni.leggi_pianificazione, impostazioni.imposta_pianificazione)
    un_invio = threading.Lock()
    # nuovi a ogni avvio; la pagina Timesheet ha il suo, che vale solo per l'invio
    gettoni = {p: secrets.token_urlsafe(32) for p in ("impostazioni.html", "timesheet.html")}
    dbpath = dbpath or db.percorso(cartella)
    radice_all = os.path.realpath(os.path.join(cartella, "allegati"))

    avviato, accesso, uno_alla_volta = [], [], threading.Lock()

    def stato_giro():
        s = aggiorna.stato_giro(cartella)
        # appena avviato il processo non ha ancora preso il turno: conta anche se e' vivo
        return dict(s, in_corso=s["in_corso"] or bool(avviato and avviato[-1].poll() is None))

    def stato_accesso():
        """esito: None finche' non e' finito, poi True o False."""
        codice = accesso[-1].poll() if accesso else None
        return {"in_corso": bool(accesso) and codice is None, "esito": None if codice is None else codice == 0,
                "account": fonti.accounts(ia.config(cartella))}

    class H(BaseHTTPRequestHandler):
        def _invia(self, codice, b, tipo, scarica=False, csp="frame-ancestors 'none'"):
            self.send_response(codice)
            self.send_header("Content-Type", tipo)
            if scarica:
                self.send_header("Content-Disposition", "attachment")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(b)

        def _json(self, codice, dati):
            self._invia(codice, json.dumps(dati, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

        def _controlla(self, scrive=False):
            """Host: un altro nome che porta a 127.0.0.1 non basta. Origin: chi scrive deve essere una nostra pagina."""
            nostri = ["%s:%d" % (h, self.server.server_address[1]) for h in ("127.0.0.1", "localhost")]
            if self.headers.get("Host", "").lower() not in nostri:
                raise Rifiutata("richiesta non ammessa: indirizzo diverso da 127.0.0.1")
            if not scrive:
                return
            origine = self.headers.get("Origin")
            protetta = urllib.parse.urlparse(self.path).path in PROTETTE
            if (origine is None and protetta) or (origine is not None and origine.lower() not in ["http://" + h for h in nostri]):
                raise Rifiutata("richiesta non ammessa: non arriva dalle pagine di Slopper")
            if protetta:
                gettone = gettoni["timesheet.html" if urllib.parse.urlparse(self.path).path.startswith("/api/invio/") else "impostazioni.html"]
                if self.headers.get_content_type() != "application/json":
                    raise Rifiutata("richiesta non ammessa: formato diverso da JSON")
                if not hmac.compare_digest(self.headers.get("X-Token", "").encode("utf-8", "replace"), gettone.encode()):
                    raise Rifiutata("pagina non più valida (il server è stato riavviato): ricaricala e ripeti le modifiche")

        def _corpo(self):
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= MAX_CORPO:
                raise ValueError("richiesta troppo grande")
            corpo = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(corpo, dict):
                raise ValueError("richiesta non valida")
            return corpo

        def _scarta_corpo(self):
            """Con dati non letti Windows puo' interrompere la connessione prima che il rifiuto arrivi."""
            self.close_connection = True
            try:
                self.connection.settimeout(2)
                self.rfile.read(max(0, min(int(self.headers.get("Content-Length", 0)), MAX_CORPO)))
            except (OSError, ValueError):
                pass

        def do_GET(self):
            try:
                self._controlla()
            except Rifiutata as e:
                return self._json(403, {"errore": str(e)})
            u = urllib.parse.urlparse(self.path)
            parti = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
            try:
                if tuple(parti) in PAGINE:
                    nome = PAGINE[tuple(parti)]
                    return self._invia(200, pagina(cartella, nome, gettoni.get(nome, "")), "text/html; charset=utf-8")
                if len(parti) == 2 and parti[0] == "web" and parti[1] in RISORSE:
                    with open(os.path.join(CARTELLA, "web", parti[1]), "rb") as f:
                        return self._invia(200, f.read(), RISORSE[parti[1]])
                if parti == ["api", "impostazioni"]:
                    return self._json(200, impostazioni.leggi(cartella))
                if parti == ["api", "regole"]:
                    with db.apri(dbpath) as con:
                        return self._json(200, self._regole(con))
                if parti == ["api", "pianificazione"]:
                    return self._json(200, leggi_pian())
                if parti == ["api", "accesso-teams"]:
                    return self._json(200, stato_accesso())
                if parti == ["api", "timesheet"]:
                    m = urllib.parse.parse_qs(u.query).get("mese", [dt.date.today().strftime("%Y-%m")])[0]
                    with db.apri(dbpath) as con:
                        return self._json(200, timesheet.mese(con, m, cartella))
                if parti[:2] == ["api", "invio"] and len(parti) == 3:
                    return self._anteprima(parti[2], urllib.parse.parse_qs(u.query))
                if parti == ["api", "statistiche"]:
                    return self._statistiche(urllib.parse.parse_qs(u.query))
                if parti == ["api", "quarantena"]:
                    with db.apri(dbpath) as con:
                        return self._json(200, db.quarantena(con))
                if parti == ["api", "contesti"]:
                    with db.apri(dbpath) as con:
                        righe = db.lista(con, "tutti")
                    vivi = processi.stati(cartella)
                    return self._json(200, [dict(r, agente=vivi.get(r["codice"], "")) for r in righe])
                if parti == ["api", "versione"]:
                    return self._json(200, {"versione": VERSIONE, "pid": os.getpid()})
                if parti == ["api", "aggiorna"]:
                    return self._json(200, stato_giro())
                if parti == ["api", "agenti"]:
                    return self._json(200, processi.stati(cartella))
                if len(parti) == 3 and parti[:2] == ["api", "contesti"]:
                    with db.apri(dbpath) as con:
                        c = db.contesto(con, parti[2])
                        if not c:
                            return self._json(404, {"errore": "contesto non trovato"})
                        return self._json(200, dict(c, elementi=db.elementi(con, parti[2]), parenti=db.parenti(con, parti[2])))
                if parti and parti[0] == "allegati":
                    p = os.path.realpath(os.path.join(cartella, *parti))
                    if not p.startswith(radice_all + os.sep) or not os.path.isfile(p):
                        return self._json(404, {"errore": "file non trovato"})
                    if attachments.is_html(p):
                        with db.apri(dbpath) as con:
                            nostro = db.allegato_manuale(con, "/".join(parti))
                        if nostro:
                            with open(p, "rb") as f:
                                return self._invia(200, f.read(), "text/html; charset=utf-8", csp=CSP_REPORT)
                    with open(p, "rb") as f:
                        return self._invia(200, f.read(), mimetypes.guess_type(p)[0] or "application/octet-stream", not attachments.opens_in_browser(p))
                self._json(404, {"errore": "non trovato"})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def do_POST(self):
            try:
                self._controlla(scrive=True)
            except Rifiutata as e:
                self._scarta_corpo()
                return self._json(403, {"errore": str(e)})
            if urllib.parse.urlparse(self.path).path in PROTETTE:
                return self._protette(urllib.parse.urlparse(self.path).path.rsplit("/", 1)[1])
            if urllib.parse.urlparse(self.path).path == "/api/aggiorna":
                try:
                    with uno_alla_volta:
                        if stato_accesso()["in_corso"]:
                            raise RuntimeError("prima completa l'accesso a Teams nella finestra di Edge")
                        if not stato_giro()["in_corso"]:
                            avviato[:] = [avvia_giro()]
                    return self._json(200, stato_giro())
                except Exception as e:
                    return self._json(500, {"errore": str(e)})
            if urllib.parse.urlparse(self.path).path.startswith("/api/timesheet/"):
                return self._timesheet(urllib.parse.urlparse(self.path).path.rsplit("/", 1)[1])
            if urllib.parse.urlparse(self.path).path == "/api/lavora":
                try:
                    body = self._corpo()
                    ris = dispatcher.lavora(str(body["codice"]), richiesta=str(body.get("richiesta") or ""),
                                            cliente=body.get("cliente") or None, cartella=cartella, dbpath=dbpath)
                    return self._json(200, ris)
                except LookupError as e:
                    return self._json(409, {"errore": str(e)})
                except Exception as e:
                    return self._json(500, {"errore": str(e)})
            if urllib.parse.urlparse(self.path).path != "/api/contesti":
                return self._json(404, {"errore": "non trovato"})
            try:
                body = self._corpo()
                cod = str(body["codice"])
                with db.apri(dbpath) as con:
                    if not db.contesto(con, cod):
                        return self._json(404, {"errore": "contesto non trovato"})
                    if body.get("completato") is not None:
                        db.imposta_completato(con, cod, bool(body["completato"]), dt.date.today().isoformat())
                    if body.get("note") is not None:
                        db.aggiorna_contesto(con, cod, note=str(body["note"]))
                    if body.get("tipo"):
                        db.imposta_tipo(con, cod, str(body["tipo"]))
                    if body.get("stato_attuale") is not None:
                        if str(body["stato_attuale"]).strip():
                            db.imposta_stato_attuale(con, cod, body["stato_attuale"])
                        else:
                            db.aggiorna_contesto(con, cod, stato_attuale="", stato_attuale_data="")
                    if body.get("in_attesa_di") is not None:
                        db.aggiorna_contesto(con, cod, in_attesa_di=" ".join(str(body["in_attesa_di"]).split())[:200])
                    if body.get("padre") is not None:
                        padre = str(body["padre"]).strip()
                        if padre and not db.contesto(con, padre):
                            raise ValueError("task non trovato: %s" % padre)
                        db.imposta_padre(con, cod, padre)
                    if body.get("fase"):
                        db.imposta_fase(con, cod, str(body["fase"]), "impostata dalla pagina", "manuale")
                    if body.get("priorita"):
                        db.imposta_priorita(con, cod, str(body["priorita"]))
                    r = [x for x in db.lista(con, "tutti") if x["codice"] == cod][0]
                if body.get("completato"):
                    r["chiusura"] = processi.chiudi(cod, cartella)
                self._json(200, dict(r, agente=processi.stati(cartella).get(cod, "")))
            except KeyError:
                self._json(400, {"errore": "codice mancante"})
            except ValueError as e:
                self._json(400, {"errore": str(e)})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def _regole(self, con):
            return {"regole": db.regole(con), "predefinite": avanzamento.REGOLE, "versione": db.versione_regole(con),
                    "usi": db.usi_regole(con), "fissi": list(avanzamento.TIPI_IA)}

        def _protette(self, cosa):
            """Impostazioni, tipi e fasi, pianificazione: gia' passate da _controlla."""
            try:
                body = self._corpo()
                if cosa == "impostazioni":
                    if not isinstance(body.get("modifiche"), list) or any(not isinstance(m, dict) for m in body["modifiche"]):
                        raise ValueError("elenco delle modifiche mancante")
                    ris = impostazioni.salva(cartella, body["modifiche"], str(body.get("versione") or ""))
                    return self._json(200, dict(impostazioni.leggi(cartella), salvato=ris))
                if cosa in ("ore", "spese"):
                    return self._json(200, self._manda(cosa, body))
                if cosa == "regole":
                    with db.apri(dbpath) as con:
                        prima = json.dumps(db.regole(con), ensure_ascii=False, indent=1).encode("utf-8")
                        db.salva_regole(con, body.get("regole"), str(body.get("versione") or ""), body.get("sostituzioni"))
                        copia = impostazioni.copia_prima(cartella, "regole", prima)
                        ris = self._regole(con)
                    return self._json(200, dict(ris, salvato={"copia": copia}))
                if cosa == "accesso-teams":
                    account = str(body.get("account") or "").lower()
                    if account not in fonti.accounts(ia.config(cartella)):
                        raise ValueError("account non presente nelle impostazioni")
                    with uno_alla_volta:
                        if stato_giro()["in_corso"]:
                            raise ValueError("lettura in corso: riprova quando è finita")
                        if not stato_accesso()["in_corso"]:
                            accesso[:] = [accedi_teams(account)]
                    return self._json(200, stato_accesso())
                imposta_pian(body.get("minuti"))
                return self._json(200, leggi_pian())
            except db.InUso as e:
                self._json(409, {"errore": str(e), "usi": e.usi})
            except db.Conflitto as e:
                self._json(409, {"errore": str(e), "conflitto": True})
            except impostazioni.NonValido as e:
                self._json(400, {"errore": "ci sono valori da correggere, non ho salvato nulla", "errori": e.errori})
            except ValueError as e:
                self._json(400, {"errore": str(e)})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def _statistiche(self, q):
            avviso = ""
            try:
                with db.apri(dbpath) as con:
                    statistiche.sincronizza(con, cartella)
            except Exception as e:           # i dati gia' raccolti si vedono lo stesso
                avviso = "token non aggiornati: %s" % e
            try:
                with db.apri(dbpath) as con:
                    r = statistiche.calcola(con, *(q.get(k, [""])[0] for k in ("dal", "al", "cliente")))
            except ValueError as e:
                return self._json(400, {"errore": str(e)})
            self._json(200, dict(r, avviso=avviso))

        def _anteprima(self, cosa, q):
            """Cosa partirebbe: la pagina lo mostra prima dell'invio."""
            try:
                cfg = ia.config(cartella)
                with db.apri(dbpath) as con:
                    if cosa == "ore":
                        ris = invio.prepara_ore(con, q.get("giorno", [""])[0], cfg)
                    elif cosa == "spese":
                        ris = invio.prepara_spese(con, q.get("mese", [""])[0], cfg)
                    else:
                        return self._json(404, {"errore": "non trovato"})
                c = cfg.get("invio") or {}
                self._json(200, dict(ris, salva=invio.salva_da_solo(cosa, cfg), connessione=c.get("connessione") or ""))
            except ValueError as e:
                self._json(400, {"errore": str(e)})

        def _manda(self, cosa, body):
            if not un_invio.acquire(blocking=False):
                raise ValueError("un altro invio è in corso")
            try:
                cfg = ia.config(cartella)
                if cosa == "spese":
                    return manda("spese", invio.trasferta(body, cfg), cfg)
                with db.apri(dbpath) as con:
                    dati = invio.prepara_ore(con, body.get("giorno"), cfg)
                if not dati["righe"]:
                    raise ValueError("nessuna riga da inviare in questa settimana")
                ris = manda("ore", dati, cfg)
                ids = ris.get("id_presenti", []) + (ris.get("id_scritte", []) if ris.get("salvato") else [])
                with db.apri(dbpath) as con:
                    timesheet.segna_inviate(con, ids)
                return ris
            finally:
                un_invio.release()

        def _timesheet(self, cosa):
            try:
                body = self._corpo()
                if cosa == "sincronizza":            # legge mail e chiama l'IA: fuori dalla transazione
                    return self._json(200, timesheet.ricalcola(dbpath, str(body.get("mese") or ""), cartella))
                if cosa == "organizza":              # apre una finestra: fuori dalla transazione
                    return self._json(200, organizza_ore(str(body.get("mese") or ""), str(body.get("richiesta") or ""), cartella, dbpath))
                with db.apri(dbpath) as con:
                    if cosa == "modifiche":              # API per agenti e skill: solo il timesheet interno, mai SAP
                        m = str(body.get("mese") or "")
                        ris = organizza.annulla(con, m, cartella) if body.get("annulla") is True else organizza.applica(
                            con, m, body.get("modifiche"), cartella, prova=body.get("prova") is True, forza=body.get("forza") is True)
                    elif cosa == "azzera":
                        ris = organizza.azzera(con, str(body.get("mese") or ""), prova=body.get("prova") is True)
                    elif cosa == "righe":
                        ris = timesheet.salva_riga(con, body)
                    elif cosa == "inviate":              # le ha salvate l'utente in SAP
                        ris = {"segnate": timesheet.segna_inviate(con, list(body["ids"]))}
                    elif cosa == "ridistribuisci":
                        m = str(body.get("mese") or "")
                        ris = {"annullate": timesheet.annulla_ridistribuzione(con, m)}
                        timesheet.sincronizza(con, cartella)          # si parte sempre dalle ore calcolate adesso
                        if not body.get("annulla"):
                            ris = timesheet.ridistribuisci(con, m, cartella)
                    elif cosa == "commesse" and body.get("elimina"):
                        timesheet.elimina_commessa(con, body["id"])
                        ris = {}
                    elif cosa == "commesse":
                        ris = timesheet.salva_commessa(con, body)
                    elif cosa == "chiamate":
                        timesheet.assegna_chiamata(con, str(body["rif"]), str(body.get("cliente") or ""))
                        ris = {"aggiornate": timesheet.sincronizza(con, cartella)}
                    else:
                        return self._json(404, {"errore": "non trovato"})
                self._json(200, ris)
            except (ValueError, KeyError) as e:
                self._json(400, {"errore": str(e)})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer(("127.0.0.1", porta), H)


def assicura():
    """Per slopper.bat: exit 0 se il server in esecuzione e' aggiornato, 1 se va avviato (fermando quello vecchio).
    A server fermo sposta l'archivio, se config.json > cartella_dati lo chiede."""
    if _server_aggiornato() and db.percorso() == (db._nuovo(CARTELLA) or db.percorso()):
        return 0
    _ferma_server()
    try:
        p = db.sposta()
        if p:
            print("Archivio spostato in " + p)
    except Exception as e:           # resta dov'era e si riprova al prossimo avvio
        print("Archivio non spostato: %s" % e)
    return 1


def _server_aggiornato():
    base = "http://127.0.0.1:%d" % porta()
    try:
        with urllib.request.urlopen(base + "/api/contesti", timeout=5) as r:
            r.read(1)
    except OSError:
        return False
    try:
        with urllib.request.urlopen(base + "/api/versione", timeout=5) as r:
            return json.load(r)["versione"] == VERSIONE
    except (OSError, ValueError, KeyError):
        return False         # server di prima della v3: non conosce /api/versione


def _porte_da_fermare(cartella=CARTELLA):
    """Quella in uso, quella dell'ultimo avvio (se la porta e' appena cambiata) e la predefinita, che pero' in una
    seconda installazione e' del server della prima."""
    porte = {porta(cartella)} | (set() if ia.config(cartella).get("istanza") else {PORTA})
    with db.apri(db.percorso(cartella)) as con:
        ultima = db.leggi_stato(con, "server_porta")
    return sorted(porte | ({int(ultima)} if ultima.isdigit() else set()))


def _ferma_server():
    ps = ("Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort %s -State Listen -ErrorAction SilentlyContinue | ForEach-Object { "
          "Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess) } | "
          "Where-Object { $_.CommandLine -like '*server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
          % ",".join(map(str, _porte_da_fermare())))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30)


def indirizzo(cartella=CARTELLA):
    """Quello che apre slopper.bat: finche' nessuna lettura e' riuscita e non ci sono task, le scelte su mail e chat."""
    giro = aggiorna.stato_giro(cartella)
    with db.apri(db.percorso(cartella)) as con:
        usato = giro["fine"] and giro["ok"] or con.execute("SELECT 1 FROM contesti LIMIT 1").fetchone()
    return "http://127.0.0.1:%d/%s" % (porta(cartella), "" if usato else "impostazioni#prelievo")


if __name__ == "__main__":
    if "--assicura" in sys.argv:
        sys.exit(assicura())
    if "--indirizzo" in sys.argv:        # per slopper.bat
        print(indirizzo())
        sys.exit(0)
    _porta = porta()
    _server = crea_server(porta=_porta)
    with db.apri(db.percorso()) as _con:
        db.scrivi_stato(_con, "server_porta", str(_porta))
    _server.serve_forever()
