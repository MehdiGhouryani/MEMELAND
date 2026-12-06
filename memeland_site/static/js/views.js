/**
 * MemeLand Views & Feed Renderer (v7.6.0 - Direct Feed Render & Reader Mode)
 */

// ⚠️ خط اثر انگشت بوت (نگاه کن به توضیح مشابه تو api.js).
try {
  if (window.logEvent) window.logEvent('BOOT', 'views.js loaded', { build: window.__MH_BUILD || '?' });
} catch (e) {}

const Views = {
  renderCurrent() {
    if (App.state.currentTab === 'signals') {
      this.renderSignalsList();
    } else if (App.state.currentTab === 'leaderboard') {
      this.renderLeaderboard();
    } else if (App.state.currentTab === 'academy') {
      this.renderAcademy();
    }
  },

  haptic(type = 'light') {
    if (window.Telegram?.WebApp?.HapticFeedback) {
      if (type === 'selection') {
        window.Telegram.WebApp.HapticFeedback.selectionChanged();
      } else if (type === 'success' || type === 'error' || type === 'warning') {
        window.Telegram.WebApp.HapticFeedback.notificationOccurred(type);
      } else {
        window.Telegram.WebApp.HapticFeedback.impactOccurred(type);
      }
    } else if (window.TGBridge) {
      TGBridge.haptic(type);
    }
  },

  // ================= تب سیگنال‌ها =================

  // ⚠️ فیچر جدید (فیلتر ⚙️): بازه‌های ثابت به‌صورت پنجره‌ی متحرک (rolling)
  // حساب می‌شن (مثلاً «این هفته» یعنی ۷ روز گذشته، نه از شنبه‌ی تقویمی) —
  // ساده‌تره و از پیچیدگی مرزهای منطقه‌زمانی جلوگیری می‌کنه.
  // ⚠️ فرمت‌کننده‌های ردیابی قیمت (PRICE_TRACKING_DESIGN.md). جدا از بقیه‌ی
  // پروژه چون قیمت میم‌کوینی معمولاً خیلی کوچیکه (مثلاً $0.00004120) — یه
  // toFixed(2) ساده همه‌شون رو صفر نشون می‌ده.
  fmtTokenPrice(p) {
    if (p == null || isNaN(p)) return '—';
    const num = Number(p);
    if (num === 0) return '$0';
    if (num >= 1) return '$' + num.toFixed(2);
    // اعداد زیر ۱ دلار: تا ۸ رقم اعشار، ولی صفرهای اضافه‌ی انتهایی حذف بشن.
    let s = num.toFixed(8).replace(/0+$/, '').replace(/\.$/, '');
    return '$' + s;
  },

  formatRelativeTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const diffMs = Date.now() - d.getTime();
    if (diffMs < 0) return 'همین الان';
    const min = Math.floor(diffMs / 60000);
    if (min < 1) return 'همین الان';
    if (min < 60) return `${min} دقیقه پیش`;
    const hr = Math.floor(min / 60);
    if (hr < 24) return `${hr} ساعت پیش`;
    const day = Math.floor(hr / 24);
    return `${day} روز پیش`;
  },

  _isWithinTimeRange(createdAt, range) {
    if (range === 'all' || !createdAt) return true;
    const created = new Date(createdAt);
    if (isNaN(created.getTime())) return true; // تاریخ خراب/نامعتبر رو فیلتر نکن، نشونش بده
    const diffMs = Date.now() - created.getTime();
    const dayMs = 24 * 60 * 60 * 1000;
    if (range === 'today') return diffMs <= dayMs;
    if (range === 'week') return diffMs <= 7 * dayMs;
    if (range === 'month') return diffMs <= 30 * dayMs;
    return true;
  },

  // تلاش مجدد بارگذاری سیگنال‌ها (از بنر خطا)
  async retrySignals() {
    await App.loadSignals();
    Views.renderSignalsList();
  },

  // کارت خطا با دکمه‌ی تلاش مجدد. retryExpr یک عبارت JS ثابت از کد ماست (نه ورودی کاربر).
  errorBlock(message, retryExpr) {
    return `<div role="alert" style="text-align:center; padding:28px 16px; color:var(--text-muted); font-size:12px;">
      <div style="font-size:24px; margin-bottom:8px; opacity:0.7;">📡</div>
      <div style="margin-bottom:12px; line-height:1.7;">${escapeHtml(message)}</div>
      <button class="btn btn-secondary" style="width:auto; padding:8px 16px;" onclick="${retryExpr}">تلاش مجدد</button>
    </div>`;
  },

  vipLockNotice(signal, compact = false) {
    const supportUrl = escapeHtml(signal?.support_url || App.state.session?.support_url || '');
    const channel = escapeHtml((signal?.channel || 'سیگنال').toString().toUpperCase());
    const spacing = compact ? 'padding:12px;' : 'padding:20px 14px;';
    return `
      <div style="${spacing} text-align:center;">
        <div style="display:flex; justify-content:center; align-items:center; gap:8px; margin-bottom:10px;">
          <span style="font-size:21px;" aria-hidden="true">🔒</span>
          <span class="badge-vip">VIP</span>
          <span class="badge-chain">${channel}</span>
        </div>
        <div style="font-size:12px; font-weight:700; color:var(--text); line-height:1.8; margin-bottom:10px;">
          این بخش مخصوص اعضای VIP است. برای عضویت با پشتیبانی در ارتباط باش.
        </div>
        <button class="btn btn-secondary" style="width:auto; min-height:38px; padding:7px 14px;"
          data-support-url="${supportUrl}" onclick="event.stopPropagation(); Views.openVipSupport(this)">💬 پشتیبانی</button>
      </div>`;
  },

  openVipSupport(button) {
    const url = button?.dataset?.supportUrl || App.state.session?.support_url || '';
    if (!url) {
      if (window.TGBridge) TGBridge.showAlert('لینک پشتیبانی تنظیم نشده است.');
      return;
    }
    if (window.TGBridge) TGBridge.openLink(url);
    else window.open(url, '_blank', 'noopener,noreferrer');
  },

  renderSignalsList() {
    const listEl = document.getElementById('signalsFeedList');
    if (!listEl) return;
    if (window.App && typeof App.updateFilterActiveDot === 'function') App.updateFilterActiveDot();

    const isClosed = App.state.signalSubTab === 'closed';
    const allSignals = App.state.signals || [];
    // حالت‌های بارگذاری/خطا: «خالی» فقط وقتی نشان داده می‌شود که پاسخ واقعاً آمده باشد.
    if (!App.state.signalsLoaded) {
      listEl.innerHTML = '<div style="text-align:center; padding:32px; color:var(--text-muted); font-size:12px;">در حال بارگذاری سیگنال‌ها…</div>';
      return;
    }
    if (App.state.signalsError && allSignals.length === 0) {
      listEl.innerHTML = Views.errorBlock('اتصال به سرور برقرار نشد.', 'Views.retrySignals()');
      return;
    }
    const staleBanner = App.state.signalsError
      ? '<div role="status" style="display:flex; align-items:center; justify-content:space-between; gap:10px; background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.3); border-radius:var(--radius-sm); padding:9px 12px; margin-bottom:10px; font-size:11.5px;">'
        + '<span style="color:var(--text-muted);">⚠️ اتصال برقرار نشد؛ داده‌ها ممکن است قدیمی باشند.</span>'
        + '<button class="btn btn-secondary" style="width:auto; padding:6px 10px; font-size:10.5px;" onclick="Views.retrySignals()">تلاش مجدد</button></div>'
      : '';
    const f = App.state.signalFilters || { sort: 'newest', timeRange: 'all', channel: 'all', risk: 'all' };

    // ⚠️ شمارش دلیلِ حذف. چرا لازم شد: تو لاگ سرور خطی مثل
    //   [VIEW] render tab=active total=8 filtered=2
    // دیده شد — یعنی ۶ سیگنال جایی حذف شدن، ولی هیچ راهی نبود بفهمیم کدوم
    // فیلتر مقصره. با شمارنده‌ی جدا برای هر شرط، همون یه خط لاگ جواب رو
    // مستقیم می‌ده به‌جای اینکه فقط بگه «چیزی نیست».
    const drop = { status: 0, search: 0, time: 0, channel: 0, risk: 0 };

    let list = allSignals.filter(s => {
      const rawStatus = String(s.outcome_status || s.status || 'open').toLowerCase();
      const matchStatus = isClosed
        ? (rawStatus === 'win' || rawStatus === 'loss' || rawStatus === 'closed')
        : (rawStatus === 'open' || rawStatus === 'active');
      if (!matchStatus) { drop.status++; return false; }

      const coinName = String(s.coin || s.symbol || s.name || '').toLowerCase();
      if (App.state.searchQuery && !coinName.includes(App.state.searchQuery.toLowerCase())) {
        drop.search++; return false;
      }
      if (!this._isWithinTimeRange(s.created_at, f.timeRange)) { drop.time++; return false; }
      if (f.channel !== 'all' && (s.channel || 'alt') !== f.channel) { drop.channel++; return false; }
      if (f.risk !== 'all' && (s.risk_level || 'low') !== f.risk) { drop.risk++; return false; }
      return true;
    });

    list = list.slice().sort((a, b) => {
      const ta = new Date(a.created_at || 0).getTime();
      const tb = new Date(b.created_at || 0).getTime();
      return f.sort === 'oldest' ? ta - tb : tb - ta;
    });

    const hiddenByFilters = drop.time + drop.channel + drop.risk;
    if (window.MHLog) {
      MHLog.throttled('VIEW', 'render', {
        tab: App.state.signalSubTab,
        total: allSignals.length,
        kept: list.length,
        dStatus: drop.status, dSearch: drop.search,
        dTime: drop.time, dChannel: drop.channel, dRisk: drop.risk,
        filters: `${f.sort}/${f.timeRange}/${f.channel}/${f.risk}`
      }, 30000, hiddenByFilters > 0 ? 'W' : 'I');
    }

    // ⚠️ فیکس UX که مستقیم با همون باگ مرتبطه: فیلترها توی localStorage
    // ذخیره می‌شن و بین باز شدن‌های اپ باقی می‌مونن. اگه کاربر یه‌بار
    // «امروز» رو انتخاب کرده باشه، هفته‌ی بعد سیگنال‌ها ناپدید می‌شن و
    // پیام «سیگنال فعالی موجود نیست» گمراه‌کننده‌ست — سیگنال هست، فیلتر
    // پنهانش کرده. حالا صریح گفته می‌شه، با دکمه‌ی پاک‌کردن.
    const filterNotice = hiddenByFilters > 0 ? `
      <div style="display:flex; align-items:center; justify-content:space-between; gap:10px;
                  background:rgba(99,102,241,0.08); border:1px solid rgba(99,102,241,0.25);
                  border-radius:var(--radius-sm); padding:9px 12px; margin-bottom:10px; font-size:11.5px;">
        <span style="color:var(--text-muted);">🔎 ${hiddenByFilters} سیگنال با فیلترهای فعلی پنهان شده</span>
        <button class="btn btn-secondary" style="width:auto; padding:4px 10px; font-size:10.5px;"
                onclick="Views.clearAllFilters()">پاک‌کردن فیلترها</button>
      </div>` : '';

    if (list.length === 0) {
      const emptyMessage = hiddenByFilters > 0
        ? 'هیچ سیگنالی با فیلترهای فعال مطابقت ندارد.'
        : App.state.searchQuery
          ? 'نتیجه‌ای برای «' + escapeHtml(App.state.searchQuery) + '» پیدا نشد.'
          : 'در این بخش هنوز سیگنالی ثبت نشده است.';
      const emptyAction = App.state.searchQuery
        ? '<button type="button" class="btn btn-secondary" style="width:auto;margin-top:12px;" onclick="App.clearSignalSearch()">پاک‌کردن جست‌وجو</button>'
        : '';
      listEl.innerHTML = staleBanner + filterNotice + `
        <div style="text-align:center; padding:44px 20px; color:var(--text-muted); font-size:12px;">
          <div style="font-size:28px; margin-bottom:8px; opacity:0.6;" aria-hidden="true">⌕</div>
          <div>${emptyMessage}</div>
          ${emptyAction}
        </div>
      `;
      return;
    }

    listEl.innerHTML = staleBanner + filterNotice + list.map(s => {
      const signalId = Number(s.id);
      if (!Number.isSafeInteger(signalId) || signalId < 1) return '';
      if (s.locked) {
        return `<article class="card-atomic card-locked" data-signal-id="${signalId}">${Views.vipLockNotice(s, true)}</article>`;
      }
      const statusKey = String(s.outcome_status || s.status || 'open').toLowerCase();
      // ⚠️ بازبینی UI: چهار وضعیت ساده برای همه‌ی کاربران (تازه‌کار و حرفه‌ای):
      // سود / ضرر / باز / منقضی. درصد زنده با ▲▼ هم نشان داده می‌شود (نه فقط رنگ).
      let roiClass, roiText;
      if (statusKey === 'win' || statusKey === 'loss') {
        roiClass = statusKey === 'win' ? 'roi-win' : 'roi-loss';
        roiText = (statusKey === 'win' ? '✅ سود' : '❌ ضرر') + (s.result ? ' ' + escapeHtml(s.result) : '');
      } else if (s.price_tracking_active && s.current_price != null && s.entry_price) {
        const pct = ((s.current_price - s.entry_price) / s.entry_price) * 100;
        roiClass = pct >= 0 ? 'roi-win' : 'roi-loss';
        // مقدار مطلق + فلش: علامت منفی در متن راست‌به‌چپ جابه‌جا می‌شد («15.0%- ▼»)
        roiText = (pct >= 0 ? '▲ ' : '▼ ') + Math.abs(pct).toFixed(1) + '%';
      } else if (s.entry_price != null && s.current_price != null) {
        // پیگیری قیمت تمام شده (بیش از ۷ روز): آخرین قیمت ثبت‌شده است، نه زنده
        roiClass = 'roi-open';
        roiText = 'منقضی';
      } else {
        roiClass = 'roi-open';
        roiText = 'باز';
      }
      const caller = escapeHtml(s.caller_name || 'تیم تحلیلی');
      const callerId = s.owner_telegram_id != null && Number.isSafeInteger(Number(s.owner_telegram_id)) && Number(s.owner_telegram_id) > 0 ? Number(s.owner_telegram_id) : null;
      const coinTitle = escapeHtml(s.coin || '—');
      const channelTitle = escapeHtml((s.channel || 'DEX').toUpperCase());
      const contractAddr = s.contract_address || null;
      const riskLevel = s.risk_level || 'low';

      // ⚠️ فیکس XSS: قبلاً contractAddr مستقیم داخل onclick="...('${contractAddr}')"
      // تزریق می‌شد — یعنی یه آپاستروف تو آدرس کافی بود که از رشته‌ی جاوااسکریپت
      // فرار کنه و کد دلخواه اجرا کنه (حتی با HTML-escape هم این بردار خاص بسته
      // نمی‌شه، چون مرورگر قبل از اجرای onclick، entity هارو دیکد می‌کنه). به‌جاش
      // آدرس رو تو یه data-attribute می‌ذاریم و از یه هندلر واحد می‌خونیمش.
      const caPart = contractAddr
        ? `<button type="button" class="ca-chip" data-contract="${escapeHtml(contractAddr)}" aria-label="کپی آدرس قرارداد ${escapeHtml(contractAddr)}" onclick="Views.copyContractFromEl(this)">📋 <span aria-hidden="true">${escapeHtml(contractAddr.length > 10 ? contractAddr.slice(0, 4) + '...' + contractAddr.slice(-4) : contractAddr)}</span></button>`
        : '';

      const callerPart = callerId
        ? `<button type="button" class="caller-chip" aria-label="مشاهدهٔ پروندهٔ ${caller}" onclick="Dossier.show(${callerId})">👤 ${caller}</button>`
        : `<span>👤 ${caller}</span>`;

      const RISK = { low: ['ریسک کم', 'risk-low'], medium: ['ریسک متوسط', 'risk-medium'], high: ['ریسک زیاد', 'risk-high'] };
      const [riskText, riskCls] = RISK[riskLevel] || RISK.low;
      const when = Views.formatRelativeTime(s.created_at);
      const metaHtml = [callerPart, `<span class="risk-tag ${riskCls}">${riskText}</span>`,
                        when ? `<span class="card-when">${escapeHtml(when)}</span>` : '']
        .filter(Boolean).join('<span class="meta-sep">·</span>');
      const entryTxt = s.entry_price != null ? Views.fmtTokenPrice(s.entry_price) : null;
      const curTxt = s.current_price != null ? Views.fmtTokenPrice(s.current_price) : null;
      const priceLine = entryTxt
        ? `<span class="card-prices">
              <span>ورود <b dir="ltr">${escapeHtml(entryTxt)}</b></span>
              ${curTxt ? `<span class="card-prices-arrow">←</span><span>الان <b dir="ltr">${escapeHtml(curTxt)}</b></span>` : ''}
            </span>`
        : '';

      return `
        <article class="card-atomic" data-signal-id="${signalId}">
          <button type="button" class="card-main-action" aria-label="مشاهدهٔ جزئیات سیگنال ${coinTitle}" onclick="Views.openSignalDetails(${signalId})">
            <span class="card-atomic-top">
              <span class="token-meta">
                <span class="token-name" dir="ltr">${coinTitle}</span>
                <span class="badge-chain">${channelTitle}</span>
                ${s.tier === 'vip' ? '<span class="badge-vip">VIP</span>' : ''}
              </span>
              <span class="roi-badge ${roiClass}">${roiText}</span>
            </span>
            ${priceLine}
          </button>
          <div class="card-atomic-bottom">
            <div class="card-meta">${metaHtml}</div>
            ${caPart}
          </div>
        </article>
      `;
    }).join('');
  },

  copyContractFromEl(el) {
    const addr = el.getAttribute('data-contract');
    if (addr) this.copyContract(addr);
  },

  copyContract(address) {
    this.haptic('light');
    if (window.TGBridge) {
      TGBridge.copyText(address, 'آدرس کانترکت کپی شد ✓');
    } else if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(address).then(() => {
        this.haptic('success');
      }).catch(() => {});
    }
  },

  openSignalDetails(signalId) {
    this.haptic('light');
    const s = (App.state.signals || []).find(item => item.id === signalId);
    if (!s) return;

    const session = App.state.session;
    const tgUid = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
    const isAdmin = Boolean(session?.is_admin || session?.is_super_admin);
    const body = document.getElementById('sheetContent');
    if (!body) return;

    if (s.locked) {
      body.innerHTML = Views.vipLockNotice(s, false);
      this.openBottomSheet();
      if (window.TGBridge) {
        TGBridge.syncBackButton(true);
        TGBridge.hideDockActions();
      }
      return;
    }

    const coinTitle = escapeHtml(s.coin || s.symbol || '—');
    const channelTitle = escapeHtml((s.channel || s.category || 'DEX').toUpperCase());
    const contractAddr = s.contract_address || s.ca || null;
    const buyLink = safeUrl(s.buy_link || s.link || null);  // برای href (escape شده)
    const buyLinkRaw = safeUrlRaw(s.buy_link || s.link || null);  // خام، برای TGBridge.openLink
    const chartImg = s.before_img || s.image || null;
    const noteText = escapeHtml(s.note || '').replace(/\n/g, '<br>');
    const riskLevel = s.risk_level || 'low';

    body.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
        <h3 style="font-size:17px; font-weight:700;"><span dir="ltr">${coinTitle}</span></h3>
        <div style="display:flex; gap:6px;">
          <span class="badge-chain">${channelTitle}</span>
          ${riskLevel === 'high' ? '<span class="badge-risk-high">🔴 پرریسک</span>' : ''}
        </div>
      </div>

      ${riskLevel === 'high' ? `
        <div style="background:rgba(239,68,68,0.08); border:1px solid rgba(239,68,68,0.25); border-radius:var(--radius-sm); padding:10px 12px; margin-bottom:14px; font-size:11.5px; color:var(--red);">
          ⚠️  این سیگنال پرریسکه — برای مدیریت سرمایه، حجم ورودت رو محدود نگه دار.
        </div>` : ''
      }

      ${chartImg ? `
        <div style="margin-bottom:14px; border-radius:var(--radius-md); overflow:hidden; border:1px solid var(--border); background:var(--bg);">
          <img src="${escapeHtml(chartImg)}" style="width:100%; display:block; max-height:260px; object-fit:contain;" alt="Chart">
        </div>` : ''
      }

      ${contractAddr ? `
        <div style="background:var(--bg); padding:10px 12px; border-radius:var(--radius-sm); border:1px solid var(--border); margin-bottom:12px; font-size:11.5px; display:flex; justify-content:space-between; align-items:center;">
          <span class="mono" style="color:var(--text); word-break:break-all; font-size:11px;" data-contract="${escapeHtml(contractAddr)}">${escapeHtml(contractAddr)}</span>
          <button class="btn btn-secondary" style="width:auto; padding:4px 10px; font-size:10.5px; margin-right:8px;" onclick="Views.copyContractFromEl(this.previousElementSibling)">کپی</button>
        </div>` : ''
      }

      ${(() => {
        // ⚠️ پنل ردیابی قیمت (PRICE_TRACKING_DESIGN.md). فقط وقتی نشان داده
        // می‌شود که قیمت ورود واقعاً واکشی شده باشد (entry_price != null) —
        // اگر هنوز در حال واکشی پس‌زمینه است یا اصلاً پیدا نشد، این بخش
        // بی‌صدا حذف می‌شود، نه یک جای خالیِ گیج‌کننده.
        if (!contractAddr || s.entry_price == null) return '';
        const entry = s.entry_price;
        const cur = s.current_price;
        const active = s.price_tracking_active;
        const pct = (cur != null) ? ((cur - entry) / entry) * 100 : null;
        const pctColor = pct == null ? 'var(--text-muted)' : (pct >= 0 ? 'var(--green)' : 'var(--red)');
        const pctText = pct == null ? '' : `${pct >= 0 ? '▲ ' : '▼ '}${Math.abs(pct).toFixed(1)}%`;
        const rel = Views.formatRelativeTime(s.price_updated_at);
        const timeLabel = rel ? (active ? rel : `${rel} · آپدیت متوقف شد`) : '';
        return `
          <div style="display:flex; background:var(--bg); border:1px solid var(--border); border-radius:var(--radius-sm); margin-bottom:12px; overflow:hidden;">
            <div style="flex:1; padding:10px 12px; text-align:center; border-left:1px solid var(--border);">
              <div style="font-size:9.5px; color:var(--text-muted); margin-bottom:4px;">قیمت ورود</div>
              <div class="mono" style="font-size:12.5px; font-weight:700; color:var(--text);">${Views.fmtTokenPrice(entry)}</div>
            </div>
            <div style="flex:1; padding:10px 12px; text-align:center;">
              <div style="font-size:9.5px; color:var(--text-muted); margin-bottom:4px;">${active ? 'قیمت لحظه‌ای' : 'آخرین قیمت ثبت‌شده'}</div>
              <div class="mono" style="font-size:12.5px; font-weight:700; color:var(--text);">${Views.fmtTokenPrice(cur)}${pctText ? ` <span style="color:${pctColor}; font-size:10.5px;">${pctText}</span>` : ''}</div>
              ${timeLabel ? `<div style="font-size:9px; color:var(--text-dim); margin-top:3px;">${escapeHtml(timeLabel)}</div>` : ''}
            </div>
          </div>`;
      })()}

      ${noteText ? `<p style="font-size:12.5px; line-height:1.8; color:var(--text-muted); margin-bottom:16px; white-space:pre-line;">${noteText}</p>` : ''}

      ${(() => {
        // ⚠️ این داده (history) از قبل توی جواب API بود ولی هیچ‌جای UI
        // نمایش داده نمی‌شد — یعنی «بخش نتایج و سوابق» فقط لیست سیگنال‌های
        // بسته‌شده رو نشون می‌داد، بدون اینکه سیر تغییر نتیجه‌ی هر کدوم
        // (مثلاً از win_2x به win_5x) قابل مشاهده باشه. این بخش همون
        // تاریخچه رو، جدیدترین اول، اضافه می‌کنه.
        const hist = Array.isArray(s.history) ? s.history : [];
        if (hist.length === 0) return '';
        const rowsHtml = hist.slice().reverse().map(h => {
          const cls = h.outcome_status === 'win' ? 'roi-win' : (h.outcome_status === 'loss' ? 'roi-loss' : 'roi-open');
          const label = escapeHtml(h.result || (h.outcome_status === 'open' ? 'بازگشایی' : '—'));
          let when = '';
          try { when = new Date(h.changed_at).toLocaleString('fa-IR', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }); } catch (e) {}
          return `<div style="display:flex; justify-content:space-between; align-items:center; padding:6px 0; border-bottom:1px solid var(--border); font-size:11px;">
                    <span class="roi-badge ${cls}" style="padding:2px 7px; font-size:9.5px;">${label}</span>
                    <span class="mono" style="color:var(--text-dim); font-size:10px;">${escapeHtml(when)}</span>
                  </div>`;
        }).join('');
        return `
          <div style="margin-bottom:14px;">
            <div style="font-size:11px; font-weight:700; color:var(--text-muted); margin-bottom:6px;">📜 سوابق تغییر نتیجه</div>
            <div style="background:var(--bg); border:1px solid var(--border); border-radius:var(--radius-sm); padding:2px 12px;">${rowsHtml}</div>
          </div>`;
      })()}

      ${(!window.Telegram?.WebApp?.initData && buyLink) ? `
        <a href="${buyLink}" target="_blank" class="btn btn-primary" style="margin-bottom:12px;">خرید مستقیم در صرافی / دکس ↗</a>
      ` : ''}

      ${isAdmin ? `
        <div class="admin-actions-grid" style="border-top:1px solid var(--border); padding-top:14px; margin-top:14px;">
          <button class="btn btn-secondary" onclick="Modals.openUpdateResult(${s.id})">🎯 ثبت نتیجه</button>
          <button class="btn-link-danger" onclick="Modals.deleteSignalAction(${s.id})">🗑️ حذف سیگنال</button>
        </div>` : ''
      }
    `;

    this.openBottomSheet();
    if (window.TGBridge) TGBridge.syncBackButton(true);

    if (window.TGBridge && typeof TGBridge.showDockActions === 'function') {
      const mainText = buyLink ? 'خرید مستقیم در صرافی ↗' : (contractAddr ? 'کپی آدرس کانترکت (CA)' : null);
      const onMainClick = buyLink 
        ? () => TGBridge.openLink(buyLinkRaw)
        : (contractAddr ? () => Views.copyContract(contractAddr) : null);

      const secondaryText = (buyLink && contractAddr) ? 'کپی آدرس کانترکت (CA)' : null;
      const onSecondaryClick = (buyLink && contractAddr) 
        ? () => Views.copyContract(contractAddr) 
        : null;

      if (mainText) {
        TGBridge.showDockActions({ mainText, onMainClick, secondaryText, onSecondaryClick });
      } else {
        TGBridge.hideDockActions();
      }
    }
  },

  openBottomSheet() {
    const sheet = document.getElementById('bottomSheet');
    const surface = sheet?.querySelector('.sheet-surface');
    const content = document.getElementById('sheetContent');
    if (!sheet || !surface) return;

    if (!sheet.classList.contains('show')) {
      const active = document.activeElement;
      const trigger = active && active !== document.body ? active : window.__sheetTrigger;
      this._bottomSheetReturnFocus = trigger && !sheet.contains(trigger) ? trigger : null;
    }
    window.__sheetTrigger = null;

    const heading = content?.querySelector('h1, h2, h3, h4');
    surface.setAttribute('aria-label', heading?.textContent?.trim() || 'جزئیات');
    sheet.setAttribute('aria-hidden', 'false');
    sheet.classList.add('show');

    const focusables = [...surface.querySelectorAll(
      'button, input, select, textarea, a[href], summary, [tabindex]:not([tabindex="-1"])'
    )].filter(el => !el.disabled && el.type !== 'hidden' &&
      !el.classList.contains('file-native-hidden') &&
      !(el.closest('details') && !el.closest('details').open && el.tagName !== 'SUMMARY'));
    (focusables[0] || surface).focus();
  },

  closeBottomSheet(options = {}) {
    const sheet = document.getElementById('bottomSheet');
    if (sheet) {
      sheet.classList.remove('show');
      sheet.setAttribute('aria-hidden', 'true');
    }

    const returnFocus = this._bottomSheetReturnFocus;
    this._bottomSheetReturnFocus = null;
    if (options.restoreFocus !== false && returnFocus &&
        returnFocus.isConnected && typeof returnFocus.focus === 'function') {
      returnFocus.focus();
    }

    if (window.TGBridge) {
      TGBridge.syncBackButton(App.state.currentTab !== 'signals');
      if (typeof TGBridge.hideDockActions === 'function') {
        TGBridge.hideDockActions();
      }
    }
  },

  // ⚠️ فیچر جدید: ردیف چیپ فیلتر (شبیه CoinMarketCap) کنار جستجو. ۳ تا
  // چیپ (مرتب‌سازی/بازه/کانال) با تغییرشون فوری اعمال می‌شن، بدون نیاز به
  // دکمه‌ی «اعمال» جدا. سطح ریسک چون کم‌کاربردتره پشت آیکون قیف (⚠️) مونده.
  //
  // ⚠️ فیکس مشاهده‌پذیری: این ۵ تابع (که از onclick/onchange مستقیم صدا
  // زده می‌شن) هرکدوم try/catch اختصاصی گرفتن. چرا این مهمه: اگه یه خطا
  // از داخل یه هندلر inline (onclick=...) به بیرون درز کنه، به
  // window.onerror سراسری می‌رسه که تو وب‌ویوی تلگرام (به‌خصوص نسخه‌ی
  // وب/دسکتاپ که Mini App رو تو iframe لود می‌کنه) ممکنه به‌صورت سانسورشده
  // ("Script error." با خط ۰) گزارش بشه — دقیقاً چیزی که تو لاگ سرور دیده
  // شد. یه catch محلی همینجا، تو همون فایل/اسکوپ، همیشه به پیام و stack
  // واقعی خطا دسترسی داره، مهم نیست وب‌ویو چیکار می‌کنه.


  syncFilterChipsUI() {
    try {
      const f = App.state.signalFilters || { sort: 'newest', timeRange: 'all', channel: 'all', risk: 'all' };
      const controls = {
        chipSort: f.sort,
        chipTimeRange: f.timeRange,
        chipChannel: f.channel,
        chipRiskModal: f.risk
      };
      Object.entries(controls).forEach(([id, value]) => {
        const input = document.getElementById(id);
        if (input) input.value = value;
      });
      App.updateFilterActiveDot();
    } catch (e) {
      window.logEvent('JSERR', 'syncFilterChipsUI', { err: e.message || e, stack: (e.stack || '').slice(0, 200) });
    }
  },

  onChipFilterChange() {
    this.applySignalFilters();
  },

  openSignalFiltersPanel() {
    try {
      this.haptic('selection');
      const body = document.getElementById('sheetContent');
      if (!body) return;

      body.innerHTML = `
        <section class="signal-filter-panel" aria-labelledby="signalFilterTitle">
          <h3 id="signalFilterTitle">فیلتر سیگنال‌ها</h3>
          <p class="signal-filter-help">می‌توانید یک یا چند مورد را هم‌زمان انتخاب کنید.</p>

          <div class="field">
            <label for="chipSort">ترتیب نمایش</label>
            <select id="chipSort">
              <option value="newest">جدیدترین ابتدا</option>
              <option value="oldest">قدیمی‌ترین ابتدا</option>
            </select>
          </div>
          <div class="field">
            <label for="chipTimeRange">بازهٔ زمانی</label>
            <select id="chipTimeRange">
              <option value="all">همهٔ زمان‌ها</option>
              <option value="today">امروز</option>
              <option value="week">این هفته</option>
              <option value="month">این ماه</option>
            </select>
          </div>
          <div class="field">
            <label for="chipChannel">کانال</label>
            <select id="chipChannel">
              <option value="all">همهٔ کانال‌ها</option>
              <option value="dex">DEX</option>
              <option value="alt">آلت‌کوین</option>
              <option value="stock">بورس جهانی</option>
              <option value="irbourse">بورس ایران</option>
            </select>
          </div>
          <div class="field">
            <label for="chipRiskModal">سطح ریسک</label>
            <select id="chipRiskModal">
              <option value="all">همهٔ سطوح</option>
              <option value="low">ریسک کم</option>
              <option value="medium">ریسک متوسط</option>
              <option value="high">ریسک زیاد</option>
            </select>
          </div>

          <div class="signal-filter-actions">
            <button type="button" class="btn btn-secondary" onclick="Views.clearAllFilters()">حذف فیلترها</button>
            <button type="button" class="btn btn-primary" onclick="Views.applySignalFilters()">اعمال فیلترها</button>
          </div>
        </section>
      `;

      this.syncFilterChipsUI();
      this.openBottomSheet();
      if (window.TGBridge && typeof TGBridge.syncBackButton === 'function') {
        TGBridge.syncBackButton(true);
        if (typeof TGBridge.hideDockActions === 'function') TGBridge.hideDockActions();
      }
    } catch (e) {
      window.logEvent('JSERR', 'openSignalFiltersPanel', { err: e.message || e, stack: (e.stack || '').slice(0, 200) });
    }
  },

  openRiskFilterPanel() {
    return this.openSignalFiltersPanel();
  },

  applySignalFilters() {
    try {
      this.haptic('success');
      const read = (id, fallback) => document.getElementById(id)?.value || fallback;
      App.state.signalFilters = Object.assign({}, App.state.signalFilters, {
        sort: read('chipSort', 'newest'),
        timeRange: read('chipTimeRange', 'all'),
        channel: read('chipChannel', 'all'),
        risk: read('chipRiskModal', 'all')
      });
      App.saveSignalFilters();
      App.updateFilterActiveDot();
      this.closeBottomSheet();
      this.renderSignalsList();
    } catch (e) {
      window.logEvent('JSERR', 'applySignalFilters', { err: e.message || e, stack: (e.stack || '').slice(0, 200) });
    }
  },

  applyRiskFilter() {
    return this.applySignalFilters();
  },

  clearAllFilters() {
    try {
      this.haptic('light');
      App.state.signalFilters = { sort: 'newest', timeRange: 'all', channel: 'all', risk: 'all' };
      App.saveSignalFilters();
      this.syncFilterChipsUI();
      this.closeBottomSheet();
      this.renderSignalsList();
    } catch (e) {
      window.logEvent('JSERR', 'clearAllFilters', { err: e.message || e, stack: (e.stack || '').slice(0, 200) });
    }
  },

  // ================= تب لیدربورد =================
  setLeaderboardType(type) {
    this.haptic('selection');
    App.state.leaderboardType = type;
    const btnCallers = document.getElementById('btnLbCallers');
    const btnGivers = document.getElementById('btnLbGivers');
    if (btnCallers) btnCallers.classList.toggle('active', type === 'callers');
    if (btnGivers) btnGivers.classList.toggle('active', type === 'signal_givers');
    this.renderLeaderboard();
  },

  async renderLeaderboard() {
    const listEl = document.getElementById('leaderboardFeedList');
    if (!listEl) return;

    if (!App.state.leaderboardData || (!App.state.leaderboardData.callers?.length && !App.state.leaderboardData.signal_givers?.length)) {
      listEl.innerHTML = '<div style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال بارگذاری رتبه‌بندی...</div>';
      try {
        App.state.leaderboardData = await API.getLeaderboard();
      } catch (e) {
        App.state.leaderboardData = null;
      }
    }

    if (App.state.leaderboardData === null) {
      listEl.innerHTML = Views.errorBlock('اتصال به سرور برقرار نشد.', 'Views.renderLeaderboard()');
      return;
    }
    const isCallers = App.state.leaderboardType === 'callers';
    const capEl = document.getElementById('leaderboardCaption');
    if (capEl) capEl.style.display = isCallers ? 'block' : 'none';
    const rows = isCallers ? (App.state.leaderboardData?.callers || []) : (App.state.leaderboardData?.signal_givers || []);

    if (!rows || rows.length === 0) {
      listEl.innerHTML = `<div style="text-align:center; padding:32px; color:var(--text-muted); font-size:12px;">هنوز رتبه‌ای ثبت نشده است.</div>`;
      return;
    }

    if (isCallers) {
      listEl.innerHTML = rows.map((r, i) => `
        <div class="card-atomic" style="cursor:default;">
          <div class="card-atomic-top">
            <div class="token-meta">
              <span class="mono" style="color:var(--accent-light); font-weight:700;">#${i + 1}</span>
              <span class="token-name">👤 ${escapeHtml(r.caller_name || 'ناشناس')}</span>
            </div>
            <span style="color:var(--gold); font-size:12.5px; font-weight:700;">★ ${escapeHtml(r.avg_rating || '5.0')}</span>
          </div>
          <div class="card-atomic-bottom">
            <span>${escapeHtml(r.count || 0)} کال ثبت‌شده</span>
            <span>${r.tier ? escapeHtml([r.tier_badge, ({ gold: 'طلایی', silver: 'نقره‌ای', bronze: 'برنزی', diamond: 'الماسی' })[r.tier] || r.tier].filter(Boolean).join(' ')) : ''}</span>
          </div>
        </div>
      `).join('');
    } else {
      listEl.innerHTML = rows.map((r, i) => `
        <div class="card-atomic" style="cursor:default;">
          <div class="card-atomic-top">
            <div class="token-meta">
              <span class="mono" style="color:var(--accent-light); font-weight:700;">#${i + 1}</span>
              <span class="token-name">📡 ${escapeHtml(r.full_name || r.username || 'کاربر')}</span>
            </div>
            <span style="color:var(--green); font-size:12.5px; font-weight:700;" class="mono">${escapeHtml(r.points || 0)} pt</span>
          </div>
          <div class="card-atomic-bottom">
            <span>${escapeHtml(r.count || 0)} سیگنال · ${escapeHtml(r.wins || 0)} برد</span>
            <span>سطح ${escapeHtml(r.level || 1)}</span>
          </div>
        </div>
      `).join('');
    }
  },

  // ================= تب آکادمی =================
  setAcademySubTab(subTab) {
    this.haptic('selection');
    App.state.academyTab = subTab;
    const btnStrat = document.getElementById('btnAcadStrat');
    const btnArt = document.getElementById('btnAcadArt');
    if (btnStrat) btnStrat.classList.toggle('active', subTab === 'strategies');
    if (btnArt) btnArt.classList.toggle('active', subTab === 'articles');
    this.renderAcademy();
  },

  async renderAcademy() {
    const listEl = document.getElementById('academyFeedList');
    if (!listEl) return;

    const session = App.state.session;
    const tgUid = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
    const isAdmin = Boolean(session?.is_admin || session?.is_super_admin);

    if (App.state.academyTab === 'strategies') {
      if (!App.state.strategies || !App.state.strategies.length) {
        listEl.innerHTML = '<div style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت استراتژی‌ها...</div>';
        try {
          const res = await API.getContent('strategies');
          App.state.strategies = res === null ? null : (Array.isArray(res) ? res : []);
        } catch (e) {
          App.state.strategies = null;
        }
      }

      if (App.state.strategies === null) {
        listEl.innerHTML = Views.errorBlock('اتصال به سرور برقرار نشد.', 'Views.renderAcademy()');
        return;
      }
      if (!App.state.strategies || App.state.strategies.length === 0) {
        listEl.innerHTML = '<div style="text-align:center; padding:32px; color:var(--text-muted); font-size:12px;">ستاپ تحلیلی ثبت نشده است.</div>';
        return;
      }

      listEl.innerHTML = App.state.strategies.map(st => `
        <div class="card-atomic" style="cursor:default;">
          <h4 style="font-size:13.5px; font-weight:700; margin-bottom:6px; color:var(--text);">${escapeHtml(st.title || 'ستاپ معاملاتی')}</h4>
          <p style="font-size:12px; color:var(--text-muted); line-height:1.75;">${escapeHtml(st.desc || st.body || '')}</p>
        </div>
      `).join('');
    } else {
      let adminActionHeader = '';
      if (isAdmin) {
        adminActionHeader = `
          <div style="margin-bottom:12px;">
            <button class="btn btn-secondary" style="border-style:dashed; border-color:var(--accent); color:var(--accent-light);" onclick="Modals.openAddArticleModal()">
              ➕ نوشتن مقاله
            </button>
          </div>
        `;
      }

      if (!App.state.articles || !App.state.articles.length) {
        listEl.innerHTML = adminActionHeader + '<div style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت مقالات...</div>';
        try {
          const res = await API.getContent('articles');
          App.state.articles = res === null ? null : (Array.isArray(res) ? res : []);
        } catch (e) {
          App.state.articles = null;
        }
      }

      if (App.state.articles === null) {
        listEl.innerHTML = adminActionHeader + Views.errorBlock('اتصال به سرور برقرار نشد.', 'Views.renderAcademy()');
        return;
      }
      if (!App.state.articles || App.state.articles.length === 0) {
        listEl.innerHTML = adminActionHeader + '<div style="text-align:center; padding:32px; color:var(--text-muted); font-size:12px;">مقاله‌ای ثبت نشده است.</div>';
        return;
      }

      const sortedArticles = [...App.state.articles].sort((a, b) => {
        const timeA = a.id ? Number(a.id) : (a.created_at ? new Date(a.created_at).getTime() : 0);
        const timeB = b.id ? Number(b.id) : (b.created_at ? new Date(b.created_at).getTime() : 0);
        return timeB - timeA;
      });

      const gridHtml = `
        <div class="articles-grid">
          ${sortedArticles.map(art => {
            const headerImg = art.image || art.header_image || null;
            const title = escapeHtml(art.title || 'مقاله آموزشی');
            const imageAlt = escapeHtml(art.image_alt || art.title || 'تصویر مقاله');
            const snippet = escapeHtml(art.desc || (art.body ? art.body.slice(0, 90) : '') || '');
            const dateStr = escapeHtml(art.created_at ? String(art.created_at).split(' ')[0] : 'اخیر');
            const statusBadge = art.status === 'draft'
              ? '<span style="font-size:10px;color:var(--gold);border:1px solid currentColor;border-radius:20px;padding:2px 7px;">پیش‌نویس</span>'
              : '';

            return `
              <button type="button" class="article-grid-card" aria-label="مطالعه مقاله: ${title}" onclick="Views.openArticleReader(${art.id})">
                <span class="article-grid-cover">
                  ${headerImg ? `
                    <img src="${escapeHtml(headerImg)}" alt="${imageAlt}" loading="lazy">
                  ` : `
                    <span class="cover-placeholder">📰</span>
                  `}
                </span>
                <span class="article-grid-body">
                  <span class="article-grid-title">${title}</span>
                  <span class="article-grid-snippet">${snippet}</span>
                  <span class="article-grid-meta">
                    <span class="mono">${dateStr}</span>
                    ${statusBadge}
                    <span class="article-read-badge">مطالعه ↗</span>
                  </span>
                </span>
              </button>
            `;
          }).join('')}
        </div>
      `;

      listEl.innerHTML = adminActionHeader + gridHtml;
    }
  },

  renderArticleContent(documentModel, fallback = '') {
    const safeText = value => escapeHtml(String(value || '')).replace(/\n/g, '<br>');
    if (!documentModel || documentModel.schema_version !== 1 || !Array.isArray(documentModel.blocks)) {
      return safeText(fallback);
    }
    return documentModel.blocks.map(block => {
      if (!block || typeof block !== 'object') return '';
      if (block.type === 'paragraph') {
        return '<p>' + safeText(block.text) + '</p>';
      }
      if (block.type === 'heading') {
        const tag = block.level === 3 ? 'h3' : 'h2';
        return '<' + tag + '>' + safeText(block.text) + '</' + tag + '>';
      }
      if (block.type === 'quote') {
        return '<blockquote>' + safeText(block.text) + '</blockquote>';
      }
      if (block.type === 'faq') {
        return '<details class="article-faq"><summary>' + safeText(block.question) +
          '</summary><div class="article-faq-answer">' + safeText(block.answer) + '</div></details>';
      }
      if (block.type === 'list' && Array.isArray(block.items)) {
        const tag = block.ordered === true ? 'ol' : 'ul';
        return '<' + tag + '>' + block.items.map(item => '<li>' + safeText(item) + '</li>').join('') + '</' + tag + '>';
      }
      return '';
    }).join('');
  },

  openArticleReader(articleId) {
    this.haptic('light');
    const art = (App.state.articles || []).find(item => Number(item.id) === Number(articleId));
    if (!art) return;

    const session = App.state.session;
    const tgUid = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
    const isAdmin = Boolean(session?.is_admin || session?.is_super_admin);
    const body = document.getElementById('sheetContent');
    if (!body) return;

    const headerImg = art.image || art.header_image || null;
    // ⚠️ فیکس XSS: قبلاً کل متن مقاله (که از یه textarea ساده میاد، نه ادیتور
    // HTML) مستقیم به‌عنوان HTML رندر می‌شد. حالا escape می‌شه و فقط خط‌های
    // جدید (که خودمون اضافه می‌کنیم، نه از ورودی کاربر) به <br> تبدیل می‌شن تا
    // ظاهر چندخطی مقاله حفظ بشه.
    const fullText = this.renderArticleContent(art.document, art.body || art.desc || '');
    const title = escapeHtml(art.title || 'مقاله آموزشی');
    const imageAlt = escapeHtml(art.image_alt || art.title || 'تصویر مقاله');
    const dateStr = escapeHtml(art.created_at || '—');
    const statusLabel = art.status === 'draft' ? 'پیش‌نویس' : 'منتشرشده';
    const authorName = String(art.author_name || '').trim();
    const authorHtml = authorName
      ? '<p class="article-reader-author">نویسنده: <strong>' + escapeHtml(authorName) + '</strong></p>'
      : '';
    const sourceRows = (Array.isArray(art.sources) ? art.sources : []).map(source => {
      if (!source || typeof source.label !== 'string' || typeof source.url !== 'string') return '';
      try {
        const parsed = new URL(source.url);
        if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password) return '';
        return '<li><a href="' + escapeHtml(parsed.href) + '" target="_blank" rel="noopener noreferrer">' +
          escapeHtml(source.label) + '</a></li>';
      } catch (_) {
        return '';
      }
    }).filter(Boolean);
    const sourcesHtml = sourceRows.length
      ? '<section class="article-reader-sources" aria-label="منابع و مراجع"><h3>منابع و مراجع</h3><ol>' +
        sourceRows.join('') + '</ol></section>'
      : '';
    const tags = Array.isArray(art.tags) ? art.tags.filter(tag => typeof tag === 'string' && tag.trim()) : [];
    const tagsHtml = tags.length
      ? '<ul class="article-reader-tags" aria-label="برچسب‌های موضوعی">' + tags.map(tag =>
          '<li><span>' + escapeHtml(tag) + '</span></li>'
        ).join('') + '</ul>'
      : '';
    const tagKey = tag => {
      if (window.Modals?._articleSlugPreview) return window.Modals._articleSlugPreview(tag);
      return String(tag || '').normalize('NFKC').toLowerCase();
    };
    const currentTagKeys = new Set(tags.map(tagKey));
    const related = (App.state.articles || []).filter(candidate =>
      Number(candidate.id) !== Number(art.id) &&
      candidate.status === 'published' &&
      Array.isArray(candidate.tags) &&
      candidate.tags.some(tag => currentTagKeys.has(tagKey(tag)))
    ).map(candidate => ({
      article: candidate,
      score: candidate.tags.filter(tag => currentTagKeys.has(tagKey(tag))).length
    })).sort((a, b) => b.score - a.score ||
      String(b.article.updated_at || '').localeCompare(String(a.article.updated_at || '')) ||
      Number(b.article.id) - Number(a.article.id)).slice(0, 3);
    const relatedHtml = related.length
      ? '<section class="article-reader-related" aria-label="مطالب مرتبط"><h3>مطالب مرتبط</h3><ul>' +
        related.map(({article}) =>
          '<li><button type="button" class="article-reader-related-link" onclick="Views.openArticleReader(' +
          Number(article.id) + ')">' + escapeHtml(article.title || 'مقاله آموزشی') + '</button></li>'
        ).join('') + '</ul></section>'
      : '';

    body.innerHTML = `
      <div class="article-reader-container">
        ${headerImg ? `
          <div class="article-reader-cover">
            <img src="${escapeHtml(headerImg)}" alt="${imageAlt}">
          </div>
        ` : ''}

        <div class="article-reader-header">
          <h2 class="article-reader-title">${title}</h2>
          <div class="article-reader-meta">
            <span class="mono">📅 ${dateStr}</span>
            <span class="article-read-badge">📚 MemeLand Academy</span>
            <span style="font-size:10px;color:${art.status === 'draft' ? 'var(--gold)' : 'var(--green)'};">${statusLabel} · نسخه ${Number(art.version) || 1}</span>
          </div>
          ${authorHtml}
        </div>

        ${tagsHtml}
        <div class="article-reader-body">${fullText}</div>
        ${sourcesHtml}
        ${relatedHtml}

        ${isAdmin ? `
          <div style="border-top:1px solid var(--border); padding-top:14px; margin-top:10px; display:grid; gap:8px;">
            <button class="btn btn-secondary" onclick="Modals.openEditArticleModal(${art.id})">✏️ ویرایش مقاله</button>
            <button class="btn btn-secondary" onclick="Modals.showArticleVersions(${art.id})">🕘 تاریخچه نسخه‌ها</button>
            ${art.status === 'draft'
              ? `<button class="btn btn-primary" onclick="Modals.publishArticleAction(${art.id}, ${Number(art.version) || 1})">🚀 انتشار برای کاربران</button>`
              : (window.Modals?.isSuperAdmin?.() ? (art.announced
                ? `<div style="font-size:11px;color:var(--text-muted);text-align:center;">✅ برای کاربران بات ارسال شده</div>`
                : `<button class="btn btn-secondary" onclick="Modals.announceArticleAction(${art.id})">📣 ارسال به کاربران بات</button>`) : '')}
            <button class="btn btn-secondary" style="color:var(--red);border-color:rgba(244,63,94,0.2);" onclick="Modals.deleteArticleAction(${art.id})">🗑️ حذف مقاله</button>
          </div>
        ` : ''}
      </div>
    `;

    this.openBottomSheet();
    if (window.TGBridge) TGBridge.syncBackButton(true);
  }
};

/* ══════════════════════════════════════════════════════════════════════
 * 🚨 فیکس ریشه‌ای (باگ اصلی این دور):
 *   `const X = {...}` در بالاترین سطح یک classic script، فقط یه binding
 *   *لغوی* توی global scope می‌سازه — برخلاف `var`، هیچ‌وقت به‌صورت
 *   `window.X` قابل‌دسترسی نیست. یعنی `X` کار می‌کرد ولی `window.X`
 *   همیشه undefined بود.
 *   کل کد (app.js، telegram.js، ...) قبل از هر فراخوانی `window.X` رو
 *   چک می‌کرد ⇒ همه‌ی گاردها رد می‌شدن، احراز هویت هیچ‌وقت اجرا نمی‌شد،
 *   سشن null می‌موند و adm=false بود. دقیقاً همون چیزی که تو لاگ دیده شد:
 *     [BOOT] guardFail check=API.getSession hasAPI=false
 *     [BOOT] guardFail check=TGBridge.init hasTGBridge=false
 *     [BOOT] guardFail check=window.Views
 *   این یه خط، اون رو می‌بنده. (avatars.js و pull_refresh.js از اول این
 *   کار رو درست انجام می‌دادن — برای همین اون دوتا هیچ‌وقت guardFail نداشتن.)
 * ══════════════════════════════════════════════════════════════════════ */
window.Views = Views;
if (window.MHLog) MHLog.info('BOOT', 'views.js', { build: window.__MH_BUILD });
