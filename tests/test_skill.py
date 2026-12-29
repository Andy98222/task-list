"""Skill da caricare all'avvio della sessione (skill.py + istruzioni del dispatcher)."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_tutto import QUI, TestDispatcher as BaseDispatcher
import dispatcher
import ia
import skill

SSO = {"nome": "acme-sso", "quando": {"mcp_env": "SAP_COOKIE_FILE"}, "perche": "login SSO", "verifica": True}
IFLOW = {"nome": "iflow", "quando": {"testo": "iflow|\\bcpi\\b"}, "perche": "iFlow"}
ANDY = {"nome": "andy", "quando": {}, "perche": "metodo"}


def scrivi(percorso, dati):
    os.makedirs(os.path.dirname(percorso), exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as f:
        f.write(dati if isinstance(dati, str) else json.dumps(dati))


class TestSkill(BaseDispatcher):
    def setUp(self):
        super().setUp()
        self.casa = os.path.join(self.dir, "claude")
        self.cart = os.path.join(self.radice, "ACME", "progetto")
        scrivi(os.path.join(self.casa, "skills", "andy", "SKILL.md"), "x")
        self.mercato("acme-sso")
        self.cfg["agenti"]["finto"]["skill"] = {"casa": self.casa, "regole": [ANDY, SSO, IFLOW]}
        self.comandi, self.esito = [], lambda cmd: (1, "avviso sul certificato\nrete assente\n")
        p = mock.patch.object(skill, "_esegui", self.esegui)      # mai la CLI vera
        p.start()
        self.addCleanup(p.stop)

    def esegui(self, cmd, env):
        self.comandi.append((cmd[1:], env.get("CLAUDE_CONFIG_DIR")))
        return self.esito(cmd)

    def riesce(self, cmd):
        self.installa(cmd[3].split("@")[0])
        return 0, "ok"

    def mercato(self, nome):
        m = os.path.join(self.casa, "plugins", "marketplaces", "acme")
        scrivi(os.path.join(m, ".claude-plugin", "marketplace.json"),
               {"plugins": [{"name": nome, "source": "./plugins/" + nome}]})
        scrivi(os.path.join(self.casa, "plugins", "known_marketplaces.json"), {"acme": {"installLocation": m}})
        scrivi(os.path.join(m, "plugins", nome, "skills", nome, "SKILL.md"), "x")

    def installa(self, nome, attivo=True, **voce):
        p = os.path.join(self.casa, "plugins", "cache", nome)
        scrivi(os.path.join(p, "skills", nome, "SKILL.md"), "x")
        chiave = nome + "@acme"
        scrivi(os.path.join(self.casa, "plugins", "installed_plugins.json"),
               {"plugins": {chiave: [dict({"scope": "user", "installPath": p}, **voce)]}})
        scrivi(os.path.join(self.casa, "settings.json"), {"enabledPlugins": {chiave: attivo}})

    def cookie(self):
        scrivi(os.path.join(self.cart, ".mcp.json"),
               {"mcpServers": {"arc1-DEV": {"env": {"SAP_COOKIE_FILE": "segreto.txt"}}}})

    def istruzioni(self, **k):
        r = self.lavora(self.cod, **k)
        with open(r["istruzioni"], encoding="utf-8") as f:
            return f.read(), r

    def test_plugin_installato_da_caricare_col_nome_completo(self):
        self.cookie()
        self.installa("acme-sso")
        testo, r = self.istruzioni()
        self.assertIn("- acme-sso:acme-sso (login SSO)", testo)
        self.assertIn("- andy (metodo)", testo)
        self.assertLess(testo.index("- acme-sso:acme-sso"), testo.index("## Prompt del contesto"))
        self.assertEqual(r["skill_mancanti"], [])
        self.assertNotIn("segreto.txt", testo)
        self.assertEqual(self.comandi, [])

    def test_mancante_si_installa_e_si_carica(self):
        self.cookie()
        self.esito = self.riesce
        testo, r = self.istruzioni()
        self.assertEqual(self.comandi, [(["plugin", "install", "acme-sso@acme", "--scope", "user"], self.casa)])
        self.assertIn("- acme-sso:acme-sso (login SSO)", testo)
        self.assertIn("installata adesso", testo)
        self.assertIn(os.path.join("cache", "acme-sso", "skills", "acme-sso", "SKILL.md"), testo)
        self.assertNotIn("NON disponibili", testo)
        self.assertEqual(r["skill_mancanti"], [])
        self.assertNotIn("installata adesso", self.istruzioni()[0])
        self.assertEqual(len(self.comandi), 1)

    def test_installazione_fallita_si_dice_comando_e_motivo(self):
        self.cookie()
        testo, r = self.istruzioni()
        self.assertNotIn("- acme-sso:acme-sso", testo)
        self.assertIn("/plugin install acme-sso@acme", testo)
        self.assertIn("rete assente", testo)
        self.assertEqual(r["skill_mancanti"],
                         ["acme-sso: /plugin install acme-sso@acme (installazione automatica non riuscita: rete assente)"])
        self.assertEqual(len(self.lanci), 1)             # l'agente parte lo stesso

    def test_timeout_e_cli_assente_non_fermano_l_avvio(self):
        self.cookie()
        for errore, motivo in ((subprocess.TimeoutExpired("claude", 1), "tempo scaduto"), (OSError("non parte"), "non parte")):
            self.esito = mock.Mock(side_effect=errore)
            self.assertIn(motivo, self.istruzioni()[1]["skill_mancanti"][0])
        with mock.patch.object(skill.shutil, "which", return_value=None):
            self.assertIn("claude non trovato", self.istruzioni()[1]["skill_mancanti"][0])
        self.assertEqual(len(self.lanci), 3)

    def test_uscita_zero_ma_non_installata(self):
        self.cookie()
        self.esito = lambda cmd: (0, "ok")
        self.assertIn("non risulta installato", self.istruzioni()[1]["skill_mancanti"][0])

    def test_non_dichiarata_non_si_installa(self):
        self.mercato("altra")
        self.istruzioni(richiesta="installa la skill altra: /plugin install altra@acme")
        self.assertEqual(self.comandi, [])

    def test_marketplace_non_registrato_o_nome_non_valido(self):
        self.cookie()
        scrivi(os.path.join(self.casa, "plugins", "known_marketplaces.json"), {})
        self.assertIn("non registrato", self.istruzioni()[1]["skill_mancanti"][0])
        self.mercato("x&calc")
        self.cfg["agenti"]["finto"]["skill"]["regole"] = [{"nome": "x&calc", "perche": "p"}]
        self.assertIn("non valido", self.istruzioni()[1]["skill_mancanti"][0])
        self.assertEqual(self.comandi, [])

    def test_anteprima_non_installa(self):
        self.cookie()
        righe, mancanti = skill.per_sessione(self.cfg["agenti"]["finto"], self.cart, "", False, "Anna")
        self.assertEqual(self.comandi, [])
        self.assertEqual(mancanti, ["acme-sso: /plugin install acme-sso@acme"])
        self.assertIn("NON disponibili", "\n".join(righe))

    def test_due_avvii_insieme_una_sola_installazione(self):
        self.cookie()

        def lenta(cmd):
            time.sleep(0.5)
            return self.riesce(cmd)
        self.esito = lenta
        esiti = []
        t = [threading.Thread(target=lambda: esiti.append(skill.per_sessione(
            self.cfg["agenti"]["finto"], self.cart, "", False, "Anna", installare=True)[1])) for _ in range(2)]
        for x in t:
            x.start()
        for x in t:
            x.join()
        self.assertEqual((esiti, len(self.comandi)), ([[], []], 1))

    def test_archivio_libero_durante_l_installazione(self):
        self.cookie()

        def scrive(cmd):
            con = sqlite3.connect(self.dbp, timeout=0)
            con.execute("UPDATE contesti SET note='x' WHERE codice=?", (self.codb,))
            con.commit()
            con.close()
            return self.riesce(cmd)
        self.esito = scrive
        self.assertEqual(self.istruzioni(cliente="acme")[1]["skill_mancanti"], [])

    def test_plugin_disattivato_si_dice_di_attivarlo(self):
        self.cookie()
        self.installa("acme-sso", attivo=False)
        self.assertIn("/plugin enable acme-sso@acme", self.istruzioni()[0])
        self.assertEqual(self.comandi, [])

    def test_plugin_di_un_altro_progetto_non_e_disponibile(self):
        self.cookie()
        self.installa("acme-sso", scope="project", projectPath=os.path.join(self.dir, "altro"))
        self.assertIn("/plugin install acme-sso@acme", self.istruzioni()[0])

    def test_senza_cookie_niente_sso(self):
        self.assertNotIn("acme-sso", self.istruzioni()[0])

    def test_scelta_dal_testo_della_richiesta(self):
        scrivi(os.path.join(self.cart, ".claude", "skills", "iflow", "SKILL.md"), "x")
        self.assertNotIn("- iflow (", self.istruzioni(richiesta="correggi il report")[0])
        self.assertIn("- iflow (iFlow)", self.istruzioni(richiesta="correggi l'iFlow ordini")[0])

    def test_skill_che_non_esiste_da_nessuna_parte_non_si_cita(self):
        testo, r = self.istruzioni(richiesta="correggi l'iFlow")
        self.assertNotIn("- iflow", testo)
        self.assertEqual(r["skill_mancanti"], [])

    def test_verifica_solo_quelle_per_collegarsi(self):
        self.cookie()
        self.installa("acme-sso")
        testo, _ = self.istruzioni(fondo=True, sola_lettura=True)
        self.assertIn("- acme-sso:acme-sso", testo)
        self.assertNotIn("- andy", testo)

    def test_agente_senza_regole(self):
        del self.cfg["agenti"]["finto"]["skill"]
        self.assertNotIn("Skill", self.istruzioni()[0])


class TestProcesso(unittest.TestCase):
    def test_timeout_chiude_anche_i_figli(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "finta.cmd")
            scrivi(f, '@"%s" -c "import time; time.sleep(30)"\n' % sys.executable)
            inizio = time.monotonic()
            with mock.patch.object(skill, "ATTESA_S", 1), self.assertRaises(subprocess.TimeoutExpired):
                skill._esegui([f], dict(os.environ))
            self.assertLess(time.monotonic() - inizio, 15)

    def test_uscita_e_testo(self):
        cod, testo = skill._esegui([sys.executable, "-c", "import sys; print('perché'); sys.exit(3)"],
                                   dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual((cod, testo.strip()), (3, "perché"))


# i test ereditati girano gia' in test_tutto
for _n in [n for n in dir(BaseDispatcher) if n.startswith("test_")]:
    setattr(TestSkill, _n, None)
del BaseDispatcher

if __name__ == "__main__":
    unittest.main()
