// Phase 2 · U3 — دکمه‌ی «+» و ردیف سهمیه بر اساس can_publish از سرور (نه فقط ادمین).
// اجرا (از پوشه‌ی signal_bot):  node tests/test_phase2_ui.js
const vm = require('vm'), fs = require('fs'), path = require('path');
const JS = path.resolve(__dirname, '..', '..', 'memeland_site', 'static', 'js');
const FILES = ['logger.js', 'telegram.js', 'api.js', 'avatars.js', 'pull_refresh.js', 'dossier.js', 'views.js', 'modals.js', 'app.js'];
let pass = 0, fail = 0;
const check = (n, c, d = '') => { c ? pass++ : fail++; console.log((c ? '  PASS  ' : '  FAIL  ') + n + (d ? '   [' + d + ']' : '')); };

function makeCtx(opened) {
  const noop = () => {};
  const els = {};
  const mk = () => ({ style: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
    addEventListener: noop, setAttribute: noop, getAttribute: () => null, appendChild: noop, insertBefore: noop,
    focus: noop, textContent: '', innerHTML: '', value: '', dataset: {}, querySelector: () => mk(), querySelectorAll: () => [] });
  const document = { readyState: 'loading', addEventListener: noop, removeEventListener: noop,
    getElementById: id => els[id] || (els[id] = mk()), querySelector: () => mk(), querySelectorAll: () => [],
    createElement: () => mk(), body: mk(), documentElement: mk(), visibilityState: 'visible' };
  const st = {};
  const storage = { getItem: k => st[k] ?? null, setItem: (k, v) => { st[k] = String(v); }, removeItem: k => { delete st[k]; } };
  const tg = { initData: '', initDataUnsafe: {}, version: '7.0', platform: 'android', ready() {}, expand() {},
    close() {}, enableClosingConfirmation() {}, setHeaderColor() {}, setBackgroundColor() {},
    openLink(u) { opened.push(u); }, openTelegramLink() {}, sendData() {}, onEvent() {}, offEvent() {},
    HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    MainButton: { text: '', isVisible: false, setParams() {}, show() {}, hide() {}, onClick() {}, offClick() {},
                  showProgress() {}, hideProgress() {}, enable() {}, disable() {} },
    BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} } };
  const win = { document, localStorage: storage, sessionStorage: storage, setTimeout, clearTimeout, setInterval,
    clearInterval, navigator: {}, alert: noop, confirm: () => true, addEventListener: noop, removeEventListener: noop,
    fetch: async () => ({ ok: true, status: 200, json: async () => [] }), console,
    location: { search: '', pathname: '/', hash: '' }, history: { replaceState: noop }, URLSearchParams,
    Telegram: { WebApp: tg } };
  win.window = win; win.globalThis = win;
  const ctx = vm.createContext(win);
  for (const f of FILES) vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), ctx, { filename: f });
  return { ctx, els };
}

function render(ctx, els, session, tab = 'signals') {
  ctx.App.state.session = session;
  ctx.App.state.currentTab = tab;
  ctx.App.updateUserInterface();
  return {
    fab: els.adminFabBtn?.style.display, bot: els.profileBotBtn?.style.display,
    quota: els.profileQuotaText?.textContent,
  };
}

(() => {
  try {
    const opened = [];
    const { ctx, els } = makeCtx(opened);

    console.log('=== گیرنده‌ی مجاز (Guardian از وب): «+» و بدون دکمه‌ی ربات');
    let r = render(ctx, els, { telegram_id: 556, can_publish: true, role: 'guardian', bot_username: 'memeland_bot',
                               quota: { role_key: 'guardian', daily_limit: 10, signals_today: 2 } });
    check('«+» نشان داده می‌شود', r.fab === 'flex', String(r.fab));
    check('دکمه‌ی ثبت از ربات پنهان است', r.bot === 'none', String(r.bot));
    check('ردیف سهمیه عددی است (نه «ثبت از ربات»)', r.quota !== 'ثبت از ربات', String(r.quota));

    console.log('=== عضو عادی: «+» پنهان، دکمه‌ی ربات نمایان، کلیک باز می‌کند');
    r = render(ctx, els, { telegram_id: 555, can_publish: false, role: 'rookie', bot_username: 'memeland_bot',
                           quota: { role_key: 'rookie', daily_limit: 3, signals_today: 0 } });
    check('«+» پنهان است', r.fab === 'none', String(r.fab));
    check('دکمه‌ی «ثبت از ربات» نمایان است', r.bot === 'inline-block', String(r.bot));
    check('ردیف سهمیه «ثبت از ربات» است', r.quota === 'ثبت از ربات', String(r.quota));
    els.profileBotBtn.onclick();
    check('کلیک، لینک t.me بات را باز می‌کند', opened.includes('https://t.me/memeland_bot'), JSON.stringify(opened));

    console.log('=== ادمین: «+» نشان داده می‌شود');
    r = render(ctx, els, { telegram_id: 777, is_admin: true, can_publish: true, bot_username: 'memeland_bot', quota: {} });
    check('«+» برای ادمین', r.fab === 'flex', String(r.fab));

    console.log('=== بدون نام بات در پاسخ: دکمه پنهان بماند (لینک خالی ساخته نشود)');
    r = render(ctx, els, { telegram_id: 555, can_publish: false, quota: { daily_limit: 3 } });
    check('دکمه‌ی ربات بدون نام بات پنهان است', r.bot === 'none', String(r.bot));

    console.log('=== «+» فقط روی تب سیگنال‌ها است');
    r = render(ctx, els, { telegram_id: 556, can_publish: true, quota: {} }, 'academy');
    check('روی تب آکادمی «+» پنهان است', r.fab === 'none', String(r.fab));
  } catch (e) {
    check('اجرای تست بدون استثنا', false, e && e.stack ? e.stack.split('\n').slice(0, 3).join(' | ') : String(e));
  }
  console.log(`\nمجموع: ${pass + fail}  |  موفق: ${pass}  |  ناموفق: ${fail}`);
  process.exit(fail ? 1 : 0);
})();
