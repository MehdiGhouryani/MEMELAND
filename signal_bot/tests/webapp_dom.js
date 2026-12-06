// هارنس DOM برای وب‌اپ: index.html واقعی + جاوااسکریپت واقعی روی jsdom.
// fetch و Telegram SDK کنترل‌شده‌اند، تا بتوان خطاهای شبکه، دوبار-کلیک و
// پاسخ‌های سرور را شبیه‌سازی کرد و نتیجه را در DOM واقعی سنجید.
const fs = require('fs'), path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..', 'memeland_site');
const JS_ORDER = ['logger.js', 'telegram.js', 'api.js', 'avatars.js', 'pull_refresh.js',
                  'dossier.js', 'views.js', 'modals.js', 'app.js'];

function loadHtml() {
  let html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  // حذف منابع خارجی (شبکه ندارد) — اسکریپت‌های محلی را جدا اجرا می‌کنیم
  html = html.replace(/<link[^>]*rel="stylesheet"[^>]*>/g, '');
  html = html.replace(/<link[^>]*fonts\.g[^>]*>/g, '');
  html = html.replace(/<script[^>]*src="[^"]*"[^>]*><\/script>/g, '');
  return html;
}

/**
 * یک نمونه‌ی وب‌اپ می‌سازد.
 * opts.route(method, url, body) → { status, json } | 'throw'
 *   — پاسخ هر درخواست را کنترل می‌کند. پیش‌فرض: موفق با آرایه‌ی خالی.
 */
async function createApp(opts = {}) {
  const requests = [];
  const route = opts.route || (() => ({ status: 200, json: [] }));
  const dom = new JSDOM(loadHtml(), {
    url: 'https://memeland.test/', runScripts: 'dangerously', pretendToBeVisual: true,
  });
  const w = dom.window;
  // ─ Telegram SDK: stub واحد (tg_stub.js) ─
  w.eval(fs.readFileSync(path.join(__dirname, 'tg_stub.js'), 'utf8'));
  if (opts.initData) w.Telegram.WebApp.initData = opts.initData;
  w.__requests = requests;
  // ─ fetch کنترل‌شده ─
  w.fetch = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? safeJson(init.body) : null;
    requests.push({ method, url: String(url), body });
    const r = await route(method, String(url), body, requests);
    if (r === 'throw') throw new TypeError('Failed to fetch');
    const status = r.status ?? 200;
    return {
      ok: status >= 200 && status < 300, status,
      json: async () => (r.json !== undefined ? r.json : {}),
      text: async () => JSON.stringify(r.json ?? {}),
    };
  };
  w.alert = () => {}; w.confirm = () => true; w.prompt = () => null;
  w.scrollTo = () => {}; w.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
  w.requestAnimationFrame = (cb) => setTimeout(cb, 0);
  // منابع خارجی حذف شده‌اند؛ اجرای handlerهای inline خودِ index برای شبیه‌سازی کلیک‌ها لازم است.
  // ─ اسکریپت‌های محلی به ترتیب ─
  for (const f of JS_ORDER) {
    w.eval(fs.readFileSync(path.join(ROOT, 'static', 'js', f), 'utf8'));
  }
  return { dom, w, requests };
}

function safeJson(s) { try { return JSON.parse(s); } catch (e) { return s; } }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function settle(ms = 30) { for (let i = 0; i < 4; i++) await sleep(ms); }

module.exports = { createApp, settle, sleep, ROOT };
