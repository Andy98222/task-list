"""Firme delle mail: contatti, loghi, banner e avvisi legali non entrano nei task.

Decide solo la posizione, senza IA: la firma e' il blocco che comincia dal nome del mittente (o dopo i saluti) ed e' seguito da
contatti. Vale per ogni messaggio della conversazione citata, ognuno col suo mittente. Le immagini ripetute non bastano come
indizio: anche gli screenshot tornano in ogni risposta. Nel dubbio non si toglie nulla."""
import html
import re
import struct
import unicodedata
from html.parser import HTMLParser

VICINE = 12              # righe piene entro cui, dopo il nome, devono comparire dei contatti
FRASE = 40               # da questa lunghezza una riga senza contatti e' testo, non firma
ALTEZZA_MAX = 350        # pixel: loghi e banner sono piu' bassi; un'immagine piu' alta e' uno screenshot incollato in fondo
IMG = "\x00"

RE_LINK = re.compile(r"<\s*(?:h(?:tt|xx)ps?|mailto|tel):[^>]*>?", re.I)
RE_CONTATTO = re.compile(r"[\w.+-]+@[\w-]+(?:\[?\.\]?[\w-]+)+|\bwww\[?\.|\blinkedin\b|\bS\.\s?[pr]\.\s?[al]\b|\+\s?\d{2}\)?[\s.]?\d|"
                         r"\b(?:tel|mob|cell|phone|fax|mobile|telefono|cellulare)\b\W{0,6}\d", re.I)
RE_TELEFONO = re.compile(r"\+\s?\d{2}\)?[\s.]?\d|\b(?:tel|mob|cell|phone|mobile)\b\W{0,6}\d", re.I)
RE_AVVISO = re.compile(r"rispetta l.ambiente|non stampare questa|before printing|informazioni contenute in quest|(?:e-?mail|message)\b.{0,60}\bintended "
                       r"(?:only|solely)|messaggio .{0,60}(?:riservat|confidenzial)|\bGDPR\b|2016/679|confidentiality notice", re.I)
RE_SALUTI = re.compile(r"\W*(?:grazie|saluti|un saluto|(?:cordiali|distinti|cari) saluti|cordialmente|buona giornata|buon lavoro|thanks?|"
                       r"(?:best|kind) regards|regards)\b.{0,25}", re.I)
RE_DA = re.compile(r"\W*(?:Da|From|Von|De|Od)\s*:\s*(.+)", re.I)
RE_QUANDO = re.compile(r"\W*(?:Inviato|Sent|Data|Date|Gesendet|Envoyé|Wysłano)\s*:", re.I)
RE_CAMPO = re.compile(r"\W*[^\W\d]{1,12}\s*:")                   # A:, Cc:, Oggetto:, Subject:...
RE_CITA = re.compile(r"\W*(?:On|Il|Am|Le)\b.*\d\d[:.]\d\d(?:\s?[AP]M)?,?\s+(.*?)\s*(?:<.*)?(?:wrote|ha scritto|schrieb|a écrit)\s*:\W*", re.I)
RE_STACCO = re.compile(r"\s*-{4,}[^-]+-{4,}\s*")                 # ----- Messaggio originale -----
RE_PERSONA = re.compile(r"[^\W\d_a-z][\w'’]+(?: [^\W\d_a-z][\w'’.]+){1,3}")


def _senza_link(r):
    return " ".join(RE_LINK.sub(" ", r).replace("\u200b", "").split())


def _nome(t):
    t = unicodedata.normalize("NFKD", _senza_link(t))
    return " ".join(re.findall(r"[a-z]+", "".join(c for c in t if not unicodedata.combining(c)).lower()))


def _messaggi(righe, mittente):
    """-> [(inizio, fine, mittente)] dei messaggi della conversazione, intestazioni escluse."""
    out, inizio, chi = [], 0, mittente
    for i, r in enumerate(righe):
        m = RE_DA.fullmatch(r.strip())
        if m and any(RE_QUANDO.match(x) for x in righe[i + 1:i + 5]):
            out.append((inizio, i, chi))
            inizio, chi = i + 1, re.split(r"[<\[(]", m.group(1))[0].strip(' "\'')
            while inizio < len(righe) and RE_CAMPO.match(righe[inizio]):
                inizio += 1
        elif not m and (RE_STACCO.fullmatch(r) or (c := RE_CITA.fullmatch(r.strip()))):
            out.append((inizio, i, chi))
            inizio, chi = i + 1, "" if RE_STACCO.fullmatch(r) else c.group(1)
    return out + [(inizio, len(righe), chi)]


def _inizio_firma(piene, testi, chi):
    """Posizione, fra le righe piene, da cui parte la firma; None se non c'e'."""
    nome = _nome(chi)
    varianti = {nome, " ".join(reversed(nome.split()))} if " " in nome else set()

    def contatti(k):
        return sum(bool(RE_CONTATTO.search(testi[i])) for i in piene[k:k + VICINE])
    for k in range(len(piene)):
        for n in range(1, 5):                        # nome e cognome possono stare in celle diverse
            t = _nome(" ".join(testi[i] for i in piene[k:k + n]))
            # "Ing. Mario Rossi" solo su una riga: su piu' righe si prenderebbe anche la fine del messaggio
            if any(t == v or (n == 1 and t.endswith(" " + v) and len(t) - len(v) <= 8) for v in varianti) and contatti(k + n):
                return k
    for k in range(len(piene)):
        if RE_SALUTI.fullmatch(testi[piene[k]]) and contatti(k + 1) > 1 and len(testi[piene[k + 1]]) < FRASE:
            return k + 1
        # casella condivisa: firma una persona diversa dal mittente. Dopo i due punti e' un recapito che serve
        vicine = [testi[i] for i in piene[k + 1:k + 6]]
        if RE_PERSONA.fullmatch(testi[piene[k]]) and not (k and testi[piene[k - 1]].endswith(":")) \
                and sum(bool(RE_CONTATTO.search(t)) for t in vicine) > 1 and any(RE_TELEFONO.search(t) for t in vicine):
            return k
    return None


def _in_firma(righe, mittente):
    """Indici delle righe che appartengono a una firma."""
    testi, via = [_senza_link(r) for r in righe], set()
    for a, b, chi in _messaggi(righe, mittente):
        piene = [i for i in range(a, b) if testi[i] and not testi[i].startswith(IMG) and re.search(r"\w", testi[i])]
        k = _inizio_firma(piene, testi, chi)
        if k is not None:
            fine = b
            for j in range(k, len(piene)):
                if RE_AVVISO.search(testi[piene[j]]):
                    break
                if len(testi[piene[j]]) >= FRASE and not any(RE_CONTATTO.search(testi[i]) or RE_AVVISO.search(testi[i]) for i in piene[j:j + 5]):
                    fine = piene[j]
                    break
            via |= set(range(piene[k], fine))
        avviso = next((i for i in piene if RE_AVVISO.search(testi[i]) and (k is None or i >= piene[k])), None)
        if avviso is not None and k is not None:
            via |= set(range(avviso, b))
    return via


def pulisci(testo, mittente=""):
    """Il testo senza firme; se non resterebbe niente, com'era."""
    righe = re.split(r"\r\n|\r|\n", testo or "")
    via = _in_firma(righe, mittente)
    if not via:
        return testo
    # al posto della firma resta una riga vuota se dopo il messaggio continua
    out = "\n".join("" if i in via or not r.replace("\u200b", "").strip() else r for i, r in enumerate(righe) if i not in via or i - 1 not in via)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", out).strip() or testo


class _Righe(HTMLParser):
    A_CAPO = {"p", "div", "br", "tr", "td", "table", "li", "h1", "h2", "h3", "hr", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.righe, self.muto = [""], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "title"):
            self.muto += 1
        elif tag == "img":
            src = dict(attrs).get("src") or ""
            if src.lower().startswith("cid:"):
                self.righe += [IMG + html.unescape(src[4:]).strip(), ""]
        elif tag in self.A_CAPO:
            self.righe.append("")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title"):
            self.muto = max(0, self.muto - 1)
        elif tag in self.A_CAPO:
            self.righe.append("")

    def handle_data(self, data):
        if not self.muto:
            self.righe[-1] += " ".join(data.split()) + " "


def immagini_firma(corpo_html, mittente=""):
    """Content-ID delle immagini che nel corpo HTML stanno dentro una firma e mai altrove."""
    p = _Righe()
    p.feed(corpo_html or "")
    p.close()
    via = _in_firma(p.righe, mittente)
    dentro = {r[1:] for i, r in enumerate(p.righe) if r.startswith(IMG) and i in via}
    return dentro - {r[1:] for i, r in enumerate(p.righe) if r.startswith(IMG) and i not in via}


def altezza(percorso):
    """Altezza in pixel di PNG, GIF e JPEG; 0 se non si capisce."""
    with open(percorso, "rb") as f:
        b = f.read()
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return struct.unpack(">I", b[20:24])[0]
    if b[:3] == b"GIF" and len(b) >= 10:
        return struct.unpack("<H", b[8:10])[0]
    i = 2 if b[:2] == b"\xff\xd8" else len(b)
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
        elif 0xC0 <= b[i + 1] <= 0xCF and b[i + 1] not in (0xC4, 0xC8, 0xCC):
            return struct.unpack(">H", b[i + 5:i + 7])[0]
        elif b[i + 1] == 0xFF:
            i += 1
        else:
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return 0


def senza_firma(allegati, cid, corpo_html, mittente=""):
    """Gli allegati tranne loghi e banner della firma. cid: Content-ID di ognuno, vuoto se e' un allegato vero."""
    della_firma = immagini_firma(corpo_html, mittente)
    return [a for a, c in zip(allegati, list(cid) + [""] * len(allegati)) if c not in della_firma or not 0 < altezza(a) < ALTEZZA_MAX]
