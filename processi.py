"""Agenti vivi: quali contesti hanno un agente aperto, se sta lavorando, e come chiuderlo (Windows).

Lo stato non si salva nel database: si legge ogni volta dai processi, quindi non resta mai "attivo" per sbaglio.
Ogni agente nasce cosi' (dispatcher.scrivi_lanciatore):
    cmd  ...\\sessioni\\<codice>\\avvia[_fondo].cmd  ->  pwsh  ->  agente (claude, codex...)  ->  server MCP
Alla chiusura si terminano solo quei processi: gli altri figli del cmd (tunnel, bridge RFC avviati dal bat del
cliente) servono anche alle altre sessioni e restano accesi.

  python processi.py chiudi <codice>      uso interno: chiude l'agente quando ha finito di rispondere
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes

import db
import ia

CARTELLA = os.path.dirname(os.path.abspath(__file__))
SESSIONI_CLAUDE = os.path.expanduser("~/.claude/sessions")
AL_LAVORO, ATTIVO = "al lavoro", "attivo"
ATTESA_S = 20            # secondi di inattivita' prima di chiudere un agente che ha completato da solo il suo task
ATTESA_MAX_S = 7200


# ---------- processi di Windows ----------

class _Voce(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("mod", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("ppid", wintypes.DWORD), ("pri", ctypes.c_long), ("flags", wintypes.DWORD),
                ("exe", ctypes.c_wchar * 260)]


def _api():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    for f in ("Process32FirstW", "Process32NextW"):
        getattr(k, f).argtypes = [wintypes.HANDLE, ctypes.POINTER(_Voce)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    return k


def _dettagli(k, pid, con_riga):
    """(istante di creazione, riga di comando) di un processo; (0, "") se non accessibile."""
    h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0, ""
    try:
        t = [ctypes.c_ulonglong() for _ in range(4)]
        nato = t[0].value if k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]) else 0
        riga = ""
        if con_riga:
            nt = ctypes.WinDLL("ntdll").NtQueryInformationProcess
            nt.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                           ctypes.POINTER(wintypes.ULONG)]
            n = wintypes.ULONG()
            nt(h, 60, None, 0, ctypes.byref(n))    # ProcessCommandLineInformation
            if n.value:
                buf = ctypes.create_string_buffer(n.value)
                if nt(h, 60, buf, n.value, ctypes.byref(n)) == 0:
                    lung = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort))[0]
                    ptr = ctypes.cast(ctypes.addressof(buf) + ctypes.sizeof(ctypes.c_void_p),
                                      ctypes.POINTER(ctypes.c_void_p))[0]
                    riga = ctypes.wstring_at(ptr, lung // 2) if ptr else ""
        return nato, riga
    finally:
        k.CloseHandle(h)


def tabella():
    """{pid: {ppid, exe, nato, riga}}; la riga di comando si legge solo per i cmd."""
    if os.name != "nt":
        return {}
    k, out = _api(), {}
    foto = k.CreateToolhelp32Snapshot(2, 0)
    v = _Voce(dwSize=ctypes.sizeof(_Voce))
    try:
        ok = k.Process32FirstW(foto, ctypes.byref(v))
        while ok:
            exe = v.exe.lower()
            nato, riga = _dettagli(k, v.pid, exe == "cmd.exe")
            out[v.pid] = {"ppid": v.ppid, "exe": exe, "nato": nato, "riga": riga}
            ok = k.Process32NextW(foto, ctypes.byref(v))
    finally:
        k.CloseHandle(foto)
    return out


def _figli(tab, pid):
    # un pid riusato puo' sembrare il padre: il figlio non nasce mai prima del padre
    return [p for p, d in tab.items() if d["ppid"] == pid and p != pid and d["nato"] >= tab[pid]["nato"]]


def _discendenza(tab, pid):
    out, coda = [], [pid]
    while coda:
        p = coda.pop(0)
        if p not in out:
            out.append(p)
            coda += _figli(tab, p)
    return out


# ---------- agenti ----------

def _occupato(pid, sessioni):
    """Claude Code tiene lo stato in ~/.claude/sessions/<pid>.json (busy | idle | ...)."""
    try:
        with open(os.path.join(sessioni, "%d.json" % pid), encoding="utf-8") as f:
            return json.load(f).get("status") == "busy"
    except (OSError, ValueError):
        return False


def agenti(cartella=CARTELLA, tab=None, sessioni=SESSIONI_CLAUDE):
    """Agenti vivi della Task list: [{codice, stato, agente, processi}]."""
    tab = tabella() if tab is None else tab
    rx = re.compile(re.escape(os.path.normcase(os.path.join(cartella, "sessioni")) + os.sep)
                    + r"(\w+)" + re.escape(os.sep) + r"avvia(_fondo)?\.cmd", re.I)
    out = []
    for pid, d in tab.items():
        m = rx.search(os.path.normcase(d["riga"])) if d["exe"] == "cmd.exe" else None
        if not m:
            continue
        for ps in [p for p in _figli(tab, pid) if tab[p]["exe"] == "pwsh.exe"]:
            for ag in [p for p in _figli(tab, ps) if tab[p]["exe"] != "conhost.exe"]:
                out.append({"codice": m.group(1), "agente": ag,
                            "stato": AL_LAVORO if m.group(2) or _occupato(ag, sessioni) else ATTIVO,
                            "processi": [pid, ps] + _discendenza(tab, ag)})
    return out


def stati(cartella=CARTELLA, **k):
    """{codice: 'al lavoro' | 'attivo'} dei contesti con un agente aperto."""
    out = {}
    for a in agenti(cartella, **k):
        if out.get(a["codice"]) != AL_LAVORO:
            out[a["codice"]] = a["stato"]
    return out


def attesa(cartella=CARTELLA):
    """Secondi di inattivita' prima della chiusura automatica; None se spenta (config.json > chiusura)."""
    c = _chiusura(cartella)
    return c.get("attesa_s", ATTESA_S) if c.get("automatica", True) else None


def _chiusura(cartella):
    try:
        return ia.config(cartella).get("chiusura") or {}
    except (OSError, ValueError):
        return {}


def _termina(pid, nato):
    k = _api()
    if _dettagli(k, pid, False)[0] != nato:        # gia' finito, o pid passato a un altro processo
        return
    h = k.OpenProcess(1, False, pid)               # PROCESS_TERMINATE
    if h:
        k.TerminateProcess(h, 0)                   # uscita 0: Windows Terminal chiude anche la scheda
        k.CloseHandle(h)


def termina(cod, cartella=CARTELLA):
    """Chiude subito gli agenti del contesto. Ritorna quanti ne ha chiusi."""
    tab = tabella()
    vivi = [a for a in agenti(cartella, tab) if a["codice"] == cod]
    for a in vivi:
        for p in a["processi"]:
            if p != os.getpid():
                _termina(p, tab[p]["nato"])
    return len(vivi)


def _sono_dentro(cod, vivi, tab):
    """Vero se questo comando lo sta eseguendo l'agente stesso del contesto."""
    if os.environ.get("TASKLIST_CODICE") == cod:
        return True
    miei, p = set(), os.getpid()
    while p in tab and p not in miei:
        miei.add(p)
        p = tab[p]["ppid"]
    return any(a["agente"] in miei for a in vivi)


def chiudi(cod, cartella=CARTELLA):
    """Contesto completato: chiude il suo agente. Se il comando arriva dall'agente stesso, la chiusura passa a un
    processo staccato che aspetta la fine della risposta. Ritorna '' | 'chiuso' | 'in chiusura'."""
    if attesa(cartella) is None:
        return ""
    tab = tabella()
    vivi = [a for a in agenti(cartella, tab) if a["codice"] == cod]
    if not vivi:
        return ""
    if not _sono_dentro(cod, vivi, tab):
        termina(cod, cartella)
        return "chiuso"
    cmd = [sys.executable, os.path.join(CARTELLA, "processi.py"), "chiudi", cod, cartella]
    base = 0x08000000 | 0x00000200                 # senza finestra, gruppo di processi suo
    for extra in (0x01000000, 0):                  # fuori dal job dell'agente, se permesso
        try:
            subprocess.Popen(cmd, cwd=CARTELLA, creationflags=base | extra, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "in chiusura"
        except OSError:
            if not extra:
                raise


def chiudi_quando_fermo(cod, cartella=CARTELLA, attesa=None, massimo=None, passo=2):
    """Aspetta `attesa` secondi di fila senza lavoro, poi chiude. Si annulla se il contesto viene riaperto."""
    c = _chiusura(cartella)
    attesa = c.get("attesa_s", ATTESA_S) if attesa is None else attesa
    massimo = c.get("attesa_max_s", ATTESA_MAX_S) if massimo is None else massimo
    inizio = fermo_da = time.monotonic()
    while time.monotonic() - inizio < massimo:
        time.sleep(passo)
        with db.apri(db.percorso(cartella)) as con:
            c = db.contesto(con, cod)
        if not c or c["stato"] != "completato":
            return 0
        stato = stati(cartella).get(cod)
        if not stato:
            return 0
        if stato == AL_LAVORO:
            fermo_da = time.monotonic()
        elif time.monotonic() - fermo_da >= attesa:
            return termina(cod, cartella)
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "chiudi":
        chiudi_quando_fermo(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else CARTELLA)
    else:
        for x in agenti():
            print("%s  %-9s  pid %d" % (x["codice"], x["stato"], x["agente"]))
