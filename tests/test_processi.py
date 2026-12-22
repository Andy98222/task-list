import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, QUI)
import db  # noqa: E402
import processi  # noqa: E402
import server  # noqa: E402


def p(ppid, exe, nato, riga=""):
    return {"ppid": ppid, "exe": exe, "nato": nato, "riga": riga}


class TestRiconoscimento(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        riga = 'cmd /k "%s"' % os.path.join(self.dir, "sessioni", "abc123", "avvia.cmd")
        self.tab = {10: p(1, "cmd.exe", 5, riga), 11: p(10, "pwsh.exe", 6), 12: p(11, "claude.exe", 7),
                    13: p(12, "node.exe", 8), 20: p(10, "cmd.exe", 6, "cmd /c start-bridge.bat"),
                    21: p(20, "node.exe", 7), 30: p(12, "vecchio.exe", 2)}

    def stato(self, s):
        with open(os.path.join(self.dir, "12.json"), "w") as f:
            json.dump({"status": s}, f)

    def test_catena_senza_bridge_ne_pid_riusati(self):
        a, = processi.agenti(self.dir, self.tab, self.dir)
        self.assertEqual((a["codice"], a["agente"], sorted(a["processi"])), ("abc123", 12, [10, 11, 12, 13]))

    def test_stati(self):
        k = {"tab": self.tab, "sessioni": self.dir}
        self.assertEqual(processi.stati(self.dir, **k), {"abc123": "attivo"})
        self.stato("busy")
        self.assertEqual(processi.stati(self.dir, **k), {"abc123": "al lavoro"})
        self.stato("idle")
        self.assertEqual(processi.stati(self.dir, **k), {"abc123": "attivo"})
        del self.tab[12]                             # uscito da claude: resta solo il prompt di pwsh
        self.assertEqual(processi.stati(self.dir, **k), {})

    def test_altra_cartella(self):
        self.assertEqual(processi.agenti(self.dir + "X", self.tab, self.dir), [])


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "serve Windows con pwsh")
class TestVeri(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with db.apri(os.path.join(self.dir, "task.db")) as con:
            self.cod = db.nuovo_contesto(con, "x", titolo="t")["codice"]
        d = os.path.join(self.dir, "sessioni", self.cod)
        os.makedirs(d)
        f = os.path.join(d, "avvia.cmd")
        with open(f, "w") as fh:
            fh.write('@echo off\nstart /b cmd /c "ping -n 90 127.0.0.2 >nul"\n'
                     'pwsh -NoExit -NoProfile -Command "& ping -n 90 127.0.0.1"\n')
        self.proc = subprocess.Popen('cmd /k "%s"' % f, creationflags=0x08000000, stdin=subprocess.PIPE,
                                     stdout=subprocess.DEVNULL)
        fine = time.time() + 20
        while time.time() < fine and not processi.stati(self.dir):
            time.sleep(0.2)
        self.tab = processi.tabella()
        a, = processi.agenti(self.dir, self.tab)
        self.catena = a["processi"]
        self.bridge = [x for x in processi._discendenza(self.tab, self.proc.pid) if x not in self.catena
                       and self.tab[x]["exe"] in ("cmd.exe", "ping.exe")]

    def tearDown(self):
        for x in self.catena + self.bridge:
            processi._termina(x, self.tab[x]["nato"])
        self.proc.stdin.close()
        self.proc.wait(10)
        time.sleep(0.2)
        shutil.rmtree(self.dir, ignore_errors=True)

    def vivi(self, pids):
        t = processi.tabella()
        return [x for x in pids if x in t and t[x]["nato"] == self.tab[x]["nato"]]

    def completa(self, si):
        with db.apri(os.path.join(self.dir, "task.db")) as con:
            db.imposta_completato(con, self.cod, si)

    def test_pagina_completa_e_chiude_solo_l_agente(self):
        srv = server.crea_server(os.path.join(self.dir, "task.db"), 0, self.dir)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = "http://127.0.0.1:%d/api/" % srv.server_address[1]
            leggi = lambda x: json.loads(urllib.request.urlopen(x).read())
            self.assertEqual(leggi(url + "agenti"), {self.cod: "attivo"})
            self.assertEqual(leggi(url + "contesti")[0]["agente"], "attivo")
            r = leggi(urllib.request.Request(url + "contesti", method="POST", data=json.dumps(
                {"codice": self.cod, "completato": True}).encode()))
            self.assertEqual((r["stato"], r["chiusura"]), ("completato", "chiuso"))
            time.sleep(0.5)
            self.assertEqual(leggi(url + "agenti"), {})
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(self.vivi(self.catena), [])
        self.assertTrue(self.bridge)
        self.assertEqual(self.vivi(self.bridge), self.bridge)

    def test_attesa_e_riapertura(self):
        k = {"attesa": 0.6, "passo": 0.2, "massimo": 20}
        self.assertEqual(processi.chiudi_quando_fermo(self.cod, self.dir, **k), 0)      # aperto: non chiude
        self.assertEqual(self.vivi(self.catena), self.catena)
        self.completa(True)
        self.assertEqual(processi.chiudi_quando_fermo(self.cod, self.dir, **k), 1)
        time.sleep(0.5)
        self.assertEqual(self.vivi(self.catena), [])


if __name__ == "__main__":
    unittest.main()
