"""Skill da caricare all'avvio della sessione (skill.py + istruzioni del dispatcher)."""
import json
import os
import unittest

from test_tutto import QUI, TestDispatcher as BaseDispatcher
import dispatcher
import skill

SSO = {"nome": "login-sso", "quando": {"mcp_env": "SAP_COOKIE_FILE"}, "perche": "login SSO", "verifica": True}
IFLOW = {"nome": "iflow", "quando": {"testo": "iflow|\\bcpi\\b"}, "perche": "iFlow"}
METODO = {"nome": "metodo-lavoro", "quando": {}, "perche": "metodo"}


def scrivi(percorso, dati):
    os.makedirs(os.path.dirname(percorso), exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as f:
        f.write(dati if isinstance(dati, str) else json.dumps(dati))


class TestSkill(BaseDispatcher):
    def setUp(self):
        super().setUp()
        self.casa = os.path.join(self.dir, "claude")
        self.cart = os.path.join(self.radice, "ACME", "progetto")
        scrivi(os.path.join(self.casa, "skills", "metodo-lavoro", "SKILL.md"), "x")
        self.mercato("login-sso")
        self.cfg["agenti"]["finto"]["skill"] = {"casa": self.casa, "regole": [METODO, SSO, IFLOW]}

    def mercato(self, nome):
        m = os.path.join(self.casa, "plugins", "marketplaces", "interno")
        scrivi(os.path.join(m, ".claude-plugin", "marketplace.json"),
               {"plugins": [{"name": nome, "source": "./plugins/" + nome}]})
        scrivi(os.path.join(m, "plugins", nome, "skills", nome, "SKILL.md"), "x")

    def installa(self, nome, attivo=True, **voce):
        p = os.path.join(self.casa, "plugins", "cache", nome)
        scrivi(os.path.join(p, "skills", nome, "SKILL.md"), "x")
        chiave = nome + "@interno"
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
        self.installa("login-sso")
        testo, r = self.istruzioni()
        self.assertIn("- login-sso:login-sso (login SSO)", testo)
        self.assertIn("- metodo-lavoro (metodo)", testo)
        self.assertLess(testo.index("- login-sso:login-sso"), testo.index("## Prompt del contesto"))
        self.assertEqual(r["skill_mancanti"], [])
        self.assertNotIn("segreto.txt", testo)

    def test_non_installata_si_dice_col_comando(self):
        self.cookie()
        testo, r = self.istruzioni()
        self.assertNotIn("- login-sso:login-sso", testo)
        self.assertIn("/plugin install login-sso@interno", testo)
        self.assertEqual(r["skill_mancanti"], ["login-sso: /plugin install login-sso@interno"])

    def test_plugin_disattivato_si_dice_di_attivarlo(self):
        self.cookie()
        self.installa("login-sso", attivo=False)
        self.assertIn("/plugin enable login-sso@interno", self.istruzioni()[0])

    def test_plugin_di_un_altro_progetto_non_e_disponibile(self):
        self.cookie()
        self.installa("login-sso", scope="project", projectPath=os.path.join(self.dir, "altro"))
        self.assertIn("/plugin install login-sso@interno", self.istruzioni()[0])

    def test_senza_cookie_niente_sso(self):
        self.assertNotIn("login-sso", self.istruzioni()[0])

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
        self.installa("login-sso")
        testo, _ = self.istruzioni(fondo=True, sola_lettura=True)
        self.assertIn("- login-sso:login-sso", testo)
        self.assertNotIn("- metodo-lavoro", testo)

    def test_agente_senza_regole(self):
        del self.cfg["agenti"]["finto"]["skill"]
        self.assertNotIn("Skill", self.istruzioni()[0])

    def test_regole_dell_esempio(self):
        with open(os.path.join(QUI, "config.example.json"), encoding="utf-8") as f:
            regole = json.load(f)["agenti"]["claude"]["skill"]["regole"]
        nomi = lambda testo: [r["nome"] for r in skill.richieste(regole, self.cart, testo, False)]
        self.assertNotIn("login-sso", nomi("Correggere la classe Z"))
        self.cookie()
        self.assertIn("login-sso", nomi("Correggere la classe Z"))
        self.assertIn("sviluppo-abap", nomi("Correggere la classe Z"))
        self.assertNotIn("sviluppo-abap", nomi("Capire il prezzo"))


# i test ereditati girano gia' in test_tutto
for _n in [n for n in dir(BaseDispatcher) if n.startswith("test_")]:
    setattr(TestSkill, _n, None)
del BaseDispatcher

if __name__ == "__main__":
    unittest.main()
