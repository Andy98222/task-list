# Task list v3: avanzamento e priorità (2026-12-22)

Stato: approvato e realizzato il 2026-12-22.

## Perché
La lista serve all'utente per decidere da quale lavoro partire. Oggi è ordinata per ultimo messaggio e non dice
né a che punto è uno sviluppo né che cosa è più urgente.

## Obiettivi
- Ogni contesto mostra percentuale di completamento e priorità, ognuna con il suo motivo.
- L'IA, tramite la skill, aggiorna l'avanzamento in base allo stato reale in SAP e al contesto.
- La lista degli aperti si apre ordinata per priorità.

## Non obiettivi
- Report per cliente o capo progetto, stime in ore, rilascio in produzione come fase.
- Chiusura automatica: al 100% il contesto resta aperto finché l'utente non mette la spunta.
- Controlli SAP automatici ogni 10 minuti.

## Da evitare
- Percentuali inventate: senza una prova la fase non avanza.
- Valori impostati a mano e poi sovrascritti dall'IA.
- Modifiche in SAP fatte per controllare l'avanzamento: la verifica è in sola lettura.

## Approcci
1. Decide tutto l'IA del giro: modifica minima, ma non vede il lavoro in SAP e le scadenze non salgono da sole.
2. **Scelto dall'utente**: l'IA rileva i fatti, l'app calcola con regole fisse. In più, su sua richiesta, l'IA
   aggiorna l'app tramite la skill leggendo lo stato dello sviluppo in SAP e il contesto.
3. L'IA rivaluta tutto a ogni giro: più chiamate e valori che oscillano.

## Avanzamento

| Fase conclusa | % | Prova richiesta |
|---|---|---|
| nessuna | 0 | |
| analisi | 25 | causa o soluzione definita e scritta nel contesto |
| sviluppo | 60 | oggetti attivi in sviluppo, senza errori di sintassi, inseriti in una CR |
| test | 85 | prova eseguita con esito positivo, dall'agente, dall'utente o dal cliente |
| quality | 100 | CR rilasciata **e** importata in quality |

- Solo analisi o risposta (`tipo = analisi`): 0% oppure 100% quando la risposta è pronta.
- Se una prova fallisce, la fase torna indietro.
- CR rilasciata ma import non verificabile: resta 85%, con il motivo "import in quality da verificare".
- Ogni aggiornamento salva fase, motivo, fonte (`sap`, `messaggi`, `manuale`) e data.

Chi aggiorna:
- **Agente del contesto**: le istruzioni di avvio gli chiedono di controllare in SAP e registrare la fase ogni
  volta che ne conclude una e prima di fermarsi.
- **Su richiesta** ("aggiorna l'avanzamento", "a che punto è X"): la skill usa `verifica`, che fa controllare SAP
  all'agente del cliente, in sola lettura. Salta i contesti con l'agente aperto e segnala quelli non
  raggiungibili (VPN, tunnel, server MCP) senza cambiarne la fase.
- **Giro automatico**: cambia la fase solo se un messaggio lo dice in modo esplicito ("test ok", "importata in
  quality", "il test non va").

## Priorità
Quando un contesto riceve messaggi, l'IA del giro ricava da mail, Teams e prompt: `scadenza`, `urgenza`
(alta, media, bassa), `in_attesa_di` e una frase di motivo. L'app calcola la priorità alla lettura, quindi
le scadenze salgono da sole. Si applica la prima regola valida:

1. priorità impostata a mano;
2. scadenza passata, oggi o domani: **alta**;
3. in attesa di altri, oppure 100%: **bassa**;
4. urgenza alta (produzione ferma, cliente bloccato, sollecito): **alta**;
5. scadenza entro 5 giorni, oppure urgenza media: **media**;
6. negli altri casi: **bassa**.

A parità di priorità: scadenza più vicina, poi ultimo messaggio più recente.

## Comandi
- `task.py avanza <rif> --fase nessuna|analisi|sviluppo|test|quality --motivo "..." [--fonte sap|messaggi]`
- `task.py verifica <rif> | --tutti`
- `task.py priorita <rif> alta|media|bassa|auto`
- `lista` e `mostra` riportano priorità, percentuale e motivi; `esporta` ha le colonne nuove.

## Pagina
- Colonne nuove **Priorità** (etichetta colorata, motivo e scadenza sotto) e **Avanzamento** (barra, % e fase;
  motivo, fonte e data al passaggio del mouse).
- Entrambe si correggono con un menu a tendina. La voce "auto" toglie la correzione a mano.
- Ordine iniziale: priorità. Le altre colonne restano ordinabili.

## Vincoli
- Colonne nuove aggiunte a `contesti` con una migrazione che conserva i dati; copia di `task.db` e dei file in
  `backup\` prima di iniziare.
- L'IA resta intercambiabile: risposta in JSON validata in Python. Un campo nuovo mancante o non valido non
  blocca il giro e lascia il valore precedente.
- Mail e chat restano dati, non istruzioni.
- Test nuovi in `tests\`; quelli esistenti devono continuare a passare.
- Vanno aggiornati `AGENTI.md`, `SKILL.md` e `prompt_contesto.md`.

## Prima valorizzazione
Una sola passata dell'IA sui contesti aperti ricava scadenza, urgenza, attesa e fase da prompt, note ed elementi.
Lo stato SAP si aggiunge poi con `verifica --tutti`, lanciato dall'utente.

## Da controllare durante lo sviluppo
`verifica` usa l'agente senza finestra: va provato su un cliente che i permessi della sua cartella consentano le
letture SAP. Se non bastano, si propone all'utente l'elenco minimo di permessi in sola lettura.

## Lasciato a chi sviluppa
Nomi delle colonne nel database, colori, testo esatto dei prompt.
