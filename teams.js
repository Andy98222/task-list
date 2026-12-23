// Lettura di Teams per la Task list (solo lettura). Edge headless, profilo dedicato, accesso SSO.
//   node teams.js leggi --da <ISO locale> --out <file.json> --allegati <cartella> [--max 50] [--no-riunioni]
//   node teams.js login        Edge visibile sullo stesso profilo, solo se l'SSO chiede un'interazione
// Uscita JSON: {fino: <ISO locale>, elementi: [{fonte:'teams', rif, data, data_iso, mittente, oggetto, testo, link, allegati}]}
// Si leggono i messaggi arrivati in (da, fino]; il giro dopo riparte da `fino`.
// Un elemento = i messaggi nuovi di UNA conversazione (chat 1:1, di gruppo, di riunione) oppure, nei
// canali, i soli messaggi che menzionano l'utente.
const path = require('path');
const os = require('os');
const fs = require('fs');
let NOME_UTENTE = 'io';
try { NOME_UTENTE = (JSON.parse(fs.readFileSync(path.join(__dirname, 'config.json'), 'utf8')).utente || {}).nome || NOME_UTENTE; } catch {}
let chromium;
try { ({ chromium } = require('playwright-core')); } catch {
  try {
    ({ chromium } = require(path.join(os.homedir(), '.claude', 'drg-super-consultant', 'node_modules', 'playwright-core')));
  } catch {
    console.error('manca playwright-core: npm install --prefix "' + __dirname + '" playwright-core@1.56.1');
    process.exit(2);
  }
}
const PROFILO = path.join(process.env.LOCALAPPDATA || os.homedir(), 'task-mail', 'profilo-teams');  // fuori da OneDrive: cookie di sessione
const URL_TEAMS = 'https://teams.microsoft.com/v2/';

const arg = (n, d) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : d; };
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

async function leggi() {
  const da = new Date(arg('--da'));
  if (isNaN(da)) throw new Error('--da mancante o non valida');
  const out = arg('--out');
  const dirAll = arg('--allegati', '');
  const max = parseInt(arg('--max', '50'), 10);
  const riunioni = !process.argv.includes('--no-riunioni');

  const fino = new Date();
  const { ctx, page } = await sessione(true);
  let auth = null; let base = null;
  page.on('request', (r) => {
    const m = r.url().match(/^(https:\/\/[^/]+\/api\/chatsvc\/[a-z]+\/v1)\//);
    if (m && r.headers().authorization && !auth) { auth = r.headers().authorization; base = m[1]; }
  });
  await page.goto(URL_TEAMS, { waitUntil: 'domcontentloaded', timeout: 60000 });
  for (let i = 0; i < 30 && !auth; i++) await page.waitForTimeout(2000);
  if (!auth) {
    const u = page.url();
    await ctx.close();
    if (/login\.microsoftonline|login\.live|\/oauth2\//.test(u)) {
      console.error('LOGIN: Teams chiede un accesso interattivo. Una volta sola: node teams.js login');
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

  const conv = (await get(`${base}/users/ME/conversations?view=msnp24Equivalent&pageSize=${max}`)).conversations || [];
  const tipi = new Set(['chat', 'space'].concat(riunioni ? ['meeting'] : []));
  const scelte = conv.slice(0, max).filter((c) => {
    const tp = (c.threadProperties || {}).threadType;
    const ultimo = new Date((c.lastMessage || {}).originalarrivaltime || 0);
    return tipi.has(tp) && ultimo > da;
  });

  const elementi = [];
  for (const c of scelte) {
    const tp = c.threadProperties.threadType;
    const ms = ((await get(`${base}/users/ME/conversations/${encodeURIComponent(c.id)}/messages?view=msnp24Equivalent&pageSize=50&startTime=${da.getTime()}`)).messages || [])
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
      const msg = { data: locale(t), allegati: [], testo: `[${pad(t.getDate())}/${pad(t.getMonth() + 1)} ${pad(t.getHours())}:${pad(t.getMinutes())}] ${m.imdisplayname || ''}: ${testoDaHtml(m.content)}` };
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
  await ctx.close();
  fs.writeFileSync(out, JSON.stringify({ fino: isoLocale(fino), elementi }, null, 1), 'utf8');
  console.log(`${elementi.length} conversazioni con messaggi nuovi su ${scelte.length} attive (${conv.length} lette)`);
}

const cmd = process.argv[2];
(cmd === 'login' ? login() : cmd === 'leggi' ? leggi() : Promise.reject(new Error('uso: node teams.js leggi|login')))
  .catch((e) => { console.error('ERRORE ' + e.message); process.exit(1); });
