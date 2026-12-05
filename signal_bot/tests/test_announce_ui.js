// رابط ارسال مقاله (فاز C): مدیر ارشد، تأییدیه، fail-safe، و عدم نمایش به غیرمدیر.
// اجرا: node tests/test_announce_ui.js   (از پوشه‌ی signal_bot)
const vm = require('vm'), fs = require('fs'), path = require('path');
const JS = path.resolve(__dirname, '..', '..', 'memeland_site', 'static', 'js');
let pass = 0, fail = 0;
const check = (n, c, d = '') => { c ? pass++ : fail++; console.log((c ? '  PASS  ' : '  FAIL  ') + n + (d ? '   [' + d + ']' : '')); };

function makeCtx(session) {
  const noop = () => {};
  const mkEl = () => ({ style: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
                         addEventListener: noop, setAttribute: noop, getAttribute: () => null, appendChild: noop,
                         insertBefore: noop, focus: noop, textContent: '', innerHTML: '', value: '', checked: false });
  const els = {};
  const getEl = id => (els[id] ||= mkEl());
  const document = { readyState: 'loading', addEventListener: noop, removeEventListener: noop, getElementById: getEl,
                     querySelector: () => mkEl(), querySelectorAll: () => [], createElement: mkEl, body: mkEl(),
                     documentElement: mkEl(), visibilityState: 'visible' };
  const st = {}; const storage = { getItem: k => st[k] ?? null, setItem: (k, v) => { st[k] = String(v); }, removeItem: k => { delete st[k]; } };
  const win = { document, localStorage: storage, sessionStorage: storage, setTimeout, clearTimeout, setInterval, clearInterval,
                navigator: {}, alert: noop, confirm: () => true, addEventListener: noop, removeEventListener: noop,
                fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }), console, URLSearchParams,
                location: { search: '', pathname: '/', hash: '' }, history: { replaceState: noop } };
  win.window = win; win.globalThis = win;
  const ctx = vm.createContext(win);
  for (const f of ['logger.js', 'telegram.js', 'api.js', 'avatars.js', 'pull_refresh.js', 'dossier.js', 'views.js', 'modals.js', 'app.js'])
    vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), ctx, { filename: f });
  vm.runInContext(`App.state.session = ${JSON.stringify(session)};`, ctx);
  return { ctx, getEl };
}

(async () => {
  // ── ۱) مدیر ارشد را از غیرمدیر تشخیص می‌دهد ──
  let { ctx } = makeCtx({ is_super_admin: true, is_admin: true });
  check('مدیر ارشد: isSuperAdmin = true', vm.runInContext('Modals.isSuperAdmin()', ctx) === true);
  ({ ctx } = makeCtx({ is_admin: true, is_super_admin: false }));
  check('ادمین عادی: isSuperAdmin = false', vm.runInContext('Modals.isSuperAdmin()', ctx) === false);
  ({ ctx } = makeCtx({ is_admin: true }));
  check('فیلد نامشخص: isSuperAdmin = false (پیش‌فرض امن)', vm.runInContext('Modals.isSuperAdmin()', ctx) === false);
  ({ ctx } = makeCtx(null));
  check('بدون سشن: isSuperAdmin = false', vm.runInContext('Modals.isSuperAdmin()', ctx) === false);
  ({ ctx } = makeCtx({ is_super_admin: 'true' }));
  check('مقدار رشته‌ای "true" به‌عنوان مدیر ارشد پذیرفته نمی‌شود', vm.runInContext('Modals.isSuperAdmin()', ctx) === false);

  // ── ۲) فرم: تیک فقط برای مدیر ارشد ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  const formSuper = vm.runInContext('Modals.isSuperAdmin() ? "yes" : "no"', ctx);
  check('فرم مدیر ارشد: تیک نمایش داده می‌شود (شرط رندر true)', formSuper === 'yes');

  // ── ۳) تأییدیه: fail-safe وقتی شمارش ممکن نیست ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  vm.runInContext(`fetch = async () => { throw new Error('network down'); };`, ctx);
  vm.runInContext(`Modals.notice = async () => 'shown';`, ctx);
  let decision = await vm.runInContext(`Modals._confirmAnnounce()`, ctx);
  check('شمارش ممکن نشد ⇒ تصمیم "no" (هیچ‌چیز منتشر/ارسال نمی‌شود)', decision === 'no', decision);

  // ── ۴) تأییدیه: ارسال خاموش ⇒ انتشار بدون ارسال، یا رد ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  vm.runInContext(`fetch = async () => ({ ok: true, status: 200, json: async () => ({ enabled: false, dry_run: false, audience: 0 }) });`, ctx);
  vm.runInContext(`Modals.confirmAction = async () => true;`, ctx);
  decision = await vm.runInContext(`Modals._confirmAnnounce({ allowPublishOnly: true })`, ctx);
  check('ارسال خاموش + allowPublishOnly + تأیید ⇒ "publish-only"', decision === 'publish-only', decision);
  vm.runInContext(`Modals.confirmAction = async () => false;`, ctx);
  decision = await vm.runInContext(`Modals._confirmAnnounce({ allowPublishOnly: true })`, ctx);
  check('ارسال خاموش + انصراف ⇒ "no"', decision === 'no', decision);
  vm.runInContext(`Modals.notice = async () => 'shown';`, ctx);
  decision = await vm.runInContext(`Modals._confirmAnnounce({ allowPublishOnly: false })`, ctx);
  check('دکمه‌ی ارسال مجزا (allowPublishOnly=false) وقتی خاموش است ⇒ "no" بدون انتشار', decision === 'no', decision);

  // ── ۵) تأییدیه: ارسال روشن، تعداد دقیق نشان داده می‌شود ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  vm.runInContext(`fetch = async () => ({ ok: true, status: 200, json: async () => ({ enabled: true, dry_run: false, audience: 2418, eta_minutes: 2.2 }) });`, ctx);
  let shown = '';
  vm.runInContext(`Modals.confirmAction = async (msg) => { globalThis.__msg = msg; return true; };`, ctx);
  decision = await vm.runInContext(`Modals._confirmAnnounce()`, ctx);
  shown = ctx.__msg || vm.runInContext('globalThis.__msg', ctx);
  check('روشن + تأیید ⇒ "yes"', decision === 'yes', decision);
  check('پیام تأییدیه تعداد دقیق (۲۴۱۸) را دارد', String(shown).includes('2418'), String(shown).slice(0, 60));

  // ── ۶) حالت آزمایشی: تأییدیه صریحاً می‌گوید فقط مدیران ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  vm.runInContext(`fetch = async () => ({ ok: true, status: 200, json: async () => ({ enabled: true, dry_run: true, will_send_to: 2, audience: 2418 }) });`, ctx);
  vm.runInContext(`Modals.confirmAction = async (msg) => { globalThis.__msg = msg; return true; };`, ctx);
  await vm.runInContext(`Modals._confirmAnnounce()`, ctx);
  const dryMsg = vm.runInContext('globalThis.__msg', ctx);
  check('dry-run: تأییدیه تعداد مدیران را می‌گوید، نه ۲۴۱۸', dryMsg.includes('مدیر') && !dryMsg.includes('2418'), dryMsg.slice(0, 60));

  // ── ۷) hideCancel: فقط یک دکمه ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  vm.runInContext(`globalThis.__opts = null; Modals.confirmAction = async (m, o) => { globalThis.__opts = o; return true; };`, ctx);
  await vm.runInContext(`Modals.notice('سلام')`, ctx);
  const nopts = vm.runInContext('globalThis.__opts', ctx);
  check('notice واقعاً confirmAction را با hideCancel صدا می‌زند', nopts && nopts.hideCancel === true, JSON.stringify(nopts));
  check('notice دکمه‌ی تک‌تأییدی (danger=false) دارد', nopts && nopts.danger === false);

  // ── ۸) پیام نتیجه ──
  ({ ctx } = makeCtx({ is_super_admin: true }));
  const m1 = vm.runInContext(`Modals._announceMessage({ status: 'queued', queued: 7 })`, ctx);
  const m2 = vm.runInContext(`Modals._announceMessage({ status: 'already' })`, ctx);
  const m3 = vm.runInContext(`Modals._announceMessage({ status: 'disabled' })`, ctx);
  const m4 = vm.runInContext(`Modals._announceMessage({ status: 'error' })`, ctx);
  check('پیام queued شامل تعداد', m1.includes('7'));
  check('پیام already تکراری بودن را می‌گوید', m2.includes('قبلاً'));
  check('پیام disabled خاموش بودن را می‌گوید', m3.includes('خاموش'));
  check('پیام error به کاربر راهنمای تلاش مجدد می‌دهد', m4.includes('دوباره'));

  // ── ۹) submitNewArticle: تیک غیرمدیر هرگز به سرور announce نمی‌فرستد ──
  ({ ctx } = makeCtx({ is_admin: true, is_super_admin: false }));
  vm.runInContext(`
    globalThis.__sent = null;
    globalThis.__confirmCalls = 0;
    fetch = async (url, opts) => {
      if (String(url).includes('/site/content/articles') && opts && opts.method === 'POST') {
        globalThis.__sent = JSON.parse(opts.body);
        return { ok: true, status: 200, json: async () => ({ ok: true, item: { id: 1 } }) };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    };
    Modals.confirmAction = async () => { globalThis.__confirmCalls++; return true; };
    Modals.getAuthContext = () => ({ token: 't', initData: 'x', telegramId: 1, headers: {} });
    Modals.closeModal = () => {};
    Modals.haptic = () => {};
    Modals.notice = async () => {};
    Views.renderAcademy = async () => {};
  `, ctx);
  // تیک را روشن کن (حتی اگر UI آن را نشان نداد — فرض بدترین حالت: دستکاری DOM)
  vm.runInContext(`
    globalThis.__tick = { checked: true };
    document.getElementById = (id) => id === 'articleAnnounce' ? globalThis.__tick
      : id === 'articleTitle' ? { value: 'T' } : id === 'articleBody' ? { value: 'B' } : id === 'articleStatus' ? { value: 'published' } : id === 'articleImage' ? { value: '' } : { value: '' };
  `, ctx);
  const titleBodyProbe = vm.runInContext(`(function(){ return typeof Modals.submitNewArticle; })()`, ctx);
  check('submitNewArticle موجود است', titleBodyProbe === 'function');
  try {
    await vm.runInContext(`Modals.submitNewArticle()`, ctx);
  } catch (e) { /* اگر فیلدهای فرم ناقص باشند، ممکن است زودتر برگردد؛ مهم گیت است */ }
  const sentA = vm.runInContext('globalThis.__sent', ctx);
  check('غیرمدیر با تیک دستکاری‌شده: announce در بدنه‌ی درخواست نیست', sentA === null || sentA.announce !== true,
        JSON.stringify(sentA));
  check('غیرمدیر: تأییدیه ارسال هم نمایش داده نشد', vm.runInContext('globalThis.__confirmCalls', ctx) === 0);

  // ── ۱۰) مدیر ارشد با تیک و تأیید ⇒ announce=true ──
  ({ ctx } = makeCtx({ is_super_admin: true, is_admin: true }));
  vm.runInContext(`
    globalThis.__sent = null; globalThis.__confirmCalls = 0;
    fetch = async (url, opts) => {
      if (String(url).includes('/announce-preview')) return { ok: true, status: 200, json: async () => ({ enabled: true, dry_run: false, audience: 10, eta_minutes: 0 }) };
      if (String(url).includes('/site/content/articles') && opts && opts.method === 'POST') {
        globalThis.__sent = JSON.parse(opts.body);
        return { ok: true, status: 200, json: async () => ({ ok: true, item: { id: 1 }, announce: { status: 'queued', queued: 10 } }) };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    };
    Modals.confirmAction = async () => { globalThis.__confirmCalls++; return true; };
    Modals.getAuthContext = () => ({ token: 't', initData: 'x', telegramId: 1, headers: {} });
    Modals.closeModal = () => {}; Modals.haptic = () => {}; Modals.notice = async () => {};
    Views.renderAcademy = async () => {};
    globalThis.__tick = { checked: true };
    document.getElementById = (id) => id === 'articleAnnounce' ? globalThis.__tick
      : id === 'articleTitle' ? { value: 'T' } : id === 'articleBody' ? { value: 'B' } : id === 'articleStatus' ? { value: 'published' } : id === 'articleImage' ? { value: '' } : { value: '' };
  `, ctx);
  try { await vm.runInContext(`Modals.submitNewArticle()`, ctx); } catch (e) {}
  const sentS = vm.runInContext('globalThis.__sent', ctx);
  check('مدیر ارشد + تیک + تأیید: announce=true در بدنه', sentS && sentS.announce === true, JSON.stringify(sentS));
  check('مدیر ارشد: تأییدیه دقیقاً یک‌بار نمایش داده شد', vm.runInContext('globalThis.__confirmCalls', ctx) === 1);

  // ── ۱۱) مدیر ارشد + تیک + انصراف ⇒ هیچ درخواستی، هیچ انتشاری ──
  ({ ctx } = makeCtx({ is_super_admin: true, is_admin: true }));
  vm.runInContext(`
    globalThis.__posts = 0;
    fetch = async (url, opts) => {
      if (String(url).includes('/announce-preview')) return { ok: true, status: 200, json: async () => ({ enabled: true, dry_run: false, audience: 10 }) };
      if (opts && opts.method === 'POST') globalThis.__posts++;
      return { ok: true, status: 200, json: async () => ({}) };
    };
    Modals.confirmAction = async () => false;
    Modals.getAuthContext = () => ({ token: 't', initData: 'x', telegramId: 1, headers: {} });
    Modals.notice = async () => {};
    globalThis.__tick = { checked: true };
    document.getElementById = (id) => id === 'articleAnnounce' ? globalThis.__tick
      : id === 'articleTitle' ? { value: 'T' } : id === 'articleBody' ? { value: 'B' } : id === 'articleStatus' ? { value: 'published' } : id === 'articleImage' ? { value: '' } : { value: '' };
  `, ctx);
  try { await vm.runInContext(`Modals.submitNewArticle()`, ctx); } catch (e) {}
  check('مدیر ارشد منصرف شد: هیچ POST ای نرفت (نه انتشار، نه ارسال)', vm.runInContext('globalThis.__posts', ctx) === 0);

  console.log('='.repeat(60)); console.log(`مجموع: ${pass + fail}  |  موفق: ${pass}  |  ناموفق: ${fail}`); console.log('='.repeat(60));
  process.exit(fail ? 1 : 0);
})();
