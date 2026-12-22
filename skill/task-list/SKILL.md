---
name: task-list
description: Task list personale per contesti (mail Outlook + chat Teams raggruppate per argomento, prompt che si aggiorna, foto) e dispatcher che apre o riprende l'agente IA nella cartella del cliente giusto. Usala quando l'utente dice "task", "task list", "contesti", "attività da mail/Teams", "cosa ho da fare", "completa/riapri il task X", "segna come fatto", "aggiungi una nota", "aggiungi un task", "segnami da fare", "prompt del task", "lavoriamo sul task X", "apri l'agente per X", "manda al cliente…", "dispatcher", "unisci i task", "archivia", "a che punto è X", "percentuale", "avanzamento", "aggiorna l'avanzamento", "priorità", "cosa faccio per primo", o cita un codice task di 6 caratteri.
---

# Task list

Le istruzioni complete, valide per qualsiasi IA, sono in `<CARTELLA_TASK_LIST>\AGENTI.md`
(sostituisci `<CARTELLA_TASK_LIST>` con il percorso dove hai clonato il repository, es.
`C:\...\Clienti\_task-list`). **Leggile prima di agire**, poi usa solo `python task.py ...` da quella
cartella. Non modificare mai `task.db` a mano.

In breve:
- `lista`, `mostra <rif>`, `completa <rif> --note "..."`, `nota`, `riapri` per gestire i contesti;
- `decidi <rif> "..."` registra ciò che l'utente ha stabilito: vale più di prompt e note e l'IA non lo cambia;
- `lista` è ordinata per priorità (calcolata da mail, Teams e prompt) e mostra la percentuale;
- `avanza <rif> --fase analisi|sviluppo|test|quality --motivo "prova" --fonte sap` registra la fase conclusa
  (25, 60, 85, 100%): usalo dopo aver controllato in SAP, ogni volta che una fase si conclude;
- `verifica <rif>|--tutti` fa leggere lo stato in SAP all'agente del cliente, in sola lettura;
- `priorita <rif> alta|media|bassa|auto` fissa la priorità o la rende di nuovo calcolata;
- `lavora <rif>` apre o riprende l'agente del contesto nella cartella del cliente, sempre con la
  stessa sessione;
- `invia "richiesta" [--lancia]` fa da dispatcher: trova o crea il contesto giusto e, con `--lancia`,
  apre anche l'agente.
