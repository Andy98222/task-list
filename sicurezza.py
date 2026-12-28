"""Sicurezza degli elementi in arrivo: link disattivati e mail sospette in quarantena.

Strato astratto: config.json -> "sicurezza" -> "valutatori" e' un elenco di valutatori. Ognuno riceve gli
elementi da controllare e restituisce, per quelli sospetti, i motivi. Basta un valutatore che segnala
perche' l'elemento vada in quarantena (non arriva all'IA del raggruppamento ne' agli agenti).

Per aggiungere un valutatore (regole locali, VirusTotal, ...): una classe con `nome` e
`valuta(elementi) -> {indice: [motivi]}`, registrata in VALUTATORI con il suo "tipo".

Valutatore disponibile:
- "ia": l'IA del config (o una sua, chiave "ia") giudica mittente e link di ogni mail, senza aprire
  nulla: domini strani, che imitano aziende note o i domini interni, link che portano altrove.

Nessun link viene mai aperto: si leggono solo i testi. I link nei testi diventano non cliccabili
(hxxps://dominio[.]it/...) prima di arrivare al database, all'IA e agli agenti.
"""
import json
import os
import re
import urllib.parse

import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))
URL_RE = re.compile(r"\b(?:https?|ftp)://[^\s<>\"'\]\)]+", re.I)
SAFELINKS_RE = re.compile(r"\.safelinks\.protection\.outlook\.com$", re.I)
DOMINI_FIDATI = ["microsoft.com", "office.com", "office365.com", "sharepoint.com", "microsoftonline.com",
                 "sap.com"]
FONTI = ["mail", "teams"]


# ---------- link ----------

def _scomponi(url):
    sch, _, resto = url.partition("://")
    m = re.match(r"([^/?#]*)(.*)", resto, re.S)
    return sch, m.group(1), m.group(2)


def scarta_safelinks(url):
    """Gli URL riscritti da Outlook (safelinks) puntano al link originale nel parametro url."""
    try:
        p = urllib.parse.urlsplit(url)
        if SAFELINKS_RE.search(p.hostname or ""):
            q = urllib.parse.parse_qs(p.query).get("url")
            if q:
                return q[0]
    except ValueError:
        pass
    return url


def dominio(url):
    try:
        return (urllib.parse.urlsplit(scarta_safelinks(url)).hostname or "").lower()
    except ValueError:
        return ""


def disattiva(testo):
    """hxxps://dominio[.]it/percorso: il link resta leggibile ma non e' piu' cliccabile."""
    def sost(m):
        sch, host, resto = _scomponi(m.group(0))
        return sch.lower().replace("tt", "xx").replace("ftp", "fxp") + "://" + host.replace(".", "[.]") + resto
    return URL_RE.sub(sost, testo or "")


def link_di(testo):
    """URL presenti nel testo (safelinks risolti), senza doppioni, nell'ordine in cui compaiono."""
    visti, out = set(), []
    for m in URL_RE.finditer(testo or ""):
        u = scarta_safelinks(m.group(0).rstrip(".,;:"))
        if u not in visti:
            visti.add(u)
            out.append(u)
    return out


def _fidato(host, fidati):
    return any(host == d or host.endswith("." + d) for d in fidati)


# ---------- valutatori ----------

class ValutatoreIA:
    """Chiede all'IA (senza strumenti) se mittente e link delle mail sono sospetti."""
    nome = "ia"

    def __init__(self, cfg_v, cfg, cartella=CARTELLA, esegui=None):
        self.cfg_ia = cfg_v.get("ia") or cfg["ia"]
        self.cartella, self.esegui = cartella, esegui
        self.fidati = fidati(cfg)
        self.max_link = cfg_v.get("max_link", 30)
        self.estratto = cfg_v.get("estratto", 600)

    def _vista(self, i, e):
        email = (e.get("email") or "").lower()
        links = link_di(e.get("testo"))
        estranei = [u for u in links if not _fidato(dominio(u), self.fidati)]
        return {"n": i, "fonte": e.get("fonte", "mail"), "mittente": e.get("mittente", ""), "email": email,
                "dominio_mittente": email.rpartition("@")[2],
                "oggetto": e.get("oggetto", ""),
                "link": [disattiva(u) for u in estranei[:self.max_link]],
                "link_omessi_su_domini_fidati": len(links) - len(estranei),
                "estratto": disattiva((e.get("testo") or "")[:self.estratto])}

    def da_valutare(self, e):
        """Si salta la chiamata quando mittente e link stanno tutti su domini fidati. Di una chat, che non ha un indirizzo,
        contano solo i link."""
        if e.get("fonte") == "teams":
            return any(not _fidato(dominio(u), self.fidati) for u in link_di(e.get("testo")))
        dom = (e.get("email") or "").lower().rpartition("@")[2]
        return not (dom and _fidato(dom, self.fidati)
                    and all(_fidato(dominio(u), self.fidati) for u in link_di(e.get("testo"))))

    def valuta(self, elementi):
        idx = [i for i, e in enumerate(elementi) if self.da_valutare(e)]
        if not idx:
            return {}
        with open(os.path.join(self.cartella, "prompt_sicurezza.md"), encoding="utf-8") as f:
            prompt = f.read().replace("{fidati}", ", ".join(self.fidati))
        prompt += json.dumps([self._vista(i, elementi[i]) for i in idx], ensure_ascii=False, indent=0)

        def valida(r):
            out = {}
            for x in r["elementi"]:
                n = int(x["n"])
                if n not in idx:
                    raise ValueError("elemento %r non richiesto" % n)
                if x.get("sospetto") is True:
                    out[n] = [str(m)[:200] for m in (x.get("motivi") or ["sospetto"])][:5]
                elif x.get("sospetto") is not False:
                    raise ValueError("sospetto deve essere true o false: %r" % x)
            mancanti = set(idx) - {int(x["n"]) for x in r["elementi"]}
            if mancanti:
                raise ValueError("elementi senza giudizio: %s" % sorted(mancanti))
            return out

        return ia.chiedi(prompt, valida, self.cfg_ia, self.esegui)


VALUTATORI = {"ia": ValutatoreIA}


def fidati(cfg):
    s = cfg.get("sicurezza") or {}
    dom = (ia.utente(cfg)["email"] or "").lower().rpartition("@")[2]
    return sorted({d.lower() for d in s.get("domini_fidati", DOMINI_FIDATI)} | ({dom} if dom else set()))


def valutatori(cfg, cartella=CARTELLA, esegui=None):
    out = []
    for v in (cfg.get("sicurezza") or {}).get("valutatori", [{"tipo": "ia"}]):
        if v.get("attivo", True) is False:
            continue
        if v["tipo"] not in VALUTATORI:
            raise ValueError("valutatore sconosciuto: %s (disponibili: %s)" % (v["tipo"], ", ".join(VALUTATORI)))
        out.append(VALUTATORI[v["tipo"]](v, cfg, cartella, esegui))
    return out


# ---------- ingresso nel giro ----------

def filtra(elementi, cfg, cartella=CARTELLA, esegui=None, vals=None):
    """-> (puliti, sospetti). Disattiva i link di tutti gli elementi delle fonti controllate; i sospetti
    portano "motivi" (lista di "valutatore: motivo"). Se un valutatore fallisce solleva: il giro non
    scrive nulla e riprova la volta dopo (meglio un ritardo che una mail di phishing fra i contesti)."""
    s = cfg.get("sicurezza") or {}
    if s.get("attivo", True) is False:
        return elementi, []
    fonti = set(s.get("fonti", FONTI))
    controllati = [e for e in elementi if e.get("fonte") in fonti]
    motivi = {}
    if controllati:
        for v in (vals if vals is not None else valutatori(cfg, cartella, esegui)):
            for i, m in v.valuta(controllati).items():
                motivi.setdefault(id(controllati[i]), []).extend("%s: %s" % (v.nome, x) for x in m)
    puliti, sospetti = [], []
    for e in elementi:
        if e.get("fonte") in fonti:
            e = dict(e, testo=disattiva(e.get("testo")), oggetto=disattiva(e.get("oggetto")),
                     _orig=id(e))
            if e.get("messaggi"):
                e["messaggi"] = [dict(m, testo=disattiva(m["testo"])) for m in e["messaggi"]]
        m = motivi.get(e.pop("_orig", id(e)))
        (sospetti if m else puliti).append(dict(e, motivi=m) if m else e)
    return puliti, sospetti
