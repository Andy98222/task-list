"""Impostazioni modificabili dalla pagina /impostazioni.

Le voci sono descritte in _voci(): etichetta, spiegazione, valore predefinito, controllo e quando valgono. I valori stanno
in config.json, tranne tipi, fasi e soglie della priorita' che stanno nel database (db.regole).

Chi salva qui decide quali comandi verranno eseguiti: i valori si controllano tutti prima di scrivere, le chiavi che la
pagina non conosce restano, la versione precedente finisce in backup/, i segreti non escono mai verso la pagina.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import threading
import time

import assenze
import attachments
import db
import filtri
import fonti
import ia
import invio
import sicurezza

CARTELLA = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ATTIVITA = "TaskDaMail"
COPIE = 20                               # copie della configurazione precedente tenute in backup/
PORTA = 8765
QUANDO = {"subito": "Vale subito", "giro": "Dal prossimo giro di mail e Teams", "agente": "Dalla prossima apertura dell'agente",
          "riavvio": "Dopo il riavvio: rilancia slopper.bat"}
SEZIONI = [("tipi", "Tipi di task e fasi"), ("prelievo", "Mail e chat"), ("agente", "Agente e terminale"), ("skill", "Skill da caricare"),
           ("clienti", "Clienti"), ("ia", "IA del giro"), ("sicurezza", "Sicurezza"), ("soglie", "Pulizia e copie"),
           ("timesheet", "Timesheet"), ("generale", "Generale")]
SEGNAPOSTO = ("sessione", "nome", "istruzione", "file", "dir_tasklist", "cartella", "codice")
CON_MODELLO = ("claude", "codex", "gemini")          # programmi che accettano --model
SEGRETO = re.compile(r"token|passw|secret|segret|credenzial|api[-_]?key|^chiave$|[-_]key$", re.I)
VALORE_SEGRETO = re.compile(r"^(sk-|ghp_|gho_|github_pat_|xox[a-z]-|eyJ|AKIA)")
MASCHERA = "‹impostato, non mostrato›"
EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_uno_alla_volta = threading.Lock()

TERMINALE = ["wt", "-w", "tasklist", "new-tab", "--title", "{titolo}", "-d", "{cartella}", "cmd", "/k", "{lanciatore}"]
IA_COMANDO = ["claude", "-p", "--output-format", "json", "--model", "opus", "--setting-sources", "local", "--tools", "",
              "--strict-mcp-config", "--no-session-persistence"]
AGENTI = {
    "claude": {
        "id_sessione": "uuid",
        "nuovo": ["claude", "--session-id", "{sessione}", "-n", "{nome}", "--remote-control", "{nome}", "{istruzione}",
                  "--add-dir", "{dir_tasklist}"],
        "riprendi": ["claude", "--resume", "{sessione}", "--remote-control", "{nome}", "{istruzione}", "--add-dir", "{dir_tasklist}"],
        "fondo_nuovo": ["claude", "-p", "--session-id", "{sessione}", "{istruzione}", "--add-dir", "{dir_tasklist}"],
        "fondo": ["claude", "-p", "--resume", "{sessione}", "{istruzione}", "--add-dir", "{dir_tasklist}"],
        "approva_mcp_progetto": True, "file_sessione": "~/.claude/projects/*/{sessione}.jsonl",
        "env": {"CLAUDE_CODE_GIT_BASH_PATH": "{git_bash}"},
        "sola_lettura": {"strumenti": ["Edit", "Write", "NotebookEdit"],
                         "mcp": ["SAPWrite", "SAPActivate", "SAPManage", "SAPGit", "Custom_ZaiRun"]}},
    "codex": {
        "id_sessione": "nessuno", "nuovo": ["codex", "{istruzione}"], "riprendi": ["codex", "resume", "--last", "{istruzione}"],
        "fondo_nuovo": ["codex", "exec", "{istruzione}"], "fondo": ["codex", "exec", "resume", "--last", "{istruzione}"]},
    "gemini": {
        "id_sessione": "nessuno", "nuovo": ["gemini", "-i", "{istruzione}"],
        "riprendi": ["gemini", "--resume", "latest", "-i", "{istruzione}"], "fondo_nuovo": ["gemini", "-p", "{istruzione}"],
        "fondo": ["gemini", "--resume", "latest", "-p", "{istruzione}"]},
}


TCODE = r"/?[A-Za-z0-9_/]{1,30}"


class NonValido(ValueError):
    """errori: {percorso: messaggio}"""
    def __init__(self, errori):
        self.errori = errori
        super().__init__("; ".join("%s: %s" % x for x in errori.items()))


# ---------- le voci ----------

def _v(percorso, sezione, campo, etichetta, spiegazione, predefinito=None, quando="subito", **extra):
    return dict(extra, percorso=percorso, sezione=sezione, campo=campo, etichetta=etichetta, spiegazione=spiegazione,
                predefinito=predefinito, quando=quando)


def _modello_supportato(comando):
    return bool(comando) and isinstance(comando, list) and \
        os.path.splitext(os.path.basename(str(comando[0])))[0].lower() in CON_MODELLO


def _voci_agente(nome, ag):
    p, base, g = "agenti/%s/" % nome, AGENTI.get(nome, {}), "Agente " + nome
    v = []
    if _modello_supportato(ag.get("nuovo")):
        v.append(_v(p + "@modello", "agente", "modello", "Modello", "Modello usato da tutti i comandi qui sotto (opzione --model). "
                    "Vuoto = quello predefinito del programma.", "", "agente", gruppo=g))
    for k, e, s in (("nuovo", "Comando: sessione nuova", "La prima volta che apri l'agente di un task."),
                    ("riprendi", "Comando: riprendi", "Le volte successive, sulla stessa conversazione."),
                    ("fondo_nuovo", "Comando: in background, sessione nuova", "Usato da «lavora --fondo» e «verifica»."),
                    ("fondo", "Comando: in background, riprendi", "Come sopra, sulla stessa conversazione.")):
        v.append(_v(p + k, "agente", "comando", e, s + " Un argomento per riga; la prima riga è il programma.", base.get(k), "agente",
                    gruppo=g, segnaposto=list(SEGNAPOSTO), uno_di=["istruzione", "file"]))
    v += [_v(p + "id_sessione", "agente", "scelta", "Identificativo della sessione", "uuid: lo sceglie Slopper e passa in {sessione}. "
             "nessuno: il programma riprende da solo l'ultima.", base.get("id_sessione", "uuid"), "agente", gruppo=g, opzioni=["uuid", "nessuno"]),
          _v(p + "env", "agente", "ambiente", "Variabili d'ambiente", "Una per riga, NOME=valore. {git_bash} diventa il percorso di bash. "
             "I valori riservati non vengono mostrati.", base.get("env", {}), "agente", gruppo=g),
          _v(p + "approva_mcp_progetto", "agente", "si_no", "Approva i server MCP del cliente", "I server del file .mcp.json della cartella "
             "partono senza chiedere conferma.", base.get("approva_mcp_progetto", False), "agente", gruppo=g),
          _v(p + "file_sessione", "agente", "testo", "File della conversazione", "Dove il programma salva la conversazione: serve a "
             "riprenderla e a contare i token. Deve contenere {sessione}; vuoto = non disponibile.", base.get("file_sessione", ""), "agente",
             gruppo=g, vuoto=True, contiene="{sessione}"),
          _v(p + "skill/regole", "skill", "skill", "Skill caricate da " + nome, "Quali skill far caricare all'avvio e quando. Le condizioni "
             "valgono tutte insieme; nessuna condizione = sempre. Server e testo sono espressioni regolari.", [], "agente")]
    if (ag.get("sola_lettura") or {}).get("opzione"):
        s = base.get("sola_lettura", {})
        v += [_v(p + "sola_lettura/strumenti", "sicurezza", "elenco", "Strumenti negati durante «verifica» (%s)" % nome, "Mentre l'agente "
                 "controlla lo stato in SAP non può usarli. Uno per riga.", s.get("strumenti", []), "agente", minimo=1),
              _v(p + "sola_lettura/mcp", "sicurezza", "elenco", "Strumenti SAP negati durante «verifica» (%s)" % nome, "Strumenti dei server "
                 "MCP che scrivono in SAP. Uno per riga.", s.get("mcp", []), "agente", minimo=1)]
    return v


def _metodo(sezione, etichetta, spiegazione, gruppo):
    metodi = fonti.available_methods(sezione)
    return _v(sezione + "/metodo", "prelievo", "scelta", etichetta, spiegazione, fonti.DEFAULT_METHOD[sezione], "giro", gruppo=gruppo,
              opzioni=metodi, nomi={m: fonti.LABELS.get(m, m) for m in metodi})


def _voci(cfg):
    agenti = cfg.get("agenti") or {}
    ricavato = ia.utente(dict(cfg, utente=dict(cfg.get("utente") or {}, nome="")))["nome"]
    v = [
        _metodo("mail", "Come leggere la posta", "Vale per le mail ricevute e inviate. Per ora c'è solo Outlook classico installato su questo PC.", "Mail"),
        _v("mail/attivo", "prelievo", "si_no", "Leggi la posta in arrivo", "Il giro legge le mail nuove di Outlook.", True, "giro", gruppo="Mail"),
        _v("mail/caselle", "prelievo", "elenco", "Altre caselle di posta", "Oltre a quella principale di Outlook, che si legge sempre. Un indirizzo "
           "per riga, fra quelli già aperti in Outlook. Di una casella nuova si leggono i messaggi da adesso in poi.", [], "giro", gruppo="Mail",
           regola=EMAIL, errore="serve un indirizzo email"),
        _v("mail/cartelle", "prelievo", "elenco", "Altre cartelle", "Oltre alla posta in arrivo. Una per riga, con il percorso completo: Posta in "
           "arrivo/Progetti. Per un'altra casella metti prima il suo indirizzo: nome@esempio.it/Posta in arrivo/Progetti.", [], "giro",
           gruppo="Mail", senza="|"),
        _v("mail/inviate", "prelievo", "si_no", "Leggi la posta inviata", "Aggiorna i task con quello che hai già risposto; da sola non ne crea.",
           True, "giro", gruppo="Mail"),
        _v("mail/margine_inviate_ore", "prelievo", "intero", "Margine sulla posta inviata", "Quanto tornare indietro rispetto all'ultimo giro: "
           "Outlook può mostrare in ritardo una mail inviata. I doppioni si saltano.", 2, "giro", gruppo="Mail", min=0, max=72, unita="ore"),
        _v("mail/togli_firme", "prelievo", "si_no", "Togli le firme", "Contatti, loghi, banner e avvisi legali sotto il nome del mittente non entrano nei task. "
           "Gli screenshot restano.", True, "giro", gruppo="Mail"),
        _v("mail/immagini_min_kb", "prelievo", "intero", "Dimensione minima delle immagini", "Sotto questa misura sono loghi e firme e si saltano.",
           20, "giro", gruppo="Mail", min=0, max=10000, unita="KB"),
        _v("allegati/tipi", "prelievo", "elenco", "Tipi di file da salvare", "Estensioni degli allegati di mail e chat, una per riga. Togline una per non "
           "salvare più quel tipo. Programmi, script, pagine web e file con macro non sono mai ammessi. Le immagini incollate in Teams si salvano sempre.",
           list(attachments.DEFAULT_TYPES), "giro", gruppo="File", regola=r"(?!(?:%s)$)[a-z0-9]{1,8}" % "|".join(attachments.FORBIDDEN),
           errore="serve un'estensione ammessa, senza punto"),
        _v("allegati/max_mb", "prelievo", "intero", "Dimensione massima di un file", "I file più grandi non si salvano.", attachments.MAX_MB, "giro",
           gruppo="File", min=1, max=100, unita="MB"),
        _v("mail/inizio", "prelievo", "data_ora", "Primo giro: leggi le mail da", "Conta solo al primo giro in assoluto; poi si riparte dall'ultima "
           "mail letta.", "2026-11-23T00:00:00", "giro", gruppo="Mail"),
        _metodo("teams", "Come leggere Teams", "Per ora c'è solo Teams aperto in un Edge nascosto, con il tuo accesso.", "Teams"),
        _v("teams/attivo", "prelievo", "si_no", "Leggi le chat di Teams", "Chat, riunioni e messaggi dei canali in cui sei menzionato.", True, "giro",
           gruppo="Teams"),
        _v("teams/account", "prelievo", "elenco", "Altri account Teams", "Oltre a quello di Windows, che si legge sempre. Un indirizzo per riga. "
           "Per ognuno serve l'accesso una volta sola, dalla cartella dell'app: node teams.js login --account nome@esempio.it", [], "giro",
           gruppo="Teams", regola=EMAIL, errore="serve un indirizzo email"),
        _v("teams/riunioni", "prelievo", "si_no", "Leggi anche le chat delle riunioni", "Se spento restano le chat 1:1 e di gruppo.", True, "giro",
           gruppo="Teams"),
        _v("teams/max_conversazioni", "prelievo", "intero", "Conversazioni controllate", "Le più recenti a ogni giro, per ogni account. Un numero "
           "alto rallenta il giro.", 50, "giro", gruppo="Teams", min=1, max=200),
        _v("teams/giorni_primo_giro", "prelievo", "intero", "Primo giro: giorni indietro", "Conta solo al primo giro di un account.", 2, "giro",
           gruppo="Teams", min=0, max=60, unita="giorni"),
        _v("lotto", "prelievo", "intero", "Elementi per volta", "Quanti messaggi dare insieme all'IA. Ogni gruppo si salva per intero o per niente.",
           10, "giro", gruppo="Elaborazione", min=1, max=100),
        _v("testo_max", "prelievo", "intero", "Lunghezza massima di un messaggio", "Caratteri di ogni messaggio dati all'IA.", 3000, "giro",
           gruppo="Elaborazione", min=200, max=50000, unita="caratteri"),
        _v("giorni_contesti_chiusi", "prelievo", "intero", "Riapri i task chiusi da meno di", "Un messaggio nuovo riapre un task completato da meno di "
           "questi giorni; oltre, ne crea uno nuovo.", 30, "giro", gruppo="Elaborazione", min=0, max=365, unita="giorni"),

        _v("agente_default", "agente", "scelta", "Agente predefinito", "Usato quando il cliente non ne ha uno suo.", "claude", "agente",
           gruppo="Avvio", opzioni=sorted(k for k in agenti if not k.startswith("_")) or ["claude"]),
        _v("terminale", "agente", "comando", "Terminale", "Come si apre la finestra dell'agente. Un argomento per riga; la prima riga è il programma.",
           TERMINALE, "agente", gruppo="Avvio", segnaposto=["titolo", "cartella", "lanciatore"], uno_di=["lanciatore"]),
        _v("fondo_timeout_s", "agente", "intero", "Tempo massimo in background", "Dopo questo tempo un lavoro senza finestra viene interrotto.", 3600,
           "agente", gruppo="Avvio", min=60, max=86400, unita="secondi"),
        _v("chiusura/automatica", "agente", "si_no", "Chiudi la sessione quando il task è completato", "Se spento, la finestra dell'agente resta "
           "aperta dopo «Fatto».", True, gruppo="Chiusura della sessione"),
        _v("chiusura/attesa_s", "agente", "intero", "Attesa prima di chiudere", "Quando è l'agente stesso a completare il task: secondi di "
           "inattività prima della chiusura.", 20, gruppo="Chiusura della sessione", min=5, max=3600, unita="secondi"),
        _v("chiusura/attesa_max_s", "agente", "intero", "Rinuncia a chiudere dopo", "Se l'agente continua a lavorare più a lungo, la finestra resta "
           "aperta.", 7200, gruppo="Chiusura della sessione", min=60, max=86400, unita="secondi"),
        _v("sessione/note_recenti", "agente", "intero", "Note riportate all'agente", "Le più recenti; le altre si leggono con «mostra».", 6, "agente",
           gruppo="Istruzioni di avvio", min=1, max=100),
        _v("sessione/note_caratteri", "agente", "intero", "Lunghezza massima delle note riportate", "L'ultima nota c'è sempre, anche se è più lunga.",
           4000, "agente", gruppo="Istruzioni di avvio", min=200, max=100000, unita="caratteri"),
    ]
    for nome in agenti:
        if not nome.startswith("_") and isinstance(agenti[nome], dict):
            v += _voci_agente(nome, agenti[nome])
    v += [
        _v("clienti_radice", "clienti", "cartella", "Cartella dei clienti", "Contiene una cartella per cliente. Relativa a quella dell'app, "
           "oppure completa.", ".."),
        _v("clienti", "clienti", "clienti", "Cartelle e avvio particolari", "Solo per i clienti che non vengono trovati da soli. Avvio: automatico, "
           "con il bat del cliente, oppure diretto.", {}, "agente"),
        _v("utente/clienti_extra", "clienti", "elenco", "Clienti senza cartella", "Nomi che l'IA può assegnare anche se non hanno una cartella. Uno per "
           "riga.", [], "giro"),

        _v("ia/tipo", "ia", "scelta", "Collegamento", "cli: un programma da terminale. openai: un servizio compatibile con le API OpenAI, anche "
           "locale.", "cli", "giro", opzioni=["cli", "openai"]),
        _v("ia/comando", "ia", "comando", "Comando", "Solo per cli. Legge il testo dall'ingresso e scrive la risposta. Un argomento per riga; una riga "
           "vuota in mezzo è un argomento vuoto.", IA_COMANDO, "giro"),
    ]
    if _modello_supportato((cfg.get("ia") or {}).get("comando", IA_COMANDO)):
        v.append(_v("ia/@modello", "ia", "modello", "Modello (cli)", "Scorciatoia per l'opzione --model del comando qui sopra.", "opus", "giro"))
    v += [
        _v("ia/url", "ia", "testo", "Indirizzo del servizio", "Solo per openai, per esempio http://127.0.0.1:11434/v1", "", "giro", vuoto=True,
           regola=r"https?://[^\s\"]+", errore="serve un indirizzo che inizia con http:// o https://"),
        _v("ia/modello", "ia", "testo", "Modello (openai)", "Solo per openai.", "", "giro", vuoto=True, regola=r"[\w.:/@\[\]-]+"),
        _v("ia/chiave_env", "ia", "testo", "Variabile con la chiave", "Nome della variabile d'ambiente che contiene la chiave del servizio. La "
           "chiave non va scritta qui.", "", "giro", vuoto=True, regola=r"[A-Za-z_][A-Za-z0-9_]*",
           errore="serve il nome di una variabile d'ambiente, non la chiave"),
        _v("ia/json_mode", "ia", "si_no", "Chiedi risposte in JSON", "Solo per openai: spegnilo se il servizio non lo supporta.", True, "giro"),
        _v("ia/timeout_s", "ia", "intero", "Tempo massimo di risposta", "Oltre, il giro si ferma e riprova la volta dopo.", 600, "giro", min=10,
           max=3600, unita="secondi"),

        _v("sicurezza/domini_ammessi", "sicurezza", "elenco", "Domini ammessi", "Mail e messaggi Teams di altri domini non arrivano all'IA né "
           "all'archivio. * = tutti. Se fai un elenco metti anche il dominio dei colleghi; una mail inviata passa se tutti i destinatari sono "
           "ammessi. I sottodomini sono compresi. Uno per riga.", filtri.DOMINI_AMMESSI, "giro", minimo=1,
           regola=r"\*|(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", errore="serve * oppure un dominio, per esempio esempio.it"),
        _v("sicurezza/parole_bloccate", "sicurezza", "elenco", "Parole bloccate", "Una mail che ne contiene una non arriva all'IA né all'archivio; "
           "in una chat si toglie solo quel messaggio. Il controllo lo fa il programma, non l'IA. * = qualunque seguito: password* blocca anche "
           "Password123. Una per riga.", filtri.PAROLE_BLOCCATE, "giro", regola=r"(?=(?:\W*\w){3}).+",
           errore="servono almeno 3 lettere o cifre, altrimenti blocca quasi tutto"),
        _v("sicurezza/attivo", "sicurezza", "si_no", "Controlla le mail in arrivo", "Disattiva i link e mette in quarantena le mail sospette.", True,
           "giro", conferma_se=False, conferma="Senza questo controllo le mail sospette e i loro link arrivano all'IA e agli agenti. Procedo?"),
        _v("sicurezza/fonti", "sicurezza", "elenco", "Fonti controllate", "mail, teams, mail-inviata. Una per riga.", sicurezza.FONTI, "giro",
           ammessi=["mail", "teams", "mail-inviata"], minimo=1),
        _v("sicurezza/domini_fidati", "sicurezza", "elenco", "Domini fidati", "Le mail con mittente e link tutti su questi domini non vengono "
           "giudicate. Il dominio della tua email aziendale è sempre compreso; quelli delle altre caselle no. Uno per riga.",
           sicurezza.DOMINI_FIDATI, "giro", regola=r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}",
           errore="serve un dominio, per esempio esempio.it"),

        _v("giorni_archivio", "soglie", "intero", "Elimina i task completati dopo", "I task chiusi da più di questi giorni vengono eliminati con "
           "messaggi e immagini, senza copia.", 60, "giro", min=7, max=3650, unita="giorni", conferma_sotto=True,
           conferma="Al prossimo giro i task completati da più di questi giorni vengono eliminati per sempre, con messaggi e immagini. Procedo?"),
        _v("copie_db", "soglie", "intero", "Copie giornaliere dell'archivio", "Quante tenerne nella cartella backup.", 7, "giro", min=1, max=90),

        _v("timesheet/ore_giorno", "timesheet", "numero", "Ore di una giornata", "Per colorare i totali sotto o sopra l'orario.", 8, min=1, max=24,
           unita="ore"),
        _v("timesheet/dal", "timesheet", "data", "Calcola le ore dal", "Prima di questo giorno le righe non vengono ricalcolate.",
           dt.date.today().replace(day=1).isoformat()),
        _v("timesheet/pausa_min", "timesheet", "intero", "Pausa che interrompe il lavoro", "Senza attività per più di così, il blocco di lavoro si "
           "chiude. Cambia le ore di tutte le righe non fissate a mano.", 30, min=5, max=240, unita="minuti"),
        _v("timesheet/coda_min", "timesheet", "intero", "Tempo dopo l'ultima attività", "Aggiunto alla fine di ogni blocco di lavoro.", 10, min=0,
           max=120, unita="minuti"),
        _v("timesheet/passo_ore", "timesheet", "scelta", "Arrotondamento", "Le ore si arrotondano a multipli di questo valore.", 0.5,
           opzioni=[0.25, 0.5, 1]),
        _v("timesheet/chiamate_min_min", "timesheet", "intero", "Chiamate: durata minima", "Se in un giorno ci sono solo chiamate più brevi, niente "
           "ore.", 5, min=0, max=120, unita="minuti"),
        _v("timesheet/chiamate_max_ore", "timesheet", "numero", "Riunioni lunghe da confermare", "Oltre questa durata contano solo se scegli tu il "
           "cliente.", 4, min=0.5, max=24, unita="ore"),
        _v("timesheet/festivi", "timesheet", "elenco", "Altri giorni festivi", "Le feste nazionali ci sono già. Aggiungi il patrono o le chiusure aziendali, "
           "come GG/MM. Una per riga.", [], regola=r"(0[1-9]|[12]\d|3[01])/(0[1-9]|1[0-2])", errore="serve GG/MM, per esempio 07/12"),
        _v("timesheet/interni", "timesheet", "elenco", "Clienti interni", "Cartelle che valgono come lavoro interno. Una per riga.", []),
        _v("timesheet/pernr", "timesheet", "testo", "Matricola", "Riportata nelle righe nuove (campo PERNR di CAT2).", "", vuoto=True, regola=r"\d{1,8}",
           errore="servono solo cifre, al massimo 8"),
        _v("timesheet/descrizione_max", "timesheet", "intero", "Descrizione attività: lunghezza massima", "CAT2 ne accetta 35.", 35, gruppo="Descrizioni",
           min=10, max=40, unita="caratteri"),
        _v("timesheet/descrizione_ia", "timesheet", "si_no", "Accorcia le descrizioni con l'IA", "Con «Ricalcola ore», una volta per testo. Se spento il testo "
           "viene solo tagliato. La descrizione scritta nella commessa ha la precedenza.", True, gruppo="Descrizioni"),

        _v("assenze/attivo", "timesheet", "si_no", "Cerca ferie e permessi nelle mail inviate", "Con «Ricalcola ore». Commessa e tipo attività sono quelli "
           "del cliente «Assenze» in Commesse per cliente.", True, gruppo="Ferie e permessi"),
        _v("assenze/parole", "timesheet", "elenco", "Parole da cercare", "Solo le mail che ne contengono una arrivano all'IA, che ne ricava giorni e orari. "
           "Una per riga; * vale qualsiasi seguito.", assenze.PAROLE, gruppo="Ferie e permessi", minimo=1),
        _v("assenze/orario", "timesheet", "elenco", "Orario di lavoro", "Serve a contare le ore di un permesso senza la pausa pranzo. Un tratto per riga.",
           assenze.ORARIO, gruppo="Ferie e permessi", minimo=1, regola=r"([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d", errore="serve HH:MM-HH:MM"),
        _v("assenze/giorni_prima", "timesheet", "intero", "Quanto cercare indietro", "Giorni prima dell'inizio del mese: le ferie si chiedono in anticipo.",
           assenze.GIORNI_PRIMA, gruppo="Ferie e permessi", min=0, max=365, unita="giorni"),

        _v("invio/metodo", "timesheet", "scelta", "Come inviare", "Vale per le ore e per il rimborso spese. Per ora c'è solo SAP GUI.", "sapgui",
           gruppo="Invio", opzioni=list(invio.METHODS), nomi={m: invio.LABELS.get(m, m) for m in invio.METHODS}),
        _v("invio/connessione", "timesheet", "testo", "Collegamento SAP", "Il nome che si legge in SAP Logon. Si entra con il tuo accesso, in VPN.", "",
           gruppo="Invio", vuoto=True),
        _v("invio/salva", "timesheet", "si_no", "Salva le ore da solo", "Se spento Slopper compila la schermata e il salvataggio lo fai tu, dopo averla controllata.",
           False, gruppo="Invio", conferma_se=True, conferma="I dati verranno salvati in SAP senza che tu li abbia controllati a video. Procedo?"),
        _v("invio/solo_confermate", "timesheet", "si_no", "Invia solo le righe confermate", "Se spento parte anche ciò che è in bozza.", False, gruppo="Invio"),
        _v("invio/transazione_ore", "timesheet", "testo", "Transazione delle ore", "Quella che apre il time sheet.", "CAT2", gruppo="Invio", regola=TCODE, errore="codice non valido"),
        _v("invio/profilo", "timesheet", "testo", "Profilo di acquisizione", "Quello della prima schermata di CAT2; vuoto = quello proposto da SAP.", "",
           gruppo="Invio", vuoto=True),
        _v("invio/lstar", "timesheet", "testo", "TdA predefinito", "Per le commesse che non ne hanno uno.", "", gruppo="Invio", vuoto=True),
        _v("invio/awart", "timesheet", "testo", "Tipo attività predefinito", "Per le commesse che non ne hanno uno.", "", gruppo="Invio", vuoto=True),

        _v("invio/transazione_spese", "timesheet", "testo", "Transazione del rimborso", "Quella che apre la gestione trasferte.", "PR05", gruppo="Rimborso spese", regola=TCODE, errore="codice non valido"),
        _v("rimborso/motivo", "timesheet", "testo", "Motivo", "Vuoto = il cliente con più ore nel mese.", "", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/wbs", "timesheet", "testo", "Commessa delle spese", "Vuota = quella del cliente con più ore.", "", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/localita", "timesheet", "testo", "Località", "Luogo riportato nella trasferta.", "", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/paese", "timesheet", "testo", "Paese", "Codice di due lettere.", "IT", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/salva", "timesheet", "si_no", "Salva il rimborso da solo", "Se spento Slopper compila la trasferta e la salvi tu in SAP.",
           False, gruppo="Rimborso spese", conferma_se=True, conferma="La trasferta verrà salvata in SAP appena premi il tasto. Procedo?"),
        _v("rimborso/presso_cliente", "timesheet", "si_no", "Trasferta presso il cliente", "La risposta alla domanda che SAP fa al salvataggio.", False,
           gruppo="Rimborso spese"),
        _v("rimborso/struttura", "timesheet", "testo", "Struttura della trasferta", "Come si legge nell'elenco che SAP apre con «Creare»; vuota = quella "
           "proposta da SAP.", "", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/tipo", "timesheet", "testo", "Tipo di trasferta", "Il codice del campo TTr.c.n.", "", gruppo="Rimborso spese", vuoto=True),
        _v("rimborso/pasto_codice", "timesheet", "testo", "Codice del buono pasto", "Una riga per ogni giorno lavorato.", "BPAS", gruppo="Rimborso spese"),
        _v("rimborso/pasto_importo", "timesheet", "numero", "Importo del buono pasto", "Per giorno; 0 se lo valorizza SAP.", 0, gruppo="Rimborso spese", min=0, max=1000, unita="€"),
        _v("rimborso/indennita_codice", "timesheet", "testo", "Codice dell'indennità", "Una riga per ogni giorno scelto.", "INTQ", gruppo="Rimborso spese"),
        _v("rimborso/indennita_importo", "timesheet", "numero", "Importo dell'indennità", "Per giorno.", 0, gruppo="Rimborso spese", min=0, max=1000, unita="€"),
        _v("rimborso/max_indennita", "timesheet", "intero", "Indennità proposte al mese", "Slopper propone i primi giorni lavorati; quelli giusti li scegli tu "
           "prima dell'invio.", 0, gruppo="Rimborso spese", min=0, max=31, unita="giorni"),
        _v("rimborso/ore_minime", "timesheet", "numero", "Ore minime per il buono pasto", "I giorni con meno ore non vengono proposti.", 0,
           gruppo="Rimborso spese", min=0, max=24, unita="ore"),
        _v("rimborso/fine_settimana", "timesheet", "si_no", "Anche sabato e domenica", "Propone anche i giorni lavorati nel fine settimana.", False,
           gruppo="Rimborso spese"),
        _v("rimborso/divisa", "timesheet", "testo", "Divisa", "Vale per tutte le righe.", "EUR", gruppo="Rimborso spese", regola=r"[A-Z]{3}", errore="tre lettere maiuscole"),
        _v("timesheet/excel", "timesheet", "testo", "File Excel della vecchia skill", "Letto quando cambia; vuoto = non usato. ~ è la tua cartella "
           "utente.", "", vuoto=True),
        _v("timesheet/buffer", "timesheet", "testo", "File degli eventi di Claude Code", "Scritto dall'hook che registra il lavoro.", "", vuoto=True),

        _v("utente/email", "generale", "testo", "Email aziendale", "La principale: da qui si ricava il tuo nome e il suo dominio è sempre fidato. "
           "Altre caselle e altri account si aggiungono in «Mail e chat».", "", "giro", vuoto=True, gruppo="Profilo", regola=EMAIL,
           errore="serve un indirizzo email"),
        _v("utente/nome", "generale", "testo", "Nome", "Facoltativo: vuoto = ricavato dall'email aziendale (adesso «%s»). Scrivilo solo per "
           "correggerlo." % ricavato, "", "giro", vuoto=True, gruppo="Profilo"),
        _v("utente/ruolo", "generale", "testo", "Ruolo", "Riportato nelle istruzioni all'IA e agli agenti.", "consulente/sviluppatore SAP", "giro",
           vuoto=True, gruppo="Profilo"),
        _v("utente/azienda", "generale", "testo", "Azienda", "Riportata nelle istruzioni all'IA.", "", "giro", vuoto=True, gruppo="Profilo"),
        _v("utente/tema", "generale", "scelta", "Tema predefinito", "Vale per i browser in cui non ne hai scelto uno dal menu. Si vede ricaricando la "
           "pagina.", "sistema", gruppo="Pagina", opzioni=["scuro", "chiaro", "sistema"]),
        _v("porta", "generale", "intero", "Porta del server", "La pagina si apre su http://127.0.0.1:porta, solo da questo PC.", PORTA, "riavvio",
           gruppo="Pagina", min=1024, max=65535),
    ]
    return v


# ---------- lettura ----------

def _prendi(cfg, percorso):
    for k in percorso.split("/"):
        if not isinstance(cfg, dict) or k not in cfg:
            return None
        cfg = cfg[k]
    return cfg


def _metti(cfg, percorso, valore):
    *su, ultimo = percorso.split("/")
    for k in su:
        if not isinstance(cfg.get(k), dict):
            cfg[k] = {}
        cfg = cfg[k]
    cfg[ultimo] = valore


def _comandi_del_modello(percorso):
    p = percorso[:-len("@modello")]
    return ["ia/comando"] if p == "ia/" else [p + k for k in ("nuovo", "riprendi", "fondo_nuovo", "fondo")]


def _modello_di(comando):
    for i, a in enumerate(comando or []):
        if a in ("--model", "-m") and i + 1 < len(comando):
            return comando[i + 1]
        if str(a).startswith("--model="):
            return a[len("--model="):]
    return ""


def _con_modello(comando, modello):
    out, salta, posto = [], False, None
    for a in comando:
        if salta:
            salta = False
            continue
        if a in ("--model", "-m") or str(a).startswith("--model="):
            posto, salta = len(out), not str(a).startswith("--model=")
            continue
        out.append(a)
    if modello:
        posto = 1 if posto is None else posto
        out[posto:posto] = ["--model", modello]
    return out


def valore(cfg, v):
    if v["campo"] == "modello":
        return _modello_di(_prendi(cfg, _comandi_del_modello(v["percorso"])[0]) or (IA_COMANDO if v["percorso"] == "ia/@modello" else []))
    x = _prendi(cfg, v["percorso"])
    return v["predefinito"] if x is None else x


def _segreti(comando):
    """Posizioni degli argomenti riservati."""
    out = set()
    for i, a in enumerate(comando):
        a = str(a)
        nome, uguale, _ = a.partition("=")
        if VALORE_SEGRETO.match(a) or (uguale and a.startswith("-") and SEGRETO.search(nome)):
            out.add(i)
        elif a.startswith("-") and not uguale and SEGRETO.search(a) and i + 1 < len(comando) and not str(comando[i + 1]).startswith("-"):
            out.add(i + 1)
    return out


def _maschera(campo, x):
    if campo == "comando" and isinstance(x, list):
        s = _segreti(x)
        return [MASCHERA if i in s else a for i, a in enumerate(x)]
    if campo == "ambiente" and isinstance(x, dict):
        return {k: MASCHERA if SEGRETO.search(k) or VALORE_SEGRETO.match(str(a)) else a for k, a in x.items()}
    return x


def _smaschera(campo, nuovo, vecchio):
    """Un valore riservato rimandato indietro com'era resta quello di prima."""
    if campo == "comando" and isinstance(nuovo, list) and MASCHERA in nuovo:
        veri = [vecchio[i] for i in sorted(_segreti(vecchio or []))]
        if nuovo.count(MASCHERA) != len(veri):
            raise ValueError("un argomento riservato è stato tolto o ripetuto: riscrivi il comando per intero")
        it = iter(veri)
        return [next(it) if a == MASCHERA else a for a in nuovo]
    if campo == "ambiente" and isinstance(nuovo, dict):
        if any(a == MASCHERA and k not in (vecchio or {}) for k, a in nuovo.items()):
            raise ValueError("per rinominare una variabile riservata riscrivi anche il valore")
        return {k: vecchio[k] if a == MASCHERA else a for k, a in nuovo.items()}
    return nuovo


def _file(cartella):
    return os.path.join(cartella, "config.json")


def _carica(cartella):
    """-> (configurazione, contenuto del file)"""
    try:
        with open(_file(cartella), "rb") as f:
            b = f.read()
    except FileNotFoundError:
        return {}, b""
    try:
        cfg = json.loads(b.decode("utf-8-sig"))
    except ValueError as e:
        raise ValueError("config.json non è leggibile, correggilo a mano o riprendi una copia da backup: %s" % e) from None
    if not isinstance(cfg, dict):
        raise ValueError("config.json non contiene un oggetto")
    return cfg, b


def _versione(b):
    return hashlib.sha1(b).hexdigest()[:12]


def _avvisi(cfg, voci):
    out = []
    for v in voci:
        x = valore(cfg, v) if v["campo"] == "comando" else None
        if x and not shutil.which(x[0]) and ia._eseguibile(x[0]) == x[0] and not os.path.isfile(x[0]):
            out.append({"percorso": v["percorso"], "testo": "programma non trovato su questo PC: %s" % x[0]})
    return out


def leggi(cartella=CARTELLA):
    """Tutto cio' che serve alla pagina; i valori riservati sono mascherati."""
    cfg, b = _carica(cartella)
    voci = _voci(cfg)
    out = []
    for v in voci:
        x = valore(cfg, v)
        d = dict(v, valore=_maschera(v["campo"], x), modificato=v["predefinito"] is not None and x != v["predefinito"])
        if v["campo"] == "clienti":
            d["valore"] = {k: a for k, a in x.items() if not k.startswith("_")}
            d["modificato"] = bool(d["valore"])
        if v["percorso"] == "ia/chiave_env":
            d["impostata"] = bool(x and os.environ.get(x))
        out.append(d)
    return {"versione": _versione(b), "sezioni": [{"id": k, "nome": n} for k, n in SEZIONI], "quando": QUANDO, "voci": out,
            "avvisi": _avvisi(cfg, voci), "file": _file(cartella)}


# ---------- controlli ----------

def _testo_semplice(x, cosa="il valore"):
    if not isinstance(x, str):
        raise ValueError("%s deve essere un testo" % cosa)
    if '"' in x or any(ord(c) < 32 for c in x):
        raise ValueError("%s non può contenere virgolette doppie o caratteri di controllo" % cosa)
    if len(x) > 2000:
        raise ValueError("%s è troppo lungo" % cosa)
    return x


def _comando(v, x):
    if not isinstance(x, list) or not x or len(x) > 80:
        raise ValueError("serve almeno il programma da avviare")
    for a in x:
        _testo_semplice(a, "un argomento")
    if not x[0].strip():
        raise ValueError("la prima riga deve essere il programma da avviare")
    if "segnaposto" not in v:
        return x
    if "{" in x[0]:
        raise ValueError("il programma da avviare non può essere un segnaposto")
    usati = set()
    for a in x:
        try:
            parti = list(string.Formatter().parse(a))
        except ValueError:
            raise ValueError("parentesi graffe non valide in: %s" % a) from None
        for _, nome, formato, conversione in parti:
            if nome is None:
                continue
            if nome not in v["segnaposto"] or formato or conversione:
                raise ValueError("segnaposto sconosciuto {%s}; ammessi: %s" % (nome, ", ".join("{%s}" % s for s in v["segnaposto"])))
            usati.add(nome)
    if not usati & set(v["uno_di"]):
        raise ValueError("deve contenere " + " oppure ".join("{%s}" % s for s in v["uno_di"]))
    return x


def _elenco(v, x):
    if not isinstance(x, list) or any(not isinstance(a, str) for a in x):
        raise ValueError("serve un elenco, una voce per riga")
    x = list(dict.fromkeys(_testo_semplice(a.strip(), "una voce") for a in x if a.strip()))
    if len(x) < v.get("minimo", 0):
        raise ValueError("serve almeno una voce")
    for a in x:
        if ("ammessi" in v and a not in v["ammessi"]) or ("regola" in v and not re.fullmatch(v["regola"], a, re.I)) or \
                ("senza" in v and v["senza"] in a):
            raise ValueError("«%s» non va bene: %s" % (a, v.get("errore") or ("ammessi: " + ", ".join(v["ammessi"]) if "ammessi" in v
                                                                               else "carattere non ammesso")))
    return x


def _ambiente(x):
    if not isinstance(x, dict):
        raise ValueError("serve un elenco NOME=valore")
    for k, a in x.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise ValueError("nome di variabile non valido: %s" % k)
        _testo_semplice(a, "il valore di " + k)
    return x


def _regole_skill(x):
    if not isinstance(x, list) or any(not isinstance(r, dict) for r in x):
        raise ValueError("elenco delle skill non valido")
    out = []
    for r in x:
        nome = _testo_semplice(str(r.get("nome") or "").strip(), "il nome della skill")
        if not re.fullmatch(r"[\w:.-]{1,100}", nome):
            raise ValueError("nome di skill non valido: %s" % (nome or "(vuoto)"))
        q = {}
        for k in ("mcp_env", "mcp_server", "testo"):
            t = str((r.get("quando") or {}).get(k) or "").strip()
            if t:
                try:
                    re.compile(t)
                except re.error as e:
                    raise ValueError("%s: espressione non valida «%s» (%s)" % (nome, t, e)) from None
                q[k] = t
        voce = {"nome": nome, "perche": " ".join(str(r.get("perche") or "").split())[:200], "quando": q}
        out.append(dict(voce, verifica=True) if r.get("verifica") else voce)
    return out


def _radice(cfg, cartella):
    return os.path.normpath(os.path.join(cartella, cfg.get("clienti_radice") or ".."))


def _clienti(x, cartella, cfg):
    if not isinstance(x, dict):
        raise ValueError("elenco dei clienti non valido")
    vecchi, radice = cfg.get("clienti") or {}, _radice(cfg, cartella)
    out = {k: a for k, a in vecchi.items() if k.startswith("_")}
    for nome, d in x.items():
        nome = _testo_semplice(nome.strip(), "il nome del cliente")
        d = {"cartella": d} if isinstance(d, str) else d
        if not nome or nome.startswith("_") or not isinstance(d, dict):
            raise ValueError("nome di cliente non valido: %s" % (nome or "(vuoto)"))
        cart = _testo_semplice(str(d.get("cartella") or "").strip(), "la cartella")
        if not cart or not os.path.isdir(os.path.join(radice, cart)):
            raise ValueError("%s: la cartella non esiste: %s" % (nome, os.path.join(radice, cart)))
        voce = dict(vecchi[nome]) if isinstance(vecchi.get(nome), dict) else {}
        voce["cartella"] = cart
        for k in ("avvio", "bat"):
            t = _testo_semplice(str(d.get(k) or "").strip(), k)
            voce.pop(k, None)
            if t:
                voce[k] = t
        if voce.get("avvio", "bat") not in ("bat", "diretto"):
            raise ValueError("%s: avvio non valido" % nome)
        out[nome] = voce
    return out


def controlla(v, x, cartella, cfg):
    """-> il valore da scrivere; ValueError con la spiegazione."""
    c = v["campo"]
    if c == "si_no":
        if not isinstance(x, bool):
            raise ValueError("serve sì o no")
    elif c in ("intero", "numero"):
        if isinstance(x, bool) or not isinstance(x, int if c == "intero" else (int, float)) or not v["min"] <= x <= v["max"]:
            raise ValueError("serve un numero%s fra %s e %s" % (" intero" if c == "intero" else "", v["min"], v["max"]))
    elif c == "scelta":
        if isinstance(x, bool) or x not in v["opzioni"]:
            raise ValueError("scegli fra: %s" % ", ".join(map(str, v["opzioni"])))
    elif c in ("data", "data_ora"):
        try:
            (dt.date if c == "data" else dt.datetime).fromisoformat(x)
        except (TypeError, ValueError):
            raise ValueError("data non valida") from None
    elif c == "testo":
        x = _testo_semplice(x).strip()
        if not x and not v.get("vuoto"):
            raise ValueError("non può essere vuoto")
        if x and (("regola" in v and not re.fullmatch(v["regola"], x)) or v.get("contiene", "") not in x):
            raise ValueError(v.get("errore") or ("deve contenere " + v["contiene"] if "contiene" in v else "formato non valido"))
    elif c == "modello":
        if not isinstance(x, str) or not re.fullmatch(r"[A-Za-z0-9][\w.:/@\[\]-]{0,100}|", x):
            raise ValueError("nome del modello non valido")
    elif c == "cartella":
        x = _testo_semplice(x).strip()
        if not x or not os.path.isdir(_radice({"clienti_radice": x}, cartella)):
            raise ValueError("la cartella non esiste")
    elif c == "comando":
        x = _comando(v, x)
    elif c == "elenco":
        x = _elenco(v, x)
    elif c == "ambiente":
        x = _ambiente(x)
    elif c == "skill":
        x = _regole_skill(x)
    elif c == "clienti":
        x = _clienti(x, cartella, cfg)
    return x


# ---------- salvataggio ----------

def copia_prima(cartella, nome, contenuto):
    """backup/<nome>_prima_<data>.json con la versione che si sta per sostituire. -> percorso"""
    d = os.path.join(cartella, "backup")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, "%s_prima_%s.json" % (nome, dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")))
    with open(f, "wb") as fh:
        fh.write(contenuto)
    vecchie = sorted(x for x in os.listdir(d) if re.fullmatch(nome + r"_prima_[\d_]+\.json", x))
    for x in vecchie[:-COPIE]:
        os.remove(os.path.join(d, x))
    return f


def _sostituisci(tmp, finale):
    for tentativo in range(10):
        try:
            return os.replace(tmp, finale)
        except PermissionError:          # tenuto un attimo da OneDrive o dall'antivirus
            if tentativo == 9:
                raise
            time.sleep(0.2)


def salva(cartella, modifiche, versione):
    """modifiche: [{percorso, valore} | {percorso, ripristina: true}]. O si salvano tutte o nessuna."""
    with _uno_alla_volta:
        cfg, b = _carica(cartella)
        if versione != _versione(b):
            raise db.Conflitto("config.json è stato modificato nel frattempo da un altro programma: ricarica la pagina e ripeti le modifiche")
        voci = {v["percorso"]: v for v in _voci(cfg)}
        nuovo, errori, fatte = json.loads(json.dumps(cfg)), {}, []
        # prima la radice dei clienti (le loro cartelle si controllano li'), per ultimi i modelli (cambiano i comandi)
        for m in sorted(modifiche, key=lambda m: 2 if str(m.get("percorso")).endswith("@modello") else m.get("percorso") != "clienti_radice"):
            p = str(m.get("percorso"))
            v = voci.get(p)
            try:
                if not v:
                    raise ValueError("impostazione sconosciuta")
                if m.get("ripristina"):
                    if v["predefinito"] is None:
                        raise ValueError("non c'è un valore predefinito")
                    x = json.loads(json.dumps(v["predefinito"]))
                else:
                    x = _smaschera(v["campo"], m.get("valore"), valore(cfg, v))
                x = controlla(v, x, cartella, nuovo)
                if v["campo"] == "modello":
                    for c in _comandi_del_modello(p):
                        cmd = _prendi(nuovo, c) or (IA_COMANDO if c == "ia/comando" else None)
                        if cmd:
                            _metti(nuovo, c, _con_modello(cmd, x))
                else:
                    _metti(nuovo, p, x)
                fatte.append(v)
            except ValueError as e:
                errori[p] = str(e)
        if errori:
            raise NonValido(errori)
        ris = {"copia": "", "riavvio": any(v["quando"] == "riavvio" for v in fatte)}
        if nuovo != cfg:
            rientro = re.search(rb"\n([ \t]+)", b)
            tmp = _file(cartella) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(nuovo, f, ensure_ascii=False, indent=rientro.group(1).decode() if rientro else 1)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            try:
                if b:
                    ris["copia"] = copia_prima(cartella, "config", b)
                if _carica(cartella)[1] != b:
                    raise db.Conflitto("config.json è stato modificato proprio adesso da un altro programma: ricarica la pagina e ripeti")
                _sostituisci(tmp, _file(cartella))
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
    return ris


# ---------- attivita' pianificata di Windows ----------

def minuti_di(durata):
    """PT10M, PT1H30M, P1D -> minuti; None se manca o non si capisce."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?", durata or "")
    n = sum(int(x or 0) * k for x, k in zip(m.groups(), (1440, 60, 1))) if m else 0
    return n or None


def nome_attivita(cartella=CARTELLA):
    """Ogni installazione ha la sua attivita' pianificata: la seconda non deve sostituire quella della prima."""
    try:
        with open(os.path.join(cartella, "config.json"), encoding="utf-8") as f:
            istanza = json.load(f).get("istanza")
    except (OSError, ValueError):
        istanza = ""
    return ATTIVITA + ("-" + istanza if istanza else "")


def leggi_pianificazione(esegui=subprocess.run, cartella=CARTELLA):
    """Com'e' davvero l'attivita' in Windows. -> {minuti, stato, ultimo, prossimo}; minuti None se non c'e'."""
    ps = ("$ErrorActionPreference='Stop'; $t=Get-ScheduledTask -TaskName '%s'; $i=$t | Get-ScheduledTaskInfo; "
          "$f={param($d) if($d){$d.ToString('yyyy-MM-dd HH:mm')}else{''}}; "
          "@{stato=[string]$t.State; intervallo=[string]$t.Triggers[0].Repetition.Interval; ultimo=(& $f $i.LastRunTime); "
          "prossimo=(& $f $i.NextRunTime)} | ConvertTo-Json -Compress" % nome_attivita(cartella))
    r = esegui(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    if r.returncode:
        return {"minuti": None, "stato": "non trovata", "ultimo": "", "prossimo": ""}
    d = json.loads(r.stdout)
    return {"minuti": minuti_di(d["intervallo"]), "stato": d["stato"], "ultimo": d["ultimo"], "prossimo": d["prossimo"]}


def imposta_pianificazione(minuti, cartella=CARTELLA, esegui=subprocess.run):
    if isinstance(minuti, bool) or not isinstance(minuti, int) or not 2 <= minuti <= 1440:
        raise ValueError("serve un numero intero di minuti fra 2 e 1440")
    r = esegui(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(cartella, "installa_pianificazione.ps1"),
                "-Nome", nome_attivita(cartella), "-Minuti", str(minuti)], capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError("attività pianificata non aggiornata: " + (r.stderr or r.stdout)[-300:])
