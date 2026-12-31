# Installazione guidata di Slopper

Per l'agente IA che accompagna l'utente. Un passo alla volta: esegui, mostra l'esito, passa al successivo solo se è riuscito.
I comandi si lanciano dalla cartella dell'app. Se `config.json` c'è già, l'app è installata: usa solo `controlla` e ripara
ciò che manca, senza rifare la configurazione.

**Prima di iniziare, di' all'utente** che l'app legge le sue mail di Outlook e le sue chat di Teams, che ne passa il testo
all'IA configurata e che conserva l'archivio sul suo PC. Chiedi se la sua azienda lo consente, anche per i dati dei clienti;
se non lo sa, fermati e fagli chiedere a IT o al referente privacy.

**Chiedi conferma** prima di installare programmi, prima della prima lettura e prima di attivare il giro automatico.

1. **Cartella.** L'app sta in una cartella sua dentro la cartella dei clienti, per esempio `Clienti\_slopper`.
2. **Requisiti.** `python installa.py controlla` elenca cosa manca e come rimediare. Se manca Python:
   `winget install --source winget Python.Python.3.14`, poi apri un terminale nuovo. Per l'IA verifica anche l'accesso: `claude -p "rispondi ok"`.
3. **Configurazione.** Chiedi email aziendale e cartella dei clienti, poi
   `python installa.py configura --email nome@azienda.it --clienti "C:\...\Clienti"`.
   Crea `config.json` e installa la skill. Non sovrascrive ciò che esiste. L'archivio va in `%LOCALAPPDATA%\task-mail`, fuori da OneDrive.
   **Solo con Claude Code:** chiedi conferma e aggiungi il percorso completo della cartella dell'app a
   `permissions.additionalDirectories` in `~/.claude/settings.json`, senza togliere ciò che c'è: gli agenti devono leggerla.
   Vale per tutte le sessioni di Claude Code dell'utente. Non usare `--add-dir` nei comandi degli agenti: Claude Code
   chiederebbe la fiducia a ogni avvio.
4. **Scelte dell'utente.** Lancia `slopper.bat`: si apre la pagina. In Impostazioni fagli rivedere:
   - *Mail e chat*: metodo di lettura, cosa leggere, da quale giorno (al primo giro gli ultimi 7);
   - *Sicurezza*: domini ammessi (`*` = tutti) e parole bloccate. Vanno decisi ora: ciò che è già stato letto non si filtra più.
5. **Accesso a Teams**, se lo legge: `node teams.js login` apre Edge; l'accesso lo completa l'utente, tu non chiedere password.
6. **Primo giro.** `python aggiorna.py`; può durare alcuni minuti. L'esito è nelle ultime righe di `aggiorna.log`:
   deve esserci `fine giro`. Poi `python task.py lista`.
7. **Giro automatico.** Se il primo giro è riuscito: `pwsh -ExecutionPolicy Bypass -File installa_pianificazione.ps1`
   (ogni 10 minuti, solo a utente collegato).
8. **Verifica finale.** Ripeti `python installa.py controlla`, poi riepiloga cosa è attivo e cosa no.

## Installazione con SlopperSetup.exe

Senza agente: doppio clic su `SlopperSetup.exe` e si risponde alle domande nel terminale; Invio accetta la risposta proposta.
Chiede quale IA e quale modello usare (predefinito Claude), trova la casella in Outlook, propone di installare i programmi che
mancano e crea l'icona sul desktop. Non legge messaggi: alla prima apertura si va in Impostazioni, «Mail e chat», dove si sceglie
che cosa leggere, si accede a Teams, si avvia la prima lettura e si attiva il giro automatico. L'app va in `%LOCALAPPDATA%\Programs\Slopper`. Non richiede diritti di amministratore, tranne
quelli che potrebbero chiedere i programmi mancanti. Il file non ha firma digitale: Windows può avvisare.

Se Slopper c'è già, l'exe lo aggiorna (e completa un'installazione interrotta) oppure crea un'installazione separata («Slopper 2») con archivio, porta e giro propri.

Per creare l'exe: `pwsh -File crea_exe.ps1 -Exe C:\percorso\SlopperSetup.exe`. Contiene solo il programma, mai dati.

## Problemi frequenti

| Sintomo in `aggiorna.log` | Rimedio |
|---|---|
| `estrazione mail fallita` | aprire Outlook classico e controllare la casella |
| `LOGIN: Teams chiede un accesso` | `node teams.js login` |
| `manca playwright-core` | `npm install --prefix . playwright-core@1.56.1` |
| (all'apertura di un agente) Claude Code chiede ogni volta se fidarsi della cartella dell'app | passo 3, `permissions.additionalDirectories`; togliere `--add-dir` dai comandi in `config.json` |
| errore dell'IA | rifare l'accesso al programma indicato in Impostazioni > IA |

## Dare l'app a un collega

`python installa.py pacchetto "C:\percorso\nuova cartella"`, e dagli quella. **Non copiare la cartella dell'app:** contiene
mail, allegati, sessioni e configurazione personali. Il collega apre il suo agente IA in quella cartella e gli dice
«leggi INSTALLA.md e guidami nell'installazione».

## Disinstallare

`Unregister-ScheduledTask TaskDaMail`, poi, solo se l'utente conferma di voler perdere l'archivio, si eliminano la cartella
dell'app, `%LOCALAPPDATA%\task-mail` e la skill `slopper`.
