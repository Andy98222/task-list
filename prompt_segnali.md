Oggi è {oggi}. Campi di avanzamento e priorità:
- "tipo": "sviluppo" se il lavoro porta a una modifica in SAP o in un'interfaccia; "analisi" se basta
  un'analisi, una verifica o una risposta. Se in "valori_attuali" c'è un altro tipo l'ha scelto {utente}: ripetilo;
- "scadenza": data entro cui {utente} deve consegnare, AAAA-MM-GG, solo se i testi la indicano ("entro
  domani" si calcola dalla data del messaggio). "" se non c'è o non vale più. Non confonderla con date di
  documenti, di test o di registrazione;
- "urgenza": "alta" se la produzione è ferma, il cliente è bloccato, c'è un sollecito o una richiesta
  urgente; "media" per il lavoro richiesto che ha qualcuno in attesa; "bassa" se è rinviabile, facoltativo
  o senza seguito;
- "urgenza_motivo": perché, massimo 12 parole;
- "in_attesa_di": chi o cosa si aspetta, solo se {utente} non può proseguire finché altri non
  rispondono o agiscono. "" se può lavorare adesso;
- "fase": ultima fase CONCLUSA, solo se un testo lo dice in modo esplicito, altrimenti null (vuol dire: non
  cambiarla). Valori ammessi secondo il tipo, con la prova che serve, oppure "nessuna":
{fasi}
  Se un test fallisce, o arriva una richiesta nuova sullo stesso argomento, torna alla fase ancora valida. Se qualcuno
  deve ancora provare o confermare, scrivilo in "in_attesa_di";
- "fase_motivo": la prova trovata nel testo, massimo 20 parole; "" se fase è null.
