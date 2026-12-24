// Comune a tutte le pagine: tema, navigazione, piccole funzioni. Va caricato nell'<head>: il tema si applica prima del disegno.
const TEMI = ["scuro", "chiaro", "sistema"], buio = matchMedia("(prefers-color-scheme: dark)"), radice = document.documentElement;
const temaBase = TEMI.includes(radice.dataset.base) ? radice.dataset.base : "scuro";      // config.json > utente.tema
function temaScelto() { try { const t = localStorage.getItem("tema"); if (TEMI.includes(t)) return t; } catch (e) {} return temaBase; }
function applicaTema() { const t = temaScelto(); radice.dataset.tema = t === "sistema" ? (buio.matches ? "scuro" : "chiaro") : t; }
buio.addEventListener("change", applicaTema); applicaTema();

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const pad = n => String(n).padStart(2, "0");

const PAGINE = [["/", "Task"], ["/timesheet", "Timesheet"], ["/statistiche", "Statistiche"], ["/impostazioni", "Impostazioni"]];
addEventListener("DOMContentLoaded", () => {
  const qui = location.pathname === "/index.html" ? "/" : location.pathname;
  $("nav").innerHTML = '<a class="salta" href="#contenuto">Vai al contenuto</a>' + PAGINE.map(([u, t]) => `<a href="${u}" ${u === qui ? 'aria-current="page"' : ""}>${t}</a>`).join("") +
    `<select id="tema" aria-label="Tema" title="Tema"><option value="scuro">Tema scuro</option><option value="chiaro">Tema chiaro</option><option value="sistema">Come Windows</option></select>`;
  $("tema").value = temaScelto();
  $("tema").addEventListener("change", e => {
    const t = e.target.value;             // uguale al predefinito: si torna a seguire config.json
    try { t === temaBase ? localStorage.removeItem("tema") : localStorage.setItem("tema", t); } catch (err) {}
    applicaTema();
  });
});
