"""File ricevuti in mail e chat: quali tipi si salvano (config.json > allegati) e come si recuperano per un task gia' creato.

I controlli sono nel codice, non li fa l'IA. Il contenuto dei file non si controlla: chi li apre li tratta come dati."""
import os
import re
import shutil
import tempfile

import db
import filtri
import fonti

IMAGES = ("png", "jpg", "jpeg", "gif", "bmp", "webp")
DEFAULT_TYPES = IMAGES + ("pdf", "docx", "xlsx", "pptx", "csv", "txt", "json", "xml", "html")
# programmi, script, pagine e file con macro: mai, nemmeno se scritti nelle Impostazioni
FORBIDDEN = ("exe", "com", "scr", "msi", "msix", "bat", "cmd", "ps1", "psm1", "vbs", "vbe", "js", "jse", "wsf", "hta", "lnk", "url", "dll", "jar", "reg",
             "cpl", "chm", "iso", "img", "py", "sh", "html", "htm", "xhtml", "mht", "mhtml", "svg", "docm", "xlsm", "pptm", "dotm", "xltm", "xlam", "one")
OWN_ONLY = ("html", "htm")          # si possono scrivere nelle Impostazioni, ma valgono solo per i file aggiunti con task.py aggiungi --allegato
MAX_MB = 20
RE_TEAMS = re.compile(r"teams:(.+):(\d+)(?:#\d+)?")
RE_FILE_MARK = re.compile(r" ?\[file(?: non salvato)?: [^\]]*\]")


def allowed_types(cfg, own=False):
    """Tipi delle Impostazioni. own: file aggiunti dall'utente o dall'agente; quelli ricevuti in mail e chat non sono mai pagine web."""
    forbidden = set(FORBIDDEN) - set(OWN_ONLY if own else ())
    types = (cfg.get("allegati") or {}).get("tipi", DEFAULT_TYPES)
    clean = [str(t).strip().lstrip(".").lower() for t in types]
    return list(dict.fromkeys(t for t in clean if re.fullmatch(r"[a-z0-9]{1,8}", t) and t not in forbidden))


def check_own_file(path, cfg):
    """File aggiunto dall'utente o dall'agente (task.py aggiungi --allegato). Vale il filtro delle Impostazioni; l'HTML e' ammesso perche' non arriva da fuori e si apre isolato."""
    if not os.path.isfile(path):
        raise ValueError("allegato non trovato: %s" % path)
    if extension(path) not in allowed_types(cfg, own=True):
        raise ValueError("allegato non ammesso: il tipo .%s non e' fra i «Tipi di file da salvare» delle Impostazioni: %s" % (extension(path), path))
    if os.path.getsize(path) > max_mb(cfg) * 1024 * 1024:
        raise ValueError("allegato oltre %s MB: %s" % (max_mb(cfg), path))


def max_mb(cfg):
    return (cfg.get("allegati") or {}).get("max_mb", MAX_MB)


def extension(name):
    return os.path.splitext(name)[1].lstrip(".").lower()


def is_image(name):
    return extension(name) in IMAGES


def is_html(name):
    return extension(name) in OWN_ONLY


def opens_in_browser(name):
    """Gli altri si scaricano: un XML aperto nella pagina potrebbe eseguire codice con i permessi di Slopper."""
    return is_image(name) or extension(name) == "pdf"


# ---------- rilettura ----------

def files_of(messages, element_text):
    """I file dei soli messaggi che stanno nell'elemento: una chat puo' essere divisa fra piu' task."""
    text = _comparable(element_text)
    return [f for m in messages if _comparable(m["testo"]) in text for f in m.get("allegati") or []]


def _comparable(text):
    return re.sub(r"\s+", " ", RE_FILE_MARK.sub("", text)).strip()


def fetch_files(element, cfg, cartella, tmp):
    """Riscarica i file dell'elemento da Outlook o Teams."""
    if element["fonte"] == "mail":
        mail = fonti.estrai_mail(cartella, "2000-01-01T00:00:00", tmp, cfg["mail"].get("immagini_min_kb", 20), (), "",
                                 cfg["mail"].get("togli_firme", True), (allowed_types(cfg), max_mb(cfg)), element["rif"])
        return [f for m in mail for f in m["allegati"]]
    chat, last = RE_TEAMS.fullmatch(element["rif"]).groups()
    options = dict(cfg["teams"], tipi=allowed_types(cfg), max_mb=max_mb(cfg), chat=chat, ultimo=last)
    _, read, _ = fonti.estrai_teams(cartella, element["data"].replace(" ", "T") + ":00", tmp, options)
    return files_of([m for e in read for m in e["messaggi"]], element["testo"])


def reread(con, cod, cfg, cartella, fetch=fetch_files):
    """Aggiunge ai messaggi del task i file che mancano. -> [(elemento, [nomi aggiunti])]"""
    out = []
    for e in db.elementi(con, cod):
        if e["fonte"] != "mail" and not (e["fonte"] == "teams" and RE_TEAMS.fullmatch(e["rif"])):
            continue
        tmp = tempfile.mkdtemp(prefix="taskmail_")
        try:
            files = filtri.file_ammessi(fetch(e, cfg, cartella, tmp), filtri.regole_parole(cfg))
            names = db.aggiungi_file(con, cod, e["id"], files, cartella)
        finally:
            shutil.rmtree(tmp, True)
        if names:
            out.append((e, names))
    return out
