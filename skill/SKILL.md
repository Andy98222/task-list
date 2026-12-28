---
name: task-mail
description: Slopper, task list personale per contesti (mail Outlook + chat Teams raggruppate per argomento, prompt che si aggiorna, foto) e dispatcher che apre o riprende l'agente IA nella cartella del cliente giusto. Usala quando l'utente dice "Slopper", "task", "task list", "contesti", "attività da mail/Teams", "cosa ho da fare", "completa/riapri il task X", "segna come fatto", "aggiungi una nota", "aggiungi un task", "segnami da fare", "prompt del task", "lavoriamo sul task X", "apri l'agente per X", "manda al cliente X…", "dispatcher", "unisci i task", "archivia", "a che punto è X", "percentuale", "avanzamento", "aggiorna l'avanzamento", "priorità", "cosa faccio per primo", o cita un codice task di 6 caratteri. Usala anche per installare, configurare, riparare o passare a un collega l'app: "installa Slopper", "installa la task list", "configura la task app", "non legge più le mail/Teams", "dai l'app a un collega".
---

# Slopper

Le istruzioni complete, valide per qualsiasi IA, sono in
`{cartella_app}\AGENTI.md`.
**Leggile prima di agire**, poi usa solo `python task.py ...` da quella cartella. Non modificare mai
`task.db` a mano.

**Installare, riparare o dare l'app a un collega:** segui `INSTALLA.md` nella stessa cartella, un passo alla volta. Parti da
`python installa.py controlla`, che non cambia nulla. Se la cartella dell'app non esiste, chiedi all'utente dove l'ha messa.

In breve:
- `lista`, `mostra <rif>`, `completa <rif> --note "..."`, `nota`, `riapri` per gestire i contesti;
- `decidi <rif> "..."` registra ciò che l'utente ha stabilito: vale più di prompt e note e l'IA non lo cambia;
- `lista` è ordinata per priorità (calcolata da mail, Teams e prompt) e mostra la percentuale;
- `stato <rif> "..."` riscrive il riassunto dello stato attuale (breve, sostituisce il precedente, vale più di prompt e
  note vecchie): aggiornalo a fine lavoro;
- `avanza <rif> --fase analisi|sviluppo|test|quality --motivo "prova" --fonte sap` registra la fase conclusa
  (25, 60, 85, 100%): usalo dopo aver controllato in SAP, ogni volta che una fase si conclude; con `--attesa "chi"` il
  task aspetta la prova di qualcuno e non arriva al 100%;
- `tipo <rif> sviluppo|analisi|trasporto|promemoria` cambia il tipo, e con esso le fasi (`tipi` le elenca);
- `nato-da <rif> <padre>|nessuno` collega un task a quello da cui è nato;
- `aggiungi --task "..." [--cliente X] [--tipo trasporto] [--priorita alta] [--nato-da <rif>]` crea un task;
- `verifica <rif>|--tutti` fa leggere lo stato in SAP all'agente del cliente, in sola lettura;
- `priorita <rif> alta|media|bassa|auto` fissa la priorità o la rende di nuovo calcolata;
- `lavora <rif>` apre o riprende l'agente del contesto nella cartella del cliente, sempre con la
  stessa sessione;
- `invia "richiesta" [--lancia]` fa da dispatcher: trova o crea il contesto giusto e, con `--lancia`,
  apre anche l'agente.

Comandi, frequenza del giro, caselle e account in più, tipi e fasi si cambiano dalla pagina Impostazioni (`slopper.bat`).
