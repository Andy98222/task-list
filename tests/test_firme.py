"""Firme delle mail: testo e immagini del blocco sotto il nome del mittente non entrano nei task; gli screenshot si'."""
import json
import os
import struct
import sys
import tempfile
import unittest
import unittest.mock

QUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [QUI, os.path.join(QUI, "tests")]
import firme  # noqa: E402
import fonti  # noqa: E402

LINK = " <https://eur01.safelinks.protection.outlook.com/?url=https%3A%2F%2Fwww.acme.example%2F&data=05> "
SPLIT = "\t\u200b\u200b\t\nAnna\t \tBianchi\t\nProject Manager\t\n" + LINK + "\t\nVia Roma, 1\t\n20100 Milano (MI)\t\nTel: \t(+39) 02.000000 <tel:(+39)%2002000000> \t\n" \
        "E\u2011Mail: \tanna.bianchi@acme.example <mailto:anna.bianchi@acme.example> \t\n" + LINK + "\t\n" \
        "Rispetta l'ambiente: se non ti è necessario non stampare questa mail.\nThis e-mail (including attachments) is intended only for the recipient(s) named above.\n" \
        "Le informazioni contenute in questo messaggio sono riservate e confidenziali.\n"
ONE_LINE = "Mario Rossi\nSAP Consultant\nmario.rossi@acme.example <mailto:mario.rossi@acme.example>  | +39 340 0000000\nAcme S.p.A. - Sede di Milano\nwww.acme.example" + LINK + " | Linkedin" + LINK + "\n"
HEADER = "________________________________\nDa: Mario Rossi <mario.rossi@acme.example>\nInviato: lunedì 28 dicembre 2026 10:00\nA: Anna Bianchi <anna.bianchi@acme.example>\nOggetto: R: prova\n"


class TestText(unittest.TestCase):
    def test_signature_and_disclaimer_go_away_the_message_stays(self):
        self.assertEqual(firme.pulisci("Ciao.\nServe il metodo POST\n" + SPLIT, "Anna Bianchi"), "Ciao.\nServe il metodo POST")

    def test_every_message_of_the_thread_with_its_own_sender(self):
        t = firme.pulisci("Ok grazie\n" + SPLIT + HEADER + "Ciao Anna,\nriprova ora\nSaluti\n" + ONE_LINE, "Anna Bianchi")
        self.assertIn("Oggetto: R: prova\nCiao Anna,\nriprova ora\nSaluti", t)
        for x in ("Project Manager", "SAP Consultant", "ambiente", "linkedin", "Linkedin", "S.p.A."):
            self.assertNotIn(x, t)

    def test_links_already_disabled(self):
        t = ("Vedi sotto\n" + ONE_LINE).replace("https", "hxxps").replace(".example", "[.]example")
        self.assertEqual(firme.pulisci(t, "Mario Rossi"), "Vedi sotto")

    def test_closing_formula_when_the_name_is_different(self):
        self.assertEqual(firme.pulisci("Ti confermo la modifica.\nCordiali saluti\nUfficio Acquisti\nTel. 02 000000\nacquisti@acme.example\n", "Portale"),
                         "Ti confermo la modifica.\nCordiali saluti")

    def test_nothing_is_cut_without_contacts(self):
        for t in ("Grazie,\nLuca", "Il cliente è:\nMario Rossi\nva creato in PRD", "Grazie\nPuoi scrivere a supporto@acme.example entro domani per avere il report completo?", ""):
            self.assertEqual(firme.pulisci(t, "Mario Rossi"), t)

    def test_text_written_after_the_signature_stays(self):
        t = firme.pulisci("Ecco\n" + ONE_LINE + "\nPS: ricordati di rilasciare anche la CR del report entro venerdì sera\nciao\n", "Mario Rossi")
        self.assertEqual(t, "Ecco\n\nPS: ricordati di rilasciare anche la CR del report entro venerdì sera\nciao")

    def test_a_header_without_address_is_not_a_signature(self):
        head = "Da: Mario Rossi \nInviato: venerdì 20 novembre 2026 10:30\nA: Anna Bianchi <anna.bianchi@acme.example>\nOggetto: prova\n"
        self.assertEqual(firme.pulisci("Ok\n" + head + "Controlla il layout\nGrazie\n" + ONE_LINE, "Anna Bianchi"), "Ok\n" + head + "Controlla il layout\nGrazie")

    def test_other_ways_to_quote_a_message(self):
        for quote in ("On Wed, Dec 9, 2026 at 11:15\u202fAM Anna Bianchi <a@acme.example> wrote:", "Il giorno mer 9 dic 2026 alle ore 11:15 Anna Bianchi <a@acme.example> ha scritto:",
                      "---------- Forwarded message ---------", "-----Messaggio originale-----", "Od: Anna Bianchi\nWysłano: wtorek 1"):
            t = firme.pulisci("Ciao\n" + ONE_LINE + quote + "\nCan we have a call at 16:00?\n" + SPLIT, "Mario Rossi")
            self.assertEqual(t, "Ciao\n\n" + quote + "\nCan we have a call at 16:00?" + ("" if "Anna" in quote else t.split("16:00?")[1]), quote)

    def test_shared_mailbox_signed_by_a_person(self):
        self.assertEqual(firme.pulisci("Bianco = Release 2025\n\nSimone Neri\n\nAcme S.p.A.\n\nTel. +39 02 000000\n\ne-mail: magazzino@acme.example\n", "magazzino@acme.example"), "Bianco = Release 2025")

    def test_contact_details_given_as_information_stay(self):
        t = "Il referente è:\nSimone Neri\nTel. +39 02 000000\nsimone.neri@acme.example\nchiamalo domani"
        self.assertEqual(firme.pulisci(t, "Anna Bianchi"), t)

    def test_a_mail_made_only_of_the_signature_stays(self):
        self.assertEqual(firme.pulisci(ONE_LINE, "Mario Rossi"), ONE_LINE)


def html(*parts):
    return "<html><head><style>p{color:red}</style></head><body>" + "".join(p if p.startswith("<") else "<p>%s</p>" % p for p in parts) + "</body></html>"


def img(cid):
    return '<p><img width=100 src="cid:%s" alt="x"></p>' % cid


SIGN = ("<table><tr><td>Anna</td><td>Bianchi</td></tr><tr><td>Tel: (+39) 02.000000</td></tr></table>", "<p>anna.bianchi@acme.example</p>")


class TestImages(unittest.TestCase):
    def test_only_the_images_inside_the_signature(self):
        h = html("Ecco l'errore", img("err@1"), *SIGN, img("logo@1"), img("auguri@1"), "Rispetta l'ambiente: non stampare",
                 "<p><b>Da:</b> Mario Rossi &lt;m@x.example&gt;<br><b>Inviato:</b> ieri<br><b>A:</b> Anna</p>", "vecchio errore", img("old@1"),
                 "Mario Rossi", "m@x.example | +39 340 0000000", img("logo@2"))
        self.assertEqual(firme.immagini_firma(h, "Anna Bianchi"), {"logo@1", "auguri@1", "logo@2"})

    def test_no_html_no_images(self):
        self.assertEqual(firme.immagini_firma("", "Anna"), set())


class TestExtraction(unittest.TestCase):
    def png(self, name, w, h):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", w, h))
        return p

    def read(self, **k):
        self.tmp = tempfile.mkdtemp()
        a, b, c, d = self.png("1.png", 800, 200), self.png("2.png", 900, 300), self.png("3.png", 1200, 700), self.png("4.png", 300, 100)
        mail = {"id": "1", "data_mail": "2026-12-28 10:00", "data_iso": "2026-12-28T10:00:00", "mittente": "Anna Bianchi", "oggetto": "o",
                "corpo": "Ciao\n" + SPLIT + HEADER + "x" * 4000, "allegati": [a, b, c, d], "cid": ["err@1", "banner@1", "shot@1", ""],
                "html": html(img("err@1"), *SIGN, img("banner@1"), img("shot@1"))}

        def run(cmd, **kw):
            with open(cmd[cmd.index("-Out") + 1], "w", encoding="utf-8") as f:
                json.dump([mail], f)
            return unittest.mock.Mock(returncode=0, stdout="", stderr="")
        with unittest.mock.patch.object(fonti.subprocess, "run", run):
            return fonti.OutlookInboxSource({"mail": k, "utente": {}}, QUI).fetch_since("2026-12-01T00:00:00", self.tmp).elements[0]

    def names(self, e):
        return [os.path.basename(p) for p in e["allegati"]]

    def test_signature_images_dropped_but_tall_ones_are_screenshots(self):
        e = self.read()
        self.assertEqual(self.names(e), ["1.png", "3.png", "4.png"])
        self.assertTrue(e["testo"].startswith("Ciao\n") and "xxxx" in e["testo"] and len(e["testo"]) == 3000)
        self.assertNotIn("Project Manager", e["testo"])
        self.assertFalse({"html", "cid"} & set(e))

    def test_can_be_switched_off(self):
        e = self.read(togli_firme=False)
        self.assertEqual(len(e["allegati"]), 4)
        self.assertIn("Project Manager", e["testo"])


if __name__ == "__main__":
    unittest.main()
