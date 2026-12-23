"""Server locale per la pagina della Task list: http://127.0.0.1:8765/"""
import datetime as dt
import json
import mimetypes
import os
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import aggiorna
import db
import dispatcher
import ia
import processi
import timesheet

CARTELLA = os.path.dirname(os.path.abspath(__file__))
PORTA = 8765


def _versione():
    """Impronta dei file .py: cambia quando l'app viene aggiornata."""
    return str(max(os.stat(os.path.join(CARTELLA, f)).st_mtime_ns for f in os.listdir(CARTELLA) if f.endswith(".py")))


VERSIONE = _versione()       # letta all'avvio: e' quella del codice in esecuzione


def pagina(cartella, nome="index.html"):
    """La pagina con il tema predefinito dell'utente (config.json > utente.tema: scuro, chiaro, sistema)."""
    try:
        tema = ia.utente_di(cartella).get("tema")
    except ValueError:       # config.json non leggibile: la pagina si apre lo stesso
        tema = None
    with open(os.path.join(cartella, nome), "rb") as f:
        return f.read().replace(b"{tema}", (tema if tema in ("scuro", "chiaro", "sistema") else "sistema").encode())


def _avvia_giro():
    """Lo stesso giro dell'attivita' pianificata, in un processo a parte."""
    return subprocess.Popen([sys.executable, os.path.join(CARTELLA, "aggiorna.py")], cwd=CARTELLA,
                            creationflags=ia.NO_WINDOW)


def crea_server(dbpath=None, porta=PORTA, cartella=CARTELLA, avvia_giro=_avvia_giro):
    dbpath = dbpath or db.percorso(cartella)
    radice_all = os.path.realpath(os.path.join(cartella, "allegati"))

    avviato, uno_alla_volta = [], threading.Lock()

    def stato_giro():
        s = aggiorna.stato_giro(cartella)
        # appena avviato il processo non ha ancora preso il turno: conta anche se e' vivo
        return dict(s, in_corso=s["in_corso"] or bool(avviato and avviato[-1].poll() is None))

    class H(BaseHTTPRequestHandler):
        def _invia(self, codice, b, tipo):
            self.send_response(codice)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _json(self, codice, dati):
            self._invia(codice, json.dumps(dati, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            parti = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
            try:
                if not parti or parti == ["index.html"]:
                    return self._invia(200, pagina(cartella), "text/html; charset=utf-8")
                if parti == ["timesheet"]:
                    return self._invia(200, pagina(cartella, "timesheet.html"), "text/html; charset=utf-8")
                if parti == ["api", "timesheet"]:
                    m = urllib.parse.parse_qs(u.query).get("mese", [dt.date.today().strftime("%Y-%m")])[0]
                    with db.apri(dbpath) as con:
                        return self._json(200, timesheet.mese(con, m, cartella))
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
                        return self._json(200, dict(c, elementi=db.elementi(con, parti[2])))
                if parti and parti[0] == "allegati":
                    p = os.path.realpath(os.path.join(cartella, *parti))
                    if not p.startswith(radice_all + os.sep) or not os.path.isfile(p):
                        return self._json(404, {"errore": "file non trovato"})
                    with open(p, "rb") as f:
                        return self._invia(200, f.read(), mimetypes.guess_type(p)[0] or "application/octet-stream")
                self._json(404, {"errore": "non trovato"})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def do_POST(self):
            if urllib.parse.urlparse(self.path).path == "/api/aggiorna":
                try:
                    with uno_alla_volta:
                        if not stato_giro()["in_corso"]:
                            avviato[:] = [avvia_giro()]
                    return self._json(200, stato_giro())
                except Exception as e:
                    return self._json(500, {"errore": str(e)})
            if urllib.parse.urlparse(self.path).path.startswith("/api/timesheet/"):
                return self._timesheet(urllib.parse.urlparse(self.path).path.rsplit("/", 1)[1])
            if urllib.parse.urlparse(self.path).path == "/api/lavora":
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    body = json.loads(self.rfile.read(n) or b"{}")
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
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                cod = str(body["codice"])
                with db.apri(dbpath) as con:
                    if not db.contesto(con, cod):
                        return self._json(404, {"errore": "contesto non trovato"})
                    if body.get("completato") is not None:
                        db.imposta_completato(con, cod, bool(body["completato"]), dt.date.today().isoformat())
                    if body.get("note") is not None:
                        db.aggiorna_contesto(con, cod, note=str(body["note"]))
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
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def _timesheet(self, cosa):
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                with db.apri(dbpath) as con:
                    if cosa == "righe":
                        ris = timesheet.salva_riga(con, body)
                    elif cosa == "commesse" and body.get("elimina"):
                        timesheet.elimina_commessa(con, body["id"])
                        ris = {}
                    elif cosa == "commesse":
                        ris = timesheet.salva_commessa(con, body)
                    elif cosa == "chiamate":
                        timesheet.assegna_chiamata(con, str(body["rif"]), str(body.get("cliente") or ""))
                        ris = {"aggiornate": timesheet.sincronizza(con, cartella)}
                    elif cosa == "sincronizza":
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
    """Per task.bat: exit 0 se il server in esecuzione e' aggiornato, 1 se va avviato (fermando quello vecchio).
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
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/contesti" % PORTA, timeout=5) as r:
            r.read(1)
    except OSError:
        return False
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/versione" % PORTA, timeout=5) as r:
            return json.load(r)["versione"] == VERSIONE
    except (OSError, ValueError, KeyError):
        return False         # server di prima della v3: non conosce /api/versione


def _ferma_server():
    ps = ("Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort %d -State Listen | ForEach-Object { "
          "Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess) } | "
          "Where-Object { $_.CommandLine -like '*server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" % PORTA)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30)


if __name__ == "__main__":
    if "--assicura" in sys.argv:
        sys.exit(assicura())
    crea_server().serve_forever()
