"""Skill da caricare all'avvio della sessione (skill.py + istruzioni del dispatcher)."""
import json
import os
import unittest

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

    def mercato(self, nome):
        m = os.path.join(self.casa, "plugins", "marketplaces", "acme")
        scrivi(os.path.join(m, ".claude-plugin", "marketplace.json"),
               {"plugins": [{"name": nome, "source": "./plugins/" + nome}]})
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

    def test_non_installata_si_dice_col_comando(self):
        self.cookie()
        testo, r = self.istruzioni()
        self.assertNotIn("- acme-sso:acme-sso", testo)
        self.assertIn("/plugin install acme-sso@acme", testo)
        self.assertEqual(r["skill_mancanti"], ["acme-sso: /plugin install acme-sso@acme"])

    def test_plugin_disattivato_si_dice_di_attivarlo(self):
        self.cookie()
        self.installa("acme-sso", attivo=False)
        self.assertIn("/plugin enable acme-sso@acme", self.istruzioni()[0])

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


# i test ereditati girano gia' in test_tutto
for _n in [n for n in dir(BaseDispatcher) if n.startswith("test_")]:
    setattr(TestSkill, _n, None)
del BaseDispatcher

if __name__ == "__main__":
    unittest.main()
