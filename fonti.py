"""Fonti dei messaggi: da dove il giro legge mail e chat.

Il giro conosce solo l'interfaccia `MessageSource`. Come si legge (oggi Outlook installato e Teams nel browser, domani per
esempio un'API ufficiale) lo sa la singola classe. Per aggiungere un metodo: una classe che estende `MessageSource`,
costruttore `(cfg, cartella, name)`, registrata in `METHODS` ed etichettata in `LABELS`. Si sceglie con `mail.metodo` e
`teams.metodo` in config.json o dalla pagina Impostazioni; filtri, sicurezza, raggruppamento e archivio non cambiano."""
import datetime as dt
import json
import logging
import os
import re
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import attachments
import filtri
import firme
import ia

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RE_CITAZIONE = re.compile(r"^(?:-{3,}.*|(?:Da|From):[^\n]*\r?\n(?:Inviato|Data|Sent|Date):.*)$", re.I | re.M)
MARGINE_INVIATE = 2                           # ore: Outlook puo' mostrare in ritardo una mail inviata; i doppioni si saltano
REQUIRED_FIELDS = ("fonte", "rif", "data", "data_iso", "mittente", "oggetto", "testo")


# ---------- interfaccia ----------

@dataclass(frozen=True)
class Reading:
    """Esito di una lettura.

    elements: dizionari con REQUIRED_FIELDS e, se ci sono, email, link, allegati (percorsi di file), e inoltre:
      - posta inviata: `destinatari`, gli indirizzi di tutti i destinatari;
      - chat: `messaggi`, uno per messaggio con data, testo, nome, email, mio, allegati.
      Senza questi dati i filtri per dominio e parola bloccano piu' del necessario.
      `rif` e' l'identificativo stabile del messaggio: evita di rileggerlo due volte.
    restart_from: data ISO locale da cui ripartire al prossimo giro; vuota = resta quella di prima.
    calls: chiamate e riunioni per il timesheet."""
    elements: list
    restart_from: str = ""
    calls: list = field(default_factory=list)


class MessageSource(ABC):
    kind = ""            # mail | inviate | teams | ...: con name forma la chiave del punto di ripartenza
    name = ""            # casella o account; vuoto = principale
    required = False     # True: se non si legge il giro si ferma e riprova

    @abstractmethod
    def fetch_since(self, since, tmp):
        """-> Reading con i messaggi dopo `since` (data ISO locale). `tmp`: cartella esistente per i file temporanei,
        solo di questa fonte. Se non riesce a leggere solleva: il punto di ripartenza resta fermo."""


def check_reading(reading):
    for e in reading.elements:
        missing = [k for k in REQUIRED_FIELDS if k not in e]
        if missing:
            raise ValueError("elemento senza " + ", ".join(missing))
    return reading


# ---------- Outlook installato e Teams nel browser: script esterni ----------

TESTO_MAX = 3000


def estrai_mail(cartella, da, tmp, min_kb, cartelle=(), casella="", togli_firme=True, file=None, solo_id=""):
    """file: (tipi ammessi, MB massimi), None = solo immagini. solo_id: rilegge quella mail e basta."""
    out = os.path.join(tmp, "mail.json")
    r = subprocess.run(
        ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(cartella, "estrai_mail.ps1"),
         "-Da", da, "-Out", out, "-Allegati", os.path.join(tmp, "mail"), "-MinKB", str(min_kb),
         "-Me", ia.utente_di(cartella)["email"]] + (["-Cartelle", "|".join(cartelle)] if cartelle else [])
        + (["-Casella", casella] if casella else []) + (["-Tipi", "|".join(file[0]) or "-", "-MaxMB", str(file[1])] if file else [])
        + (["-Id", solo_id] if solo_id else []),
        capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("estrazione mail fallita: " + (r.stderr or r.stdout)[-500:])
    for riga in r.stdout.splitlines():
        if riga.startswith("cartella non trovata"):
            logging.warning("Outlook%s: %s", " " + casella if casella else "", riga)
    with open(out, encoding="utf-8-sig") as f:
        mail = json.load(f) or []
    if togli_firme:                               # prima del taglio: lo spazio va al messaggio, non alla firma
        mail = [dict(m, corpo=firme.pulisci(m.get("corpo") or "", m["mittente"]),
                     allegati=firme.senza_firma(m.get("allegati") or [], m.get("cid") or [], m.get("html"), m["mittente"])) for m in mail]
    return [{"fonte": "mail", "rif": m["id"], "data": m["data_mail"], "data_iso": m["data_iso"],
             "mittente": m["mittente"], "email": m.get("mittente_email", ""), "oggetto": m["oggetto"],
             "testo": (m.get("corpo") or "")[:TESTO_MAX], "link": "", "allegati": m.get("allegati") or []} for m in mail]


def senza_citazione(testo):
    """Solo cio' che l'utente ha scritto: la conversazione sotto e' gia' nota. Un inoltro senza testo resta intero."""
    m = RE_CITAZIONE.search(testo)
    return (testo[:m.start()].strip() if m else "") or testo


def estrai_inviate(cartella, da, casella="", miei=(), togli_firme=True):
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        r = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(cartella, "estrai_inviate.ps1"),
                            "-Da", da, "-Out", out, "-Me", ia.utente_di(cartella)["email"]]
                           + (["-Casella", casella] if casella else []) + (["-Miei", "|".join(miei)] if len(miei) > 1 else []),
                           capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError("estrazione inviate fallita: " + (r.stderr or r.stdout)[-400:])
        with open(out, encoding="utf-8-sig") as f:
            mail = json.load(f) or []
    finally:
        os.remove(out)
    if togli_firme:
        mail = [dict(m, corpo=firme.pulisci(m["corpo"] or "", m["mittente"])) for m in mail]
    return [{"fonte": "mail-inviata", "rif": m["id"], "data": m["data_iso"][:16].replace("T", " "),
             "data_iso": m["data_iso"], "mittente": "%s a %s" % (m["mittente"], m["a"]), "email": "",
             "destinatari": m.get("destinatari") or [], "oggetto": m["oggetto"], "testo": senza_citazione(m["corpo"] or "")[:TESTO_MAX], "link": "",
             "allegati": []} for m in mail]


def estrai_teams(cartella, da, tmp, cfg_t, account=""):
    os.makedirs(tmp, exist_ok=True)
    out = os.path.join(tmp, "teams.json")
    cmd = ["node", os.path.join(cartella, "teams.js"), "leggi", "--da", da, "--out", out,
           "--allegati", os.path.join(tmp, "teams"), "--max", str(cfg_t.get("max_conversazioni", 50))]
    if not cfg_t.get("riunioni", True):
        cmd.append("--no-riunioni")
    if cfg_t.get("con_email"):
        cmd.append("--email")
    if cfg_t.get("tipi"):
        cmd += ["--tipi", ",".join(cfg_t["tipi"]), "--max-mb", str(cfg_t["max_mb"])]
    if cfg_t.get("chat"):                         # rilettura di una sola chat, fino al messaggio indicato
        cmd += ["--chat", cfg_t["chat"], "--ultimo", cfg_t["ultimo"]]
    if account:
        cmd += ["--account", account]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=600,
                       cwd=cartella, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("Teams (exit %s): %s" % (r.returncode, (r.stderr or r.stdout)[-500:]))
    with open(out, encoding="utf-8") as f:
        d = json.load(f)
    return d["fino"], d["elementi"], d.get("chiamate") or []


def _cartelle_di(cartelle, casella, caselle):
    """Le cartelle in piu' di una casella: "indirizzo/percorso"; senza indirizzo sono della principale."""
    out = []
    for c in cartelle:
        primo, _, resto = c.partition("/")
        sua = primo.lower() if primo.lower() in caselle else ""
        if sua == casella:
            out.append(resto if sua else c)
    return out


class OutlookInboxSource(MessageSource):
    kind = "mail"

    def __init__(self, cfg, cartella, name=""):
        m = cfg["mail"]
        self.cartella, self.name, self.required = cartella, name, not name
        self.min_kb = m.get("immagini_min_kb", 20)
        self.strip_signatures = m.get("togli_firme", True)
        self.files = (attachments.allowed_types(cfg), attachments.max_mb(cfg))
        self.folders = _cartelle_di(m.get("cartelle") or [], name, mailboxes(cfg)[1:])

    def fetch_since(self, since, tmp):
        mail = estrai_mail(self.cartella, since, tmp, self.min_kb, self.folders, self.name, self.strip_signatures, self.files)
        # la casella serve a riconoscere la stessa mail arrivata a due indirizzi
        return Reading([dict(e, casella=self.name) for e in mail], max((e["data_iso"] for e in mail), default=""))


class OutlookSentSource(MessageSource):
    kind = "inviate"

    def __init__(self, cfg, cartella, name=""):
        self.cartella, self.name = cartella, name
        self.margin = dt.timedelta(hours=cfg["mail"].get("margine_inviate_ore", MARGINE_INVIATE))
        self.own_addresses = ia.indirizzi(cfg)
        self.strip_signatures = cfg["mail"].get("togli_firme", True)

    def fetch_since(self, since, tmp):
        start = (dt.datetime.fromisoformat(since) - self.margin).strftime("%Y-%m-%dT%H:%M:%S")
        mail = estrai_inviate(self.cartella, start, self.name, self.own_addresses, self.strip_signatures)
        return Reading(mail, max([since] + [e["data_iso"] for e in mail]))


class TeamsBrowserSource(MessageSource):
    kind = "teams"

    def __init__(self, cfg, cartella, name=""):
        self.cartella, self.name = cartella, name
        # l'indirizzo dei mittenti si chiede a Teams solo se serve a filtrarli
        self.options = dict(cfg["teams"], con_email=not filtri.tutti_i_domini(cfg),
                            tipi=attachments.allowed_types(cfg), max_mb=attachments.max_mb(cfg))

    def fetch_since(self, since, tmp):
        until, elements, calls = estrai_teams(self.cartella, since, tmp, self.options, self.name)
        return Reading(elements, until, calls)


# ---------- scelta del metodo ----------

METHODS = {"mail": {"outlook": OutlookInboxSource},
           "inviate": {"outlook": OutlookSentSource},
           "teams": {"browser": TeamsBrowserSource}}
DEFAULT_METHOD = {"mail": "outlook", "teams": "browser"}
LABELS = {"outlook": "Outlook installato sul PC", "browser": "Teams nel browser (Edge nascosto)"}


def available_methods(section):
    """Metodi che si possono scegliere: per la posta devono saper leggere sia le ricevute sia le inviate."""
    kinds = ("mail", "inviate") if section == "mail" else (section,)
    return [m for m in METHODS[kinds[0]] if all(m in METHODS[k] for k in kinds)]


def mailboxes(cfg):
    return [""] + [c.lower() for c in cfg["mail"].get("caselle") or []]


def accounts(cfg):
    return [""] + [a.lower() for a in cfg["teams"].get("account") or []]


def _create(kind, section, cfg, cartella, name):
    method = cfg[section].get("metodo") or DEFAULT_METHOD[section]
    if method not in METHODS[kind]:
        raise ValueError("metodo di lettura sconosciuto per %s: %s (disponibili: %s)" % (kind, method, ", ".join(METHODS[kind])))
    return METHODS[kind][method](cfg, cartella, name)


def create_sources(cfg, cartella):
    """Una fonte per ogni casella e account, nell'ordine in cui si leggono; quelle spente non si creano."""
    out = []
    for c in mailboxes(cfg):
        if cfg["mail"].get("attivo", True):
            out.append(_create("mail", "mail", cfg, cartella, c))
        if cfg["mail"].get("inviate", True):
            out.append(_create("inviate", "mail", cfg, cartella, c))
    if cfg["teams"].get("attivo", True):
        out += [_create("teams", "teams", cfg, cartella, a) for a in accounts(cfg)]
    return out
