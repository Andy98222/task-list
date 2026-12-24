# Task list: lavoro da mail e Teams, raggruppato per contesto, con dispatcher verso gli agenti IA dei clienti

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
  contesto chiuso, si riapre. Gli screenshot di mail e chat vengono salvati e collegati.
- **Dice da cosa partire.** La lista è ordinata per **priorità**, calcolata da scadenza, urgenza e risposte attese
  che l'IA ricava da mail, Teams e prompt: le scadenze salgono da sole e ogni valore ha il suo motivo.
- **Mostra a che punto è.** Ogni sviluppo ha una **percentuale** legata all'ultima fase conclusa: analisi 25,
  sviluppo 60, test 85, rilascio in quality 100. La registra l'agente dopo aver controllato in SAP, oppure
  `python task.py verifica`, che fa leggere lo stato in SAP senza modificare nulla. Priorità e fase si possono
  fissare a mano dalla pagina.
- **Controlla le mail.** I link diventano non cliccabili e le mail sospette finiscono in quarantena.
- **Smista (dispatcher).** «Apri agente» su un contesto apre una scheda di Windows Terminal nella cartella del
  cliente con l'agente IA: la prima volta una sessione nuova, poi sempre la stessa, quindi ricorda tutto.
  L'agente legge il contesto dalla Task list, sceglie il sistema SAP dal `.mcp.json` della cartella e alla fine
  scrive l'esito nella Task list.
  Con Claude la sessione parte con **Remote Control**: se l'agente ti fa una domanda puoi rispondere anche da
  claude.ai/code o dall'app Claude sul telefono, dove compare con il codice e il titolo del contesto.
- **Si pulisce.** I contesti chiusi da più di 60 giorni vengono eliminati con le loro foto, senza copia.
- **Timesheet.** La pagina `/timesheet` propone le ore del mese per cliente e commessa, con i campi di CAT2, da lavoro con
  Claude Code, chiamate Teams e task. Si modifica nella pagina e le modifiche restano.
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
├── _task-list\                   <- questo repository (il nome inizia con _ : non è un cliente)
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

1. Clona il repository dentro la radice dei clienti, in una cartella che inizia con `_`:
   ```
   cd C:\...\Clienti
   git clone <url del repository> _task-list
   cd _task-list
   ```
2. Copia `config.example.json` in `config.json` e compila almeno:
   - `utente`: nome, email, ruolo, azienda (finiscono nei prompt dell'IA e nelle istruzioni agli agenti);
     `clienti_extra` per i clienti senza cartella (es. attività interne);
     `tema` della pagina: `scuro`, `chiaro` o `sistema` (il menu in alto a destra lo cambia per quel browser);
   - `mail.inizio`: da quando leggere la posta al primo giro;
   - `ia`: l'IA del giro automatico (default `claude -p` con Opus).
3. Teams (facoltativo, `teams.attivo`): `npm install playwright-core`, poi una prova con
   `node teams.js leggi --da 2026-01-01T00:00:00 --out prova.json`. Se risponde che serve l'accesso:
   `node teams.js login`.
4. Giro automatico ogni 10 minuti: `pwsh -File installa_pianificazione.ps1` (attività pianificata `TaskDaMail`).
5. Pagina: doppio clic su `task.bat` → http://127.0.0.1:8765
6. Skill per Claude Code: copia `skill/task-list` in `%USERPROFILE%\.claude\skills\task-list` e nel suo
   `SKILL.md` sostituisci `<CARTELLA_TASK_LIST>` con il percorso di questa cartella.
7. Memoria degli accessi ai clienti: `python task.py clienti` (elenca cartella, modo di avvio e server SAP che
   ha trovato per ogni cliente).

Test: `python -m unittest discover -s tests` (non toccano Outlook, Teams né l'IA vera).

## Uso

| Cosa | Come |
|---|---|
| vedere i contesti, prompt, elementi e foto | pagina (`task.bat`) o `python task.py lista` / `mostra <rif>` |
| leggere subito mail e Teams | «Aggiorna ora» nella pagina (lo stesso giro che parte ogni 10 minuti) |
| aprire o riprendere l'agente di un contesto | «Apri agente» nella pagina, o `python task.py lavora <rif> [--richiesta "..."]` |
| far lavorare l'agente senza finestra | `python task.py lavora <rif> --fondo` (la risposta finisce nel contesto) |
| richiesta libera al dispatcher | `python task.py invia "controlla la nota 1234567 per ClienteA" --lancia` |
| aggiornare l'avanzamento leggendo SAP | `verifica <rif>` o `verifica --tutti` (sola lettura) |
| registrare una fase / fissare la priorità | `avanza <rif> --fase test --motivo "..."`, `priorita <rif> alta` |
| fissare una decisione (l'IA la legge e non la cambia) | `decidi <rif> "..."` |
| chiudere / riaprire / annotare | `completa <rif> --note "..."`, `riapri <rif>`, `nota <rif> "..."` |
| correggere i raggruppamenti | `sposta` (`--da HH:MM`: solo i messaggi di una chat da quell'ora), `unisci`, `proponi-unioni` |

Elenco completo dei comandi e regole per gli agenti: [AGENTI.md](AGENTI.md).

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

## Dati e privacy

L'archivio `task.db` sta nella cartella indicata da `cartella_dati` in `config.json` (di norma `%LOCALAPPDATA%\task-mail`):
in una cartella sincronizzata, come OneDrive, rischia blocchi e conflitti. Ogni giorno ne va una copia in `backup\`
(le ultime 7). Se `task.db` era nella cartella dell'app, `task.bat` lo sposta da solo al primo avvio.

Il resto è nella cartella dell'app ed è escluso da git (`.gitignore`): `config.json`,
`accessi.json`, `allegati\`, `sessioni\`, `archivio\`, `aggiorna.log`. Il profilo Edge di Teams (cookie di
sessione) sta in `%LOCALAPPDATA%\task-mail\profilo-teams`, fuori dalle cartelle sincronizzate. I testi di mail e
chat vengono inviati all'IA configurata in `ia`: scegline una ammessa per quei dati.

Prima di aprire un agente Claude, il dispatcher approva i server MCP del `.mcp.json` della cartella del cliente
(`enabledMcpjsonServers` in `.claude/settings.local.json`), così la sessione parte senza domande: tieni in quel
`.mcp.json` solo i sistemi che l'agente può usare. Le istruzioni all'agente dicono di usare la produzione solo in
lettura, salvo tua richiesta esplicita.

## Struttura

| File | Ruolo |
|---|---|
| `aggiorna.py` | giro automatico: mail + Teams → IA → contesti; eliminazione dei vecchi |
| `estrai_mail.ps1`, `estrai_inviate.ps1`, `teams.js` | lettura di Outlook (COM), posta inviata compresa, e Teams (Edge headless, API chat) |
| `raggruppa.py`, `prompt_assegna.md`, `prompt_contesto.md` | assegnazione ai contesti e riscrittura del prompt |
| `avanzamento.py`, `prompt_segnali.md`, `prompt_valuta.md` | percentuale e priorità dei contesti |
| `sicurezza.py`, `prompt_sicurezza.md` | link disattivati e quarantena delle mail sospette |
| `processi.py` | stato e chiusura degli agenti aperti |
| `ia.py` | chiamata all'IA, indipendente dal fornitore |
| `timesheet.py`, `timesheet.html` | ore e commesse in formato CAT2 |
| `statistiche.py`, `statistiche.html` | tempi di chiusura e token |
| `impostazioni.py` | lettura, controllo e salvataggio delle impostazioni |
| `web/` | pagine, stile e script comuni |
| `db.py` | archivio SQLite (contesti, elementi, allegati, sessioni) |
| `dispatcher.py` | apertura degli agenti nelle cartelle dei clienti, memoria degli accessi |
| `task.py` | riga di comando |
| `server.py`, `task.bat` | server locale delle pagine |
| `skill/task-list/SKILL.md` | skill di Claude Code |
| `docs/DESIGN.md`, `docs/DESIGN_v3_avanzamento.md` | scelte di progetto |
