"""Filtri in ingresso: domini ammessi e parole bloccate. Li applica il codice, prima di qualunque IA."""
import os
import subprocess
import sys
import unittest

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import aggiorna  # noqa: E402
import db  # noqa: E402
import filtri  # noqa: E402
import impostazioni  # noqa: E402
from test_tutto import CFG, Base, IAFinta, giro_finto, mail  # noqa: E402


def cfg(**s):
    return dict(CFG, sicurezza=s, utente={"email": "io@acme.it"})


def msg(testo, email="a@clientea.example", nome="Anna", mio=False, allegati=()):
    return {"data": "2026-12-21 10:00", "testo": "[21/12 10:00] %s: %s" % (nome, testo), "email": email, "nome": nome, "mio": mio,
            "allegati": list(allegati)}


def chat(*messaggi):
    return {"fonte": "teams", "rif": "teams:1:9", "data": "2026-12-21 10:00", "data_iso": "2026-12-21T10:00:00", "mittente": "Anna, Bruno",
            "email": "", "oggetto": "Chat con Anna", "testo": "\n".join(m["testo"] for m in messaggi), "messaggi": list(messaggi), "link": "",
            "allegati": [a for m in messaggi for a in m["allegati"]]}


class TestParole(unittest.TestCase):
    def bloccata(self, testo, *parole):
        return bool(filtri.parola_bloccata(testo, filtri.compila(parole or ("password*",))))

    def test_asterisco_finale(self):
        for t in ("la password è x", "PASSWORD: x", "Password123!", "passwords", "(password)", "a\npassword\nb"):
            self.assertTrue(self.bloccata(t), t)
        for t in ("parola", "passo", "nuovapassword", ""):
            self.assertFalse(self.bloccata(t), t)

    def test_altre_posizioni_e_frasi(self):
        self.assertTrue(self.bloccata("nuovapassword1", "*password*"))
        self.assertFalse(self.bloccata("pins", "pin"))
        self.assertTrue(self.bloccata("il Codice  di\naccesso", "codice di accesso"))
        self.assertFalse(self.bloccata("aXb", "a.b"))              # i caratteri speciali valgono per quello che sono

    def test_caratteri_invisibili_e_larghi(self):
        self.assertTrue(self.bloccata("pass\u200bword"))
        self.assertTrue(self.bloccata("\uff50\uff41\uff53\uff53word"))


class TestDomini(unittest.TestCase):
    def passa(self, e, *domini):
        return bool(filtri.filtra([e], cfg(domini_ammessi=list(domini), parole_bloccate=[]))[0])

    def test_predefinito_tutti(self):
        puliti, bloccati, _ = filtri.filtra([mail(1, "x"), dict(mail(2, "y"), email="")], cfg())
        self.assertEqual((len(puliti), len(bloccati)), (2, 0))

    def test_ricevute(self):
        self.assertTrue(self.passa(mail(1, "x"), "clientea.example"))
        self.assertTrue(self.passa(dict(mail(1, "x"), email="a@posta.clientea.example"), "clientea.example"))
        self.assertTrue(self.passa(dict(mail(1, "x"), email="io@acme.it"), "clientea.example"))         # promemoria a se stesso
        for email in ("a@falsoclientea.example", "a@clientea.example.truffa.com", "b@acme.it", "", "/o=exch/cn=x"):
            self.assertFalse(self.passa(dict(mail(1, "x"), email=email), "clientea.example"), email)

    def test_inviate_contano_tutti_i_destinatari(self):
        e = dict(mail(1, "x"), fonte="mail-inviata", email="")
        self.assertTrue(self.passa(dict(e, destinatari=["a@clientea.example", "io@acme.it"]), "clientea.example"))
        self.assertFalse(self.passa(dict(e, destinatari=["a@clientea.example", "b@gmail.com"]), "clientea.example"))
        self.assertFalse(self.passa(dict(e, destinatari=[]), "clientea.example"))


class TestChat(unittest.TestCase):
    def test_toglie_solo_i_messaggi_bloccati(self):
        e = chat(msg("ciao", allegati=["a.png"]), msg("password: x", nome="Bruno", allegati=["b.png"]))
        puliti, bloccati, conta = filtri.filtra([e], cfg())
        self.assertEqual(bloccati, [])
        self.assertEqual((puliti[0]["testo"], puliti[0]["allegati"], puliti[0]["mittente"]), ("[21/12 10:00] Anna: ciao", ["a.png"], "Anna"))
        self.assertEqual(len(puliti[0]["messaggi"]), 1)
        self.assertEqual(dict(conta), {"parola password*": 1})
        self.assertEqual(len(e["messaggi"]), 2)

    def test_domini_e_messaggi_miei(self):
        e = chat(msg("si"), msg("no", email="x@gmail.com"), msg("ignoto", email=""), msg("mio", email="", mio=True))
        puliti, _, conta = filtri.filtra([e], cfg(domini_ammessi=["clientea.example"]))
        self.assertEqual([m["testo"].split(": ")[1] for m in puliti[0]["messaggi"]], ["si", "mio"])
        self.assertEqual(dict(conta), {"dominio gmail.com": 1, "dominio sconosciuto": 1})

    def test_restano_solo_i_miei_o_nessuno(self):
        for mm in ([msg("password")], [msg("password"), msg("mio", mio=True)]):
            puliti, bloccati, _ = filtri.filtra([chat(*mm)], cfg())
            self.assertEqual((len(puliti), len(bloccati)), (0, 1))


class TestGiroFiltri(Base):
    def test_bloccata_non_arriva_a_ia_ne_archivio_e_non_si_rilegge(self):
        finta, chiesti = IAFinta([("nuovo", "N1")]), []

        class Valutatore:
            nome = "finto"

            def valuta(self, elementi):
                chiesti.extend(e["rif"] for e in elementi)
                return {}
        buona, cattiva = mail(1, "ordine"), dict(mail(2, "accesso"), testo="La Password è Segreta99")
        for _ in range(2):
            st = self.giro([buona, cattiva], finta, valutatori=[Valutatore()])
            self.assertEqual(st["bloccati"], 1 if _ == 0 else 0)
        self.assertEqual(chiesti, ["M1"])
        self.assertFalse(any("Segreta99" in p for p in finta.chiamate))
        with open(self.db, "rb") as f:
            self.assertNotIn(b"Segreta99", f.read())
        with db.apri(self.db) as con:
            self.assertEqual(db.quarantena(con), [])

    def test_nel_registro_solo_il_conteggio(self):
        with self.assertLogs(level="INFO") as log:
            self.giro([dict(mail(1, "oggetto riservato"), testo="password abc")], IAFinta([]))
        testo = "\n".join(log.output)
        self.assertIn("parola password*: 1", testo)
        self.assertNotIn("riservato", testo)

    def test_teams_chiede_le_email_solo_se_servono(self):
        for domini, attesa in ((["*"], False), (["clientea.example"], True)):
            visti = []
            giro_finto(self.dir, cfg(domini_ammessi=domini, attivo=False), estrai_m=lambda *a: [], esegui=IAFinta([]), dbpath=self.db,
                          estrai_t=lambda c, d, t, cfg_t, *a: visti.append(bool(cfg_t.get("con_email"))) or ("2026-12-21T12:00:00", [], []))
            self.assertEqual(visti, [attesa])

    def test_chiamate_col_titolo_nascosto_ma_con_le_ore(self):
        def ch(i, titolo, chi="Anna"):
            return {"rif": "c%d" % i, "inizio": "2026-12-21 1%d:00" % i, "fine": "2026-12-21 1%d:30" % i, "titolo": titolo, "partecipanti": chi,
                    "tipo": "riunione"}
        giro_finto(self.dir, cfg(attivo=False), estrai_m=lambda *a: [], esegui=IAFinta([]), dbpath=self.db,
                      estrai_t=lambda *a: ("2026-12-21T12:00:00", [], [ch(0, "SAL ClienteA"), ch(1, "Password di rete"), ch(2, "password vpn")]))
        with db.apri(self.db) as con:
            righe = [tuple(r) for r in con.execute("SELECT titolo,inizio FROM ts_chiamate ORDER BY inizio")]
        self.assertEqual(righe[0][0], "SAL ClienteA")
        self.assertEqual(len({t for t, _ in righe}), 3)            # titoli distinti: il cliente scelto per uno non passa all'altro
        self.assertFalse(any("assword" in t for t, _ in righe))

    def test_testo_della_pagina(self):
        st = {"nuovi": 0, "aggiornati": 0, "riaperti": 0}
        self.assertEqual(aggiorna._descrivi(dict(st, bloccati=2)), "2 bloccati dai filtri")
        self.assertEqual(aggiorna._descrivi(st), "nessuna novità")


class TestImpostazioniFiltri(unittest.TestCase):
    def voce(self, p):
        return next(v for v in impostazioni._voci({}) if v["percorso"] == p)

    def test_predefiniti(self):
        self.assertEqual(self.voce("sicurezza/domini_ammessi")["predefinito"], ["*"])
        self.assertIn("password*", self.voce("sicurezza/parole_bloccate")["predefinito"])

    def test_convalida(self):
        v = self.voce("sicurezza/domini_ammessi")
        self.assertEqual(impostazioni._elenco(v, ["*"]), ["*"])
        self.assertEqual(impostazioni._elenco(v, ["clientea.example"]), ["clientea.example"])
        for x in ([], ["a@clientea.example"], ["*.it x"]):
            with self.assertRaises(ValueError):
                impostazioni._elenco(v, x)
        p = self.voce("sicurezza/parole_bloccate")
        self.assertEqual(impostazioni._elenco(p, []), [])
        for x in ("*", "**", "* *", "a*"):                          # bloccherebbero quasi tutto
            with self.assertRaises(ValueError):
                impostazioni._elenco(p, [x])


if __name__ == "__main__":
    unittest.main()
