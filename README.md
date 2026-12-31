# Slopper: lavoro da mail e Teams, raggruppato per contesto, con dispatcher verso gli agenti IA dei clienti

Lista personale delle cose da fare che si compila da sola leggendo **Outlook** e **Teams**. Raggruppa le
richieste per **contesto** (stesso argomento, anche con oggetti diversi) e da ogni contesto apre l'**agente IA
del cliente giusto**, nella sua cartella e con i suoi sistemi SAP, riprendendo sempre la stessa sessione.

Il repository contiene l'**app** (Python + una pagina web locale) e la **skill** di Claude Code che insegna
all'assistente a usarla.

## Cosa fa

- **Raccoglie.** Ogni 10 minuti legge le mail nuove e le 50 conversazioni Teams più recenti (chat 1:1, di
  gruppo e di riunione, più i messaggi dei canali in cui sei menzionato). Un'IA tiene solo il lavoro vero
  (sviluppi, analisi, bug) e scarta newsletter, notifiche, chiacchiere, amministrazione.
- **Segue le tue risposte.** Legge anche la posta inviata: il contesto sa cosa hai già risposto e chi si aspetta. Non
  apre contesti nuovi, e una mail con invio programmato conta solo da quando parte.
- **Raggruppa.** Ogni lavoro è un **contesto**: cliente, titolo e un prompt che riassume tutto e si aggiorna a
  ogni elemento nuovo (mail, blocco di chat, richiesta tua, risposta di un agente). Se arriva qualcosa su un
  contesto chiuso, si riapre. Screenshot e file ricevuti (PDF, Word,
  Excel e altri tipi scelti nelle Impostazioni) vengono salvati e collegati; firme, loghi e avvisi legali si tolgono.
- **Dice da cosa partire.** La lista è ordinata per **priorità**, calcolata da scadenza, urgenza e risposte attese
  che l'IA ricava da mail, Teams e prompt: le scadenze salgono da sole e ogni valore ha il suo motivo.
- **Mostra a che punto è.** Ogni sviluppo ha una **percentuale** legata all'ultima fase conclusa: analisi 25,
  sviluppo 60, test 85, rilascio in quality 100. La registra l'agente dopo aver controllato in SAP, oppure
  `python task.py verifica`, che fa leggere lo stato in SAP senza modificare nulla. Priorità e fase si possono
  fissare a mano dalla pagina.
- **Filtra prima dell'IA.** Domini ammessi e parole bloccate (per esempio `password*`) si applicano nel codice: ciò che non passa non
  arriva all'IA né all'archivio. Programmi, script e file con macro non si salvano mai. I link di mail e chat diventano non cliccabili e i messaggi sospetti finiscono in quarantena.
- **Smista (dispatcher).** «Apri agente» su un contesto apre una scheda di Windows Terminal nella cartella del
  cliente con l'agente IA: la prima volta una sessione nuova, poi sempre la stessa, quindi ricorda tutto.
  L'agente legge il contesto da Slopper, sceglie il sistema SAP dal `.mcp.json` della cartella e alla fine
  scrive l'esito in Slopper.
  Con Claude la sessione parte con **Remote Control**: se l'agente ti fa una domanda puoi rispondere anche da
  claude.ai/code o dall'app Claude sul telefono, dove compare con il codice e il titolo del contesto.
- **Si pulisce.** I contesti chiusi da più di 60 giorni vengono eliminati con le loro foto, senza copia.
- **Timesheet.** La pagina `/timesheet` propone le ore del mese per cliente e commessa, con i campi di CAT2, da lavoro con
  Claude Code, chiamate Teams, task, e ferie e permessi trovati nelle mail inviate. Le tue modifiche restano.
  - *Ridistribuisci ore* porta i giorni lavorati a giornata piena, tenendo conto dei festivi; si può annullare.
  - *Organizza ore con IA* apre un agente dedicato: gli dici come vuoi le ore, propone e le cambia solo dopo la tua conferma. Per
    capire che cosa è stato fatto può interrogare un cliente in sola lettura.
  - *Azzera ore* mette a zero le ore del mese, tranne ferie e permessi; si può annullare e in SAP non cambia nulla.
  - *Invia ore* e *Rimborso spese* compilano CAT2 e PR05 con SAP GUI Scripting. Li avvia solo l'utente.
- **Tipi di lavoro.** Sviluppo, analisi, trasporto e promemoria hanno ognuno le proprie fasi; un task può restare in attesa
  della prova di qualcuno, avere un riassunto dello stato attuale ed essere collegato a quello da cui è nato.
- **Impostazioni.** Dalla pagina `/impostazioni` si cambiano tipi e fasi, frequenza del giro, caselle e account Teams,
  comandi e modello degli agenti, terminale, sicurezza e porta. Ogni salvataggio tiene la versione precedente in `backup/`.
- **Statistiche.** La pagina `/statistiche` mostra tempi di chiusura dei task e token spesi, per periodo e cliente.
- **Non dipende da un fornitore.** L'IA del giro automatico e gli agenti dei clienti si configurano in
  `config.json`: Claude Code, Codex, Gemini, Ollama o un endpoint compatibile OpenAI.

## Presupposto: una cartella per cliente

```
Clienti\                          <- radice dei clienti (clienti_radice)
├── _slopper\                     <- questo repository (il nome inizia con _ : non è un cliente)
├── ClienteA\
│   └── progetto-ai\              <- cartella dell'agente: .mcp.json (server SAP), CLAUDE.md, skill...
│       └── start-claude.bat      <- facoltativo: preparazione (VPN, tunnel, bridge) prima dell'agente
└── ClienteB\
    └── progetto-ai\
```

Il nome della sottocartella di primo livello **è il nome del cliente**. Dentro, la cartella dell'agente si
trova da sola: quella con il `.mcp.json` (a parità, preferisce `project-template-claude-code-cli`). Per forzarla,
o per i clienti con un nome diverso, si usa la sezione `clienti` di `config.json`.

## Requisiti

- Windows 10/11 con **Outlook desktop** (lettura via COM) e **Windows Terminal** (`wt`).
- **Python 3.11+** (solo libreria standard), **PowerShell 7** (`pwsh`).
- Per Teams: **Node.js** e `playwright-core` (`npm install playwright-core` in questa cartella), **Microsoft
  Edge**. L'accesso usa l'SSO dell'account Windows; se serve un'interazione, una volta sola: `node teams.js login`.
- Almeno una CLI di IA: per esempio **Claude Code** (`claude`), autenticata. Con Claude su Windows serve anche
  **Git for Windows** (gli hook usano `bash.exe`: il dispatcher lo trova e lo imposta da solo).

## Installazione

### Con SlopperSetup.exe

Un solo file, da terminale: propone una risposta per ogni domanda e Invio la accetta. Chiede quale IA e quale modello usare
(predefinito Claude), trova la casella in Outlook, propone di installare i programmi che mancano e crea il
collegamento sul desktop. Non legge messaggi: alla prima apertura si sceglie che cosa leggere in *Impostazioni*, «Mail e chat», e da
lì si accede a Teams e si avvia la prima lettura. Rilanciarlo completa un'installazione interrotta. Installa in `%LOCALAPPDATA%\Programs\Slopper`. Se Slopper c'è già, lo aggiorna senza toccare dati e
impostazioni, oppure crea un'installazione separata con archivio, porta e giro propri.

L'exe si crea da questa cartella con strumenti già presenti in Windows e contiene solo il programma:

```
pwsh -File crea_exe.ps1 -Exe C:\percorso\SlopperSetup.exe
```

Non ha firma digitale, quindi Windows può avvisare. Le stesse domande si hanno senza exe con `python wizard.py`.

### Dal repository

Il modo più semplice: clona il repository, apri il tuo agente IA nella cartella e digli «leggi INSTALLA.md e guidami
nell'installazione». A mano:

1. Clona il repository dentro la cartella dei clienti, in una cartella che inizia con `_`:
   ```
   cd C:\...\Clienti
   git clone <url del repository> _slopper
   cd _slopper
   ```
2. `python installa.py controlla` elenca i requisiti mancanti e come rimediare.
3. `python installa.py configura --email nome@azienda.it --clienti "C:\...\Clienti"` crea `config.json` e installa la skill di
   Claude Code. Non sovrascrive ciò che esiste.
4. `slopper.bat` apre la pagina, http://127.0.0.1:8765: rivedi *Impostazioni*, soprattutto domini ammessi e parole bloccate.
5. Teams (facoltativo): `npm install --prefix . playwright-core@1.56.1`, poi `node teams.js login`.
6. Primo giro: `python aggiorna.py`. Se riesce, `pwsh -ExecutionPolicy Bypass -File installa_pianificazione.ps1` lo ripete ogni 10 minuti.

Dettagli, problemi frequenti e disinstallazione: [INSTALLA.md](INSTALLA.md).

**Dalla versione «Task list»:** `task.bat` è diventato `slopper.bat`, `config.example.json` è `config.esempio.json` e la skill è in
`skill/SKILL.md`. `config.json` e l'archivio restano validi; il nome dell'attività pianificata (`TaskDaMail`) non cambia.

Per l'invio in SAP servono anche SAP GUI per Windows con lo scripting attivo e `pywin32`; il collegamento si imposta in *Impostazioni > Timesheet*.

Test: `python -m unittest discover -s tests` (non toccano Outlook, Teams, SAP né l'IA vera).

## Uso

| Cosa | Come |
|---|---|
| vedere i contesti, prompt, elementi e foto | pagina (`slopper.bat`) o `python task.py lista` / `mostra <rif>` |
| recuperare i file dei messaggi che mancano in un contesto | `python task.py rileggi <rif>` |
| leggere subito mail e Teams | «Aggiorna ora» nella pagina (lo stesso giro che parte ogni 10 minuti) |
| aprire o riprendere l'agente di un contesto | «Apri agente» nella pagina, o `python task.py lavora <rif> [--richiesta "..."]` |
| far lavorare l'agente senza finestra | `python task.py lavora <rif> --fondo` (la risposta finisce nel contesto) |
| richiesta libera al dispatcher | `python task.py invia "controlla la nota 1234567 per ClienteA" --lancia` |
| aggiornare l'avanzamento leggendo SAP | `verifica <rif>` o `verifica --tutti` (sola lettura) |
| registrare una fase / fissare la priorità | `avanza <rif> --fase test --motivo "..."`, `priorita <rif> alta` |
| fissare una decisione (l'IA la legge e non la cambia) | `decidi <rif> "..."` |
| chiudere / riaprire / annotare | `completa <rif> --note "..."`, `riapri <rif>`, `nota <rif> "..."` |
| correggere i raggruppamenti | `sposta` (`--da HH:MM`: solo i messaggi di una chat da quell'ora), `unisci`, `proponi-unioni` |
| organizzare le ore con l'agente | «Organizza ore con IA» nel Timesheet, o `python task.py organizza apri AAAA-MM` |

Elenco completo dei comandi e regole per gli agenti: [AGENTI.md](AGENTI.md).

### API per modificare le ore

Solo da questo PC e solo sul timesheet interno, mai in SAP:

```
POST http://127.0.0.1:8765/api/timesheet/modifiche
{"mese": "2026-12", "prova": true, "modifiche": [
  {"giorno": "2026-12-14", "cliente": "ClienteA", "commessa": "0000000.00", "ore": 4, "descrizione": "..."}]}
```

`ore` è il valore finale. Le modifiche valgono tutte o nessuna; con `"prova": true` si controllano soltanto, con `"annulla": true` si
toglie l'ultima. Assenze, righe già inviate e commesse sconosciute vengono rifiutate; festivi e straordinari richiedono `"forza": true`.

## Clienti con un `start-claude.bat`

Se un cliente ha bisogno di preparazione prima dell'agente (VPN, tunnel, bridge), il dispatcher passa dal suo
`start-claude.bat`, a patto che il bat contenga l'aggancio in [esempi/aggancio-start-claude.bat](esempi/aggancio-start-claude.bat):
due righe prima del lancio dell'agente e il menu saltato quando è definita `TASKLIST_AGENTE`. Avviato a mano il
bat funziona come prima.

## Cambiare IA

- **Giro automatico** (`ia` in `config.json`): `tipo: "cli"` con il comando che legge il prompt da stdin
  (esempi pronti in `ia._esempi`: codex, gemini, ollama) oppure `tipo: "openai"` con `url`, `modello` e la
  variabile d'ambiente della chiave. La risposta è JSON, validata in Python.
- **Agenti dei clienti** (`agenti`): per ogni fornitore i comandi `nuovo`, `riprendi`, `fondo_nuovo`, `fondo`,
  con i segnaposto `{sessione}` `{nome}` `{istruzione}` `{dir_tasklist}`. `agente_default` sceglie quello
  usato; `--agente` lo cambia per un avvio. Claude è verificato; i modelli di Codex e Gemini sono da provare.

## Cambiare fonte o destinazione

Mail e Teams si leggono dall'interfaccia `MessageSource` (`fonti.py`), le ore si inviano da `SendTarget` (`invio.py`). Oggi ci sono Outlook
installato, Teams nel browser e SAP GUI. Per un altro metodo, come un'API ufficiale, si aggiunge una classe: compare da sola nelle Impostazioni.

## Dati e privacy

L'archivio `task.db` sta nella cartella indicata da `cartella_dati` in `config.json` (di norma `%LOCALAPPDATA%\task-mail`):
in una cartella sincronizzata, come OneDrive, rischia blocchi e conflitti. Ogni giorno ne va una copia in `backup\`
(le ultime 7). Se `task.db` era nella cartella dell'app, `slopper.bat` lo sposta da solo al primo avvio.

Il resto è nella cartella dell'app ed è escluso da git (`.gitignore`): `config.json`,
`accessi.json`, `allegati\`, `sessioni\`, `archivio\`, `aggiorna.log`. Il profilo Edge di Teams (cookie di
sessione) sta in `%LOCALAPPDATA%\task-mail\profilo-teams` (nella cartella dati, per le installazioni aggiuntive), fuori dalle cartelle sincronizzate. I testi di mail e
chat vengono inviati all'IA configurata in `ia`: scegline una ammessa per quei dati.

Slopper legge mail e chat con il tuo utente e ne passa il testo all'IA: verifica che la tua azienda lo consenta, anche per i dati dei clienti.

Prima di aprire un agente Claude, il dispatcher approva i server MCP del `.mcp.json` della cartella del cliente
(`enabledMcpjsonServers` in `.claude/settings.local.json`), così la sessione parte senza domande: tieni in quel
`.mcp.json` solo i sistemi che l'agente può usare. Le istruzioni all'agente dicono di usare la produzione solo in
lettura, salvo tua richiesta esplicita.

Installa anche le skill che mancano tra quelle elencate in `config.json` (`agenti.claude.skill.regole`) e necessarie al
contesto: solo da un marketplace già registrato in Claude Code, per il tuo utente, senza accettare conferme al posto tuo.
Se non riesce, l'agente parte lo stesso e trovi il comando da dare e il motivo.

## Struttura

| File | Ruolo |
|---|---|
| `aggiorna.py` | giro automatico: mail + Teams → IA → contesti; eliminazione dei vecchi |
| `estrai_mail.ps1`, `estrai_inviate.ps1`, `teams.js` | lettura di Outlook (COM), posta inviata compresa, e Teams (Edge headless, API chat) |
| `fonti.py`, `filtri.py` | interfaccia delle fonti; domini ammessi e parole bloccate |
| `attachments.py`, `firme.py` | tipi di file ammessi e rilettura; pulizia delle firme |
| `raggruppa.py`, `prompt_assegna.md`, `prompt_contesto.md` | assegnazione ai contesti e riscrittura del prompt |
| `avanzamento.py`, `prompt_segnali.md`, `prompt_valuta.md` | percentuale e priorità dei contesti |
| `sicurezza.py`, `prompt_sicurezza.md` | link disattivati e quarantena delle mail sospette |
| `processi.py` | stato e chiusura degli agenti aperti |
| `ia.py` | chiamata all'IA, indipendente dal fornitore |
| `timesheet.py`, `assenze.py` | ore e commesse in formato CAT2, ferie e permessi |
| `organizza.py` | agente del timesheet e modifiche controllate alle ore |
| `invio.py`, `sapgui.py` | invio di ore e rimborso spese, oggi con SAP GUI |
| `statistiche.py` | tempi di chiusura e token |
| `impostazioni.py` | lettura, controllo e salvataggio delle impostazioni |
| `web/` | pagine, stile e script comuni |
| `db.py` | archivio SQLite (contesti, elementi, allegati, sessioni) |
| `dispatcher.py` | apertura degli agenti nelle cartelle dei clienti, memoria degli accessi |
| `task.py` | riga di comando |
| `server.py`, `slopper.bat` | server locale delle pagine |
| `wizard.py`, `crea_exe.ps1`, `prepara.ps1` | installazione da terminale e creazione di SlopperSetup.exe |
| `installa.py`, `INSTALLA.md` | installazione guidata da un agente e copia per un collega |
| `skill/SKILL.md` | skill di Claude Code |
| `docs/DESIGN.md`, `docs/DESIGN_v3_avanzamento.md` | scelte di progetto |
