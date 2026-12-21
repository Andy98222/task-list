# Task list (istruzioni per qualsiasi agente IA)

Lista personale dei lavori dell'utente, organizzata per **contesti**. Un contesto è un argomento di lavoro
(CR, bug, sviluppo, analisi) di un cliente. Ha un **prompt** che si aggiorna da solo e degli **elementi**:
mail, blocchi di chat Teams, richieste manuali e risposte degli agenti, con le loro immagini.

Cartella: quella di questo file (dentro la radice dei clienti, es. `Clienti\_task-list\`).
Dati: `task.db` (SQLite). **Non modificarlo a mano: usa sempre `python task.py ...`** da questa cartella.
Pagina: `task.bat` → http://127.0.0.1:8765

## Comandi

| Cosa | Comando |
|---|---|
| contesti aperti | `python task.py lista` (`--stato completato\|tutti`, `--cliente ClienteA`, `--cerca "testo"`) |
| dettaglio: prompt, note, elementi, immagini | `python task.py mostra <rif>` |
| completare | `python task.py completa <rif> --note "cosa è stato fatto"` |
| riaprire | `python task.py riapri <rif>` |
| nota datata | `python task.py nota <rif> "testo"` (`--sostituisci` per riscriverla) |
| nuovo contesto a mano | `python task.py aggiungi --task "..." --cliente ClienteA [--prompt "..."]` |
| aggiungere una richiesta a un contesto | `python task.py aggiungi --a <rif> --testo "..."` (l'IA aggiorna il prompt) |
| **dispatcher**: richiesta libera, l'IA trova o crea il contesto | `python task.py invia "testo" [--lancia \| --fondo]` |
| **aprire/riprendere l'agente del contesto** | `python task.py lavora <rif> [--richiesta "..."] [--fondo] [--cliente X] [--agente codex]` |
| memoria degli accessi ai clienti | `python task.py clienti [--riscopri]` |
| correggere un raggruppamento | `python task.py sposta <id elemento> <rif>` · `python task.py unisci <rif da> <rif in>` |
| proposte di unione (non scrive) | `python task.py proponi-unioni` |
| archiviare a mano | `python task.py archivia --giorni 60` |
| esportare in CSV | `python task.py esporta` |

`<rif>` è il codice di 6 caratteri oppure parole che individuano un solo contesto. Se il riferimento è
ambiguo il comando elenca i candidati: chiedi all'utente quale.

## Come comportarsi

- "Lavoriamo su X" / "apri l'agente per X": usa `lavora <rif>`. Si apre una scheda di Windows Terminal
  nella cartella del cliente, con la **sessione del contesto**: la prima volta è nuova, poi è sempre la
  stessa (`--resume`), quindi l'agente ricorda tutto. Il sistema/mandante SAP lo sceglie l'agente del
  cliente in base ai server del suo `.mcp.json`. `--fondo` esegue senza finestra e salva la risposta
  nel contesto.
- Richiesta libera ("chiedi a ClienteA di…", "segnami da fare…"): usa `invia "..."`. Con `--lancia` apre anche
  l'agente.
- "Completa X": usa `completa` con una nota sintetica (oggetti, CR/trasporto, esito). Se non sai cosa è
  stato fatto, chiedi la nota.
- Mostra all'utente codice, cliente e titolo. Non stampare gli id di Outlook o di Teams.

## Come funziona

- **Giro automatico** (`aggiorna.py`, attività pianificata Windows `TaskDaMail` ogni 10 minuti, log in
  `aggiorna.log`):
  - legge le mail nuove di Outlook (con le immagini allegate da 20 KB in su);
  - legge le 50 conversazioni Teams più recenti: chat 1:1, di gruppo e di riunione, più i messaggi dei
    canali che menzionano l'utente, con le immagini;
  - l'IA assegna ogni elemento a un contesto esistente, ne apre uno nuovo o lo scarta, poi riscrive il
    prompt dei contesti toccati. Un contesto chiuso che riceve un elemento nuovo si riapre.
- **Teams**: `teams.js` usa Edge headless con il profilo in `%LOCALAPPDATA%\task-mail\profilo-teams` e
  accede con l'SSO dell'account Windows. Se l'accesso chiede un'interazione, una volta sola:
  `node teams.js login`.
- **Pulizia**: a ogni giro i contesti completati da più di 60 giorni vanno in
  `archivio\archivio_AAAAMM.zip` (dati e foto) e vengono cancellati.
- **IA intercambiabile** (`config.json`):
  - `ia` è l'IA del giro automatico: un comando da terminale (claude, codex, gemini, ollama…) oppure
    un endpoint compatibile OpenAI;
  - `agenti` contiene, per ogni fornitore, i comandi per aprire, riprendere e lavorare in background
    nella cartella del cliente;
  - `clienti` forza la cartella o il modo di avvio di un cliente.
- **Memoria degli accessi** (`accessi.json`): per ogni cliente registra cartella, modo di avvio,
  sistemi SAP e ultimo avvio o errore. Viene scoperta da sola e riscoperta se la cartella sparisce o se
  un avvio fallisce.
- **Avvio con il bat del cliente**: se `start-claude.bat` contiene `TASKLIST_AGENTE` (per esempio i clienti
  che preparano VPN, tunnel o bridge prima di partire), l'agente parte da lì. Il bat esegue la sua
  preparazione, salta il menu e lancia la sessione. Avviato a mano funziona come sempre.
