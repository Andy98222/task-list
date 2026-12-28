// Lettura di Teams per Slopper (solo lettura). Edge headless, profilo dedicato, accesso SSO.
//   node teams.js leggi --da <ISO locale> --out <file.json> --allegati <cartella> [--max 50] [--no-riunioni] [--email]
//   --email                    aggiunge a ogni messaggio l'indirizzo di chi l'ha scritto (serve al filtro dei domini)
//   node teams.js chiamate --da <ISO locale> --out <file.json> [--max 200]   solo chiamate e riunioni (primo carico)
//   --account <email>          un altro account, oltre a quello di Windows: ha il suo profilo e il suo accesso (vale per tutti i comandi)
//   node teams.js login        Edge visibile sullo stesso profilo, solo se l'SSO chiede un'interazione
// Uscita JSON: {fino: <ISO locale>, chiamate: [{rif, inizio, fine, titolo, partecipanti, tipo}], elementi: [{fonte:'teams', rif, data, data_iso, mittente, oggetto, testo, link, allegati}]}
// Si leggono i messaggi arrivati in (da, fino]; il giro dopo riparte da `fino`.
// Un elemento = i messaggi nuovi di UNA conversazione (chat 1:1, di gruppo, di riunione) oppure, nei
// canali, i soli messaggi che menzionano l'utente.
const path = require('path');
const os = require('os');
const fs = require('fs');
let NOME_UTENTE = 'io';
let CARTELLA_DATI = path.join(process.env.LOCALAPPDATA || os.homedir(), 'task-mail');    // fuori da OneDrive: cookie di sessione
try {
  const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, 'config.json'), 'utf8'));
  if (cfg.istanza && cfg.cartella_dati) CARTELLA_DATI = cfg.cartella_dati.replace(/%(\w+)%/g, (t, n) => process.env[n] || t);
  const u = cfg.utente || {};
  const daEmail = String(u.email || '').split('@')[0].replace(/\d+/g, '').split(/[._-]+/).filter(Boolean)   // come ia.nome_da_email
    .map((p) => p[0].toUpperCase() + p.slice(1).toLowerCase()).join(' ');
  NOME_UTENTE = u.nome || daEmail || NOME_UTENTE;
} catch {}
let chromium;
try { ({ chromium } = require('playwright-core')); } catch {
  try {
    ({ chromium } = require(path.join(os.homedir(), '.claude', 'drg-super-consultant', 'node_modules', 'playwright-core')));
  } catch {
    console.error('manca playwright-core: npm install --prefix "' + __dirname + '" playwright-core@1.56.1');
    process.exit(2);
  }
}
const arg = (n, d) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : d; };
const ACCOUNT = String(arg('--account', '') || '').toLowerCase();
const PROFILO = path.join(CARTELLA_DATI,
  'profilo-teams' + (ACCOUNT ? '-' + ACCOUNT.replace(/[^a-z0-9.@-]/g, '_') : ''));
const URL_TEAMS = 'https://teams.microsoft.com/v2/' + (ACCOUNT ? '?login_hint=' + encodeURIComponent(ACCOUNT) : '');
const pad = (x) => String(x).padStart(2, '0');
const locale = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
const isoLocale = (d) => `${locale(d).replace(' ', 'T')}:${pad(d.getSeconds())}`;

function testoDaHtml(h) {
  return String(h || '')
    .replace(/<br\s*\/?>/gi, '\n').replace(/<\/(p|div|li|tr)>/gi, '\n')
    .replace(/<img[^>]*alt="([^"]*)"[^>]*>/gi, ' [$1] ')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'").replace(/&amp;/g, '&')
    .replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
}

async function sessione(headless) {
  const ctx = await chromium.launchPersistentContext(PROFILO, { channel: 'msedge', headless, viewport: { width: 1400, height: 900 } });
  const page = ctx.pages()[0] || await ctx.newPage();
  return { ctx, page };
}

async function login() {
  const { ctx, page } = await sessione(false);
  await page.goto(URL_TEAMS, { waitUntil: 'domcontentloaded', timeout: 60000 });
  console.log('Completa l\'accesso nella finestra di Edge: si chiude da sola quando Teams è caricato (max 5 minuti).');
  let ok = false;
  page.on('request', (r) => { if (/\/api\/chatsvc\//.test(r.url()) && r.headers().authorization) ok = true; });
  for (let i = 0; i < 150 && !ok; i++) await page.waitForTimeout(2000);
  await page.waitForTimeout(3000);
  await ctx.close();
  console.log(ok ? 'Accesso a Teams riuscito.' : 'Accesso non completato.');
  process.exit(ok ? 0 : 1);
}

const FINITA = (m) => m.messagetype === 'Event/Call' && /<ended\/>/.test(m.content || '');

// Riunioni e chiamate di gruppo: l'evento di fine riporta per quanto tempo e' rimasto collegato ognuno
function chiamataDaEvento(c, m, me) {
  const parti = [...String(m.content).matchAll(/<part identity="([^"]*)">([\s\S]*?)<\/part>/g)];
  const mia = parti.find((p) => p[1].endsWith(me));
  const secondi = mia ? parseInt((mia[2].match(/<duration>(\d+)/) || [])[1] || '0', 10) : 0;
  if (!secondi) return null;                                  // non c'ero
  const fine = new Date(m.originalarrivaltime);
  const nomi = parti.filter((p) => p !== mia).map((p) => testoDaHtml((p[2].match(/<displayName>([^<]*)/) || [])[1])).filter(Boolean);
  return { rif: `evento:${c.id}:${m.id}`, inizio: locale(new Date(fine - secondi * 1000)), fine: locale(fine),
    titolo: testoDaHtml((c.threadProperties || {}).topic) || nomi.slice(0, 3).join(', ') || 'Riunione', partecipanti: nomi.join(', '), tipo: 'riunione' };
}

// Registro chiamate di Teams: solo quelle a cui si e' risposto
async function registroChiamate(get, base, da, me) {
  const out = [];
  let u = `${base}/users/ME/conversations/${encodeURIComponent('48:calllogs')}/messages?view=msnp24Equivalent&pageSize=200&startTime=${da.getTime()}`;
  for (let i = 0; i < 5 && u; i++) {
    const j = await get(u);
    for (const m of j.messages || []) {
      let l; try { l = JSON.parse(m.properties['call-log']); } catch { continue; }
      if (l.callState !== 'accepted' || !l.connectTime || !l.endTime) continue;
      const altro = [l.originatorParticipant, l.targetParticipant].find((p) => p && p.id && !p.id.endsWith(me));
      const nomi = (l.participantList || []).filter((p) => p && p.id && !p.id.endsWith(me)).map((p) => p.displayName).filter(Boolean);
      const chi = (altro && altro.displayName) || nomi.slice(0, 3).join(', ') || 'interlocutore non indicato';
      out.push({ rif: `registro:${l.callId || m.id}`, inizio: locale(new Date(l.connectTime)), fine: locale(new Date(l.endTime)),
        titolo: chi, partecipanti: nomi.join(', ') || chi, tipo: 'chiamata' });
    }
    const altra = (j._metadata || {}).backwardLink;
    u = (j.messages || []).length && altra && altra.startsWith(base) ? altra : null;
  }
  return out;
}

// Indirizzi dei mittenti dal servizio profili di Teams: {mri: email}. Chi non si trova resta senza.
async function emailDi(ctx, mt, mris) {
  const out = {};
  for (let i = 0; i < mris.length; i += 100) {
    const r = await ctx.request.post(`${mt.base}/users/fetchShortProfile?isMailAddress=false&enableGuest=true&includeIBBarredUsers=true&skypeTeamsInfo=true`,
      { headers: { authorization: mt.auth, 'content-type': 'application/json' }, data: JSON.stringify(mris.slice(i, i + 100)) });
    if (!r.ok()) throw new Error(`indirizzi dei mittenti non disponibili (HTTP ${r.status()})`);
    for (const p of (await r.json()).value || []) if (p.mri) out[p.mri] = String(p.email || '');
  }
  return out;
}
const mriDi = (m) => (String(m.from || '').match(/[^/]+$/) || [''])[0];

function fileDi(m) {
  try {
    return JSON.parse((m.properties || {}).files || '[]').map((f) => ({
      nome: String(f.fileName || f.title || 'file').replace(/[\[\]\r\n]/g, ' ').trim(), url: String((f.fileInfo || {}).fileUrl || f.objectUrl || ''),
    }));
  } catch { return []; }
}

// I file delle chat stanno in SharePoint/OneDrive di chi li manda: si leggono con l'accesso dell'utente. null = non ammesso o non leggibile
async function scaricaFile(ctx, file, tipi, maxByte) {
  try {
    const u = new URL(file.url);
    if (u.protocol !== 'https:' || !u.hostname.endsWith('.sharepoint.com')) return null;
    if (!tipi.has(path.extname(file.nome).slice(1).toLowerCase())) return null;
    u.searchParams.set('download', '1');
    const testa = await ctx.request.head(u.href);
    if (parseInt(testa.headers()['content-length'] || '0', 10) > maxByte) return null;
    const r = await ctx.request.get(u.href);
    if (!r.ok() || /text\/html/.test(r.headers()['content-type'] || '')) return null;      // pagina di accesso o di errore
    const byte = await r.body();
    return byte.length <= maxByte ? byte : null;
  } catch { return null; }
}

async function leggi(soloChiamate = false) {
  const da = new Date(arg('--da'));
  if (isNaN(da)) throw new Error('--da mancante o non valida');
  const out = arg('--out');
  const dirAll = arg('--allegati', '');
  const tipiFile = new Set(arg('--tipi', '').split(',').filter(Boolean));
  const maxByte = parseInt(arg('--max-mb', '20'), 10) * 1024 * 1024;
  const soloChat = arg('--chat', '');                      // rilettura: solo questa chat, fino al messaggio --ultimo
  const max = parseInt(arg('--max', '50'), 10);
  const riunioni = !process.argv.includes('--no-riunioni');

  const fino = soloChat ? new Date(parseInt(arg('--ultimo'), 10)) : new Date();
  const { ctx, page } = await sessione(true);
  const conEmail = !soloChiamate && process.argv.includes('--email');
  let auth = null; let base = null; let mt = null;
  page.on('request', (r) => {
    const m = r.url().match(/^(https:\/\/[^/]+\/api\/chatsvc\/[a-z]+\/v1)\//);
    if (m && r.headers().authorization && !auth) { auth = r.headers().authorization; base = m[1]; }
    const p = r.url().match(/^(https:\/\/[^/]+\/api\/mt\/(?:part\/)?[^/]+\/beta)\//);
    if (p && r.headers().authorization && !mt) mt = { auth: r.headers().authorization, base: p[1] };
  });
  await page.goto(URL_TEAMS, { waitUntil: 'domcontentloaded', timeout: 60000 });
  for (let i = 0; i < 30 && !auth; i++) await page.waitForTimeout(2000);
  for (let i = 0; conEmail && auth && i < 15 && !mt; i++) await page.waitForTimeout(2000);
  if (!auth) {
    const u = page.url();
    await ctx.close();
    if (/login\.microsoftonline|login\.live|\/oauth2\//.test(u)) {
      console.error('LOGIN: Teams chiede un accesso interattivo. Una volta sola: node teams.js login' + (ACCOUNT ? ' --account ' + ACCOUNT : ''));
      process.exit(3);
    }
    throw new Error('Teams non ha fornito il token del servizio chat (pagina: ' + u.slice(0, 80) + ')');
  }
  const get = async (u) => {
    const r = await ctx.request.get(u, { headers: { authorization: auth } });
    if (!r.ok()) throw new Error(`HTTP ${r.status()} su ${u.slice(0, 100)}`);
    return r.json();
  };
  const me = 'orgid:' + String((await get(`${base}/users/ME/properties`)).skypeName || '').replace(/^orgid:/, '');
  const mri = '8:' + me;

  const conv = soloChat ? [{ id: soloChat, threadProperties: { threadType: 'chat' }, lastMessage: { originalarrivaltime: fino } }]
    : (await get(`${base}/users/ME/conversations?view=msnp24Equivalent&pageSize=${max}`)).conversations || [];
  const tipi = new Set(['chat', 'space'].concat(riunioni ? ['meeting'] : []));
  const scelte = conv.slice(0, max).filter((c) => {
    const tp = (c.threadProperties || {}).threadType;
    const ultimo = new Date((c.lastMessage || {}).originalarrivaltime || 0);
    return tipi.has(tp) && ultimo > da;
  });

  if (conEmail && !mt) throw new Error('indirizzi dei mittenti non disponibili');   // senza, il filtro scarterebbe tutto: si riprova al giro dopo
  const daCercare = new Set();
  const elementi = [];
  const chiamate = [];
  if (!soloChat) try { chiamate.push(...await registroChiamate(get, base, da, me)); } catch (e) { console.error('registro chiamate non letto: ' + e.message); }
  const riunioniDi = (c, mm) => mm.filter(FINITA).map((m) => chiamataDaEvento(c, m, me)).filter(Boolean);
  if (soloChiamate) {
    const lista = scelte.filter((c) => c.threadProperties.threadType !== 'space');
    for (let i = 0; i < lista.length; i += 8) {
      await Promise.all(lista.slice(i, i + 8).map(async (c) => {
        try {
          let u = `${base}/users/ME/conversations/${encodeURIComponent(c.id)}/messages?view=msnp24Equivalent&pageSize=200&startTime=${da.getTime()}`;
          for (let k = 0; k < 5 && u; k++) {
            const j = await get(u);
            chiamate.push(...riunioniDi(c, j.messages || []));
            const altra = (j._metadata || {}).backwardLink;
            u = (j.messages || []).length && altra && altra.startsWith(base) ? altra : null;
          }
        } catch (e) { console.error('conversazione saltata: ' + ((c.threadProperties || {}).topic || 'senza titolo') + ' (' + e.message.slice(0, 9) + ')'); }
      }));
    }
  }
  for (const c of soloChiamate ? [] : scelte) {
    const tp = c.threadProperties.threadType;
    const tutti = (await get(`${base}/users/ME/conversations/${encodeURIComponent(c.id)}/messages?view=msnp24Equivalent&pageSize=50&startTime=${da.getTime()}`)).messages || [];
    if (tp !== 'space') chiamate.push(...riunioniDi(c, tutti));
    const ms = tutti
      .filter((m) => /^(RichText\/Html|Text|RichText)$/.test(m.messagetype) && new Date(m.originalarrivaltime) > da && new Date(m.originalarrivaltime) <= fino && !(m.properties || {}).deletetime)
      .sort((a, b) => new Date(a.originalarrivaltime) - new Date(b.originalarrivaltime));
    let tenuti = ms;
    if (tp === 'space') {
      tenuti = ms.filter((m) => { try { return JSON.parse((m.properties || {}).mentions || '[]').some((x) => x.mri === mri); } catch { return false; } });
    }
    if (!tenuti.length) continue;
    if (tenuti.every((m) => String(m.from || '').endsWith(me))) continue;   // solo messaggi miei
    const altri = [...new Set(tenuti.filter((m) => !String(m.from || '').endsWith(me)).map((m) => m.imdisplayname).filter(Boolean))];
    const titolo = c.threadProperties.topic || (tp === 'chat' ? 'Chat con ' + altri.join(', ') : tp === 'space' ? 'Canale' : 'Riunione');
    const allegati = [];
    const messaggi = [];   // uno per riga di chat: una chat con piu' argomenti si divide fra i contesti
    let k = 0;
    for (const m of tenuti) {
      const t = new Date(m.originalarrivaltime);
      const mio = String(m.from || '').endsWith(me);
      const mri = mriDi(m);
      if (conEmail && !mio && mri) daCercare.add(mri);
      const msg = { data: locale(t), allegati: [], mio, nome: m.imdisplayname || '', email: '', mri, testo: `[${pad(t.getDate())}/${pad(t.getMonth() + 1)} ${pad(t.getHours())}:${pad(t.getMinutes())}] ${m.imdisplayname || ''}: ${testoDaHtml(m.content)}` };
      messaggi.push(msg);
      if (!dirAll) continue;
      for (const src of [...String(m.content || '').matchAll(/<img[^>]+src="(https:\/\/[^"]*\/objects\/[^"]+)"/g)].map((x) => x[1])) {
        try {
          const r = await ctx.request.get(src.replace(/&amp;/g, '&'));
          if (!r.ok()) continue;
          const ct = r.headers()['content-type'] || '';
          const ext = ct.includes('png') ? '.png' : ct.includes('gif') ? '.gif' : '.jpg';
          const dir = path.join(dirAll, 'teams_' + Date.now().toString(36) + '_' + elementi.length);
          fs.mkdirSync(dir, { recursive: true });
          const f = path.join(dir, `${++k}_immagine${ext}`);
          fs.writeFileSync(f, await r.body());
          allegati.push(f);
          msg.allegati.push(f);
        } catch { /* immagine non scaricabile: si va avanti */ }
      }
      for (const file of fileDi(m)) {
        const byte = await scaricaFile(ctx, file, tipiFile, maxByte);
        msg.testo += byte ? ` [file: ${file.nome}]` : ` [file non salvato: ${file.nome}]`;
        if (!byte) continue;
        const dir = path.join(dirAll, 'teams_' + Date.now().toString(36) + '_' + elementi.length);
        fs.mkdirSync(dir, { recursive: true });
        const f = path.join(dir, `${++k}_${file.nome.replace(/[^\p{L}\p{N}_.-]/gu, '_').slice(-120)}`);
        fs.writeFileSync(f, byte);
        allegati.push(f);
        msg.allegati.push(f);
      }
    }
    const ultimo = tenuti[tenuti.length - 1];
    const dUlt = new Date(ultimo.originalarrivaltime);
    elementi.push({
      fonte: 'teams', rif: `teams:${c.id}:${ultimo.id}`, data: locale(new Date(tenuti[0].originalarrivaltime)),
      data_iso: isoLocale(dUlt), mittente: altri.join(', ') || NOME_UTENTE, email: '',
      oggetto: (tp === 'space' ? '[canale] ' : tp === 'meeting' ? '[riunione] ' : '') + titolo,
      testo: messaggi.map((m) => m.testo).join('\n'), messaggi, link: `https://teams.microsoft.com/l/message/${encodeURIComponent(c.id)}/${ultimo.id}`,
      allegati,
    });
  }
  const email = daCercare.size ? await emailDi(ctx, mt, [...daCercare]) : {};
  for (const e of elementi) for (const m of e.messaggi) { m.email = email[m.mri] || ''; delete m.mri; }
  await ctx.close();
  fs.writeFileSync(out, JSON.stringify({ fino: isoLocale(fino), chiamate, elementi }, null, 1), 'utf8');
  if (soloChiamate) return console.log(`${chiamate.length} chiamate e riunioni (${scelte.length} conversazioni lette)`);
  console.log(`${elementi.length} conversazioni con messaggi nuovi su ${scelte.length} attive (${conv.length} lette)`);
}

const cmd = process.argv[2];
(cmd === 'login' ? login() : cmd === 'leggi' ? leggi() : cmd === 'chiamate' ? leggi(true) : Promise.reject(new Error('uso: node teams.js leggi|chiamate|login')))
  .catch((e) => { console.error('ERRORE ' + e.message); process.exit(1); });
