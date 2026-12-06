// تست‌های DOM وب‌اپ: حالت بارگذاری/خطا، تلاش مجدد، محافظت از دوبار-ارسال،
// بازخورد خطای شبکه، و دسترس‌پذیری لمسی/زوم. اجرا: node tests/test_webapp_dom.js
const fs = require('fs'), path = require('path');
const { createApp, settle, sleep, ROOT } = require('./webapp_dom.js');

let pass = 0, fail = 0;
const results = [];
const check = (name, cond, detail = '') => {
  cond ? pass++ : fail++;
  results.push([name, !!cond]);
  console.log((cond ? '  PASS  ' : '  FAIL  ') + name + (detail ? `   [${detail}]` : ''));
};

const SUPER_SESSION = { telegram_id: 2088114041, is_admin: true, is_super_admin: true, role: 'admin' };
const SIG = { id: 1, coin: '$PEPE', outcome_status: 'open', channel: 'dex', risk_level: 'low',
              created_at: new Date().toISOString() };

// route پایه: احراز هویت و سشن موفق، بقیه‌ی درخواست‌ها بر اساس override
function baseRoute(override = {}) {
  return async (method, url, body, requests) => {
    for (const [pattern, handler] of Object.entries(override)) {
      const [m, p] = pattern.split(' ');
      if (method === m && url.includes(p)) return handler(method, url, body, requests);
    }
    if (url.includes('/site/auth')) return { json: { ...SUPER_SESSION, token: 't' } };
    if (url.includes('/site/session')) return { json: SUPER_SESSION };
    if (url.includes('/site/features/public')) return { json: { features: {} } };
    if (url.includes('/site/signals') && method === 'GET') return { json: [SIG] };
    if (url.includes('/site/content/articles') && method === 'GET') return { json: [] };
    if (url.includes('/site/content/strategies') && method === 'GET') return { json: [] };
    if (url.includes('/site/leaderboard')) return { json: { callers: [], signal_givers: [] } };
    return { json: {} };
  };
}

const listText = (w) => (w.document.getElementById('signalsFeedList') || {}).textContent || '';
const bodyText = (w) => w.document.body.textContent || '';
const countPost = (requests, p) => requests.filter(r => r.method === 'POST' && r.url.includes(p)).length;
async function runTestWithTimeout(test, timeoutMs = 20000) {
  let timer;
  try {
    await Promise.race([
      test(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('test timeout after ' + timeoutMs + 'ms')), timeoutMs);
      })
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function t1_boot_regression() {
  console.log('\n=== ۱) بوت و رندر پایه (رگرسیون) ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  check('بوت بدون خطا و لیست سیگنال رندر شد', listText(w).includes('PEPE'), listText(w).slice(0, 60));
}

async function t2_signals_network_error_shows_error_not_empty() {
  console.log('\n=== ۲) قطع شبکه هنگام بارگذاری سیگنال‌ها ===');
  const { w } = await createApp({ route: baseRoute({ 'GET /site/signals': () => 'throw' }) });
  await settle();
  const txt = listText(w);
  check('خطای شبکه با پیام خطا نشان داده می‌شود (نه «سیگنال موجود نیست»)',
        !txt.includes('موجود نیست'), txt.slice(0, 80));
  check('دکمه‌ی تلاش مجدد وجود دارد', /تلاش مجدد|تلاش دوباره/.test(txt), txt.slice(0, 80));
}

async function t3_stale_data_kept_on_failure() {
  console.log('\n=== ۳) خطای بازبارگذاری: داده‌ی قبلی حفظ می‌شود ===');
  let fail = false;
  const { w } = await createApp({ route: baseRoute({
    'GET /site/signals': () => (fail ? 'throw' : { json: [SIG] }) }) });
  await settle();
  fail = true;
  // دقیقاً همان ترتیب pull-to-refresh در app.js: بارگذاری، سپس رندر (حتی وقت خطا)
  await w.App.loadSignals();
  w.Views.renderSignalsList();
  await settle(10);
  check('بعد از خطا، سیگنال قبلی هنوز نمایش داده می‌شود', listText(w).includes('PEPE'), listText(w).slice(0, 60));
  check('و به کاربر گفته می‌شود داده قدیمی است', /قدیمی|آخرین|اتصال/.test(listText(w)), listText(w).slice(0, 80));
}

async function t4_loading_state_before_first_load() {
  console.log('\n=== ۴) حالت بارگذاری قبل از اولین پاسخ ===');
  let release;
  const gate = new Promise(r => { release = r; });
  const { w } = await createApp({ route: baseRoute({
    'GET /site/signals': async () => { await gate; return { json: [SIG] }; } }) });
  await sleep(20);
  const txt = listText(w);
  check('تا اولین پاسخ، پیام «سیگنال موجود نیست» نشان داده نمی‌شود', !txt.includes('موجود نیست'), txt.slice(0, 80));
  check('و پیام بارگذاری نشان داده می‌شود', /بارگذاری|در حال/.test(txt), txt.slice(0, 60));
  release(); await settle();
}

async function t5_double_tap_creates_one_signal() {
  console.log('\n=== ۵) دوبار ضربه روی «ثبت سیگنال» فقط یک سیگنال می‌سازد ===');
  const { w, requests } = await createApp({ route: baseRoute({
    'POST /site/signals': async () => { await sleep(40); return { json: { id: 9, bot_synced: true } }; } }) });
  await settle();
  w.Modals.openAddSignalModal();
  w.document.getElementById('newCoin').value = '$DOUBLE';
  const p1 = w.Modals.submitNewSignal();
  await sleep(5);
  const btn = w.document.getElementById('btnSubmitSignal');
  check('هنگام ارسال، دکمه غیرفعال و با برچسب «در حال ارسال» است', !!btn && btn.disabled === true && /در حال ارسال/.test(btn.textContent), btn ? btn.textContent.slice(0, 30) : 'no btn');
  const p2 = w.Modals.submitNewSignal();
  await Promise.allSettled([p1, p2]); await settle(10);
  check('بعد از پاسخ، دکمه دوباره فعال و برچسبش برگشته است', !!w.document.getElementById('btnSubmitSignal') === false || w.document.getElementById('btnSubmitSignal').disabled === false);
  check('فقط یک POST /site/signals ارسال شد', countPost(requests, '/site/signals') === 1,
        `POST ها: ${countPost(requests, '/site/signals')}`);
}

async function t6_network_error_on_submit_is_shown() {
  console.log('\n=== ۶) قطع شبکه هنگام ثبت سیگنال: کاربر پیام می‌بیند ===');
  const { w } = await createApp({ route: baseRoute({ 'POST /site/signals': () => 'throw' }) });
  await settle();
  w.Modals.openAddSignalModal();
  w.document.getElementById('newCoin').value = '$OFFLINE';
  let threw = false;
  try { await w.Modals.submitNewSignal(); } catch (e) { threw = true; }
  check('خطای شبکه به‌صورت استثنای مدیریت‌نشده بالا نمی‌آید', !threw);
  check('و پیام خطای قابل‌فهم به کاربر نشان داده می‌شود',
        /اتصال|خطا|دوباره/.test(w.document.getElementById('modalBody')?.textContent || '') || w.__alerts.length > 0,
        (w.document.getElementById('modalBody')?.textContent || '').slice(0, 60));
  check('مودال ثبت باز می‌ماند تا داده‌ی کاربر از بین نرود',
        w.document.getElementById('modalOverlay')?.classList.contains('show') === true
        || w.document.getElementById('newCoin') !== null);
}

async function t7_double_tap_creates_one_article() {
  console.log('\n=== ۷) دوبار ضربه روی «انتشار مقاله» فقط یک مقاله می‌سازد ===');
  const { w, requests } = await createApp({ route: baseRoute({
    'POST /site/content/articles': async () => { await sleep(40); return { json: { ok: true, item: { id: 3 } } }; } }) });
  await settle();
  const notices = [];
  w.Modals.notice = async message => { notices.push(String(message)); };
  w.Modals.openAddArticleModal();
  w.document.getElementById('articleTitle').value = 'T';
  w.document.getElementById('articleBody').value = 'B';
  const p1 = w.Modals.submitNewArticle();
  const p2 = w.Modals.submitNewArticle();
  await Promise.allSettled([p1, p2]); await settle(10);
  check('فقط یک POST /site/content/articles ارسال شد', countPost(requests, '/site/content/articles') === 1,
        `POST ها: ${countPost(requests, '/site/content/articles')}`);
  check('ذخیرهٔ پیش‌نویس پیام موفقیت را نشان می‌دهد',
    notices.some(message => message.includes('پیش‌نویس ذخیره شد')), notices.join(' | '));
}

async function t8_articles_network_error_not_shown_as_empty() {
  console.log('\n=== ۸) قطع شبکه هنگام بارگذاری مقالات ===');
  const { w } = await createApp({ route: baseRoute({ 'GET /site/content/articles': () => 'throw' }) });
  await settle();
  w.App.state.academyTab = 'articles';
  await w.Views.renderAcademy(); await settle(10);
  const txt = bodyText(w);
  check('«مقاله‌ای ثبت نشده است» برای خطای شبکه نمایش داده نمی‌شود', !txt.includes('مقاله‌ای ثبت نشده'));
  check('خطا با دکمه‌ی تلاش مجدد نشان داده می‌شود', /تلاش مجدد|تلاش دوباره/.test(txt));
}

async function t9_leaderboard_network_error_not_shown_as_empty() {
  console.log('\n=== ۹) قطع شبکه هنگام بارگذاری لیدربورد ===');
  const { w } = await createApp({ route: baseRoute({ 'GET /site/leaderboard': () => 'throw' }) });
  await settle();
  await w.Views.renderLeaderboard(); await settle(10);
  const txt = bodyText(w);
  check('«هنوز رتبه‌ای ثبت نشده» برای خطای شبکه نمایش داده نمی‌شود', !txt.includes('هنوز رتبه‌ای ثبت نشده'));
  check('خطا با دکمه‌ی تلاش مجدد نشان داده می‌شود', /تلاش مجدد|تلاش دوباره/.test(txt));
}

function t10_viewport_allows_zoom() {
  console.log('\n=== ۱۰) زوم کاربر (دسترس‌پذیری WCAG ۱.۴.۴) ===');
  const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  const vp = (html.match(/<meta name="viewport"[^>]*>/) || [''])[0];
  check('viewport اجازه‌ی زوم می‌دهد (بدون user-scalable=no و maximum-scale)',
        !/user-scalable\s*=\s*no/i.test(vp) && !/maximum-scale/i.test(vp), vp.slice(0, 110));
}

function t11_inputs_16px_on_touch() {
  console.log('\n=== ۱۱) ورودی‌ها روی لمس: ۱۶px (جلوگیری از زوم خودکار iOS) ===');
  const css = ['style.css', 'roles.css', 'pull_refresh.css']
    .map(f => fs.readFileSync(path.join(ROOT, 'static', 'css', f), 'utf8')).join('\n');
  const touchBlock = css.match(/@media\s*\([^)]*pointer:\s*coarse[^)]*\)\s*\{[\s\S]*?\n\}/);
  const ok = !!touchBlock && /input[^{]*\{[^}]*font-size:\s*16px/.test(touchBlock[0]);
  check('قاعده‌ی ۱۶px برای ورودی‌ها در حالت لمسی وجود دارد', ok);
}

function t12_buttons_44px_touch_target() {
  console.log('\n=== ۱۲) اندازه‌ی هدف لمسی دکمه‌ها (حداقل ۴۴px) ===');
  const css = fs.readFileSync(path.join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const btn = (css.match(/\.btn\s*\{([^}]*)\}/) || ['', ''])[1];
  const mh = (btn.match(/min-height:\s*(\d+)px/) || [])[1];
  check('.btn حداقل ارتفاع ۴۴px دارد', mh && Number(mh) >= 44, mh ? `${mh}px` : 'تعریف نشده');
}

async function t13_fab_follows_tab_and_role() {
  console.log('\n=== ۱۳) دکمه‌ی «+» فقط روی تب سیگنال و فقط برای ادمین ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  const fab = () => w.document.getElementById('adminFabBtn');
  check('ادمین روی تب سیگنال: دکمه‌ی + نمایش داده می‌شود', fab().style.display === 'flex', fab().style.display);
  w.App.switchTab('academy'); await settle(5);
  check('روی تب مقالات: دکمه‌ی + پنهان است (قبلاً فرم سیگنال را باز می‌کرد)', fab().style.display === 'none', fab().style.display);
  w.App.switchTab('signals'); await settle(5);
  check('برگشت به تب سیگنال: دکمه دوباره نمایش داده می‌شود', fab().style.display === 'flex', fab().style.display);
}

async function t28_web_navigation_feature_controls() {
  console.log('\n=== ۲۸) کنترل تب‌های وب‌اپ: نمایش، وضعیت فعال و جلوگیری از دورزدن UI ===');
  const features = {
    'web.nav.signals': { visible: true, enabled: true },
    'web.nav.leaderboard': { visible: false, enabled: true },
    'web.nav.academy': { visible: true, enabled: false },
    'web.nav.profile': { visible: true, enabled: true }
  };
  const { w, requests } = await createApp({
    route: baseRoute({
      'GET /site/features/public': () => ({ json: { features } })
    })
  });
  await settle();
  const nav = (tab) => w.document.querySelector(`.bottom-nav .nav-btn[data-tab-name="${tab}"]`);
  check('snapshot وضعیت تب‌ها از API خوانده می‌شود',
        requests.some(r => r.method === 'GET' && r.url.includes('/site/features/public')));
  check('تب مخفی از نوار پایین حذف می‌شود',
        nav('leaderboard').hidden === true);
  check('تب غیرفعال نمایش داده می‌شود اما دکمه‌اش disabled است',
        nav('academy').hidden === false && nav('academy').disabled === true);
  check('دکمه‌های فعال در دسترس می‌مانند',
        !nav('signals').disabled && !nav('profile').disabled);

  const before = w.App.state.currentTab;
  const rejected = w.App.switchTab('academy');
  check('فراخوانی مستقیم switchTab نمی‌تواند تب غیرفعال را باز کند',
        rejected === false && w.App.state.currentTab === before);
  const hiddenRejected = w.App.switchTab('leaderboard');
  check('تب مخفی نیز با فراخوانی مستقیم باز نمی‌شود',
        hiddenRejected === false && w.App.state.currentTab === before);

  w.App.switchTab('profile');
  w.App.state.featureControls['web.nav.profile'].enabled = false;
  w.App.applyFeatureControls();
  check('خاموش‌شدن تب جاری کاربر را به یک تب مجاز منتقل می‌کند',
        w.App.state.currentTab === 'signals');
  check('API فید همچنان جدا از دکمه‌های مخفی کنترل می‌شود',
        requests.some(r => r.method === 'GET' && r.url.includes('/site/signals')));
}

async function t29_superadmin_web_feature_manager() {
  console.log('\n=== ۲۹) پنل سوپرادمین برای مدیریت تب‌های وب‌اپ ===');
  let items = [
    { key: 'web.nav.signals', title: 'سیگنال‌ها', description: 'فید سیگنال‌ها', surface: 'web', visible: true, enabled: true, version: 0 },
    { key: 'web.nav.leaderboard', title: 'رتبه‌بندی', description: 'جدول رتبه‌بندی', surface: 'web', visible: true, enabled: true, version: 0 },
    { key: 'web.nav.academy', title: 'آکادمی', description: 'محتوای آموزشی', surface: 'web', visible: true, enabled: true, version: 0 },
    { key: 'web.nav.profile', title: 'پروفایل', description: 'اطلاعات کاربر', surface: 'web', visible: true, enabled: true, version: 0 }
  ];
  const snapshot = () => ({
    features: Object.fromEntries(items.map(item => [item.key, {
      visible: item.visible, enabled: item.enabled
    }]))
  });
  let confirmationCalls = 0;
  const { w, requests } = await createApp({
    route: baseRoute({
      'GET /site/settings': () => ({ json: { settings: {} } }),
      'GET /site/features/public': () => ({ json: snapshot() }),
      'GET /site/features': () => ({ json: { audience: 'all', features: items } }),
      'POST /site/features': (_method, _url, body) => {
        const item = items.find(row => row.key === body.key);
        if (!item || item.version !== body.expected_version) return { status: 409, json: { error: 'تعارض نسخه' } };
        if (typeof body.visible === 'boolean') item.visible = body.visible;
        if (typeof body.enabled === 'boolean') item.enabled = body.enabled;
        item.version += 1;
        return { json: { ok: true, feature: item } };
      }
    })
  });
  await settle();
  await w.Modals.openSettingsModal();
  await settle();
  check('دکمه مدیریت تب‌ها در تنظیمات سوپرادمین دیده می‌شود',
        !!w.document.getElementById('webFeatureControlsOpen'));
  await w.Modals.openWebFeatureControls();
  await settle();
  check('فهرست چهار تب وب‌اپ در پنل مدیریت نشان داده می‌شود',
        /سیگنال‌ها/.test(w.document.getElementById('modalBody').textContent)
        && /رتبه‌بندی/.test(w.document.getElementById('modalBody').textContent)
        && /آکادمی/.test(w.document.getElementById('modalBody').textContent)
        && /پروفایل/.test(w.document.getElementById('modalBody').textContent));

  w.Modals.confirmAction = async () => { confirmationCalls++; return true; };
  const result = await w.Modals.toggleWebFeatureControl('web.nav.academy', 'enabled', false, 0);
  check('خاموش‌کردن عملکرد تب با تأیید جداگانه ارسال می‌شود',
        result === true && confirmationCalls === 1
        && items.find(x => x.key === 'web.nav.academy').enabled === false);
  const post = requests.find(r => r.method === 'POST' && r.url.includes('/site/features'));
  check('درخواست ذخیره همراه expected_version ارسال می‌شود',
        !!post && post.body.key === 'web.nav.academy'
        && post.body.expected_version === 0 && post.body.enabled === false);
  check('پس از ذخیره، وضعیت ناوبری در کلاینت تازه‌سازی می‌شود',
        w.App.state.featureControls['web.nav.academy']?.enabled === false);

  w.App.state.session.is_super_admin = false;
  w.Modals.renderAppSettings({});
  check('ادمین غیرارشد دکمه مدیریت تب‌های وب‌اپ را نمی‌بیند',
        !w.document.getElementById('webFeatureControlsOpen'));
}


async function t30_superadmin_operations_dashboard() {
  console.log('\n=== ۳۰) داشبورد عملیاتی سوپرادمین: دیتابیس، Worker، صف و Backup ===');
  const health = {
    status: 'ok',
    generated_at: '2026-12-03T18:00:00Z',
    databases: { bot_db: 'ok', site_db: 'ok', notify_db: 'ok' },
    workers: {
      status: 'ok', required_healthy: 4, required_total: 4, missing_workers: [],
      workers: [{
        name: 'vip_expiry', required: false, status: 'ok', interval_sec: 3600,
        run_count: 7, failure_count: 1, consecutive_failures: 0, running: false,
        last_success_age_sec: 12, last_started_age_sec: 12, duration_ms: 18,
        has_last_error: false
      }]
    },
    queues: {
      notification_outbox: { status: 'ok', pending: 2, sending: 1, dead: 0, retrying: 1, sent_24h: 8, oldest_active_age_sec: 5 },
      durable_sync: {
        status: 'ok',
        bot: { status: 'ok', pending: 2, processing: 0, retrying: 1, oldest_active_age_sec: 8, has_last_error: false },
        site: { status: 'ok', pending: 1, processing: 1, retrying: 0, oldest_active_age_sec: 3, has_last_error: false }
      },
      entry_price: { status: 'ok', pending: 4, processing: 1, done: 50, dead: 0, oldest_active_age_sec: 10 },
      payment_ipn: { status: 'ok', events: 21, pending: 1, sending: 0, sent: 20, dead: 0, review: 0 }
    },
    logs: { status: 'ok', size_kb: 64, errors: 1, warnings: 2 },
    backups: { schedule_status: 'not_configured', pre_release_backup: true, offsite_publish: 'manual', retention: 'manual' }
  };
  let reads = 0;
  const { w, requests } = await createApp({
    route: baseRoute({
      'GET /site/settings': () => ({ json: { settings: {} } }),
      'GET /site/operations/health': () => { reads++; return { json: health }; }
    })
  });
  await settle();
  await w.Modals.openSettingsModal(); await settle();
  check('دکمه داشبورد فقط در تنظیمات سوپرادمین نمایش داده می‌شود',
        !!w.document.getElementById('operationsDashboardOpen'));
  await w.Modals.openOperationsDashboard(); await settle();
  const body = w.document.getElementById('modalBody').textContent;
  check('وضعیت دیتابیس‌ها نمایش داده می‌شود', /دیتابیس‌ها/.test(body) && /دیتابیس ربات/.test(body));
  check('جزئیات Worker و وضعیت حیاتی‌ها نمایش داده می‌شود',
        /Workerهای زمان‌بندی‌شده/.test(body) && /vip_expiry/.test(body) && /۴/.test(body));
  check('صف اعلان، سینک، قیمت و پرداخت نمایش داده می‌شوند',
        /صف اعلان‌ها/.test(body) && /صف همگام‌سازی/.test(body)
        && /صف قیمت ورود/.test(body) && /دفتر اعلان پرداخت/.test(body));
  check('نبود Backup دوره‌ای و Backup قبل از انتشار شفاف اعلام می‌شود',
        /زمان‌بندی نشده/.test(body) && /Backup در اسکریپت انتشار فعال است/.test(body));
  check('داده از endpoint محافظت‌شده خوانده می‌شود',
        requests.some(r => r.method === 'GET' && r.url.includes('/site/operations/health')));
  await w.Modals.loadOperationsDashboard(); await settle();
  check('تازه‌سازی وضعیت دوباره snapshot می‌خواند', reads === 2);
  const priorReads = reads;
  w.Modals.closeModal();
  w.App.state.session.is_super_admin = false;
  const denied = await w.Modals.openOperationsDashboard();
  check('کلاینت غیرسوپرادمین حتی با فراخوانی مستقیم پنل را باز نمی‌کند',
        denied === false && reads === priorReads);
  w.Modals.renderAppSettings({});
  check('دکمه داشبورد بعد از حذف نقش سوپرادمین مخفی می‌شود',
        !w.document.getElementById('operationsDashboardOpen'));
}

async function t14_card_redesign() {
  console.log('\n=== ۱۴) کارت سیگنال: وضعیت‌های ساده، ریسک، زمان، قیمت ورود/فعلی، نماد LTR ===');
  const now = Date.now();
  const SIGS = [
    { id: 11, coin: '$PEPE', outcome_status: 'open', channel: 'dex', risk_level: 'low',
      created_at: new Date(now - 10 * 60000).toISOString(), entry_price: 0.0000412, current_price: 0.0000553,
      price_tracking_active: true, caller_name: 'Mehdi', owner_telegram_id: 1 },
    { id: 12, coin: '$BONK', outcome_status: 'win', result: '+240%', channel: 'alt', risk_level: 'high',
      created_at: new Date(now - 3 * 3600000).toISOString(), caller_name: 'Sara', owner_telegram_id: 2 },
    { id: 13, coin: '$WIF', outcome_status: 'open', channel: 'dex', risk_level: 'medium',
      created_at: new Date(now - 86400000).toISOString(), caller_name: 'Ali', owner_telegram_id: 3 },
    { id: 15, coin: '$DROP', outcome_status: 'open', channel: 'alt', risk_level: 'high',
      created_at: new Date(now - 2 * 3600000).toISOString(), entry_price: 1, current_price: 0.85,
      price_tracking_active: true, caller_name: 'Nima', owner_telegram_id: 5 },
    { id: 14, coin: '$OLD', outcome_status: 'open', channel: 'dex', risk_level: 'low',
      created_at: new Date(now - 9 * 86400000).toISOString(), entry_price: 1, current_price: 1.5,
      price_tracking_active: false, caller_name: 'Reza', owner_telegram_id: 4 },
  ];
  const { w } = await createApp({ route: baseRoute({ 'GET /site/signals': () => ({ json: SIGS }) }) });
  await settle();
  const cards = w.document.querySelectorAll('#signalsFeedList .card-atomic');
  const byId = (id) => [...cards].find(c => c.getAttribute('data-signal-id') === String(id));
  const t = (id) => (byId(id) || { textContent: '' }).textContent.replace(/\s+/g, ' ');
  const h = (id) => (byId(id) || { innerHTML: '' }).innerHTML;
  check('کارت بازِ قیمت‌دار: درصد زنده با ▲ (مقدار مطلق) و قیمت ورود → فعلی', /▲ 34\.2%/.test(t(11)) && /ورود/.test(t(11)) && /الان/.test(t(11)), t(11).slice(0, 80));
  check('کارت کم‌ریسک: برچسب «ریسک کم» همیشه نمایش داده می‌شود', /ریسک کم/.test(t(11)));
  check('کارت متوسط: «ریسک متوسط»', /ریسک متوسط/.test(t(13)));
  // سیگنال بسته‌شده فقط در تب «نتایج و سوابق» دیده می‌شود (رفتار درست فیلتر، نه باگ)
  w.App.setSignalSubTab('closed'); w.Views.renderSignalsList(); await settle(5);
  const closedCards = w.document.querySelectorAll('#signalsFeedList .card-atomic');
  const c12 = [...closedCards].find(c => c.getAttribute('data-signal-id') === '12');
  const t12 = c12 ? c12.textContent.replace(/\s+/g, ' ') : '';
  check('کارت پرریسک در تب سوابق: «ریسک زیاد»', /ریسک زیاد/.test(t12), t12.slice(0, 70));
  check('نتیجه‌ی بسته‌شده: «✅ سود» با نتیجه', /✅ سود\s*\+240%/.test(t12), t12.slice(0, 70));
  check('زمان نسبی روی کارت بسته: «ساعت پیش»', /ساعت پیش/.test(t12), t12.slice(0, 70));
  check('بدون قیمت و بدون آدرس: وضعیت «باز»', /باز/.test(t(13)) && !/ورود/.test(t(13)));
  // کارت ضرر باز است: باید به تب «کال‌های باز» برگردیم (تب قبلی سوابق بود)
  w.App.setSignalSubTab('active'); w.Views.renderSignalsList(); await settle(5);
  const loss = [...w.document.querySelectorAll('#signalsFeedList .card-atomic')].find(c => c.getAttribute('data-signal-id') === '15');
  const lossTxt = loss ? loss.textContent.replace(/\s+/g, ' ') : '';
  check('ضرر زنده: ▼ با مقدار مطلق (بدون علامت منفی در متن)', /▼ 15\.0%/.test(lossTxt) && !/-15/.test(lossTxt), lossTxt.slice(0, 60));
  check('پیگیری تمام‌شده: «منقضی»، نه «زنده»', /منقضی/.test(t(14)) && !/▲|▼/.test(t(14)), t(14).slice(0, 80));
  check('زمان نسبی روی کارت باز: «دقیقه پیش»', /دقیقه پیش/.test(t(11)));
  check('نماد داخل span با dir=ltr است (نه وارونه)', /<span class="token-name" dir="ltr">\$PEPE<\/span>/.test(h(11)));
  check('حذف برچسب قدیمی «در حال معامله»', !/در حال معامله/.test(w.document.getElementById('signalsFeedList').textContent));
  const phTxt = w.document.getElementById('tokenSearchInput').placeholder;
  check('جستجو: بدون $ وارونه‌شونده در placeholder', !phTxt.includes('$'), phTxt);
  const chipMin = w.getComputedStyle ? null : null;
  check('کنترل‌های فیلتر در CSS حداقل ۴۴px دارند', /\.filter-chip\s*\{[^}]*min-height:\s*44px/.test(require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8')));
  const filterTrigger = w.document.getElementById('riskFilterBtn');
  check('ردیف فیلتر فقط یک کنترل روشن دارد و انتخاب‌گرها در صفحه پخش نیستند',
    Boolean(filterTrigger && filterTrigger.textContent.includes('فیلترها') &&
      w.document.querySelectorAll('#filterChipsRow select').length === 0));
  w.Views.openSignalFiltersPanel();
  check('پنل واحد هر چهار معیار فیلتر را کنار هم نشان می‌دهد',
    Boolean(w.document.getElementById('chipSort') && w.document.getElementById('chipTimeRange') &&
      w.document.getElementById('chipChannel') && w.document.getElementById('chipRiskModal')));
  w.document.getElementById('chipSort').value = 'oldest';
  w.document.getElementById('chipTimeRange').value = 'week';
  w.document.getElementById('chipChannel').value = 'alt';
  w.document.getElementById('chipRiskModal').value = 'high';
  w.Views.applySignalFilters();
  const filteredCards = [...w.document.querySelectorAll('#signalsFeedList .card-atomic')];
  check('اعمال هم‌زمان فیلترها فقط سیگنال منطبق را نگه می‌دارد',
    filteredCards.length === 1 && /\$DROP/.test(filteredCards[0].textContent));
  check('شمارنده تعداد همهٔ فیلترهای فعال را نشان می‌دهد',
    w.document.getElementById('filterActiveDot').textContent === '۴');
  w.Views.openSignalFiltersPanel();
  check('بازکردن دوبارهٔ پنل انتخاب‌های فعلی را حفظ می‌کند',
    w.document.getElementById('chipSort').value === 'oldest' &&
      w.document.getElementById('chipTimeRange').value === 'week' &&
      w.document.getElementById('chipChannel').value === 'alt' &&
      w.document.getElementById('chipRiskModal').value === 'high');
  w.document.getElementById('chipChannel').value = 'stock';
  w.Views.applySignalFilters();
  check('نتیجه خالی ناشی از فیلتر با پیام درست توضیح داده می‌شود',
    /با فیلترهای فعال/.test(w.document.getElementById('signalsFeedList').textContent));
  check('حذف فیلترها همهٔ معیارها را به حالت پیش‌فرض برمی‌گرداند',
    (w.Views.clearAllFilters(), w.App.isSignalFiltersDefault()) &&
      w.document.getElementById('filterActiveDot').hidden === true);
  w.App.onSearchInput('NO_MATCH');
  check('جست‌وجوی بدون نتیجه از نبود سیگنال تفکیک می‌شود',
    /برای «no_match» پیدا نشد/.test(w.document.getElementById('signalsFeedList').textContent));
  w.App.clearSignalSearch();
  check('پاک‌کردن جست‌وجو ورودی و فهرست را به حالت عادی برمی‌گرداند',
    w.App.state.searchQuery === '' && w.document.getElementById('tokenSearchInput').value === '' &&
      w.document.querySelectorAll('#signalsFeedList .card-atomic').length === 4);
  w.App.state.signalFilters = { sort: 'oldest', timeRange: 'all', channel: 'all', risk: 'all' };
  w.Views.renderSignalsList();
  check('فیلتر ذخیره‌شده از نخستین رندر شمارندهٔ فعال را نشان می‌دهد',
    w.document.getElementById('filterActiveDot').textContent === '۱' &&
      w.document.getElementById('filterActiveDot').hidden === false);
  w.Views.clearAllFilters();

}

async function t35_profile_entry_and_mobile_layout() {
  console.log('\n=== ۳۵) پروفایل: دکمه‌ی هدر، نمایش ثبت از ربات و چیدمان موبایل ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();

  const profileTrigger = w.document.querySelector('.user-pill');
  check('میانبر پروفایل در هدر یک دکمه‌ی واقعی با مقصد مشخص است',
    profileTrigger?.tagName === 'BUTTON' &&
      profileTrigger.type === 'button' &&
      profileTrigger.getAttribute('aria-controls') === 'tab-profile');
  profileTrigger?.click();
  check('کلیک میانبر هدر تب پروفایل را باز می‌کند', w.App.state.currentTab === 'profile');

  let openedUrl = '';
  w.Telegram.WebApp.openLink = url => { openedUrl = url; };
  w.App.state.session = {
    telegram_id: 555,
    display_name: 'کاربر آزمایشی با نام بلند برای بررسی شکست خط',
    username: 'profile_test',
    bot_username: '@MemeLandBot',
    can_publish: false,
    quota: { daily_limit: 5, signals_today: 2 }
  };
  w.App.updateUserInterface();

  const botButton = w.document.getElementById('profileBotBtn');
  check('دکمه‌ی ثبت از ربات فقط برای کاربر غیرمجاز با نام ربات نمایش داده می‌شود',
    botButton?.style.display === 'inline-flex' &&
      botButton.classList.contains('profile-bot-link') &&
      botButton.getAttribute('aria-label').includes('ثبت سیگنال'));
  botButton?.click();
  check('دکمه‌ی ثبت از ربات آدرس دقیق ربات را باز می‌کند',
    openedUrl === 'https://t.me/MemeLandBot', openedUrl);

  w.App.state.session.can_publish = true;
  w.App.updateUserInterface();
  check('پس از فعال‌شدن دسترسی وب، میانبر ثبت از ربات پنهان می‌شود',
    botButton.style.display === 'none');

  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const html = require('fs').readFileSync(require('path').join(ROOT, 'index.html'), 'utf8');
  check('نام بلند پروفایل در چیدمان اجازه‌ی شکستن خط دارد',
    /\.profile-name\s*\{[^}]*overflow-wrap:\s*anywhere/s.test(css));
  check('ردیف‌های پروفایل در عرض کم می‌شکنند و مقدار بلند از کارت بیرون نمی‌زند',
    /\.status-item\s*\{[^}]*flex-wrap:\s*wrap/s.test(css) &&
      /\.status-val\s*\{[^}]*overflow-wrap:\s*anywhere/s.test(css));
  check('میانبر هدر و ثبت از ربات حداقل ۴۴px ارتفاع دارند',
    /\.user-pill\s*\{[^}]*min-height:\s*44px/s.test(css) &&
      /\.profile-bot-link\s*\{[^}]*min-height:\s*44px/s.test(css));
  check('کلید کش CSS بعد از تغییر پروفایل به‌روز شده است',
    /style\.css\?v=9\.3\.3/.test(html));
}




async function t38_dynamic_form_labels_are_associated() {
  console.log('\n=== ۳۸) فرم‌های پویا: اتصال برنامه‌ای label و control ===');
  const { w } = await createApp({
    route: baseRoute({ 'GET /site/staff': () => ({ json: [] }) })
  });
  await settle();

  const isAssociated = id => {
    const control = w.document.getElementById(id);
    const label = [...w.document.querySelectorAll('label[for]')].find(item => item.htmlFor === id);
    return Boolean(control && label && label.control === control);
  };

  w.Modals.openAddSignalModal();
  const signalFields = ['newCoin', 'newChannel', 'signalPhotoFileInput', 'newCA', 'newBuyLink', 'newNote'];
  check('هر شش فیلد فرم ثبت سیگنال label متصل دارند',
    signalFields.every(isAssociated), signalFields.filter(isAssociated).join(', '));

  w.Modals.openUpdateResult(1);
  const resultFields = ['updResult', 'updStatus'];
  check('دو فیلد ثبت نتیجه label متصل دارند',
    resultFields.every(isAssociated), resultFields.filter(isAssociated).join(', '));

  await w.Modals.openManageStaffModal();
  const staffFields = ['staffUserId', 'staffRole'];
  check('دو فیلد مدیریت کادر label متصل دارند',
    staffFields.every(isAssociated), staffFields.filter(isAssociated).join(', '));
}

async function t37_search_accessibility_and_filtering() {
  console.log('\n=== ۳۷) جست‌وجوی سیگنال: نام دسترس‌پذیر و رفتار جست‌وجو ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();

  const region = w.document.querySelector('.search-wrap');
  const input = w.document.getElementById('tokenSearchInput');
  check('جست‌وجو و فیلترها یک landmark نام‌گذاری‌شده دارند',
    region?.getAttribute('role') === 'search' &&
      region.getAttribute('aria-label') === 'جستجو و فیلتر سیگنال‌ها');
  check('فیلد جست‌وجو نام مستقل و مقصد نتایج مشخص دارد',
    input?.getAttribute('aria-label') === 'جستجوی نماد یا سیگنال' &&
      input.getAttribute('aria-controls') === 'signalsFeedList' &&
      !!w.document.getElementById(input.getAttribute('aria-controls')));
  check('صفحه‌کلید موبایل حالت جست‌وجو دارد و spellcheck خاموش است',
    input?.getAttribute('inputmode') === 'search' &&
      input.getAttribute('enterkeyhint') === 'search' &&
      input.getAttribute('spellcheck') === 'false');

  input.value = 'NO_MATCH';
  input.dispatchEvent(new w.Event('input', { bubbles: true }));
  await settle(5);
  check('عبارت ناموجود، state و پیام بی‌نتیجهٔ جست‌وجو را به‌روز می‌کند',
    w.App.state.searchQuery === 'no_match' &&
      listText(w).includes('نتیجه‌ای برای') &&
      listText(w).includes('no_match'));

  input.value = 'PEPE';
  input.dispatchEvent(new w.Event('input', { bubbles: true }));
  await settle(5);
  check('با اصلاح عبارت، سیگنال مطابق دوباره نمایش داده می‌شود',
    w.App.state.searchQuery === 'pepe' &&
      listText(w).includes('PEPE') &&
      !listText(w).includes('نتیجه‌ای برای'));

  w.App.clearSignalSearch();
  check('پاک‌کردن جست‌وجو هم فیلد و هم نتایج را به حالت عادی برمی‌گرداند',
    input.value === '' &&
      w.App.state.searchQuery === '' &&
      listText(w).includes('PEPE'));
}

async function t36_article_card_uses_phrasing_content() {
  console.log('\n=== ۳۶) کارت مقاله: محتوای معتبر در دکمهٔ بومی ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();

  const articles = [
    { id: 901, title: 'مقالهٔ بدون تصویر', desc: 'خلاصهٔ کوتاه', body: 'متن مقاله', status: 'draft', created_at: '2026-12-06' },
    { id: 902, title: 'دسترس‌پذیری آکادمی', desc: 'خواندن مقاله روی موبایل', body: 'متن کامل مقاله', status: 'published', image: 'https://example.com/academy.jpg', image_alt: 'تصویر آموزشی', created_at: '2026-12-05' }
  ];
  w.App.state.currentTab = 'academy';
  w.App.state.academyTab = 'articles';
  w.App.state.articles = articles;
  await w.Views.renderAcademy();

  const cards = [...w.document.querySelectorAll('#academyFeedList .article-grid-card')];
  check('هر مقاله با یک دکمهٔ بومی و نام قابل‌فهم نمایش داده می‌شود',
    cards.length === 2 && cards.every(card =>
      card.tagName === 'BUTTON' && card.getAttribute('aria-label').startsWith('مطالعه مقاله: ')));
  check('داخل دکمه هیچ عنصر block یا کنترل تعاملی تو‌در‌تو وجود ندارد',
    cards.length === 2 && cards.every(card =>
      !card.querySelector('div, h1, h2, h3, h4, h5, h6, p, section, article, button, a, input, select, textarea')));
  check('کاور، بدنه، عنوان، خلاصه و metadata از span استفاده می‌کنند',
    cards.length === 2 && cards.every(card =>
      ['.article-grid-cover', '.article-grid-body', '.article-grid-title', '.article-grid-snippet', '.article-grid-meta']
        .every(selector => card.querySelector(selector)?.tagName === 'SPAN')));
  const fallbackCard = cards.find(card => card.querySelector('.cover-placeholder'));
  check('جایگزین تصویر نیز محتوای درون‌خطی معتبر است',
    fallbackCard?.querySelector('.cover-placeholder')?.tagName === 'SPAN');
  check('مسیر تصویر واقعی همچنان درون کارت رندر می‌شود',
    cards.some(card => card.querySelector('.article-grid-cover img')));

  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const html = require('fs').readFileSync(require('path').join(ROOT, 'index.html'), 'utf8');
  check('کاور span به‌صورت block و بدنه به‌صورت flex چیدمان می‌شود',
    /\.article-grid-cover\s*\{[^}]*display:\s*block/s.test(css) &&
      /\.article-grid-body\s*\{[^}]*display:\s*flex/s.test(css));
  check('نسخهٔ cache فایل‌های تغییرکرده و شناسهٔ build به‌روز است',
    /style\.css\?v=9\.3\.3/.test(html) &&
      /views\.js\?v=9\.3\.3/.test(html) &&
      /modals\.js\?v=9\.5\.1/.test(html) &&
      /2026-12-06\.10/.test(html));

  cards[0]?.click();
  await settle(5);
  check('کلیک کارت، مقاله را در reader باز می‌کند',
    w.document.getElementById('bottomSheet')?.classList.contains('show') === true &&
      w.document.querySelector('#sheetContent .article-reader-title')?.textContent === articles[1].title);
}

async function t34_mobile_signal_layout_contracts() {
  console.log('\n=== ۳۴) موبایل: شکست خط کارت، اهداف لمسی و کش CSS ===');
  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const html = require('fs').readFileSync(require('path').join(ROOT, 'index.html'), 'utf8');
  check('CSS جدید با نسخه‌ی مستقل بارگذاری می‌شود', /style\.css\?v=9\.3\.3/.test(html));
  check('ردیف نماد و نتیجه روی صفحه‌ی باریک اجازه‌ی شکست خط دارد',
    /\.card-atomic-top\s*\{[^}]*flex-wrap:\s*wrap/s.test(css));
  check('اطلاعات نماد فضای قابل‌کوچک‌شدن دارد و در عرض کم می‌شکند',
    /\.token-meta\s*\{[^}]*min-width:\s*0[^}]*flex-wrap:\s*wrap/s.test(css));
  check('نتیجه‌ی سود/ضرر روی دو خط تقسیم نمی‌شود',
    /\.roi-badge\s*\{[^}]*white-space:\s*nowrap/s.test(css));
  check('اقدام اصلی کارت حداقل ۴۴px ارتفاع دارد',
    /\.card-main-action\s*\{[^}]*min-height:\s*44px/s.test(css));
  check('دکمه‌های کپی و پرونده حداقل ۴۴px واقعی دارند',
    /\.ca-chip,\s*\.caller-chip\s*\{[^}]*min-height:\s*44px/s.test(css));
  check('ناوبری پایین در هر چهار تب هدف لمسی حداقل ۴۴px دارد',
    /\.nav-btn\s*\{[^}]*min-height:\s*44px/s.test(css));
  check('گسترش پنهان pseudo-element که هدف‌های مجاور را هم‌پوشانی کند حذف شده',
    !/\.ca-chip::after,\s*\.caller-chip::after/.test(css));
}

async function t33_signal_card_actions_are_semantic() {
  console.log('\n=== ۳۳) کارت سیگنال: سه اقدام مستقل و قابل‌دسترسی ===');
  const signal = {
    id: 71, coin: '$SIGNAL', outcome_status: 'open', channel: 'dex',
    risk_level: 'low', caller_name: 'Test Caller', owner_telegram_id: 7001,
    contract_address: '0x1234567890abcdef', created_at: new Date().toISOString()
  };
  const locked = {
    id: 72, coin: '$VIPONLY', outcome_status: 'open', locked: true,
    channel: 'dex', support_url: 'https://t.me/support'
  };
  const { w } = await createApp({
    route: baseRoute({ 'GET /site/signals': () => ({ json: [signal, locked] }) })
  });
  await settle();

  const card = w.document.querySelector('#signalsFeedList [data-signal-id="71"]');
  const mainAction = card?.querySelector('.card-main-action');
  const callerAction = card?.querySelector('.caller-chip');
  const copyAction = card?.querySelector('.ca-chip');
  check('کارت یک article مستقل است و کلیک سراسری ندارد',
    card?.tagName === 'ARTICLE' && !card.hasAttribute('onclick'));
  check('مشاهدهٔ جزئیات یک دکمه با نام روشن و بدون کنترل تو‌در‌تو است',
    mainAction?.tagName === 'BUTTON' &&
      mainAction.getAttribute('aria-label').includes('جزئیات سیگنال') &&
      !mainAction.querySelector('button, a, input, select, textarea'));
  check('مشاهدهٔ پروندهٔ کالر دکمهٔ مستقل با نام قابل‌فهم است',
    callerAction?.tagName === 'BUTTON' &&
      callerAction.getAttribute('aria-label').includes('پروندهٔ Test Caller'));
  check('کپی قرارداد دکمهٔ مستقل با نام شامل آدرس کامل است',
    copyAction?.tagName === 'BUTTON' &&
      copyAction.getAttribute('aria-label').includes(signal.contract_address) &&
      copyAction.getAttribute('data-contract') === signal.contract_address);

  let dossierId = null;
  w.Dossier.show = id => { dossierId = id; };
  callerAction?.click();
  check('اقدام پرونده مستقل اجرا می‌شود و شناسهٔ کالر را می‌فرستد', dossierId === 7001);

  let copiedAddress = null;
  w.Views.copyContractFromEl = el => { copiedAddress = el.getAttribute('data-contract'); };
  copyAction?.click();
  check('اقدام کپی مستقل اجرا می‌شود و آدرس کامل را دریافت می‌کند',
    copiedAddress === signal.contract_address);

  mainAction?.click();
  check('دکمهٔ اصلی جزئیات را باز می‌کند', w.document.getElementById('bottomSheet').classList.contains('show'));

  const lockedCard = w.document.querySelector('#signalsFeedList [data-signal-id="72"]');
  check('کارت قفل‌شده هم کلیک سراسری ندارد و دکمهٔ پشتیبانی مستقل دارد',
    lockedCard?.tagName === 'ARTICLE' &&
      !lockedCard.hasAttribute('onclick') &&
      lockedCard.querySelector('.btn-secondary[data-support-url]')?.tagName === 'BUTTON');
}

async function t32_navigation_current_page_semantics() {
  console.log('\n=== ۳۲) ناوبری اصلی: وضعیت تب فعال برای صفحه‌خوان ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  const nav = w.document.querySelector('.bottom-nav');
  const currentTabs = () => [...nav.querySelectorAll('.nav-btn[aria-current="page"]')]
    .map(button => button.getAttribute('data-tab-name'));

  check('ناوبری اصلی یک نام قابل‌فهم برای landmark دارد',
    nav.getAttribute('aria-label') === 'ناوبری اصلی');
  check('در شروع فقط تب سیگنال‌ها به‌عنوان صفحه‌ی جاری اعلام می‌شود',
    currentTabs().length === 1 && currentTabs()[0] === 'signals');

  w.App.switchTab('leaderboard');
  check('با تغییر تب، aria-current به لیدربورد منتقل می‌شود',
    currentTabs().length === 1 && currentTabs()[0] === 'leaderboard' &&
      nav.querySelector('[data-tab-name="leaderboard"]').classList.contains('active') &&
      w.document.activeElement === nav.querySelector('[data-tab-name="leaderboard"]'));

  w.App.switchTab('academy');
  check('وضعیت جاری همگام با تب آکادمی به‌روز می‌شود',
    currentTabs().length === 1 && currentTabs()[0] === 'academy');

  w.App.state.featureControls['web.nav.profile'] = { visible: false, enabled: false };
  const accepted = w.App.switchTab('profile');
  check('تب غیرفعال نه باز می‌شود و نه وضعیت جاری را تغییر می‌دهد',
    accepted === false && currentTabs().length === 1 && currentTabs()[0] === 'academy');
}

async function t31_bottom_sheet_accessibility() {
  console.log('\n=== ۳۱) باتم‌شیت: معنای دیالوگ، تله‌ی فوکوس و بازگشت فوکوس ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  const opener = w.document.getElementById('riskFilterBtn');
  const sheet = w.document.getElementById('bottomSheet');
  const surface = sheet.querySelector('.sheet-surface');
  opener.focus();
  w.__sheetTrigger = opener;
  w.Views.openSignalFiltersPanel();
  await settle(5);

  check('باتم‌شیت با نقش دیالوگ مودال و نام قابل‌فهم باز می‌شود',
    surface.getAttribute('role') === 'dialog' &&
      surface.getAttribute('aria-modal') === 'true' &&
      surface.getAttribute('aria-label').includes('فیلتر سیگنال‌ها') &&
      sheet.getAttribute('aria-hidden') === 'false');
  check('فوکوس پس از بازشدن داخل باتم‌شیت قرار می‌گیرد',
    surface.contains(w.document.activeElement));

  const nestedAction = w.document.createElement('button');
  nestedAction.textContent = 'اقدام داخل پنل';
  surface.appendChild(nestedAction);
  nestedAction.click();
  check('کلیک داخل باتم‌شیت، محرک مودال بعدی را ثبت می‌کند',
    w.__modalTrigger === nestedAction && w.__sheetTrigger === null);

  const focusables = [...surface.querySelectorAll('button, input, select, textarea, a[href], summary')]
    .filter(el => !el.disabled && el.type !== 'hidden');
  const first = focusables[0], last = focusables[focusables.length - 1];
  const key = (name, shift) => w.document.dispatchEvent(
    new w.KeyboardEvent('keydown', { key: name, shiftKey: !!shift, bubbles: true })
  );
  first.focus();
  key('Tab', true);
  check('Shift+Tab از ابتدای باتم‌شیت به آخرین کنترل برمی‌گردد', w.document.activeElement === last);
  last.focus();
  key('Tab');
  check('Tab از انتهای باتم‌شیت به اولین کنترل برمی‌گردد', w.document.activeElement === first);
  key('Escape');
  check('Escape باتم‌شیت را می‌بندد و از درخت دسترس‌پذیری پنهان می‌کند',
    !sheet.classList.contains('show') && sheet.getAttribute('aria-hidden') === 'true');
  check('پس از بستن، فوکوس به دکمه‌ی فراخوان فیلترها برمی‌گردد',
    w.document.activeElement === opener);
}

async function t15_form_progressive_disclosure() {
  console.log('\n=== ۱۵) فرم ثبت: فیلدهای اصلی باز، جزئیات زیر «جزئیات بیشتر» ===');
  let posted = null;
  const { w } = await createApp({ route: baseRoute({
    'POST /site/signals': (m, u, body) => { posted = body; return { json: { id: 77, bot_synced: true } }; } }) });
  await settle();
  w.Modals.openAddSignalModal();
  const det = w.document.querySelector('#modalBody details.form-more');
  check('بخش «جزئیات بیشتر» وجود دارد و به‌طور پیش‌فرض بسته است', !!det && det.open === false);
  const ca = w.document.getElementById('newCA');
  check('آدرس قرارداد بیرون از بخش بسته است (فیلد اصلی)', !!ca && !det.contains(ca));
  check('توضیحات و لینک داخل بخش «جزئیات» هستند', det.contains(w.document.getElementById('newNote')) && det.contains(w.document.getElementById('newBuyLink')));
  check('تعداد فیلدهای قابل‌دیدن قبل از باز شدن ≤ ۳ (نماد، شبکه، قرارداد)',
        [...w.document.querySelectorAll('#modalBody input, #modalBody select, #modalBody textarea')]
          .filter(e => e.type !== 'file' && e.type !== 'hidden' && !det.contains(e)).length <= 3);
  w.document.getElementById('newCoin').value = '$SIMPLE';
  await w.Modals.submitNewSignal(); await settle(5);
  check('ثبت فقط با نماد (بخش جزئیات بسته) کار می‌کند', posted && posted.coin === '$SIMPLE', JSON.stringify(posted).slice(0, 60));
}

function t16_escape_closes_modal() {
  console.log('\n=== ۱۶) کلید Esc مودال را می‌بندد ===');
  return createApp({ route: baseRoute() }).then(async ({ w }) => {
    await settle();
    w.Modals.openAddSignalModal();
    const ov = () => w.document.getElementById('modalOverlay');
    check('مودال باز است', ov().classList.contains('show'));
    w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape' }));
    check('Esc مودال را می‌بندد', !ov().classList.contains('show'));
  });
}

async function t17_nav_icons_are_svg() {
  console.log('\n=== ۱۷) آیکون‌های ناوبری SVG و پنهان از خوانش صفحه ===');
  const html = require('fs').readFileSync(require('path').join(ROOT, 'index.html'), 'utf8');
  const icons = (html.match(/<span class="nav-icon">[\s\S]*?<\/span>/g) || []);
  check('هر چهار آیکون ناوبری SVG هستند', icons.length === 4 && icons.every(i => i.includes('<svg')), String(icons.length));
  check('SVG ها aria-hidden دارند (برچسب متنی کافی است)', icons.every(i => i.includes('aria-hidden="true"')));
  check('ایموجی در آیکون ناوبری باقی نمانده', !icons.some(i => /[\u{1F300}-\u{1FAFF}]/u.test(i)));
}

function t18_contrast_wcag_aa() {
  console.log('\n=== ۱۸) کنتراست متن (WCAG AA ≥ ۴.۵) روی پس‌زمینه‌های واقعی ===');
  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const root = (css.match(/:root\s*\{([^}]*)\}/) || ['', ''])[1];
  const v = (name) => (root.match(new RegExp(name + ':\\s*(#[0-9a-fA-F]{6})')) || [])[1];
  const lin = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  const L = (hx) => { const n = parseInt(hx.slice(1), 16); return 0.2126 * lin(n >> 16) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255); };
  const R = (a, b) => { const x = L(a), y = L(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bgs = [v('--bg-surface'), v('--bg')];
  for (const name of ['--text', '--text-muted', '--text-dim']) {
    const fg = v(name);
    const worst = Math.min(...bgs.map(b => R(fg, b)));
    check(`${name} روی پس‌زمینه ≥ ۴.۵`, fg && worst >= 4.5, fg ? worst.toFixed(2) : 'یافت نشد');
  }
}

function t19_dialog_semantics() {
  console.log('\n=== ۱۹) معنای دیالوگ و برچسب دکمه‌ی بستن ===');
  const html = require('fs').readFileSync(require('path').join(ROOT, 'index.html'), 'utf8');
  check('مودال role=dialog و aria-modal دارد', /class="modal-box"[^>]*role="dialog"[^>]*aria-modal="true"/.test(html));
  check('دکمه‌ی بستن برچسب قابل‌خواندن دارد', /aria-label="بستن"/.test(html));
}

async function t20_detail_title_ltr_and_delete_link() {
  console.log('\n=== ۲۰) جزئیات سیگنال: عنوان LTR، حذف به‌صورت لینک جدا ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  w.App.state.signals = [SIG];
  w.Views.openSignalDetails(SIG.id); await settle(5);
  const sheet = w.document.getElementById('sheetContent').innerHTML;
  check('عنوان نماد داخل span با dir=ltr است ($PEPE، نه PEPE$)', sheet.includes('<span dir="ltr">$PEPE</span>'));
  const del = w.document.querySelector('#sheetContent .btn-link-danger');
  check('حذف سیگنال به‌صورت btn-link-danger (لینک جدا) است', !!del && del.textContent.includes('حذف'));
  check('دکمه‌ی حذف دیگر هم‌ردیف دکمه‌ی اصلی نیست (کلاس btn-secondary ندارد)', !!del && !del.classList.contains('btn-secondary'));
}

async function t21_file_picker_persian() {
  console.log('\n=== ۲۱) انتخاب فایل: دکمه‌ی فارسی، ورودی بومی پنهان و کار می‌کند ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  w.Modals.openAddArticleModal(); await settle(5);
  const btn = w.document.querySelector('#modalBody .file-pick-btn');
  const inp = w.document.getElementById('articlePhotoInput');
  check('دکمه‌ی «انتخاب تصویر» فارسی ساخته شد', !!btn && btn.textContent.includes('انتخاب تصویر'));
  check('ورودی بومی فایل کلاس پنهان دارد', !!inp && inp.classList.contains('file-native-hidden'));
  let clicked = 0;
  inp.addEventListener('click', () => { clicked++; });
  btn.click();
  check('کلیک دکمه‌ی فارسی ورودی فایل را باز می‌کند', clicked === 1, String(clicked));
  check('ورودی فایل هنوز رویداد onchange دارد', inp.getAttribute('onchange') && inp.getAttribute('onchange').includes('handleImageUpload'));
}

async function t22_focus_trap() {
  console.log('\n=== ۲۲) تله‌ی فوکوس: Tab و Shift+Tab داخل مودال، عنصر دقیق ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  w.Modals.openAddSignalModal(); await settle(5);
  const box = w.document.querySelector('.modal-box');
  // ترتیب واقعی عناصر قابل‌فوکوس (همان منطق تله، بدون بخش‌های بسته)
  const focusables = [...box.querySelectorAll('button, input, select, textarea, summary')]
    .filter(el => !el.disabled && el.type !== 'hidden' && !el.classList.contains('file-native-hidden')
      && !(el.closest('details') && !el.closest('details').open && el.tagName !== 'SUMMARY'));
  const first = focusables[0], last = focusables[focusables.length - 1];
  const key = (k, shift) => w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: k, shiftKey: !!shift, bubbles: true }));
  last.focus();
  key('Tab');
  check('Tab از آخرین عنصر دقیقاً به اولین عنصر مودال می‌رود', w.document.activeElement === first,
        (w.document.activeElement && (w.document.activeElement.id || w.document.activeElement.className)) + ' ≠ ' + (first.id || first.className));
  first.focus();
  key('Tab', true);
  check('Shift+Tab از اولین عنصر دقیقاً به آخرین عنصر مودال می‌رود', w.document.activeElement === last,
        (w.document.activeElement && (w.document.activeElement.id || w.document.activeElement.className)) + ' ≠ ' + (last.id || last.className));
  w.document.activeElement.blur();
  key('Tab');
  check('فوکوس خارج از مودال (بعد از blur) با Tab به اولین عنصر داخل مودال برمی‌گردد', w.document.activeElement === first,
        String(w.document.activeElement && (w.document.activeElement.id || w.document.activeElement.tagName)));
}

function t23_touch_areas_and_css_contracts() {
  console.log('\n=== ۲۳) ناحیه‌ی لمسی چیپ‌ها و قراردادهای CSS ===');
  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  check('چیپ‌های کپی و پرونده هدف لمسی واقعی با حداقل ۴۴px دارند',
        /\.ca-chip,\s*\.caller-chip\s*\{[^}]*min-height:\s*44px/s.test(css));
  check('ورودی فایل بومی دیده نمی‌شود اما در DOM می‌ماند', /\.file-native-hidden\s*\{[^}]*opacity:\s*0/.test(css));
  check('چک‌باکس ارسال همگانی حداقل ۲۲px است', /width:22px;\s*height:22px/.test(require('fs').readFileSync(require('path').join(ROOT, 'static', 'js', 'modals.js'), 'utf8')));
}

async function t24_leaderboard_caller_rows() {
  console.log('\n=== ۲۴) لیدربورد: شکل واقعی پاسخ سرور (بدون امتیاز/برد ساختگی) ===');
  // همان کلیدهای get_top_callers در site/ratings.py: caller_telegram_id، caller_name، avg_rating، count، tier، tier_badge
  const LB = { callers: [
    { caller_telegram_id: 1, caller_name: 'Mehdi', avg_rating: 4.5, count: 12, tier: 'gold', tier_badge: '🥇' },
    { caller_telegram_id: 2, caller_name: 'Sara', avg_rating: 4.2, count: 9, tier: null, tier_badge: null } ], signal_givers: [] };
  const { w } = await createApp({ route: baseRoute({ 'GET /site/leaderboard': () => ({ json: LB }) }) });
  await settle();
  w.App.switchTab('leaderboard'); await settle(10);
  const txt = w.document.getElementById('leaderboardFeedList').textContent.replace(/\s+/g, ' ');
  check('سطح تعیین‌شده: نشان سرور و نام فارسی (🥇 طلایی)', txt.includes('🥇 طلایی'), txt.slice(0, 90));
  check('کالر بی‌سطح: هیچ سطح ساختگی («برنزی») نشان داده نمی‌شود', !txt.includes('برنزی'));
  check('امتیاز و برد ساختگی نمایش داده نمی‌شود (سرور این فیلدها را نمی‌فرستد)', !/امتیاز|برد/.test(txt));
  check('تعداد سیگنال‌ها نمایش داده می‌شود', txt.includes('12 کال ثبت‌شده'));
  const cap = w.document.getElementById('leaderboardCaption');
  check('توضیح رتبه‌بندی برای فهرست کالرها دیده می‌شود', !!cap && cap.style.display === 'block' && cap.textContent.includes('میانگین امتیاز'));
}

async function t25_profile_quota_and_role_text() {
  console.log('\n=== ۲۵) پروفایل: سهمیه‌ی ادمین «نامحدود»، نقش فارسی ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  const quota = w.document.getElementById('profileQuotaText').textContent;
  const role = w.document.getElementById('profileRoleText').textContent;
  check('سهمیه‌ی ادمین «نامحدود» است، نه «۰ از ۹۹۹»', quota.includes('نامحدود') && !quota.includes('999'), quota);
  check('نقش مدیر ارشد به فارسی است', role.includes('مدیر ارشد') && !role.includes('Super'), role);
}

async function t26_focus_returns_to_opener() {
  console.log('\n=== ۲۶) بستن مودال فوکوس را به فرستنده برمی‌گرداند ===');
  const { w } = await createApp({ route: baseRoute() });
  await settle();
  const opener = w.document.createElement('button');
  opener.textContent = 'باز کن';
  w.document.body.appendChild(opener);
  opener.addEventListener('click', () => w.Modals.openAddSignalModal());
  opener.focus();
  opener.click(); await settle(5);
  check('مودال باز شد', w.document.getElementById('modalOverlay').classList.contains('show'));
  // کاربر داخل مودال ضربه می‌زند: فوکوس از فرستنده به یک فیلد مودال می‌رود (رفتار واقعی موبایل)
  w.document.getElementById('newCoin').focus();
  check('فوکوس داخل مودال است (پیش‌شرط)', w.document.activeElement === w.document.getElementById('newCoin'));
  w.Modals.closeModal(); await settle(5);
  check('بعد از بستن، فوکوس به فرستنده برگشت', w.document.activeElement === opener,
        String(w.document.activeElement && (w.document.activeElement.textContent || w.document.activeElement.tagName)));
}

function t27_filled_accent_contrast_from_css() {
  console.log('\n=== ۲۷) کنتراست سفید روی رنگ تأکید پرشده (از خود فایل CSS) ===');
  const css = require('fs').readFileSync(require('path').join(ROOT, 'static', 'css', 'style.css'), 'utf8');
  const solid = (css.match(/--accent-solid:\s*(#[0-9a-fA-F]{6})/) || [])[1];
  check('متغیر --accent-solid تعریف شده', !!solid, String(solid));
  const lin = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  const L = (hx) => { const n = parseInt(hx.slice(1), 16); return 0.2126 * lin(n >> 16) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255); };
  const r = 1.05 / (L(solid) + 0.05);
  check('سفید روی --accent-solid ≥ ۴.۵ است (WCAG AA)', r >= 4.5, r.toFixed(2));
  check('دکمه‌ی اصلی، برچسب ادمین و شمارنده از رنگ پرشده استفاده می‌کنند',
        /\.btn-primary,\s*\.admin-chip,\s*\.count-badge\s*\{\s*background:\s*var\(--accent-solid\)/.test(css));
}

(async () => {
  const tests = [t1_boot_regression, t2_signals_network_error_shows_error_not_empty,
    t3_stale_data_kept_on_failure, t4_loading_state_before_first_load, t5_double_tap_creates_one_signal,
    t6_network_error_on_submit_is_shown, t7_double_tap_creates_one_article,
    t8_articles_network_error_not_shown_as_empty, t9_leaderboard_network_error_not_shown_as_empty,
    t10_viewport_allows_zoom, t11_inputs_16px_on_touch, t12_buttons_44px_touch_target, t13_fab_follows_tab_and_role, t14_card_redesign,
    t15_form_progressive_disclosure, t16_escape_closes_modal, t17_nav_icons_are_svg, t18_contrast_wcag_aa, t19_dialog_semantics,
    t20_detail_title_ltr_and_delete_link, t21_file_picker_persian, t22_focus_trap, t23_touch_areas_and_css_contracts,
    t24_leaderboard_caller_rows, t25_profile_quota_and_role_text, t26_focus_returns_to_opener, t27_filled_accent_contrast_from_css,
    t28_web_navigation_feature_controls, t29_superadmin_web_feature_manager,
    t30_superadmin_operations_dashboard, t31_bottom_sheet_accessibility, t32_navigation_current_page_semantics, t33_signal_card_actions_are_semantic, t34_mobile_signal_layout_contracts, t35_profile_entry_and_mobile_layout, t36_article_card_uses_phrasing_content, t37_search_accessibility_and_filtering, t38_dynamic_form_labels_are_associated];
  for (const t of tests) {
    try { await runTestWithTimeout(t); }
    catch (e) { fail++; console.log('  FAIL  (استثنا) ' + t.name + ': ' + (e.message || e)); }
  }
  console.log('Executed ' + tests.length + ' webapp DOM regression tests.');
  console.log('\n' + '='.repeat(60));
  console.log(`مجموع: ${pass + fail}  |  موفق: ${pass}  |  ناموفق: ${fail}`);
  console.log('='.repeat(60));
  process.exit(fail ? 1 : 0);
})();
