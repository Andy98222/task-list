---
name: task-list
description: Task list personale per contesti (mail Outlook + chat Teams raggruppate per argomento, prompt che si aggiorna, foto) e dispatcher che apre o riprende l'agente IA nella cartella del cliente giusto. Usala quando l'utente dice "task", "task list", "contesti", "attività da mail/Teams", "cosa ho da fare", "completa/riapri il task X", "segna come fatto", "aggiungi una nota", "aggiungi un task", "segnami da fare", "prompt del task", "lavoriamo sul task X", "apri l'agente per X", "manda al cliente…", "dispatcher", "unisci i task", "archivia", o cita un codice task di 6 caratteri.
---

# Task list

Le istruzioni complete, valide per qualsiasi IA, sono in `<CARTELLA_TASK_LIST>\AGENTI.md`
(sostituisci `<CARTELLA_TASK_LIST>` con il percorso dove hai clonato il repository, es.
`C:\...\Clienti\_task-list`). **Leggile prima di agire**, poi usa solo `python task.py ...` da quella
cartella. Non modificare mai `task.db` a mano.

In breve:
- `lista`, `mostra <rif>`, `completa <rif> --note "..."`, `nota`, `riapri` per gestire i contesti;
- `lavora <rif>` apre o riprende l'agente del contesto nella cartella del cliente, sempre con la
  stessa sessione;
- `invia "richiesta" [--lancia]` fa da dispatcher: trova o crea il contesto giusto e, con `--lancia`,
  apre anche l'agente.
