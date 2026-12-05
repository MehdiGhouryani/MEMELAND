/**
 * MemeLand Core Controller (v7.6.0 - Guaranteed Session Sync & Signals Feed)
 */

// ⚠️ فیکس مهم: قبلاً این فایل خودش یه sendRemoteLog جدا + دو تا error/
// unhandledrejection listener جداگانه داشت که رو نسخه‌ی index.html سوار
// می‌شدن (window.addEventListener اجازه می‌ده چندتا listener هم‌زمان باشن).
// نتیجه‌ش این بود که یه خطای واحد گاهی ۲ بار جدا لاگ می‌شد (یکی از اینجا،
// یکی از index.html) — دقیقاً همون الگوی «JSERR: Script error. @ :0» و
// «... @ app.js:0» تقریباً هم‌زمانی که تو لاگ‌های قبلی دیده شد. رشته‌ی
// "app.js" اونجا صرفاً fallback هاردکد همین هندلر بود وقتی filename واقعی
// در دسترس نبود، نه لزوماً محل واقعی خطا. الان همه‌چی از یه جا (index.html،
// با logEvent/sid یکسان) میاد — اینجا فقط از همون استفاده می‌کنیم.

// ⚠️ خط اثر انگشت بوت (نگاه کن به توضیح مشابه تو api.js).
try {
  if (window.logEvent) window.logEvent('BOOT', 'app.js', { build: window.__MH_BUILD || '?' });
} catch (e) {}

const App = {
  _initialized: false,

  state: {
    currentTab: 'signals',
    signalSubTab: 'active',
    searchQuery: '',
    session: null,
    featureControls: {},
    signalsLoaded: false,   // اولین پاسخ دریافت شد؟ (تا آن زمان: حالت بارگذاری، نه «خالی»)
    signalsError: false,    // آخرین بارگذاری شکست خورد؟ (داده‌ی قبلی حفظ می‌شود)
    signals: [],
    leaderboardType: 'callers',
    leaderboardData: { callers: [], signal_givers: [] },
    academyTab: 'strategies',
    strategies: [],
    articles: [],
    staffList: [],
    // ⚠️ فیچر جدید: فیلتر/سورت سیگنال‌ها (دکمه ⚙️ کنار جستجو). مقدار
    // پیش‌فرض «همه چیز، جدیدترین اول» — دقیقاً همون رفتار قبلی، تا کسی که
    // هیچ‌وقت فیلتر نمی‌زنه چیزی عوض نشه.
    signalFilters: { sort: 'newest', timeRange: 'all', channel: 'all', risk: 'all' }
  },

  haptic(type = 'light') {
    if (window.Telegram?.WebApp?.HapticFeedback) {
      if (type === 'selection') window.Telegram.WebApp.HapticFeedback.selectionChanged();
      else if (type === 'success' || type === 'error') window.Telegram.WebApp.HapticFeedback.notificationOccurred(type);
      else window.Telegram.WebApp.HapticFeedback.impactOccurred(type);
    } else if (window.TGBridge && typeof TGBridge.haptic === 'function') {
      TGBridge.haptic(type);
    }
  },

  // فیلتر انتخابی کاربر بین باز کردن‌های بعدی اپ باقی می‌مونه (دقیقاً مثل
  // اکثر اپ‌ها/سایت‌ها — مثلاً همون رفتار فیلتر تو اپ‌های فروشگاهی) تا هربار
  // مجبور نشه از اول تنظیم کنه.
  loadSignalFilters() {
    try {
      const raw = localStorage.getItem('mh_signal_filters');
      if (raw) {
        const saved = JSON.parse(raw);
        this.state.signalFilters = Object.assign({}, this.state.signalFilters, saved);
      }
    } catch (e) { /* دیتای خراب تو localStorage نباید کل اپ رو بترکونه */ }
  },

  saveSignalFilters() {
    try {
      localStorage.setItem('mh_signal_filters', JSON.stringify(this.state.signalFilters));
    } catch (e) {}
  },

  isSignalFiltersDefault() {
    const f = this.state.signalFilters;
    return f.sort === 'newest' && f.timeRange === 'all' && f.channel === 'all' && f.risk === 'all';
  },

  // ⚠️ فیکس: بعد از تبدیل ۳ فیلتر به چیپ‌های همیشه-نمایان (که خودشون مقدار
  // فعلی‌شون رو نشون می‌دن)، فقط سطح ریسک پشت آیکونه — پس نقطه‌ی فعال باید
  // فقط همینو نشون بده، نه هر ۴ تا رو (وگرنه با انتخاب یه کانال خاص، نقطه
  // رو آیکون ریسک روشن می‌شد که گمراه‌کننده‌ست).
  updateFilterActiveDot() {
    const filters = this.state.signalFilters || {};
    const activeCount = [
      filters.sort !== 'newest',
      filters.timeRange !== 'all',
      filters.channel !== 'all',
      filters.risk !== 'all'
    ].filter(Boolean).length;
    const count = document.getElementById('filterActiveDot');
    const trigger = document.getElementById('riskFilterBtn');

    if (count) {
      count.textContent = activeCount.toLocaleString('fa-IR');
      count.hidden = activeCount === 0;
      count.style.display = activeCount === 0 ? 'none' : 'inline-flex';
    }
    if (trigger) {
      trigger.setAttribute('aria-label', activeCount
        ? activeCount.toLocaleString('fa-IR') + ' فیلتر فعال'
        : 'فیلترهای سیگنال');
    }
  },

  // یه خط واحد که وضعیت لود همه‌ی ماژول‌ها رو نشون می‌ده. اگه هر کدوم ۰
  // بود یعنی یا فایلش لود نشده (دیپلوی/کش) یا موقع parse خطا داده —
  // و نه یه باگ منطقی داخل اپ.
  logModuleHealth() {
    const mods = ['API', 'Views', 'Modals', 'TGBridge', 'Dossier', 'PullRefresh', 'AvatarRenderer'];
    const kv = { build: window.__MH_BUILD };
    let missing = 0;
    mods.forEach(m => { const ok = Boolean(window[m]); kv[m] = ok ? 1 : 0; if (!ok) missing++; });
    kv.tgSdk = window.Telegram?.WebApp ? 1 : 0;
    kv.initLen = (window.Telegram?.WebApp?.initData || '').length;
    if (window.MHLog) {
      missing ? MHLog.error('BOOT', 'modules', kv) : MHLog.info('BOOT', 'modules', kv);
    }
  },

  // ══════════════════════════════════════════════════════════════════════
  // لینک مستقیم از اعلان‌های بات: SITE_URL/?open=signal_123  یا  ?open=article_9
  // ⚠️ قبلاً هیچ مسیریابی نبود (سرور start_param را برمی‌گرداند ولی هیچ JS ای
  // نمی‌خواند). ورودی عمداً با regex سخت‌گیرانه اعتبارسنجی می‌شود (فقط
  // signal|article + عدد)، و پارامتر بعد از خواندن پاک می‌شود تا refresh دوباره
  // پنجره را باز نکند. هر مورد ناموفق (سیگنال در فید نیست، مقاله حذف شده) بی‌صدا
  // رد می‌شود — اپ باید همیشه عادی بالا بیاید.
  // ══════════════════════════════════════════════════════════════════════
  async handleDeepLink() {
    try {
      const open = new URLSearchParams(window.location.search || '').get('open');
      if (!open) return false;
      try { window.history.replaceState(null, '', window.location.pathname + (window.location.hash || '')); } catch (e) {}
      const m = /^(signal|article)_(\d{1,12})$/.exec(open);
      if (!m) {
        if (window.MHLog) MHLog.warn('DEEPLINK', 'invalid', { open: String(open).slice(0, 40) });
        return false;
      }
      const id = Number(m[2]);
      if (m[1] === 'signal') {
        if (!(this.state.signals || []).some(s => s.id === id)) {
          if (window.MHLog) MHLog.info('DEEPLINK', 'signalNotInFeed', { id });
          return false;
        }
        window.Views.openSignalDetails(id);
      } else {
        if (!(this.state.articles || []).length) {
          try { this.state.articles = (await window.API.getContent('articles')) || []; } catch (e) { this.state.articles = []; }
        }
        if (!this.state.articles.some(a => Number(a.id) === id)) {
          if (window.MHLog) MHLog.info('DEEPLINK', 'articleNotFound', { id });
          return false;
        }
        window.Views.openArticleReader(id);
      }
      if (window.MHLog) MHLog.info('DEEPLINK', 'opened', { kind: m[1], id });
      return true;
    } catch (e) {
      if (window.MHLog) MHLog.error('DEEPLINK', 'err', { msg: e.message || String(e) });
      return false;
    }
  },

  async init() {
    if (this._initialized) return;
    this._initialized = true;

    this.loadSignalFilters();

    // ⚠️ به‌جای چند خط guardFail پراکنده (که قبلاً باید کنار هم می‌ذاشتی‌شون
    // تا بفهمی چی لود نشده)، یه خط واحد: دقیقاً می‌گه کدوم ماژول‌ها روی
    // window نشستن. اگه همه ۱ باشن، مشکل از لود ماژول‌ها نیست.
    this.logModuleHealth();

    if (window.TGBridge && typeof TGBridge.init === 'function') {
      TGBridge.init();
    }
    this.startSplashTicker();

    // ⚠️ فیکس: قبلاً splashStartedAt/MIN_SPLASH_MS وجود نداشت — به محض
    // تموم‌شدن try (که می‌تونه خیلی سریع باشه، مثلاً ۳۰۰ میلی‌ثانیه)، فقط
    // ۱۵۰ میلی‌ثانیه صبر می‌کرد و اسپلش رو مخفی می‌کرد. safetyTimer در واقع
    // فقط یه سقفِ حداکثر انتظار بود (برای وقتی چیزی گیر می‌کنه)، نه تضمین
    // حداقل نمایش. الان اسپلش حداقل ۲ ثانیه (خواسته‌ی شما) نمایش داده می‌شه.
    const MIN_SPLASH_MS = 2000;
    const splashStartedAt = Date.now();
    const safetyTimer = setTimeout(() => this.hideSplash(), 8000);

    try {
      let session = null;
      try {
        if (window.API && typeof API.authenticateWebApp === 'function') {
          session = await API.authenticateWebApp();
        }
        if (!session && window.API && typeof API.getSession === 'function') {
          session = await API.getSession();
        }
      } catch (e) {
        window.logEvent('APP', 'authNotice', { err: e.message || e });
      }
      this.state.session = session;
      await this.loadFeatureControls();

      // حالت بارگذاری قبل از شروع درخواست: تا پاسخ، لیست «در حال بارگذاری» است (نه خالیِ بی‌نشانه)
      if (window.Views && typeof Views.renderSignalsList === 'function') Views.renderSignalsList();
      if (this.isFeatureEnabled('web.nav.signals')) {
        await this.loadSignals();
      } else {
        this.state.signalsLoaded = true;
        this.state.signalsError = false;
        this.state.signals = [];
      }
      this.updateUserInterface();

      if (window.Views) {
        if (typeof Views.syncFilterChipsUI === 'function') {
          Views.syncFilterChipsUI();
        }
        if (typeof Views.renderSignalsList === 'function') {
          Views.renderSignalsList();
        } else if (typeof Views.renderCurrent === 'function') {
          Views.renderCurrent();
        }
      }

      if (window.Views) await this.handleDeepLink();

      const tgUid = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
      const isAdm = Boolean(session?.is_admin || session?.is_super_admin);
      // ⚠️ verified: آیا سشن از initData امضاشده اومده یا فقط از آیدی خام
      // تلگرام. این تنها چیزیه که توضیح می‌ده «چرا ادمین نیستم» — اگه
      // verified=0 باشه، سرور عمداً دسترسی ادمین نمی‌ده (چون هویت اثبات
      // نشده)، و مشکل از لیست ادمین‌ها نیست.
      window.logEvent('APP', 'ready', {
        sessUid: session?.telegram_id || 'none',
        tgUid: tgUid || 'none',
        adm: isAdm,
        verified: session ? (session.unverified ? 0 : 1) : 'none',
        role: session?.role || 'none',
        sigCount: this.state.signals.length
      });

      if (window.PullRefresh && typeof PullRefresh.init === 'function') {
        PullRefresh.init('#tab-signals', async (isSilent) => {
          await App.loadSignals();
          if (window.Views && typeof Views.renderSignalsList === 'function') {
            Views.renderSignalsList();
          }
          if (!isSilent && window.API && typeof API.getSession === 'function') {
            const fresh = await API.getSession();
            if (fresh) {
              App.state.session = fresh;
              App.updateUserInterface();
            }
          }
        });
      }
    } catch (err) {
      window.logEvent('APP', 'initErr', { err: err.message || err, stack: (err.stack || '').slice(0, 300) });
    } finally {
      clearTimeout(safetyTimer);
      const elapsed = Date.now() - splashStartedAt;
      const remaining = Math.max(0, MIN_SPLASH_MS - elapsed);
      setTimeout(() => this.hideSplash(), remaining + 150);
    }
  },

  startSplashTicker() {
    const statusEl = document.getElementById('splashStatusText');
    if (!statusEl) return;
    const steps = ['در حال همگام‌سازی شبکه آلفا...', 'اسکن پامپ‌های دکس...', 'دریافت وضعیت سهمیه...'];
    let idx = 0;
    this._splashInterval = setInterval(() => {
      idx = (idx + 1) % steps.length;
      statusEl.textContent = steps[idx];
    }, 600);
  },

  hideSplash() {
    if (this._splashInterval) clearInterval(this._splashInterval);
    const splash = document.getElementById('splashScreen');
    if (splash) {
      splash.classList.add('fade-out');
      setTimeout(() => { splash.style.display = 'none'; }, 350);
    }
  },

  updateUserInterface() {
    const s = this.state.session;
    const headerName = document.getElementById('headerUserName');
    const headerAdmin = document.getElementById('headerAdminBadge');
    const profileName = document.getElementById('profileFullName');
    const profileUser = document.getElementById('profileUsername');
    const profileId = document.getElementById('profileTelegramId');
    const profileRole = document.getElementById('profileRoleText');
    const profileQuota = document.getElementById('profileQuotaText');
    const adminSec = document.getElementById('adminPanelSection');
    const adminFab = document.getElementById('adminFabBtn');
    const avatarFrame = document.getElementById('profileAvatarFrame');
    const avatarContainer = document.getElementById('avatarSvgContainer');
    const avatarMiniBadge = document.getElementById('avatarMiniBadge');

    const tgUser = window.Telegram?.WebApp?.initDataUnsafe?.user;
    const tid = s ? (s.telegram_id || s.user?.id || tgUser?.id) : tgUser?.id;
    const displayName = s?.display_name || s?.user?.first_name || s?.first_name || tgUser?.first_name || 'کاربر تلگرام';
    const username = s?.username || s?.user?.username || tgUser?.username || null;
    const quota = s?.quota || null;
    const photoUrl = s?.photo_url || s?.user?.photo_url || tgUser?.photo_url || null;

    const isSuper = Boolean(s?.is_super_admin === true || quota?.is_super_admin === true);
    const isAdmin = Boolean(isSuper || s?.is_admin === true || quota?.is_admin === true || s?.role === 'admin');
    // U3/S4: ثبت سیگنال از وب فقط برای کسانی که سرور اجازه داده (ادمین، VIP Helper، Guardian/Alpha/OG)
    const canPublish = Boolean(isAdmin || s?.can_publish === true);

    let roleKey = 'rookie';
    if (isSuper) {
      roleKey = 'super_admin';
    } else if (quota?.role_key && quota.role_key !== 'rookie') {
      roleKey = quota.role_key;
    } else if (s?.role && s.role !== 'member') {
      roleKey = s.role;
    } else if (isAdmin) {
      roleKey = 'admin';
    }

    if (avatarContainer) {
      if (photoUrl) {
        avatarContainer.innerHTML = `<img src="${escapeHtml(photoUrl)}" alt="${escapeHtml(displayName)}" style="width:100%; height:100%; object-fit:cover; border-radius:50%; display:block;" onerror="this.outerHTML=window.AvatarRenderer ? AvatarRenderer.getAvatarSvg('${roleKey}') : ''">`;
      } else if (window.AvatarRenderer) {
        avatarContainer.innerHTML = AvatarRenderer.getAvatarSvg(roleKey);
      }
    }

    if (avatarMiniBadge && window.AvatarRenderer) {
      avatarMiniBadge.textContent = AvatarRenderer.getRoleMiniBadge(roleKey);
    }
    if (avatarFrame) {
      avatarFrame.className = `avatar-frame theme-${roleKey}`;
    }

    if (headerName) headerName.textContent = displayName;
    if (profileName) profileName.textContent = displayName;
    if (profileUser) profileUser.textContent = username ? `@${username.replace('@', '')}` : '—';
    if (profileId) profileId.textContent = tid ? String(tid) : '—';
    
    const displayRole = isSuper ? '👑 مدیر ارشد' : (isAdmin ? '💎 مدیر سیستم' : (quota?.display_role || 'عضو رسمی'));
    if (profileRole) profileRole.textContent = displayRole;
    if (profileQuota) {
      const consumed = quota?.signals_today || 0;
      const total = isAdmin ? 999 : (quota?.daily_limit || 5);
      // ۹۹۹ مقدار نگهبان برای ادمین‌ها (بدون سقف) است؛ به‌جای «۰ از ۹۹۹» نامحدود نشان داده می‌شود
      profileQuota.textContent = !canPublish ? 'ثبت از ربات' : (total >= 999 ? `نامحدود · ${consumed} امروز` : `${consumed} از ${total} مصرف شده`);
    }

    if (headerAdmin) headerAdmin.style.display = isAdmin ? 'inline-block' : 'none';
    if (adminSec) adminSec.style.display = isAdmin ? 'block' : 'none';
    const botBtn = document.getElementById('profileBotBtn');
    if (botBtn) {
      const bot = String(s?.bot_username || '').replace(/^@/, '');
      botBtn.style.display = (!canPublish && bot) ? 'inline-block' : 'none';
      botBtn.onclick = () => { if (bot && window.TGBridge) TGBridge.openLink(`https://t.me/${bot}`); };
    }
    this.syncFab(canPublish);
  },

  // دکمه‌ی شناور «+» فقط برای ثبت سیگنال است: فقط روی تب سیگنال و فقط برای ادمین.
  // قبلاً روی تب مقالات هم نشان داده می‌شد و فرم «سیگنال» را باز می‌کرد.
  syncFab(isAdmin) {
    const fab = document.getElementById('adminFabBtn');
    if (!fab) return;
    const adm = typeof isAdmin === 'boolean'
      ? isAdmin
      : Boolean(this.state.session?.can_publish === true || this.state.session?.is_admin || this.state.session?.is_super_admin);
    fab.style.display = (adm && this.state.currentTab === 'signals') ? 'flex' : 'none';
  },

  async loadFeatureControls() {
    try {
      if (!window.API || typeof API.getPublicFeatureControls !== 'function') {
        this.state.featureControls = {};
        return false;
      }
      const snapshot = await API.getPublicFeatureControls();
      if (!snapshot || !snapshot.features || typeof snapshot.features !== 'object') {
        this.state.featureControls = {};
        this.applyFeatureControls();
        return false;
      }
      this.state.featureControls = snapshot.features;
      this.applyFeatureControls();
      return true;
    } catch (e) {
      if (window.MHLog) MHLog.warn('FEATURES', 'navigationLoadFailed', { err: e.message || e });
      this.state.featureControls = {};
      this.applyFeatureControls();
      return false;
    }
  },

  isFeatureEnabled(featureKey) {
    const control = this.state.featureControls?.[featureKey];
    return !control || control.enabled !== false;
  },

  isFeatureAvailable(featureKey) {
    const control = this.state.featureControls?.[featureKey];
    return !control || (control.visible !== false && control.enabled !== false);
  },

  applyFeatureControls() {
    const tabs = ['signals', 'leaderboard', 'academy', 'profile'];
    const available = [];
    tabs.forEach((tabName) => {
      const key = `web.nav.${tabName}`;
      const control = this.state.featureControls?.[key] || {};
      const button = document.querySelector(`.bottom-nav .nav-btn[data-tab-name="${tabName}"]`);
      if (button) {
        const visible = control.visible !== false;
        const enabled = control.enabled !== false;
        button.hidden = !visible;
        button.disabled = !enabled;
        button.setAttribute('aria-disabled', enabled ? 'false' : 'true');
        button.classList.toggle('nav-btn-disabled', !enabled);
      }
      if (control.visible !== false && control.enabled !== false) available.push(tabName);
    });

    // A settings change can invalidate the currently selected tab. Move the
    // user to the first safe destination rather than leaving a dead view open.
    if (available.length && !available.includes(this.state.currentTab)) {
      this.switchTab(available[0]);
    }
  },

  switchTab(tabName) {
    const control = this.state.featureControls?.[`web.nav.${tabName}`];
    if (control && (control.visible === false || control.enabled === false)) {
      this.haptic('error');
      if (window.logEvent) {
        window.logEvent('FEATURES', 'blockedTabSwitch', {
          tab: tabName, visible: control.visible !== false, enabled: control.enabled !== false
        });
      }
      return false;
    }
    this.haptic('selection');
    this.state.currentTab = tabName;
    this.syncFab();

    if (window.Views && typeof Views.closeBottomSheet === 'function') {
      Views.closeBottomSheet({ restoreFocus: false });
    }

    document.querySelectorAll('.tab-view').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.bottom-nav .nav-btn').forEach(el => {
      el.classList.remove('active');
      el.removeAttribute('aria-current');
    });

    const activeView = document.getElementById(`tab-${tabName}`);
    if (activeView) activeView.classList.add('active');

    const navBtn = document.querySelector(`.bottom-nav .nav-btn[data-tab-name="${tabName}"]`);
    if (navBtn) {
      navBtn.classList.add('active');
      navBtn.setAttribute('aria-current', 'page');
      navBtn.focus();
    }

    if (window.TGBridge) TGBridge.syncBackButton(tabName !== 'signals');
    if (window.Views && typeof Views.renderCurrent === 'function') {
      Views.renderCurrent();
    }
    return true;
  },

  setSignalSubTab(subTab) {
    this.haptic('selection');
    this.state.signalSubTab = subTab;
    document.getElementById('subTabActive')?.classList.toggle('active', subTab === 'active');
    document.getElementById('subTabClosed')?.classList.toggle('active', subTab === 'closed');
    if (window.Views && typeof Views.renderSignalsList === 'function') {
      Views.renderSignalsList();
    }
  },

  onSearchInput(val) {
    this.state.searchQuery = (val || '').trim().toLowerCase();
    if (window.Views && typeof Views.renderSignalsList === 'function') {
      Views.renderSignalsList();
    }
  },

  clearSignalSearch() {
    const input = document.getElementById('tokenSearchInput');
    if (input) input.value = '';
    this.onSearchInput('');
  },

  async loadSignals() {
    try {
      // ⚠️ فیکس صداقت لاگ: قبلاً اگه این شرط رد می‌شد (API لود نشده)، هیچ
      // خطایی ثبت نمی‌شد و در ادامه `loadSignalsOK total=0` لاگ می‌شد —
      // یعنی لاگ می‌گفت «موفق، صفر تا سیگنال» در حالی که اصلاً درخواستی
      // زده نشده بود. همین یه خط، چند دور دیباگ رو به بیراهه برد.
      if (!window.API || typeof API.getSignals !== 'function') {
        if (window.MHLog) MHLog.error('APP', 'loadSignalsSkipped', { reason: 'API missing' });
        this.state.signalsError = true;
        this.state.signalsLoaded = true;
        return;
      }

      const res = await API.getSignals();
      if (res === null) {
        // ⚠️ خطای شبکه/سرور: داده‌ی قبلی را نگه می‌داریم و خطا را نشان می‌دهیم.
        // قبلاً لیست را خالی می‌کرد و کاربر «سیگنالی نیست» می‌دید.
        this.state.signalsError = true;
        this.state.signalsLoaded = true;
        if (window.MHLog) MHLog.error('APP', 'loadSignalsFail', { kept: (this.state.signals || []).length });
        // شمارنده‌ی کال‌های باز: اگر داده‌ای نداریم «صفر» گمراه‌کننده است؛ «—» یعنی نامشخص
        if (!(this.state.signals || []).length) {
          const cb = document.getElementById('activeCountBadge');
          if (cb) cb.textContent = '—';
        }
        return;
      }
      this.state.signalsError = false;
      this.state.signalsLoaded = true;
      this.state.signals = Array.isArray(res) ? res : (res?.items || res?.signals || res?.feed || []);
      
      const openCount = (this.state.signals || []).filter(s => {
        const st = String(s.outcome_status || s.status || 'open').toLowerCase();
        return st === 'open' || st === 'active';
      }).length;

      const countBadge = document.getElementById('activeCountBadge');
      if (countBadge) countBadge.textContent = openCount;

      // ⚠️ throttled: این تابع با هر pull-refresh دوباره صدا زده می‌شه؛
      // بدون throttle همون ۱۴ بار تو ۴۰ ثانیه‌ای بود که لاگ‌های مهم‌تر رو
      // له می‌کرد.
      if (window.logEventThrottled) {
        window.logEventThrottled('APP', 'loadSignalsOK', { total: this.state.signals.length, open: openCount }, 30000);
      }
    } catch (e) {
      if (window.logEvent) window.logEvent('APP', 'loadSignalsErr', { err: e.message || e });
      this.state.signalsError = true;
      this.state.signalsLoaded = true;
    }
  }
};

/* ══════════════════════════════════════════════════════════════════════
 * 🚨 فیکس ریشه‌ای: `const App = {...}` هیچ‌وقت `window.App` نمی‌ساخت.
 *   TGBridge.init() (دکمه‌ی بازگشت) و چند جای دیگه `window.App` رو چک
 *   می‌کردن و همیشه رد می‌شدن. این خط باید *قبل از* App.init() باشه.
 * ══════════════════════════════════════════════════════════════════════ */
window.App = App;

// نگه‌داشتن دکمه‌ی فراخوان برای بازگرداندن فوکوس پس از بستن لایه‌ی بازشو.
document.addEventListener('click', (e) => {
  const ov = document.getElementById('modalOverlay');
  if (ov && ov.classList.contains('show')) return;
  const t = e.target && e.target.closest ? e.target.closest('button, a, [onclick]') : null;
  if (!t) return;
  window.__modalTrigger = t;
  const sheet = document.getElementById('bottomSheet');
  if (sheet && sheet.classList.contains('show') && sheet.contains(t)) return;
  window.__sheetTrigger = t;
}, true);

document.addEventListener('keydown', (e) => {
  const ov = document.getElementById('modalOverlay');
  const modalOpen = Boolean(ov && ov.classList.contains('show'));
  if (modalOpen && window.Modals) {
    if (e.key === 'Escape') { window.Modals.closeModal(); return; }
    if (e.key !== 'Tab') return;
    const box = ov.querySelector('.modal-box');
    if (!box) return;
    const focusables = [...box.querySelectorAll('button, input, select, textarea, a[href], summary')]
      .filter(el => !el.disabled && el.type !== 'hidden' && !el.classList.contains('file-native-hidden')
        && !(el.closest('details') && !el.closest('details').open && el.tagName !== 'SUMMARY'));
    if (!focusables.length) return;
    const first = focusables[0], last = focusables[focusables.length - 1];
    const active = document.activeElement;
    const inside = box.contains(active);
    if (e.shiftKey && (active === first || !inside)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (active === last || !inside)) { e.preventDefault(); first.focus(); }
    return;
  }

  const sheet = document.getElementById('bottomSheet');
  if (!sheet || !sheet.classList.contains('show') || !window.Views) return;
  if (e.key === 'Escape') { window.Views.closeBottomSheet(); return; }
  if (e.key !== 'Tab') return;
  const surface = sheet.querySelector('.sheet-surface');
  if (!surface) return;
  const focusables = [...surface.querySelectorAll(
    'button, input, select, textarea, a[href], summary, [tabindex]:not([tabindex="-1"])'
  )].filter(el => !el.disabled && el.type !== 'hidden' &&
    !el.classList.contains('file-native-hidden') &&
    !(el.closest('details') && !el.closest('details').open && el.tagName !== 'SUMMARY'));
  if (!focusables.length) {
    e.preventDefault();
    surface.focus();
    return;
  }
  const first = focusables[0], last = focusables[focusables.length - 1];
  const active = document.activeElement;
  const inside = surface.contains(active);
  if (e.shiftKey && (active === first || !inside)) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && (active === last || !inside)) { e.preventDefault(); first.focus(); }
});

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => App.init());
} else {
  App.init();
}