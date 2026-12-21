# Task list v2 — contesti (2026-12-21)

## Perché
Mail con oggetti diversi sullo stesso argomento diventavano task separati. Le richieste arrivano anche da Teams.

## Modello
- **Contesto** (= il "task" di prima): codice 6 car., cliente, titolo, prompt cumulativo, note, stato.
- **Elementi** del contesto (1:n): mail, blocco di messaggi Teams di una chat, prompt/nota manuale.
- **Allegati** di un elemento: immagini salvate in `allegati/<codice>/`.
- SQLite `task.db` (WAL).

## Giro (ogni 10 min, `aggiorna.py`)
1. Fonti: mail Outlook (COM, immagini allegate >= 20 KB) + Teams (`teams.js`, Edge headless, profilo
   `%LOCALAPPDATA%\task-mail\profilo-teams`, SSO Windows; API chatsvc; 50 conversazioni più recenti; chat 1:1/gruppo/riunione
   + messaggi dei canali che menzionano l'utente; immagini AMS scaricate). Teams in errore non blocca le mail.
2. Scarto: già visti (`visti`), case SAP.
3. IA passo 1 (assegna): elementi nuovi + contesti aperti e chiusi da <= 30 gg (codice, cliente, titolo,
   sintesi) → per elemento: scarta / contesto esistente / nuovo (etichetta, più elementi possono
   condividerla).
4. IA passo 2 (prompt): per ogni contesto toccato, prompt attuale + elementi nuovi → prompt riscritto,
   titolo, cliente.
5. Scrittura: contesti nuovi, elementi, allegati spostati, contesto chiuso toccato → riaperto, visti, stato.
   Errore IA → niente scritto, stato non avanza.

## IA intercambiabile
`config.json` → `ia.tipo`: `cli` (comando che legge il prompt da stdin e scrive la risposta: claude -p,
codex exec, gemini, ollama…) o `openai` (endpoint /chat/completions compatibile, chiave da variabile
d'ambiente). La risposta è JSON validato in Python; testo attorno al JSON tollerato. Nessuna funzione
specifica di un fornitore è obbligatoria.

## Pulizia
Ogni giro: contesti completati da > 60 gg → `archivio/archivio_AAAAMM.zip` (contesto.json + allegati),
poi cancellati da db e disco.

## Istruzioni per gli agenti
`README.md` nella cartella (qualsiasi IA); `SKILL.md` di Claude Code rimanda lì.

## Dispatcher
`task.py lavora <rif>` / pulsante «Apri agente»: apre l'agente IA del cliente nella sua cartella
(`<radice>\<Cliente>\<cartella con .mcp.json>`), una sessione per contesto ripresa a ogni avvio.
Istruzioni in `sessioni/<cod>/<ts>.md`, lanciatore `sessioni/<cod>/avvia[_fondo].cmd` (diretto o tramite
il `start-claude.bat` del cliente se contiene `TASKLIST_AGENTE`). Memoria degli accessi in `accessi.json`.
