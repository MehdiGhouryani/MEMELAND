// مسیریاب لینک مستقیم وب‌اپ (App.handleDeepLink): ورودی بدخواهانه، فید بدون سیگنال، مقاله، خطا.
// اجرا:  node tests/test_deeplink.js   (از پوشه‌ی signal_bot؛ مسیر JS نسبت به ریشه‌ی پروژه)
const vm = require('vm'), fs = require('fs'), path = require('path');
const JS = path.resolve(__dirname, '..', '..', 'memeland_site', 'static', 'js');
let pass = 0, fail = 0;
const check = (n, c, d = '') => { c ? pass++ : fail++; console.log((c ? '  PASS  ' : '  FAIL  ') + n + (d ? '   [' + d + ']' : '')); };

function makeCtx() {
  const noop = () => {};
  const el = { style: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false }, addEventListener: noop,
               setAttribute: noop, getAttribute: () => null, appendChild: noop, insertBefore: noop, focus: noop,
               textContent: '', innerHTML: '', value: '' };
  const document = { readyState: 'loading', addEventListener: noop, removeEventListener: noop, getElementById: () => el,
                     querySelector: () => el, querySelectorAll: () => [], createElement: () => el, body: el,
                     documentElement: el, visibilityState: 'visible' };
  const st = {}; const storage = { getItem: k => st[k] ?? null, setItem: (k, v) => { st[k] = String(v); }, removeItem: k => { delete st[k]; } };
  const win = { document, localStorage: storage, sessionStorage: storage, setTimeout, clearTimeout, setInterval, clearInterval,
                navigator: {}, alert: noop, confirm: () => true, addEventListener: noop, removeEventListener: noop,
                fetch: async () => ({ ok: true, status: 200, json: async () => [] }), console,
                location: { search: '', pathname: '/', hash: '' }, history: { replaceState: noop },
                URLSearchParams };   // API مرورگر؛ داخل vm به‌طور پیش‌فرض نیست
  win.window = win; win.globalThis = win;
  return vm.createContext(win);
}

(async () => {
  const ctx = makeCtx();
  for (const f of ['logger.js', 'telegram.js', 'api.js', 'avatars.js', 'pull_refresh.js', 'dossier.js', 'views.js', 'modals.js', 'app.js'])
    vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), ctx, { filename: f });
  // readyState='loading' ⇒ init منتظر DOMContentLoaded می‌ماند و در تست اجرا نمی‌شود (فقط handleDeepLink را می‌سنجیم)

  const run = async (search, { signals = [], articles = [], throwOnOpen = false, articleApi = null } = {}) => {
    const calls = { sig: [], art: [], replace: 0 };
    ctx.location.search = search;
    ctx.history.replaceState = () => { calls.replace++; };
    ctx.App.state.signals = signals; ctx.App.state.articles = articles;
    ctx.Views.openSignalDetails = id => { if (throwOnOpen) throw new Error('boom'); calls.sig.push(id); };
    ctx.Views.openArticleReader = id => { calls.art.push(id); };
    if (articleApi) ctx.API.getContent = articleApi;
    const ret = await ctx.App.handleDeepLink();
    return { ret, calls };
  };

  let r = await run('', {});
  check('بدون پارامتر: false، بدون دستکاری URL', r.ret === false && r.calls.replace === 0);

  r = await run('?open=signal_5', { signals: [{ id: 5 }] });
  check('سیگنال موجود: باز می‌شود', r.ret === true && r.calls.sig[0] === 5);
  check('پارامتر از URL پاک شد (refresh دوباره باز نکند)', r.calls.replace === 1);

  r = await run('?open=signal_5', { signals: [{ id: 6 }] });
  check('سیگنال در فید نیست: بی‌صدا رد', r.ret === false && r.calls.sig.length === 0);

  for (const bad of ['signal_abc', 'signal_1;alert(1)', '__proto__', 'signal_', 'article_-1', 'SIGNAL_5',
                     'signal_1234567890123', 'signal_5%0Aarticle_1', '<script>', 'signal_5 ', 'other_5']) {
    r = await run('?open=' + encodeURIComponent(bad), { signals: [{ id: 5 }], articles: [{ id: 5 }] });
    check('ورودی نامعتبر رد می‌شود: ' + JSON.stringify(bad), r.ret === false && !r.calls.sig.length && !r.calls.art.length);
  }

  r = await run('?open=article_9', { articles: [{ id: 9 }] });
  check('مقاله‌ی موجود در state: باز می‌شود', r.ret === true && r.calls.art[0] === 9);

  r = await run('?open=article_9', { articles: [], articleApi: async () => [{ id: 9 }, { id: 10 }] });
  check('مقاله‌ها lazy لود می‌شوند و بعد باز می‌شود', r.ret === true && r.calls.art[0] === 9);

  r = await run('?open=article_9', { articles: [], articleApi: async () => [{ id: 1 }] });
  check('مقاله‌ی حذف‌شده: بی‌صدا رد', r.ret === false && r.calls.art.length === 0);

  r = await run('?open=article_9', { articles: [], articleApi: async () => { throw new Error('net'); } });
  check('شکست شبکه هنگام لود مقاله‌ها: کرش نمی‌کند', r.ret === false);

  r = await run('?open=signal_5', { signals: [{ id: 5 }], throwOnOpen: true });
  check('خطای داخل باز کردن: false (کرش نمی‌کند)', r.ret === false);

  r = await run('?foo=bar&open=signal_7&x=1', { signals: [{ id: 7 }] });
  check('پارامتر در کنار پارامترهای دیگر', r.ret === true && r.calls.sig[0] === 7);

  console.log('='.repeat(60)); console.log(`مجموع: ${pass + fail}  |  موفق: ${pass}  |  ناموفق: ${fail}`); console.log('='.repeat(60));
  process.exit(fail ? 1 : 0);
})();
