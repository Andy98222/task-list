"""Server locale per la pagina della Task list: http://127.0.0.1:8765/"""
import datetime as dt
import json
import mimetypes
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import db
import dispatcher

CARTELLA = os.path.dirname(os.path.abspath(__file__))
PORTA = 8765


def crea_server(dbpath=os.path.join(CARTELLA, "task.db"), porta=PORTA, cartella=CARTELLA):
    radice_all = os.path.realpath(os.path.join(cartella, "allegati"))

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
                    with open(os.path.join(cartella, "index.html"), "rb") as f:
                        return self._invia(200, f.read(), "text/html; charset=utf-8")
                if parti == ["api", "contesti"]:
                    with db.apri(dbpath) as con:
                        return self._json(200, db.lista(con, "tutti"))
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
                    r = [x for x in db.lista(con, "tutti") if x["codice"] == cod][0]
                self._json(200, r)
            except KeyError:
                self._json(400, {"errore": "codice mancante"})
            except Exception as e:
                self._json(500, {"errore": str(e)})

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer(("127.0.0.1", porta), H)


if __name__ == "__main__":
    crea_server().serve_forever()
