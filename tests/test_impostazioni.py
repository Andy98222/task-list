"""Pagina Impostazioni, protezioni del server, nome dall'email, piu' caselle e piu' account Teams."""
import datetime as dt
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import types
import unittest

from test_tutto import CFG, QUI, Base, IAFinta, giro_finto, mail

import aggiorna
import avanzamento
import db
import dispatcher
import ia
import impostazioni as imp
import processi
import raggruppa
import server
import timesheet

CONF = {
    "utente": {"email": "mario.rossi@example.com", "tema": "chiaro"}, "clienti_radice": "..", "agente_default": "claude",
    "terminale": ["wt", "{lanciatore}"], "clienti": {"_nota": "x", "Alfa": {"cartella": "Alfa Demo", "extra": 1}},
    "agenti": {"claude": {"nuovo": ["claude", "--api-key", "valorefinto1", "{istruzione}"], "riprendi": ["claude", "{istruzione}"],
                          "fondo_nuovo": ["claude", "-p", "{istruzione}"], "fondo": ["claude", "-p", "{istruzione}"],
                          "env": {"FINTO_TOKEN": "valorefinto2", "MODO": "x"}, "sola_lettura": {"opzione": "--no", "strumenti": ["Edit"]}}},
    "ia": {"tipo": "cli", "comando": ["claude", "-p", "--model", "uno"]}, "mail": {"attivo": True}, "teams": {"attivo": True},
    "chiave_mia": {"resta": [1, 2]}, "timesheet": {"dal": "2026-12-01"}}


class BaseImp(unittest.TestCase):
    def setUp(self):
        self.radice = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.radice, ignore_errors=True)
        self.dir = os.path.join(self.radice, "_app")
        for d in ("_app", "Alfa Demo", "Beta Demo"):
            os.makedirs(os.path.join(self.radice, d))
        self.scrivi(CONF)

    def scrivi(self, cfg):
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2) if isinstance(cfg, dict) else f.write(cfg)

    def cfg(self):
        with open(os.path.join(self.dir, "config.json"), encoding="utf-8") as f:
            return json.load(f)

    def voce(self, p):
        return next(v for v in imp.leggi(self.dir)["voci"] if v["percorso"] == p)

    def salva(self, **k):
        return self.salva_voci({p.replace("__", "/"): x for p, x in k.items()})

    def salva_voci(self, voci):
        return imp.salva(self.dir, [{"percorso": p, "valore": x} for p, x in voci.items()], imp.leggi(self.dir)["versione"])

    def rifiuta(self, p, x):
        prima = self.cfg()
        with self.assertRaises(imp.NonValido) as e:
            self.salva_voci({p: x})
        self.assertEqual(list(e.exception.errori), [p])
        self.assertEqual(self.cfg(), prima)
        return e.exception.errori[p]


class TestVoci(BaseImp):
    def test_ogni_voce_e_descritta_e_il_predefinito_e_valido(self):
        d = imp.leggi(self.dir)
        sezioni = {s["id"] for s in d["sezioni"]}
        self.assertEqual(len({v["percorso"] for v in d["voci"]}), len(d["voci"]))
        for v in d["voci"]:
            self.assertTrue(v["etichetta"] and v["spiegazione"], v["percorso"])
            self.assertIn(v["sezione"], sezioni)
            self.assertIn(v["quando"], d["quando"])
            if v["predefinito"] is not None:
                imp.controlla(v, v["predefinito"], self.dir, self.cfg())

    def test_senza_config_la_pagina_si_apre(self):
        os.remove(os.path.join(self.dir, "config.json"))
        self.assertTrue(imp.leggi(self.dir)["voci"])

    def test_nessun_segreto_nella_pagina_e_restano_quelli_di_prima(self):
        self.assertNotIn("valorefinto", json.dumps(imp.leggi(self.dir)))
        c = self.voce("agenti/claude/nuovo")["valore"]
        self.salva_voci({"agenti/claude/nuovo": c + ["--verbose"], "agenti/claude/env": dict(self.voce("agenti/claude/env")["valore"], NUOVA="1")})
        ag = self.cfg()["agenti"]["claude"]
        self.assertEqual(ag["nuovo"], ["claude", "--api-key", "valorefinto1", "{istruzione}", "--verbose"])
        self.assertEqual(ag["env"], {"FINTO_TOKEN": "valorefinto2", "MODO": "x", "NUOVA": "1"})
        self.rifiuta("agenti/claude/env", {"ALTRO": imp.MASCHERA})


class TestSalva(BaseImp):
    def test_conserva_il_resto_e_tiene_una_copia(self):
        with open(os.path.join(self.dir, "config.json"), "rb") as f:
            prima = f.read()
        r = self.salva(lotto=25, chiusura__automatica=False)
        self.assertEqual(self.cfg(), dict(CONF, lotto=25, chiusura={"automatica": False}))
        with open(r["copia"], "rb") as f:
            self.assertEqual(f.read(), prima)
        self.assertFalse([x for x in os.listdir(self.dir) if x.endswith(".tmp")])

    def test_valori_sbagliati(self):
        for p, x in (("lotto", 0), ("lotto", "10"), ("lotto", True), ("lotto", None), ("mail/attivo", 1), ("ia/tipo", "altro"),
                     ("timesheet/dal", "31/12"), ("porta", 80), ("clienti_radice", "non-esiste"), ("giorni_archivio", 1),
                     ("agenti/claude/nuovo", []), ("agenti/claude/nuovo", ["claude"]), ("agenti/claude/nuovo", ["{istruzione}"]),
                     ("agenti/claude/nuovo", ["claude", "{istruzione.__class__}"]), ("agenti/claude/nuovo", ["claude", "{istruzione}", "{boh}"]),
                     ("agenti/claude/nuovo", ["claude", "{istruzione}", 'a" & calc']), ("agenti/claude/nuovo", ["claude", "{istruzione}", "a\nb"]),
                     ("terminale", ["wt"]), ("agenti/claude/env", {"A B": "1"}), ("agenti/claude/@modello", "a & b"),
                     ("agenti/claude/skill/regole", [{"nome": "s", "quando": {"testo": "("}}]), ("clienti", {"Zeta": {"cartella": "Manca"}}),
                     ("sicurezza/domini_fidati", ["non un dominio"]), ("ia/chiave_env", "sk-finta-123"), ("mail/caselle", ["non-email"]),
                     ("teams/account", ["a b@example.com"]), ("mail/caselle", ["a|b@example.com"]), ("sconosciuta", 1)):
            with self.subTest(p=p, x=x):
                self.assertTrue(self.rifiuta(p, x))

    def test_o_tutte_o_nessuna(self):
        with self.assertRaises(imp.NonValido) as e:
            self.salva_voci({"lotto": 5, "testo_max": 1, "porta": 1})
        self.assertEqual(set(e.exception.errori), {"testo_max", "porta"})
        self.assertEqual(self.cfg(), CONF)

    def test_conflitto(self):
        v = imp.leggi(self.dir)["versione"]
        self.scrivi(dict(CONF, lotto=7))
        with self.assertRaises(db.Conflitto):
            imp.salva(self.dir, [{"percorso": "lotto", "valore": 9}], v)
        self.assertEqual(self.cfg()["lotto"], 7)

    def test_config_rovinato_non_si_sovrascrive(self):
        self.scrivi("{ rotto")
        with self.assertRaisesRegex(ValueError, "non è leggibile"):
            imp.salva(self.dir, [{"percorso": "lotto", "valore": 9}], "x")
        with open(os.path.join(self.dir, "config.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "{ rotto")

    def test_ripristina(self):
        self.salva(lotto=25)
        imp.salva(self.dir, [{"percorso": "lotto", "ripristina": True}], imp.leggi(self.dir)["versione"])
        self.assertEqual(self.cfg()["lotto"], 10)

    def test_modello_in_tutti_i_comandi(self):
        self.assertEqual(self.voce("ia/@modello")["valore"], "uno")
        self.salva_voci({"ia/@modello": "due", "agenti/claude/@modello": "tre"})
        self.assertEqual(self.cfg()["ia"]["comando"], ["claude", "-p", "--model", "due"])
        for k in ("nuovo", "riprendi", "fondo_nuovo", "fondo"):
            self.assertEqual(self.cfg()["agenti"]["claude"][k][:3], ["claude", "--model", "tre"])
        self.salva_voci({"agenti/claude/@modello": ""})
        self.assertEqual(self.cfg()["agenti"], CONF["agenti"])

    def test_clienti(self):
        self.salva(clienti={"Alfa": {"cartella": "Alfa Demo"}, "Beta": {"cartella": "Beta Demo", "avvio": "diretto"}})
        self.assertEqual(self.cfg()["clienti"], {"_nota": "x", "Alfa": {"cartella": "Alfa Demo", "extra": 1},
                                                 "Beta": {"cartella": "Beta Demo", "avvio": "diretto"}})

    def test_copie_limitate(self):
        for i in range(imp.COPIE + 3):
            imp.copia_prima(self.dir, "config", b"%d" % i)
        self.assertEqual(len(os.listdir(os.path.join(self.dir, "backup"))), imp.COPIE)


class TestNome(unittest.TestCase):
    def test_dall_email_aziendale(self):
        for email, nome in (("mario.rossi@example.com", "Mario Rossi"), ("m_BIANCHI-verdi2@example.com", "M Bianchi Verdi"), ("", "l'utente"),
                            ("123@example.com", "l'utente")):
            self.assertEqual(ia.utente({"utente": {"email": email}})["nome"], nome)
        self.assertEqual(ia.utente({"utente": {"nome": "", "email": "mario.rossi@example.com"}})["nome"], "Mario Rossi")
        self.assertEqual(ia.utente({"utente": {"nome": "Lucia", "email": "mario.rossi@example.com"}})["nome"], "Lucia")

    def test_tutti_gli_indirizzi(self):
        c = {"utente": {"email": "Mario@example.com"}, "mail": {"caselle": ["b@example.org"]}, "teams": {"account": ["b@example.org", "c@example.net"]}}
        self.assertEqual(ia.indirizzi(c), ["mario@example.com", "b@example.org", "c@example.net"])

    def test_nessun_nome_fisso_nel_codice(self):
        """L'email configurata su questo PC non deve comparire nei file dell'app."""
        try:
            email = ia.utente_di(QUI)["email"].lower()
        except (OSError, ValueError):
            email = ""
        if not email:
            self.skipTest("nessuna email configurata")
        for r, dd, ff in os.walk(QUI):
            dd[:] = [d for d in dd if d in ("web", "tests")]
            for f in ff:
                if f.endswith((".py", ".js", ".html", ".css", ".ps1", ".bat", ".md")):
                    with open(os.path.join(r, f), encoding="utf-8", errors="replace") as fh:
                        t = fh.read().lower()
                    self.assertNotIn(email, t, f)
                    self.assertNotIn(ia.nome_da_email(email).lower(), t, f)


class TestPiuAccount(Base):
    CFG = dict(CFG, utente={"email": "mario@example.com"}, mail={"attivo": True, "inviate": True, "caselle": ["Due@example.org"],
                                                                "cartelle": ["Archivio", "due@example.org/Posta in arrivo/Clienti"]},
               teams={"attivo": True, "account": ["due@example.org"]})

    def giro_piu(self, mail_di, teams_di=None, inviate_di=None, nuovi=1):
        self.m, self.t, self.i = [], [], []

        def m(cartella, da, tmp, kb, cartelle=(), casella="", togli_firme=True, file=None):
            self.m.append((casella, da, list(cartelle)))
            r = mail_di.get(casella, [])
            if isinstance(r, Exception):
                raise r
            return [dict(x) for x in r]

        def t(cartella, da, tmp, c, account=""):
            self.t.append((account, da))
            r = (teams_di or {}).get(account, [])
            if isinstance(r, Exception):
                raise r
            return "2026-12-21T12:00:0%d" % len(self.t), [dict(x) for x in r], []

        def i(cartella, da, casella="", miei=(), togli_firme=True, file=None):
            self.i.append((casella, list(miei)))
            return (inviate_di or {}).get(casella, [])
        self.ia = IAFinta([("nuovo", "k%d" % n) for n in range(nuovi)])
        return giro_finto(self.dir, self.CFG, estrai_m=m, estrai_t=t, estrai_i=i, esegui=self.ia, dbpath=self.db, valutatori=[])

    def stato(self, k):
        with db.apri(self.db) as con:
            return db.leggi_stato(con, k)

    def test_ognuno_riparte_dal_suo_punto(self):
        self.giro_piu({"": [mail(3, "uno")], "due@example.org": [mail(5, "due")]}, nuovi=2)
        self.assertEqual([x[0] for x in self.m], ["", "due@example.org"])
        self.assertEqual([x[2] for x in self.m], [["Archivio"], ["Posta in arrivo/Clienti"]])
        self.assertEqual([x[0] for x in self.t], ["", "due@example.org"])
        self.assertEqual(self.i[1], ("due@example.org", ["mario@example.com", "due@example.org"]))
        self.assertEqual((self.stato("ultimo_mail"), self.stato("ultimo_mail:due@example.org")), ("2026-12-23T10:00:00", "2026-12-25T10:00:00"))
        self.assertEqual((self.stato("ultimo_teams"), self.stato("ultimo_teams:due@example.org")), ("2026-12-21T12:00:01", "2026-12-21T12:00:02"))
        self.giro_piu({})
        self.assertEqual([x[1] for x in self.m], ["2026-12-23T10:00:00", "2026-12-25T10:00:00"])

    def test_una_casella_che_non_si_legge_non_ferma_le_altre(self):
        st = self.giro_piu({"": [mail(3, "uno")], "due@example.org": RuntimeError("chiusa")}, {"due@example.org": RuntimeError("LOGIN")})
        self.assertEqual(st["nuovi"], 1)
        prima = self.stato("ultimo_mail:due@example.org")
        self.assertTrue(prima)
        self.giro_piu({"": [mail(6, "altra")], "due@example.org": RuntimeError("chiusa")})
        self.assertEqual(self.stato("ultimo_mail:due@example.org"), prima)

    def test_stessa_mail_a_due_caselle_una_volta_sola(self):
        a = mail(3, "uno")
        self.assertEqual(self.giro_piu({"": [a], "due@example.org": [dict(a, rif="ALTRO")]})["nuovi"], 1)

    def test_stessa_chat_da_due_account_una_volta_sola(self):
        c = dict(mail(4, "chat"), fonte="teams", rif="teams:x:1")
        self.assertEqual(self.giro_piu({}, {"": [c], "due@example.org": [c]})["nuovi"], 1)

    def test_una_sola_casella_come_prima(self):
        def rigida(cartella, da, tmp, kb, cartelle, casella, togli_firme, file):
            self.assertEqual((cartelle, casella), ([], ""))
            return [mail(1, "x")]
        giro_finto(self.dir, CFG, estrai_m=rigida, estrai_t=lambda *a: ("2026-12-21T12:00:00", [], []),
                      esegui=IAFinta([("nuovo", "a")]), dbpath=self.db, valutatori=[])


class TestOutlook(BaseImp):
    """Gli script con un Outlook finto: New-Object restituisce oggetti inventati."""
    FINTO = r'''
function Cartella($nome, $voci, $figlie) {
  $c = [pscustomobject]@{ Name = $nome; Parent = $null; Voci = $voci; Figlie = $figlie }
  $c | Add-Member ScriptProperty Items { $v = $this.Voci; $o = [pscustomobject]@{ V = $v }; $o | Add-Member ScriptMethod Restrict { param($f) $this.V }; $o }
  $c | Add-Member ScriptProperty Folders { $o = [pscustomobject]@{ F = $this.Figlie }; $o | Add-Member ScriptMethod Item { param($n) $x = $this.F | Where-Object { $_.Name -eq $n }; if (-not $x) { throw 'manca' }; $x }; $o }
  foreach ($f in $figlie) { $f.Parent = $c }
  $c }
function Mail($id) { [pscustomobject]@{ Class = 43; EntryID = $id; Subject = $id; ReceivedTime = [datetime]'2026-12-20 10:00'; SenderName = 'Lucia'; SenderEmailType = 'SMTP';
  SenderEmailAddress = 'lucia@example.com'; Body = 'testo'; To = 'x'; CC = ''; Recipients = @(); Attachments = @() } }
function New-Object { param([Parameter(ValueFromRemainingArguments)]$resto)
  if ("$resto" -notlike '*Outlook*') { return Microsoft.PowerShell.Utility\New-Object @resto }
  $prog = Cartella 'Progetti' @((Mail 'P1'), (Mail 'A1')) @()
  $arrivo = Cartella 'Posta in arrivo' @(Mail 'A1') @($prog); $null = Cartella 'radice' @() @($arrivo)
  $altra = Cartella 'Posta in arrivo' @(Mail 'B1') @(); $null = Cartella 'radice2' @() @($altra)
  $store = [pscustomobject]@{ C = $altra; DisplayName = 'due@example.org' }; $store | Add-Member ScriptMethod GetDefaultFolder { param($t) $this.C }
  $ns = [pscustomobject]@{ C = $arrivo; Accounts = @([pscustomobject]@{ SmtpAddress = 'due@example.org'; DeliveryStore = $store }); Stores = @($store); CurrentUser = $null }
  $ns | Add-Member ScriptMethod GetDefaultFolder { param($t) $this.C }
  $ol = [pscustomobject]@{ N = $ns }; $ol | Add-Member ScriptMethod GetNamespace { param($x) $this.N }; $ol }
'''

    def leggi(self, *argomenti):
        out = os.path.join(self.radice, "out.json")
        with open(os.path.join(self.radice, "prova.ps1"), "w", encoding="utf-8-sig") as f:
            f.write(self.FINTO + "\n. '%s' -Da '2026-12-01T00:00:00' -Out '%s' -Allegati '%s' %s\n" % (
                os.path.join(QUI, "estrai_mail.ps1"), out, self.radice, " ".join(argomenti)))
        r = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(self.radice, "prova.ps1")], capture_output=True,
                           text=True, timeout=60)
        if r.returncode or not os.path.isfile(out):
            return None, r.stdout + r.stderr
        with open(out, encoding="utf-8-sig") as f:
            return sorted(m["id"] for m in json.load(f)), r.stdout

    def test_principale(self):
        self.assertEqual(self.leggi()[0], ["A1"])

    def test_cartelle_in_piu_senza_doppioni(self):
        ids, testo = self.leggi("-Cartelle 'Posta in arrivo/Progetti|Che non c''e'")
        self.assertEqual(ids, ["A1", "P1"])
        self.assertIn("cartella non trovata: Che non c'e", testo)

    def test_altra_casella(self):
        self.assertEqual(self.leggi("-Casella 'due@example.org'")[0], ["B1"])
        ids, testo = self.leggi("-Casella 'manca@example.org'")
        self.assertTrue(ids is None or "casella non aperta" in testo)


class TestEffetti(BaseImp):
    def test_durate_del_timesheet(self):
        self.addCleanup(timesheet._durate, {})
        self.salva(timesheet__pausa_min=45, timesheet__passo_ore=0.25)
        timesheet._cfg(self.dir)
        self.assertEqual((timesheet.PAUSA, timesheet.PASSO), (dt.timedelta(minutes=45), 0.25))
        timesheet._durate({})
        self.assertEqual((timesheet.PAUSA, timesheet.PASSO), (dt.timedelta(minutes=30), 0.5))

    def test_porta(self):
        self.assertEqual(server.porta(self.dir), 8765)
        self.salva(porta=9100)
        self.assertEqual(server.porta(self.dir), 9100)
        self.scrivi(dict(CONF, porta="8000; calc"))
        self.assertEqual(server.porta(self.dir), 8765)

    def test_chiusura(self):
        self.salva(chiusura__attesa_s=33)
        self.assertIn(33, tuple(processi.attesa(self.dir)) if isinstance(processi.attesa(self.dir), tuple) else (processi.attesa(self.dir),))

    def test_il_testo_dei_messaggi_non_cambia_il_comando(self):
        cmd = dispatcher._riempi(["prog", "-n", "{nome}", "{istruzione}"], {"nome": 'x" & calc {istruzione}', "istruzione": "leggi"})
        self.assertEqual(len(cmd), 4)
        self.assertEqual(cmd[3], "leggi")


class TestPianificazione(unittest.TestCase):
    def test_durate(self):
        self.assertEqual([imp.minuti_di(x) for x in ("PT10M", "PT1H30M", "P1D", "", None, "boh")], [10, 90, 1440, None, None, None])

    def test_imposta(self):
        visti = []
        imp.imposta_pianificazione(15, "C:/x", lambda c, **k: visti.append(c) or types.SimpleNamespace(returncode=0))
        self.assertEqual(visti[0][-2:], ["-Minuti", "15"])
        for n in (1, 1441, "15", 2.5, True, None):
            with self.assertRaises(ValueError):
                imp.imposta_pianificazione(n, "C:/x", lambda *a, **k: self.fail("non deve partire"))
        with self.assertRaises(RuntimeError):
            imp.imposta_pianificazione(15, "C:/x", lambda c, **k: types.SimpleNamespace(returncode=1, stderr="no", stdout=""))

    def test_leggi(self):
        dato = '{"stato":"Ready","intervallo":"PT10M","ultimo":"","prossimo":""}'
        r = imp.leggi_pianificazione(lambda c, **k: types.SimpleNamespace(returncode=0, stdout=dato))
        self.assertEqual((r["minuti"], r["stato"]), (10, "Ready"))
        self.assertIsNone(imp.leggi_pianificazione(lambda c, **k: types.SimpleNamespace(returncode=1))["minuti"])


class TestServer(BaseImp):
    def setUp(self):
        super().setUp()
        self.db = os.path.join(self.dir, "task.db")
        self.minuti = 10
        self.srv = server.crea_server(self.db, 0, self.dir, avvia_giro=lambda: self.fail("giro avviato"),
                                      pianificazione=(lambda: {"minuti": self.minuti}, self.imposta), accedi_teams=self.accedi)
        self.porta = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        with db.apri(self.db) as con:
            self.a, self.b = (db.nuovo_contesto(con, s, "Alfa", "Titolo " + s, "p")["codice"] for s in "ab")
        self.token = re.search(r'data-token="([^"]{30,})"', self.chiedi("/impostazioni")[1])[1]

    def accedi(self, account):
        self.accessi = getattr(self, "accessi", []) + [account]
        return types.SimpleNamespace(poll=lambda: getattr(self, "uscita", None))

    def imposta(self, n):
        if n == 1:
            raise ValueError("troppo spesso")
        self.minuti = n

    def chiedi(self, u, corpo=None, metodo=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=20)
        h = {k.replace("_", "-"): v for k, v in h.items() if v is not None}
        c.request(metodo or ("GET" if corpo is None else "POST"), u, None if corpo is None else json.dumps(corpo), h)
        r = c.getresponse()
        t = r.read().decode("utf-8")
        self.testate = r.headers
        c.close()
        return r.status, t

    def scrivi_api(self, u, corpo, **h):
        base = {"Origin": "http://127.0.0.1:%d" % self.porta, "X_Token": self.token, "Content_Type": "application/json"}
        s, t = self.chiedi(u, corpo, **dict(base, **h))
        return s, json.loads(t)

    def test_salva_conflitto_errore(self):
        v = json.loads(self.chiedi("/api/impostazioni")[1])["versione"]
        corpo = {"versione": v, "modifiche": [{"percorso": "lotto", "valore": 12}]}
        s, j = self.scrivi_api("/api/impostazioni", corpo)
        self.assertEqual((s, self.cfg()["lotto"]), (200, 12))
        self.assertEqual(self.scrivi_api("/api/impostazioni", corpo)[0], 409)
        s, j = self.scrivi_api("/api/impostazioni", {"versione": j["versione"], "modifiche": [{"percorso": "lotto", "valore": -1}]})
        self.assertEqual((s, list(j["errori"])), (400, ["lotto"]))

    def test_un_altro_sito_non_scrive_i_comandi(self):
        v = imp.leggi(self.dir)["versione"]
        corpi = {"/api/impostazioni": {"versione": v, "modifiche": [{"percorso": "terminale", "valore": ["calc", "{lanciatore}"]}]},
                 "/api/regole": {"regole": avanzamento.REGOLE}, "/api/pianificazione": {"minuti": 99}, "/api/accesso-teams": {}}
        attacchi = [{"X_Token": None}, {"X_Token": "sbagliato"}, {"X_Token": "è"}, {"Origin": None}, {"Origin": "null"}, {"Origin": "https://esempio.example"},
                    {"Origin": "http://127.0.0.1:1"}, {"Host": "esempio.example:%d" % self.porta}, {"Content_Type": "text/plain"}]
        for u, corpo in corpi.items():
            for h in attacchi:
                with self.subTest(u=u, h=h):
                    self.assertEqual(self.scrivi_api(u, corpo, **h)[0], 403)
        self.assertEqual((self.cfg(), self.minuti), (CONF, 10))
        self.assertFalse(hasattr(self, "accessi"))

    def test_un_altro_sito_non_usa_il_resto(self):
        for u in ("/api/contesti", "/api/lavora", "/api/aggiorna", "/api/timesheet/righe"):
            for h in ({"Origin": "https://esempio.example"}, {"Origin": "null"}, {"Host": "esempio.example"}):
                with self.subTest(u=u, h=h):
                    self.assertEqual(self.chiedi(u, {"codice": self.a, "note": "x"}, **h)[0], 403)
        for u in ("/", "/impostazioni", "/api/contesti", "/api/impostazioni"):
            self.assertEqual(self.chiedi(u, Host="esempio.example")[0], 403)

    def test_pagine(self):
        for u in ("/", "/timesheet", "/statistiche", "/impostazioni"):
            s, t = self.chiedi(u)
            self.assertEqual((s, self.testate["X-Frame-Options"]), (200, "DENY"))
            self.assertIn('data-base="chiaro"', t)
            self.assertIn('href="/impostazioni"', t)
            self.assertNotIn("{token}", t)
            if u != "/impostazioni":
                self.assertNotIn(self.token, t)
            self.assertFalse(re.findall(r'(?:src|href)="https?://', t))
        for u in ("/web/stile.css", "/web/comune.js"):
            self.assertEqual(self.chiedi(u)[0], 200)
        for u in ("/web/..%2fserver.py", "/web/../config.json", "/web/index.html", "/config.json"):
            self.assertEqual(self.chiedi(u)[0], 404)

    def test_regole(self):
        with db.apri(self.db) as con:
            db.imposta_fase(con, self.a, "test", fonte="manuale")
        j = json.loads(self.chiedi("/api/regole")[1])
        self.assertEqual(j["usi"]["sviluppo"], {"test": 1, "nessuna": 1})
        r = j["regole"]
        r["tipi"][0]["fasi"][2]["nome"] = "provato"
        s, j = self.scrivi_api("/api/regole", {"regole": r, "versione": j["versione"]})
        self.assertEqual(s, 200)
        riga = [x for x in json.loads(self.chiedi("/api/contesti")[1]) if x["codice"] == self.a][0]
        self.assertEqual((riga["fase_nome"], riga["percentuale"]), ("provato", 85))
        del r["tipi"][0]["fasi"][2]
        s, u = self.scrivi_api("/api/regole", {"regole": r, "versione": j["versione"]})
        self.assertEqual((s, u["usi"][0]["quanti"]), (409, 1))
        s, _ = self.scrivi_api("/api/regole", {"regole": r, "versione": j["versione"], "sostituzioni": {"fasi": {"sviluppo": {"test": "sviluppo"}}}})
        self.assertEqual(s, 200)
        self.assertEqual(self.scrivi_api("/api/regole", {"regole": r, "versione": "vecchia"})[0], 409)

    def test_pianificazione(self):
        self.assertEqual(self.scrivi_api("/api/pianificazione", {"minuti": 20}), (200, {"minuti": 20}))
        self.assertEqual(self.scrivi_api("/api/pianificazione", {"minuti": 1})[0], 400)

    def test_accesso_a_teams(self):
        self.assertEqual(self.scrivi_api("/api/accesso-teams", {"account": "altro@example.com"})[0], 400)
        s, j = self.scrivi_api("/api/accesso-teams", {"account": ""})
        self.assertEqual((s, j["in_corso"], j["esito"]), (200, True, None))
        self.scrivi_api("/api/accesso-teams", {"account": ""})
        self.assertEqual(self.accessi, [""])                                # una finestra sola
        self.assertEqual(self.scrivi_api("/api/aggiorna", {})[0], 500)      # il profilo di Teams e' occupato
        self.uscita = 1
        self.assertIs(json.loads(self.chiedi("/api/accesso-teams")[1])["esito"], False)

    def test_prima_apertura_sulle_impostazioni(self):
        vuota = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, vuota, True)
        with open(os.path.join(vuota, "config.json"), "w", encoding="utf-8") as f:
            json.dump(dict(CONF, cartella_dati=vuota), f)

        def giro(ok):
            with db.apri(db.percorso(vuota)) as con:
                db.scrivi_stato(con, "ultimo_giro", json.dumps({"fine": "2026-01-01 10:00", "ok": ok}))
        self.assertTrue(server.indirizzo(vuota).endswith("/impostazioni#prelievo"))
        giro(False)                                                         # la prima lettura non riuscita non conta
        self.assertTrue(server.indirizzo(vuota).endswith("/impostazioni#prelievo"))
        with db.apri(db.percorso(vuota)) as con:
            db.nuovo_contesto(con, "a", "Alfa", "Titolo", "p")
        self.assertTrue(server.indirizzo(vuota).endswith("/"))

    def test_task_dalla_pagina(self):
        s, j = self.scrivi_api("/api/contesti", {"codice": self.b, "tipo": "trasporto", "stato_attuale": "In corso", "in_attesa_di": "Lucia", "padre": self.a})
        self.assertEqual((s, j["tipo"], j["stato_attuale"], j["in_attesa_di"], j["padre"]), (200, "trasporto", "In corso", "Lucia", self.a))
        self.assertEqual(json.loads(self.chiedi("/api/contesti/" + self.a)[1])["parenti"]["figli"][0]["codice"], self.b)
        for corpo in ({"padre": self.b}, {"padre": "zzz"}, {"tipo": "boh"}, {"fase": "boh"}):
            self.assertEqual(self.scrivi_api("/api/contesti", dict(corpo, codice=self.a))[0], 400)
        self.assertEqual(self.scrivi_api("/api/contesti", {"codice": self.b, "stato_attuale": "", "padre": ""})[1]["stato_attuale"], "")

    def test_porte_da_fermare(self):
        with db.apri(db.percorso(self.dir)) as con:
            db.scrivi_stato(con, "server_porta", "9200")
        self.salva(porta=9100)
        self.assertEqual(server._porte_da_fermare(self.dir), [8765, 9100, 9200])


if __name__ == "__main__":
    unittest.main()
