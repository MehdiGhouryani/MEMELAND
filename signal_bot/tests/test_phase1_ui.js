// Phase 1 · U1 — لینک خرید باید خام به TGBridge.openLink برسد (بدون &amp;)؛ href جزئیات escape بماند.
// اجرا (از پوشه‌ی signal_bot):  node tests/test_phase1_ui.js
const vm = require('vm'), fs = require('fs'), path = require('path');
const JS = path.resolve(__dirname, '..', '..', 'memeland_site', 'static', 'js');
const FILES = ['logger.js', 'telegram.js', 'api.js', 'avatars.js', 'pull_refresh.js', 'dossier.js',
               'views.js', 'modals.js', 'app.js'];
let pass = 0, fail = 0;
const check = (n, c, d = '') => { c ? pass++ : fail++; console.log((c ? '  PASS  ' : '  FAIL  ') + n + (d ? '   [' + d + ']' : '')); };
const BUY = 'https://gmgn.ai/sol/token/So11111111111111111111111111111111111111112?ref=abc&utm_source=memeland';
const SIG = { id: 1, coin: 'PEPE', channel: 'dex', direction: 'long', buy_link: BUY,
              entry_price: 0.0001, risk_level: 'low', created_at: new Date().toISOString() };

function makeCtx(tg) {
  const noop = () => {};
  const el = { style: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
               addEventListener: noop, setAttribute: noop, getAttribute: () => null, appendChild: noop,
               insertBefore: noop, focus: noop, textContent: '', innerHTML: '', value: '', dataset: {},
               querySelector: () => el, querySelectorAll: () => [] };
  const document = { readyState: 'loading', addEventListener: noop, removeEventListener: noop,
                     getElementById: () => el, querySelector: () => el, querySelectorAll: () => [],
                     createElement: () => el, body: el, documentElement: el, visibilityState: 'visible' };
  const st = {};
  const storage = { getItem: k => st[k] ?? null, setItem: (k, v) => { st[k] = String(v); }, removeItem: k => { delete st[k]; } };
  const win = { document, localStorage: storage, sessionStorage: storage, setTimeout, clearTimeout, setInterval,
                clearInterval, navigator: {}, alert: noop, confirm: () => true, addEventListener: noop,
                removeEventListener: noop, fetch: async () => ({ ok: true, status: 200, json: async () => [] }),
                console, location: { search: '', pathname: '/', hash: '' }, history: { replaceState: noop },
                URLSearchParams, Telegram: { WebApp: tg } };
  win.window = win; win.globalThis = win;
  return vm.createContext(win);
}

function makeTg({ initData = 'x=1', user = { id: 555, first_name: 'Eve' }, opened, holder }) {
  return {
    initData, initDataUnsafe: user ? { user } : {}, version: '7.0', platform: 'android',
    ready() {}, expand() {}, close() {}, enableClosingConfirmation() {}, setHeaderColor() {}, setBackgroundColor() {},
    openLink(url) { opened.push(url); }, openTelegramLink() {}, sendData() {}, onEvent() {}, offEvent() {},
    HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    MainButton: { text: '', isVisible: false, setParams(p) { Object.assign(this, p); }, show() {}, hide() {},
                  onClick(cb) { holder.cb = cb; }, offClick() { holder.cb = null; },
                  showProgress() {}, hideProgress() {}, enable() {}, disable() {} },
    BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
  };
}

function loadApp(ctx) {
  for (const f of FILES) vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), ctx, { filename: f });
  return ctx;
}

(async () => {
  try {
    console.log('=== توابع خالص');
    const opened = [], holder = { cb: null };
    const ctx = loadApp(makeCtx(makeTg({ opened, holder })));
    check('safeUrlRaw: & سالم می‌ماند', ctx.safeUrlRaw(BUY) === BUY, String(ctx.safeUrlRaw(BUY)));
    check('safeUrlRaw: javascript: رد می‌شود', ctx.safeUrlRaw('javascript:alert(1)') === '');
    check('safeUrl (برای href): همچنان escape می‌کند', ctx.safeUrl(BUY) === BUY.replace(/&/g, '&amp;'));

    console.log('=== مینی‌اپ تلگرام: openSignalDetails → دکمه‌ی اصلی → TGBridge.openLink');
    vm.runInContext(`App.state.signals = [${JSON.stringify(SIG)}]; Views.openSignalDetails(1);`, ctx);
    check('دکمه‌ی اصلی «خرید مستقیم» ثبت شد', typeof holder.cb === 'function');
    if (typeof holder.cb === 'function') holder.cb();
    check('TGBridge.openLink URL خام (با &) دریافت کرد', opened[0] === BUY, String(opened[0]));

    console.log('=== مرورگر معمولی (بدون initData): href جزئیات همچنان escape است');
    const opened2 = [], holder2 = { cb: null };
    const ctx2 = loadApp(makeCtx(makeTg({ initData: '', user: null, opened: opened2, holder: holder2 })));
    vm.runInContext(`App.state.signals = [${JSON.stringify(SIG)}]; Views.openSignalDetails(1);`, ctx2);
    const html = vm.runInContext("document.getElementById('sheetContent').innerHTML", ctx2);
    check('href جزئیات escape است (&amp;)', html.includes('&amp;utm_source=memeland'),
          html.includes('gmgn.ai') ? 'link rendered, not escaped' : 'no link rendered');
  } catch (e) {
    check('اجرای تست بدون استثنا', false, e && e.message);
  }
  console.log(`\nمجموع: ${pass + fail}  |  موفق: ${pass}  |  ناموفق: ${fail}`);
  process.exit(fail ? 1 : 0);
})();
