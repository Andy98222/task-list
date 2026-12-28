"""Compila CAT2 e PR05 con SAP GUI Scripting (serve pywin32; il collegamento funziona solo in VPN).

I campi si trovano dalle etichette e le colonne dai titoli che si vedono a video, non da identificativi tecnici: se la
schermata e' diversa da quella attesa si ferma prima di scrivere e dice cosa ha trovato. Lavora sempre in una finestra SAP
nuova, per non toccare quello che l'utente ha aperto. Non salva se non glielo si chiede."""
import datetime as dt
import os
import subprocess
import time

import invio

INVIO, F5, F6, SALVA = 0, 5, 6, 11    # tasti virtuali
COLONNE_ORE = {"skostl": "CdC mitt", "lstar": "TdA", "posid": "Elemento WBS", "raufnr": "Ordine", "awart": "Tp.", "ltxa1": "Descrizione attivit",
               "tipo_ticket": "Tipo Ticket", "nr_ticket": "Nr. Ticket"}
COLONNE_SPESE = {"codice": "TpSp", "importo": "Importo", "divisa": "Divisa", "data": "Data"}
ETICHETTE_TRASFERTA = (("inizio", "Inizio"), ("fine", "Fine"), ("motivo", "Motivo"), ("localita", "Loc."), ("paese", "Paese"), ("tipo", "TTr.c.n"), ("wbs", "100%"))
CAMPI = ("GuiTextField", "GuiCTextField")


class ErroreSap(RuntimeError):
    pass


def _data(iso):
    return ".".join(reversed(iso.split("-")))


def _numero(n):
    return ("%.2f" % n).replace(".", ",")


def _valore(testo):
    try:
        return float(testo.strip().replace(".", "").replace(",", "."))
    except ValueError:
        return 0.0


def _figli(x):
    f = getattr(x, "Children", None)
    return [f.ElementAt(i) for i in range(f.Count)] if f is not None else []


class Griglia:
    """Controllo a tabella di SAP: si leggono e scrivono solo le righe visibili, quindi si scorre. Dopo ogni scorrimento
    l'oggetto va ripreso dalla schermata."""

    def __init__(self, prendi):
        self._prendi = prendi
        c = prendi().Columns
        self.titoli = [str(c.ElementAt(i).Title) for i in range(c.Count)]

    def colonna(self, inizio):
        for i, t in enumerate(self.titoli):
            if t.strip().lower().startswith(inizio.lower()):
                return i
        raise ErroreSap("colonna «%s» non trovata. Colonne presenti: %s" % (inizio, ", ".join(t for t in self.titoli if t.strip())))

    def colonna_del_giorno(self, iso):
        cerca = _data(iso)[:5]
        for i, t in enumerate(self.titoli):
            if cerca in t:
                return i
        raise ErroreSap("il giorno %s non è nella settimana aperta in SAP" % cerca)

    def _cella(self, riga, col):
        t = self._prendi()
        prima = t.VerticalScrollbar.Position
        if not prima <= riga < prima + t.VisibleRowCount:
            t.VerticalScrollbar.Position = min(riga, t.VerticalScrollbar.Maximum)
            t = self._prendi()
        return t.GetCell(riga - t.VerticalScrollbar.Position, col)

    def leggi(self, riga, col):
        """Vuoto anche se la cella non esiste, come nella riga dei totali di CAT2."""
        try:
            return str(self._cella(riga, col).Text).strip()
        except Exception:
            return ""

    def scrivibile(self, riga, col):
        try:
            return bool(self._cella(riga, col).Changeable)
        except Exception:
            return False

    def scrivi(self, riga, col, testo):
        c = self._cella(riga, col)
        if str(c.Text).strip() == testo:
            return
        if not c.Changeable:
            raise ErroreSap("campo bloccato in SAP: riga %d, colonna «%s»" % (riga + 1, self.titoli[col]))
        c.Text = testo

    def righe(self):
        return self._prendi().RowCount


class Schermata:
    def __init__(self, sessione, attesa=0.0):
        self.s, self.attesa = sessione, attesa

    def elementi(self):
        out, coda = [], _figli(self.s.FindById("wnd[0]/usr"))
        while coda:
            x = coda.pop(0)
            out.append(x)
            if x.Type != "GuiTableControl":
                coda = _figli(x) + coda
        return out

    def campo(self, etichetta, n=0):
        """Il campo a destra di un'etichetta, sulla stessa riga (n=1: il secondo). Alcune etichette sono campi bloccati."""
        ee = self.elementi()
        for e in ee:
            if (e.Type not in CAMPI or not e.Changeable) and str(e.Text).strip().lower().startswith(etichetta.lower()):
                a_destra = [c for c in ee if c.Type in CAMPI and abs(c.ScreenTop - e.ScreenTop) <= 6 and c.ScreenLeft > e.ScreenLeft]
                if len(a_destra) > n:
                    return sorted(a_destra, key=lambda c: c.ScreenLeft)[n]
        raise ErroreSap("campo «%s» non trovato. Etichette presenti: %s" % (
            etichetta, ", ".join(sorted({str(e.Text).strip() for e in ee if e.Type == "GuiLabel" and str(e.Text).strip()}))))

    def compila(self, etichetta, testo, n=0):
        """Un campo che ha gia' il valore giusto non si tocca: SAP puo' averlo proposto e bloccato."""
        c = self.campo(etichetta, n)
        if str(c.Text).strip() == testo:
            return
        if not c.Changeable:
            raise ErroreSap("il campo «%s» è bloccato in SAP con un altro valore: %s" % (etichetta, str(c.Text).strip()))
        c.Text = testo

    def griglia(self, con_colonna):
        def tabelle():
            return [e for e in self.elementi() if e.Type == "GuiTableControl"]
        for i, t in enumerate(tabelle()):
            c = t.Columns
            if any(str(c.ElementAt(k).Title).strip().lower().startswith(con_colonna.lower()) for k in range(c.Count)):
                rif = str(getattr(t, "Id", "") or "")
                if "wnd[" in rif:                 # rileggere tutta la schermata a ogni cella costerebbe 0,25 s l'una
                    rif = rif[rif.index("wnd["):]
                    return Griglia(lambda: self.s.FindById(rif))
                return Griglia(lambda: tabelle()[i])
        raise ErroreSap("tabella con la colonna «%s» non trovata" % con_colonna)

    def premi(self, tasto):
        self.s.FindById("wnd[0]").SendVKey(tasto)
        time.sleep(self.attesa)
        self.controlla()

    def scegli(self, voce):
        """Risponde alla finestra con un solo elenco a discesa."""
        elenco = next((x for x in _figli(self.s.FindById("wnd[1]/usr", False)) if x.Type == "GuiComboBox"), None)
        if elenco is None:
            return self.controlla()
        voci = {str(e.Value).strip(): e.Key for e in (elenco.Entries.ElementAt(i) for i in range(elenco.Entries.Count))}
        if voce and voce not in voci:
            raise ErroreSap("«%s» non è fra le scelte di SAP: %s" % (voce, ", ".join(voci)))
        if voce:
            elenco.Key = voci[voce]
        finestra = self.s.FindById("wnd[1]", False)
        if finestra is not None:                  # in PR05 si chiude da sola appena si sceglie
            finestra.SendVKey(INVIO)
        time.sleep(self.attesa)
        self.controlla()

    def rispondi(self, titolo, voce):
        """Preme un pulsante di una domanda che si conosce gia'; le altre le ferma controlla()."""
        w = self.s.FindById("wnd[1]", False)
        if w is None or str(w.Text).strip() != titolo:
            return
        b = next((x for x in _figli(self.s.FindById("wnd[1]/usr", False)) if x.Type == "GuiButton" and str(x.Text).strip() == voce), None)
        if b is not None:
            b.Press()
            time.sleep(self.attesa)

    def controlla(self):
        w = self.s.FindById("wnd[1]", False)
        if w is not None:
            testi = [str(getattr(x, "Text", "")).strip() for x in _figli(self.s.FindById("wnd[1]/usr", False) or w)]
            raise ErroreSap("SAP ha aperto una finestra che non so gestire: %s. %s" % (w.Text, " ".join(t for t in testi if t)[:300]))
        b = self.s.FindById("wnd[0]/sbar")
        if b.MessageType in ("E", "A"):
            raise ErroreSap("SAP: " + b.Text)

    def descrivi(self):
        out = ["Finestra: %s" % self.s.FindById("wnd[0]").Text]
        for e in self.elementi():
            if e.Type == "GuiTableControl":
                c = e.Columns
                out.append("%s | tabella | colonne: %s" % (e.Id, " | ".join(str(c.ElementAt(i).Title) for i in range(c.Count))))
            elif e.Type not in ("GuiSimpleContainer", "GuiScrollContainer"):
                testo = "" if e.Type in CAMPI else str(getattr(e, "Text", "")).strip()       # i valori dei campi restano fuori
                out.append("%s | %s | %s | %s" % (e.Id, e.Type, testo, getattr(e, "Tooltip", "")))
        return "\n".join(out)


# ---------- collegamento ----------

def _motore():
    try:
        import win32com.client
    except ImportError:
        raise ErroreSap("manca pywin32: python -m pip install pywin32") from None

    def prendi():
        return win32com.client.GetObject("SAPGUI").GetScriptingEngine
    try:
        return prendi()
    except Exception as e:
        if getattr(e, "hresult", 0) == -2147024891 or "negato" in str(e).lower():
            raise ErroreSap("SAP GUI ha rifiutato lo script: accetta l'avviso, oppure toglilo nelle opzioni di SAP GUI > Accessibilità e "
                            "scripting > Scripting") from None
    exe = next((p for p in (os.path.join(os.environ.get(v, ""), r"SAP\FrontEnd\SAPgui\saplogon.exe") for v in ("ProgramFiles(x86)", "ProgramFiles"))
                if os.path.isfile(p)), None)
    if not exe:
        raise ErroreSap("SAP Logon non è installato")
    subprocess.Popen([exe])
    for _ in range(30):
        time.sleep(1)
        try:
            return prendi()
        except Exception:
            continue
    raise ErroreSap("SAP Logon non risponde: aprilo a mano e controlla che lo scripting sia attivo nelle opzioni")


def _collegamento(motore, nome):
    """Per nome, oppure per sistema e mandante ("ABC 100"): da altri punti d'accesso il nome puo' essere diverso."""
    def sistema(c):
        try:
            i = c.Children.ElementAt(0).Info
            return "%s %s" % (i.SystemName, i.Client)
        except Exception:                         # collegamento senza finestre
            return ""
    aperti = _figli(motore)
    return next((c for c in aperti if c.Description == nome), None) or next((c for c in aperti if sistema(c) == nome), None)


def apri_sessione(nome):
    """Una finestra nuova sul collegamento: se e' gia' aperto si aggiunge un modo."""
    if not nome:
        raise ErroreSap("manca il collegamento SAP: indicalo in Impostazioni > Timesheet")
    motore = _motore()
    c = _collegamento(motore, nome)
    if c is None:
        try:
            c = motore.OpenConnection(nome, True)
        except Exception:
            raise ErroreSap("collegamento «%s» non aperto: controlla la VPN e il nome in SAP Logon" % nome) from None
        s = c.Children.ElementAt(0)
    else:
        prima = {x.Id for x in _figli(c)}
        c.Children.ElementAt(0).CreateSession()
        for _ in range(20):
            time.sleep(0.5)
            nuove = [x for x in _figli(c) if x.Id not in prima]
            if nuove:
                break
        else:
            raise ErroreSap("SAP non apre un'altra finestra: chiudine una e riprova")
        s = nuove[0]
    if not s.Info.User:
        raise ErroreSap("SAP chiede l'accesso: completalo nella finestra aperta e riprova")
    return s


# ---------- CAT2 e PR05 ----------

class SapGuiTarget(invio.SendTarget):
    def __init__(self, cfg, apri=None):
        self.cfg = cfg.get("invio") or {}
        self.pernr = str((cfg.get("timesheet") or {}).get("pernr") or "")
        self.dati = os.path.expandvars(cfg.get("cartella_dati") or "") if isinstance(cfg.get("cartella_dati"), str) else ""
        self._apri, self._attesa = apri or apri_sessione, 0 if apri else 0.3

    def inspect(self):
        c = _collegamento(_motore(), self.cfg.get("connessione"))
        if c is None:
            raise ErroreSap("collegamento «%s» non aperto" % self.cfg.get("connessione"))
        return "\n\n".join(Schermata(s).descrivi() for s in _figli(c))

    def _con_schermata(self, transazione, lavoro):
        s = self._apri(self.cfg.get("connessione"))
        v = Schermata(s, self._attesa)
        try:
            s.StartTransaction(transazione)
            v.controlla()
            return lavoro(v)
        except Exception:
            self._annota(v)                       # serve a capire cosa c'era di diverso
            raise

    def _annota(self, v):
        if not self.dati:
            return
        try:
            with open(os.path.join(self.dati, "sap_ultima_schermata.txt"), "w", encoding="utf-8") as f:
                f.write("%s\n%s" % (dt.datetime.now().isoformat(timespec="seconds"), v.descrivi()))
        except Exception:
            pass

    def _chiudi(self, v, scritte, saltate, save, risposte=None):
        if scritte:
            v.premi(INVIO)                        # SAP controlla i dati
            if save:
                v.s.FindById("wnd[0]").SendVKey(SALVA)
                time.sleep(v.attesa)
                for titolo, voce in (risposte or {}).items():
                    v.rispondi(titolo, voce)
                v.controlla()
        b = v.s.FindById("wnd[0]/sbar")
        return {"scritte": scritte, "saltate": saltate, "salvato": bool(save and scritte), "messaggio": str(b.Text)}

    def send_hours(self, week, save):
        return self._con_schermata(self.cfg.get("transazione_ore") or "CAT2", lambda v: self._ore(v, week, save))

    def _ore(self, v, week, save):
        if self.cfg.get("profilo"):
            v.compila("Profilo", self.cfg["profilo"])
        v.compila("Data iniziale", _data(week["lunedi"]))
        if self.pernr:
            v.compila("C.I.D", self.pernr)
        v.premi(F5)
        aperta = str(v.campo("Periodo").Text).strip()                 # i titoli dei giorni non dicono l'anno
        if aperta != _data(week["lunedi"]):
            raise ErroreSap("SAP ha aperto la settimana del %s invece di quella del %s" % (aperta, _data(week["lunedi"])))
        g = v.griglia(COLONNE_ORE["posid"])
        col = {k: g.colonna(t) for k, t in COLONNE_ORE.items()}
        giorni = {r["workdate"]: g.colonna_del_giorno(r["workdate"]) for r in week["righe"]}      # tutti, prima di scrivere

        presenti, vuota = {}, None
        for i in range(g.righe()):
            wbs, testo = g.leggi(i, col["posid"]), g.leggi(i, col["ltxa1"])
            if wbs:
                presenti[i] = (wbs, g.leggi(i, col["awart"]), testo)
            elif g.scrivibile(i, col["posid"]):   # la riga dei totali e' vuota ma bloccata
                vuota = i
                break
        scritte, saltate, id_scritte, id_presenti = 0, [], [], []
        for r in week["righe"]:
            c, chi = giorni[r["workdate"]], (r["posid"], r["awart"], r["ltxa1"])
            gia = sum(_valore(g.leggi(i, c)) for i, k in presenti.items() if k[0] == r["posid"])
            if gia and not any(k == chi and not g.leggi(i, c) for i, k in presenti.items()):
                if abs(gia - r["catshours"]) < 0.01:
                    id_presenti.append(r.get("id"))
                saltate.append("%s %s: in SAP ci sono già %s ore" % (_data(r["workdate"])[:5], r["posid"], _numero(gia)))
                continue
            i = next((i for i, k in presenti.items() if k == chi), None)
            if i is None:
                if vuota is None or vuota >= g.righe():
                    raise ErroreSap("in CAT2 non ci sono più righe libere")
                i, vuota = vuota, vuota + 1
                for k in COLONNE_ORE:
                    if r.get(k) and (k != "skostl" or g.scrivibile(i, col[k])):      # il CdC di norma lo mette SAP
                        g.scrivi(i, col[k], str(r[k]))
                presenti[i] = chi
            g.scrivi(i, c, _numero(r["catshours"]))
            scritte += 1
            id_scritte.append(r.get("id"))
        return dict(self._chiudi(v, scritte, saltate, save), id_scritte=id_scritte, id_presenti=id_presenti)

    def send_expenses(self, trip, save):
        return self._con_schermata(self.cfg.get("transazione_spese") or "PR05", lambda v: self._spese(v, trip, save))

    def _spese(self, v, trip, save):
        if self.pernr:
            v.compila("C.I.D", self.pernr)
        v.premi(INVIO)
        lista = v.griglia("Trasferta")
        partenza = lista.colonna("Partenza")
        for i in range(lista.righe()):
            data = lista.leggi(i, partenza)
            if not data:
                break
            if data[3:] == _data(trip["inizio"])[3:]:
                raise ErroreSap("in SAP c'è già una trasferta che parte il %s: modificala lì" % data)
        v.s.FindById("wnd[0]").SendVKey(F6)
        time.sleep(v.attesa)
        v.scegli(trip.get("struttura"))
        for k, etichetta in ETICHETTE_TRASFERTA:
            if trip[k]:
                v.compila(etichetta, _data(trip[k]) if k in ("inizio", "fine") else trip[k])
        v.compila("Fine", "24:00", 1)
        g = v.griglia(COLONNE_SPESE["codice"])
        col = {k: g.colonna(t) for k, t in COLONNE_SPESE.items()}
        for i, r in enumerate(trip["righe"]):
            for k, testo in (("codice", r["codice"]), ("importo", _numero(r["importo"])), ("divisa", r["divisa"]), ("data", _data(r["data"]))):
                g.scrivi(i, col[k], testo)
        attese = sorted((r["codice"], _data(r["data"])) for r in trip["righe"])
        a_video = sorted((g.leggi(i, col["codice"]), g.leggi(i, col["data"])) for i in range(len(attese)))
        if a_video != attese:
            raise ErroreSap("le righe rilette in SAP non sono quelle scritte: controlla la trasferta a video, non è stata salvata")
        return self._chiudi(v, len(trip["righe"]), [], save, {"Tipo Trasferta": "Sì" if trip.get("presso_cliente") else "No"})
