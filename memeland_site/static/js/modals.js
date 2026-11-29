/**
 * MemeLand Modals & Actions Controller (v7.2.0 - Resilient Multi-Header Auth & Full Staff Control)
 */

const Modals = {
  currentStaffFilter: 'all',

  // استخراج قطعی توکن و تنظیم هدرهای احراز هویت با فال‌بک مستقیم شناسه تلگرام
  getAuthContext() {
    const sess = (window.App && App.state && App.state.session) || {};
    let token = sess.token || 
                localStorage.getItem('mh_session_token') || 
                localStorage.getItem('ml_token') || 
                sessionStorage.getItem('ml_token') || '';
    
    if (!token) {
      try {
        const stored = JSON.parse(localStorage.getItem('memeland_session') || '{}');
        token = stored.token || '';
      } catch (e) {}
    }

    const initData = window.Telegram?.WebApp?.initData || '';
    const tgUser = window.Telegram?.WebApp?.initDataUnsafe?.user;
    const telegramId = sess.telegram_id || tgUser?.id || sess.user_id || '';

    const headers = {
      'Content-Type': 'application/json'
    };

    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    if (initData) {
      headers['X-Telegram-Init-Data'] = initData;
    }
    if (telegramId) {
      headers['X-Telegram-User-Id'] = String(telegramId);
    }

    return { token, initData, telegramId, headers };
  },

  haptic(type = 'light') {
    if (window.Telegram?.WebApp?.HapticFeedback) {
      if (type === 'selection') window.Telegram.WebApp.HapticFeedback.selectionChanged();
      else if (type === 'success' || type === 'error') window.Telegram.WebApp.HapticFeedback.notificationOccurred(type);
      else window.Telegram.WebApp.HapticFeedback.impactOccurred(type);
    } else if (window.TGBridge) {
      TGBridge.haptic(type);
    }
  },

  // ══════════════════════════════════════════════════════════════════════
  // 🚨 فیکس ریشه‌ای حذف: تا اینجا هر عملیات مخرب (حذف سیگنال، حذف مقاله،
  // سلب دسترسی کادر) قبلش از TGBridge.showConfirm (یعنی Telegram.WebApp.
  // showConfirm) رأی می‌گرفت. این یه محدودیت شناخته‌شده و مستندِ اکوسیستم
  // Telegram Mini App هست:
  //
  //   ۱. اگه SDK این متد رو نداشته باشه (نسخه‌ی قدیمی Bot API، یا کلاینتی
  //      که هنوز آپدیت نشده)، کد به‌جاش window.confirm خام رو صدا می‌زنه.
  //   ۲. Mini App ها داخل Telegram Web/Desktop تو یه <iframe> sandbox شده
  //      لود می‌شن که popup های بومی مرورگر (alert/confirm/prompt) توش
  //      *مسدودن* — این دقیقاً همون محدودیتیه که خودِ تلگرام برای همین
  //      مسدودشدن، showAlert/showConfirm رو به‌عنوان جایگزین ارائه داده.
  //   ۳. وقتی confirm() داخل چنین iframe ای صدا زده بشه، یا بی‌صدا false/
  //      undefined برمی‌گرده یا throw می‌کنه — و چون این فراخوانی *داخل*
  //      یه `new Promise(resolve => ...)` هست بدون try/catch، اگه throw
  //      کنه Promise برای همیشه معلق می‌مونه. یعنی `await TGBridge.
  //      showConfirm(...)` هیچ‌وقت برنمی‌گرده، و خط بعدش (خودِ فراخوانی
  //      حذف) هیچ‌وقت اجرا نمی‌شه — دقیقاً همون چیزی که با «دکمه‌ی حذف رو
  //      می‌زنم هیچی نمی‌شه، نه خطایی نه لاگی» توصیف شد.
  //
  // فیکس: دیگه به هیچ popup بومی مرورگر یا هیچ متد اختصاصی تلگرام برای
  // تأیید عملیات تکیه نمی‌کنیم. یه مودال کاملاً خودمون (همون modalOverlay
  // موجود) که تضمین می‌ده روی *هر* کلاینتی (موبایل/وب/دسکتاپ) یکسان کار
  // کنه، چون فقط HTML/CSS/JS ساده‌ست، نه یه API که رفتارش وابسته به نسخه‌ی
  // کلاینته.
  // ══════════════════════════════════════════════════════════════════════
  _confirmResolve: null,

  confirmAction(message, opts = {}) {
    this.haptic('selection');
    return new Promise((resolve) => {
      // اگه یه تأیید قبلی هنوز معلق مونده (نباید پیش بیاد، ولی برای
      // امنیت)، اول اون رو false ببند تا هیچ Promise ای برای همیشه گیر نکنه.
      if (this._confirmResolve) {
        const prev = this._confirmResolve;
        this._confirmResolve = null;
        prev(false);
      }
      this._confirmResolve = resolve;

      document.getElementById('modalTitle').textContent = opts.title || 'تأیید عملیات';
      document.getElementById('modalBody').innerHTML = `
        <p style="font-size:12.5px; line-height:1.9; color:var(--text); margin-bottom:18px;">${escapeHtml(message)}</p>
        <div style="display:flex; gap:8px;">
          ${opts.hideCancel ? '' : '<button class="btn btn-secondary" style="flex:1;" onclick="Modals._resolveConfirm(false)">انصراف</button>'}
          <button class="btn btn-primary" style="flex:1; ${opts.danger !== false ? 'background:var(--red); border-color:var(--red);' : ''}"
                  onclick="Modals._resolveConfirm(true)">${opts.confirmText || 'بله، تأیید می‌کنم'}</button>
        </div>
      `;
      document.getElementById('modalOverlay').classList.add('show');
    });
  },

  _resolveConfirm(value) {
    const resolve = this._confirmResolve;
    this._confirmResolve = null;
    this.closeModal();
    this.haptic(value ? 'success' : 'light');
    if (resolve) resolve(value);
  },

  // ================= مدال ثبت سیگنال با آپلود تصویر =================
  // فیلدهای کم‌اهمیت (عکس، لینک، توضیحات) را بعد از رندر فرم زیر «جزئیات بیشتر» می‌برد.
  // با DOM کار می‌کند نه با بریدن HTML: هر فیلد با closest('.field') پیدا و جابه‌جا می‌شود،
  // پس ساختار div ها سالم می‌ماند و id ها (که submitNewSignal می‌خواند) دست‌نخورده‌اند.
  // انتخاب فایل با دکمه‌ی فارسی: کنترل بومی (انگلیسی) مخفی می‌شود ولی رویداد onchange آن
  // دست‌نخورده می‌ماند، پس handleImageUpload همچنان اجرا می‌شود.
  _enhanceFileInputs() {
    document.querySelectorAll('#modalBody input[type=file]').forEach((inp) => {
      if (inp.dataset.enhanced) return;
      inp.dataset.enhanced = '1';
      inp.classList.add('file-native-hidden');
      const wrap = document.createElement('div');
      wrap.className = 'file-pick';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-secondary file-pick-btn';
      btn.textContent = '📎 انتخاب تصویر';
      const name = document.createElement('span');
      name.className = 'file-pick-name';
      name.textContent = 'هیچ فایلی انتخاب نشده';
      btn.addEventListener('click', () => inp.click());
      inp.addEventListener('change', () => {
        const f = inp.files && inp.files[0];
        name.textContent = f ? f.name : 'هیچ فایلی انتخاب نشده';
      });
      inp.parentNode.insertBefore(wrap, inp);
      wrap.appendChild(btn);
      wrap.appendChild(name);
      wrap.appendChild(inp);
    });
  },

  _groupSignalMoreFields() {
    const body = document.getElementById('modalBody');
    if (!body || body.querySelector('details.form-more')) return;
    const fieldOf = (id) => { const el = document.getElementById(id); return el ? el.closest('.field') : null; };
    const more = ['signalPhotoFileInput', 'newBuyLink', 'newNote'].map(fieldOf).filter(Boolean);
    if (!more.length) return;
    const det = document.createElement('details');
    det.className = 'form-more';
    det.innerHTML = '<summary>جزئیات بیشتر (اختیاری): عکس، لینک، توضیحات</summary>';
    more[0].parentNode.insertBefore(det, more[0]);
    more.forEach(f => det.appendChild(f));
  },

  openAddSignalModal() {
    this.haptic('selection');

    document.getElementById('modalTitle').textContent = 'ثبت سیگنال تحلیلی';
    document.getElementById('modalBody').innerHTML = `
      <div class="field">
        <label>نماد دارایی</label>
        <input dir="ltr" id="newCoin" placeholder="PEPE" autocomplete="off">
      </div>
      <div class="field">
        <label>شبکه / دسته‌بندی</label>
        <select id="newChannel">
          <option value="dex">دکس (Solana / EVM)</option>
          <option value="alt">آلت‌کوین</option>
          <option value="stock">سهام جهانی</option>
          <option value="irbourse">بورس ایران</option>
        </select>
      </div>
      <div class="field">
        <label>تصویر چارت</label>
        <input type="file" id="signalPhotoFileInput" accept="image/*" onchange="Modals.handleImageUpload(this, 'signalBeforeImg', 'uploadStatusText')">
        <input type="hidden" id="signalBeforeImg">
        <div id="uploadStatusText" style="font-size:11px; color:var(--text-muted); margin-top:5px;">فرمت‌های مجاز: JPG, PNG (حداکثر ۸MB)</div>
      </div>
      <div class="field">
        <label>آدرس قرارداد (اختیاری)</label>
        <input dir="ltr" id="newCA" class="mono" placeholder="0x... / Solana address">
      </div>
      <div class="field">
        <label>لینک خرید / صرافی</label>
        <input dir="ltr" id="newBuyLink" class="mono" placeholder="https://...">
      </div>
      <div class="field">
        <label>توضیحات و تارگت‌ها</label>
        <textarea id="newNote" rows="3" placeholder="سطوح ورود، حد ضرر و تارگت‌های تحلیلی..."></textarea>
      </div>
      <div id="sigFormMsg" role="alert" style="display:none; font-size:12px; line-height:1.7; padding:8px 10px; border-radius:var(--radius-sm); background:var(--red-subtle); color:var(--red); margin-bottom:10px;"></div>
      <button class="btn btn-primary" id="btnSubmitSignal" onclick="Modals.submitNewSignal()">ثبت نهایی سیگنال</button>
    `;
    this._groupSignalMoreFields();
    this._enhanceFileInputs();
    document.getElementById('modalOverlay').classList.add('show');
  },

  async handleImageUpload(input, targetHiddenId, statusElId) {
    const file = input.files[0];
    if (!file) return;

    const status = document.getElementById(statusElId);
    if (status) {
      status.textContent = 'در حال آپلود و پردازش تصویر...';
      status.style.color = 'var(--gold)';
    }

    const formData = new FormData();
    formData.append('image', file);

    const { token, initData, telegramId } = this.getAuthContext();
    const headers = {};
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (initData) headers['X-Telegram-Init-Data'] = initData;
    if (telegramId) headers['X-Telegram-User-Id'] = String(telegramId);

    try {
      const resp = await fetch('/site/upload', {
        method: 'POST',
        headers: headers,
        body: formData
      });

      if (!resp.ok) {
        const errJson = await resp.json().catch(() => ({}));
        throw new Error(`HTTP ${resp.status}: ${errJson.error || 'Upload error'}`);
      }

      const data = await resp.json();
      document.getElementById(targetHiddenId).value = data.url;
      if (status) {
        status.textContent = 'تصویر با موفقیت ثبت شد ✓';
        status.style.color = 'var(--green)';
      }
    } catch(err) {
      if (status) {
        status.textContent = 'خطا در آپلود تصویر';
        status.style.color = 'var(--red)';
      }
      if (window.logEvent) window.logEvent('UPLOAD', 'imgFail', { err: err.message || err });
    }
  },

  // ══════════════════════════════════════════════════════════════════════
  //  محافظ دوبار-ارسال و پیام خطای داخل فرم
  //  ⚠️ قبلاً هیچ‌کدام از توابع ارسال محافظ نداشت: دوبار ضربه روی «ثبت سیگنال» یا
  //  «انتشار مقاله» دو ردیف می‌ساخت (روی موبایل زیاد پیش می‌آید). حالا تا وقتی درخواست
  //  قبلی تمام نشده، ضربه‌ی بعدی نادیده گرفته می‌شود و دکمه‌ی درحال‌ارسال غیرفعال است.
  //  خطای فرم داخل خود فرم نشان داده می‌شود تا داده‌ی کاربر از بین نرود.
  // ══════════════════════════════════════════════════════════════════════
  _busy: {},
  _once(key, onclickFragment, fn) {
    if (this._busy[key]) return Promise.resolve();
    this._busy[key] = true;
    const btn = onclickFragment ? document.querySelector(`[onclick*="${onclickFragment}"]`) : null;
    const prev = btn ? { html: btn.innerHTML, disabled: btn.disabled } : null;
    if (btn) {
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      btn.innerHTML = '⏳ در حال ارسال…';
    }
    return Promise.resolve().then(fn).finally(() => {
      this._busy[key] = false;
      if (btn && btn.isConnected) {
        btn.disabled = prev.disabled;
        btn.removeAttribute('aria-busy');
        btn.innerHTML = prev.html;
      }
    });
  },
  _formMsg(id, text) {
    const el = document.getElementById(id);
    if (!el) { if (text) this.notice(text); return; }
    el.textContent = String(text || '');
    el.style.display = text ? 'block' : 'none';
  },

  submitNewSignal() {
    return this._once('signal', 'Modals.submitNewSignal()', () => this._submitNewSignal_impl());
  },

  async _submitNewSignal_impl() {
    const coin = document.getElementById('newCoin').value.trim();
    this._formMsg('sigFormMsg', '');
    if (!coin) {
      this._formMsg('sigFormMsg', 'نماد کوین الزامی است');
      return;
    }

    const payload = {
      coin,
      channel: document.getElementById('newChannel').value,
      before_img: document.getElementById('signalBeforeImg').value || null,
      contract_address: document.getElementById('newCA').value.trim() || null,
      buy_link: document.getElementById('newBuyLink').value.trim() || null,
      note: document.getElementById('newNote').value.trim() || null,
      tier: 'free',
      outcome_status: 'open'
    };

    let res;
    try {
      res = await API.createSignal(payload);
    } catch (e) {
      // قطع شبکه: فرم باز می‌ماند و اطلاعات کاربر حفظ می‌شود
      this.haptic('error');
      this._formMsg('sigFormMsg', 'اتصال به سرور برقرار نشد. اطلاعات شما حفظ شده؛ دوباره تلاش کنید.');
      return;
    }
    if (res.ok) {
      this.haptic('success');
      this.closeModal();
      await App.loadSignals();
      Views.renderSignalsList();
      const session = await API.getSession();
      if (session) {
        App.state.session = session;
        App.updateUserInterface();
      }
    } else {
      const data = await res.json().catch(() => ({}));
      this.haptic('error');
      this._formMsg('sigFormMsg', data.error || 'خطا در ثبت سیگنال');
    }
  },

  // ================= مدال افزودن مقاله و انتشار =================
  // ══════════════════════════════════════════════════════════════════════
  //  ارسال مقاله به کاربران بات (فاز C — تیک ادمین)
  //  فقط مدیر ارشد؛ پیش‌فرض خاموش؛ همیشه با تأییدیه‌ی تعداد دقیق. اگر شمارش
  //  دریافت‌کنندگان ممکن نشد، *چیزی منتشر/ارسال نمی‌شود* (fail-safe).
  // ══════════════════════════════════════════════════════════════════════
  isSuperAdmin() {
    return Boolean(window.App?.state?.session?.is_super_admin === true);
  },

  // پیام تک‌دکمه‌ای — جایگزین TGBridge.showAlert (که روی بعضی کلاینت‌ها قابل‌اتکا نیست)
  notice(message) {
    return this.confirmAction(message, { title: 'اطلاع', confirmText: 'باشه', danger: false, hideCancel: true });
  },

  // برمی‌گرداند: 'yes' (ارسال شود) | 'publish-only' (فقط انتشار، ارسال خاموش است) | 'no'
  async _confirmAnnounce({ allowPublishOnly = true } = {}) {
    const { headers } = this.getAuthContext();
    let pv;
    try {
      const r = await fetch('/site/content/announce-preview', { headers });
      if (!r.ok) throw new Error('http ' + r.status);
      pv = await r.json();
    } catch (e) {
      if (window.MHLog) MHLog.warn('MODALS', 'announcePreviewFail', { err: e.message || String(e) });
      await this.notice('شمارش دریافت‌کنندگان ممکن نشد؛ هیچ اقدامی انجام نشد. دوباره تلاش کنید.');
      return 'no';
    }
    if (!pv.enabled) {
      if (!allowPublishOnly) {
        await this.notice('ارسال اعلان‌ها خاموش است (دستور /notifyctl on در ربات).');
        return 'no';
      }
      const ok = await this.confirmAction('ارسال اعلان‌ها خاموش است. مقاله بدون ارسال به کاربران منتشر شود؟',
        { title: 'ارسال خاموش است', confirmText: 'انتشار بدون ارسال', danger: false });
      return ok ? 'publish-only' : 'no';
    }
    const msg = pv.dry_run
      ? `حالت آزمایشی روشن است: فقط برای ${pv.will_send_to} مدیر ارسال می‌شود. ادامه؟`
      : `این مقاله برای ${pv.audience} کاربر ارسال می‌شود (حدود ${pv.eta_minutes} دقیقه، در ساعت سکوت ۲۳ تا ۸ به تأخیر می‌افتد). ادامه می‌دهید؟`;
    const ok = await this.confirmAction(msg, { title: 'ارسال به کاربران بات', confirmText: 'بله، ارسال کن', danger: false });
    return ok ? 'yes' : 'no';
  },

  _announceMessage(a) {
    if (!a) return null;
    if (a.status === 'queued') return a.dry_run ? 'آزمایشی: برای مدیران در صف ارسال قرار گرفت ✅'
                                                 : `ارسال شروع شد ✅ — ${a.queued} پیام در صف قرار گرفت.`;
    if (a.status === 'already') return 'این مقاله قبلاً برای کاربران ارسال شده است.';
    if (a.status === 'disabled') return 'ارسال اعلان‌ها خاموش است؛ مقاله ارسال نشد.';
    return 'ارسال با خطا مواجه شد. از صفحه‌ی مقاله دوباره تلاش کنید.';
  },

  announceArticleAction(articleId) {
    return this._once(`ann-${articleId}`, `Modals.announceArticleAction(${articleId})`, () => this._announceArticleAction_impl(articleId));
  },

  async _announceArticleAction_impl(articleId) {
    const decision = await this._confirmAnnounce({ allowPublishOnly: false });
    if (decision !== 'yes') return;
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/content/articles/${articleId}/announce`, { method: 'POST', headers });
      const d = await resp.json().catch(() => ({}));
      if (window.MHLog) MHLog.info('MODALS', 'announceHttp', { id: articleId, status: resp.status, st: d.status });
      this.haptic(resp.ok ? 'success' : 'error');
      if (window.Views) Views.closeBottomSheet();
      App.state.articles = [];
      if (window.Views) await Views.renderAcademy();
      await this.notice(resp.ok ? this._announceMessage(d) : (d.error || 'ارسال ناموفق بود'));
    } catch (e) {
      this.haptic('error');
      await this.notice('خطا در برقراری ارتباط با سرور');
    }
  },

  openAddArticleModal() {
    this.haptic('selection');

    document.getElementById('modalTitle').textContent = 'انتشار مقاله در آکادمی';
    document.getElementById('modalBody').innerHTML = `
      <div class="field">
        <label>عنوان مقاله:</label>
        <input id="articleTitle" placeholder="مثلاً روانشناسی رفتار تریدر در میم‌کوین‌ها...">
      </div>
      <div class="field">
        <label>تصویر شاخص مقاله:</label>
        <input type="file" id="articlePhotoInput" accept="image/*" onchange="Modals.handleImageUpload(this, 'articleHeaderImg', 'articleUploadStatus')">
        <input type="hidden" id="articleHeaderImg">
        <div id="articleUploadStatus" style="font-size:11px; color:var(--text-muted); margin-top:5px;">فرمت‌های مجاز: JPG, PNG</div>
      </div>
      <div class="field">
        <label>متن کامل مقاله:</label>
        <textarea id="articleBody" rows="7" placeholder="محتوای آموزشی، تجربیات تحلیلی، استراتژی‌های مدیریت ریسک..."></textarea>
      </div>
      ${this.isSuperAdmin() ? `
      <label style="display:flex; gap:8px; align-items:flex-start; margin:4px 0 12px; font-size:12px; cursor:pointer;">
        <input type="checkbox" id="articleAnnounce" style="margin-top:2px; width:22px; height:22px; flex-shrink:0; accent-color:var(--accent);">
        <span>📣 ارسال به همه‌ی کاربران بات در پیام خصوصی<br>
          <small style="color:var(--text-muted);">پیش‌فرض خاموش — برای هر مقاله جدا. قبل از ارسال، تعداد دقیق و تأییدیه نشان داده می‌شود.</small></span>
      </label>` : ''}
      <div id="artFormMsg" role="alert" style="display:none; font-size:12px; line-height:1.7; padding:8px 10px; border-radius:var(--radius-sm); background:var(--red-subtle); color:var(--red); margin-bottom:10px;"></div>
      <button class="btn btn-primary" id="btnSubmitArticle" onclick="Modals.submitNewArticle()">انتشار مقاله</button>
    `;
    this._enhanceFileInputs();
    document.getElementById('modalOverlay').classList.add('show');
  },

  submitNewArticle() {
    return this._once('article', 'Modals.submitNewArticle()', () => this._submitNewArticle_impl());
  },

  async _submitNewArticle_impl() {
    const title = document.getElementById('articleTitle').value.trim();
    const body = document.getElementById('articleBody').value.trim();
    const image = document.getElementById('articleHeaderImg').value || null;

    if (!title || !body) {
      this._formMsg('artFormMsg', 'عنوان و متن مقاله الزامی است');
      return;
    }

    // تیک ارسال همگانی: فقط مدیر ارشد؛ و فقط بعد از تأییدیه‌ی صریح با تعداد دقیق.
    let announce = false;
    const tick = document.getElementById('articleAnnounce');
    if (tick && tick.checked && this.isSuperAdmin()) {
      const decision = await this._confirmAnnounce();
      if (decision === 'no') return;            // کاربر منصرف شد/شمارش ممکن نشد ⇒ هیچ‌چیز منتشر نمی‌شود
      announce = decision === 'yes';
    }

    const { token, initData, telegramId, headers } = this.getAuthContext();

    const payload = {
      title: title,
      body: body,
      image: image,
      init_data: initData,
      telegram_id: telegramId
    };
    if (announce) payload.announce = true;

    try {
      const resp = await fetch('/site/content/articles', {
        method: 'POST',
        headers: headers,
        body: JSON.stringify(payload)
      });

      if (!resp.ok) {
        const d = await resp.json().catch(() => ({}));
        this.haptic('error');
        this._formMsg('artFormMsg', d.error || ('خطا در انتشار مقاله (کد ' + resp.status + ')'));
        return;
      }

      const result = await resp.json().catch(() => ({}));
      this.haptic('success');
      this.closeModal();
      App.state.articles = [];
      await Views.renderAcademy();
      if (announce && result.announce) await this.notice('مقاله منتشر شد. ' + this._announceMessage(result.announce));
    } catch (e) {
      this.haptic('error');
      this._formMsg('artFormMsg', 'اتصال به سرور برقرار نشد. مطالب شما حفظ شده؛ دوباره تلاش کنید.');
    }
  },

  deleteArticleAction(articleId) {
    return this._once(`delart-${articleId}`, `Modals.deleteArticleAction(${articleId})`, () => this._deleteArticleAction_impl(articleId));
  },

  async _deleteArticleAction_impl(articleId) {
    const conf = await this.confirmAction('آیا از حذف این مقاله مطمئن هستید؟');
    if (!conf) return;

    const { headers } = this.getAuthContext();

    try {
      const resp = await fetch(`/site/content/articles/${articleId}`, {
        method: 'DELETE',
        headers: headers
      });

      if (resp.ok) {
        this.haptic('success');
        if (window.Views && typeof Views.closeBottomSheet === 'function') {
          Views.closeBottomSheet();
        }
        App.state.articles = [];
        await Views.renderAcademy();
      } else {
        if (window.TGBridge) TGBridge.showAlert('خطا در حذف مقاله');
      }
    } catch (e) {
      if (window.TGBridge) TGBridge.showAlert('خطا در ارتباط با سرور');
    }
  },

  // ================= مدال ویرایش نتیجه سیگنال =================
  openUpdateResult(signalId) {
    this.haptic('selection');

    Views.closeBottomSheet();
    const s = (App.state.signals || []).find(item => item.id === signalId);
    if (!s) return;

    document.getElementById('modalTitle').textContent = `بروزرسانی وضعیت ${s.coin || ''}`;
    document.getElementById('modalBody').innerHTML = `
      <div class="field">
        <label>درصد سود یا نتیجه نهایی:</label>
        <input id="updResult" class="mono" value="${escapeHtml(s.result || '')}" placeholder="مثلاً +240% یا تارگت نهایی">
      </div>
      <div class="field">
        <label>وضعیت بسته شدن پوزیشن:</label>
        <select id="updStatus">
          <option value="win" ${s.outcome_status === 'win' ? 'selected' : ''}>✅ برد با سود (Win)</option>
          <option value="loss" ${s.outcome_status === 'loss' ? 'selected' : ''}>❌ فعال‌سازی استاپ (Loss)</option>
          <option value="open" ${s.outcome_status === 'open' ? 'selected' : ''}>⏳ در جریان (Open)</option>
        </select>
      </div>
      <button class="btn btn-primary" onclick="Modals.submitUpdateResult(${s.id})">ثبت و ذخیره تغییرات</button>
    `;
    document.getElementById('modalOverlay').classList.add('show');
  },

  submitUpdateResult(signalId) {
    return this._once(`result-${signalId}`, 'Modals.submitUpdateResult(', () => this._submitUpdateResult_impl(signalId));
  },

  async _submitUpdateResult_impl(signalId) {
    const result = document.getElementById('updResult').value.trim();
    const status = document.getElementById('updStatus').value;

    let res;
    try {
      res = await API.updateSignalResult(signalId, result, status);
    } catch (e) {
      this.haptic('error');
      this.notice('اتصال به سرور برقرار نشد. دوباره تلاش کنید.');
      return;
    }
    if (res.ok) {
      this.haptic('success');
      this.closeModal();
      await App.loadSignals();
      Views.renderSignalsList();
    } else {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert('خطا در ثبت نتیجه');
    }
  },

  deleteSignalAction(id) {
    return this._once(`delsig-${id}`, `Modals.deleteSignalAction(${id})`, () => this._deleteSignalAction_impl(id));
  },

  async _deleteSignalAction_impl(id) {
    if (window.MHLog) MHLog.info('MODALS', 'deleteConfirmShown', { sid: id });
    const conf = await this.confirmAction('آیا از حذف این سیگنال مطمئن هستید؟ این عمل قابل بازگشت نیست.');
    if (window.MHLog) MHLog.info('MODALS', 'deleteConfirmResult', { sid: id, confirmed: conf });
    if (!conf) return;

    let resp;
    try {
      resp = await API.deleteSignal(id);
    } catch (e) {
      if (window.MHLog) MHLog.error('MODALS', 'deleteNetworkErr', { sid: id, err: e.message || e });
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert('خطا در ارتباط با سرور');
      return;
    }

    if (window.MHLog) MHLog.info('MODALS', 'deleteHttp', { sid: id, status: resp.status, ok: resp.ok });

    if (resp.ok) {
      this.haptic('success');
      Views.closeBottomSheet();
      await App.loadSignals();
      Views.renderSignalsList();
    } else {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert('خطا در حذف سیگنال — کد ' + resp.status);
    }
  },

  // ================= مدال مدیریت کادر و اعضای تیم =================
  async openManageStaffModal() {
    this.haptic('selection');
    this.currentStaffFilter = 'all';

    document.getElementById('modalTitle').textContent = 'مدیریت کادر و نقش‌های فعال';
    document.getElementById('modalBody').innerHTML = `
      <div style="background:var(--bg); border:1px solid var(--border); border-radius:var(--radius-md); padding:14px; margin-bottom:14px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
          <span style="font-size:12.5px; font-weight:700; color:var(--text);">➕ اعطا یا تغییر نقش کاربر</span>
        </div>
        <div class="field" style="margin-bottom:8px;">
          <label>شناسه عددی تلگرام (User ID):</label>
          <input id="staffUserId" class="mono" placeholder="مثلاً 123456789" autocomplete="off">
        </div>
        <div class="field" style="margin-bottom:12px;">
          <label>سطح دسترسی و نقش:</label>
          <select id="staffRole">
            <option value="admin">👑 Admin (مدیریت کامل سیستم)</option>
            <option value="vip_helper">💎 VIP Helper (دسترسی کمکی)</option>
            <option value="og">👑 Memeland OG (۵۰ کال موفق)</option>
            <option value="alpha">🚀 Alpha Master (۱۵ کال موفق)</option>
            <option value="guardian">🦈 Guardian (۸ کال موفق)</option>
            <option value="explorer">🐸 Explorer (۵ کال موفق)</option>
          </select>
        </div>
        <button class="btn btn-primary" onclick="Modals.submitAddStaff()">اعمال و ذخیره نقش</button>
      </div>

      <div class="filter-scroll" style="margin-bottom:10px;">
        <button class="chip active" id="staffFilter-all" onclick="Modals.filterStaff('all')">همه اعضا</button>
        <button class="chip" id="staffFilter-admin" onclick="Modals.filterStaff('admin')">مدیران</button>
        <button class="chip" id="staffFilter-helper" onclick="Modals.filterStaff('helper')">دستیاران</button>
        <button class="chip" id="staffFilter-traders" onclick="Modals.filterStaff('traders')">تریدرهای ویژه</button>
      </div>

      <div>
        <div id="staffListContainer" style="display:flex; flex-direction:column; gap:8px;">
          <div style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال بارگذاری لیست اعضا...</div>
        </div>
      </div>
    `;
    document.getElementById('modalOverlay').classList.add('show');
    await this.loadStaffList();
  },

  filterStaff(type) {
    this.haptic('selection');
    this.currentStaffFilter = type;
    document.querySelectorAll('[id^="staffFilter-"]').forEach(el => el.classList.remove('active'));
    document.getElementById(`staffFilter-${type}`)?.classList.add('active');
    this.renderStaffRows();
  },

  async loadStaffList() {
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch('/site/staff', { headers });
      if (!resp.ok) throw new Error();
      const list = await resp.json();
      App.state.staffList = list;
      this.renderStaffRows();
    } catch (e) {
      const cont = document.getElementById('staffListContainer');
      if (cont) cont.innerHTML = '<div style="text-align:center; padding:20px; font-size:12px; color:var(--red);">خطا در دریافت لیست مدیران</div>';
    }
  },

  renderStaffRows() {
    const cont = document.getElementById('staffListContainer');
    if (!cont) return;

    let list = App.state.staffList || [];
    const filter = this.currentStaffFilter;

    if (filter === 'admin') {
      list = list.filter(x => x.role === 'admin' || x.is_super);
    } else if (filter === 'helper') {
      list = list.filter(x => x.role === 'vip_helper');
    } else if (filter === 'traders') {
      list = list.filter(x => ['og', 'alpha', 'guardian', 'explorer'].includes(x.role));
    }

    if (!list.length) {
      cont.innerHTML = `
        <div style="text-align:center; padding:24px 10px; background:var(--bg); border:1px dashed var(--border); border-radius:var(--radius-md); font-size:11.5px; color:var(--text-muted);">
          عضوی در این دسته‌بندی یافت نشد.
        </div>
      `;
      return;
    }

    const roleBadgeMap = {
      admin: '👑 مدیر',
      vip_helper: '💎 دستیار',
      og: '👑 OG',
      alpha: '🚀 Alpha',
      guardian: '🦈 Guardian',
      explorer: '🐸 Explorer'
    };

    cont.innerHTML = list.map(item => {
      const roleText = escapeHtml(item.is_super ? '👑 Super Admin' : (roleBadgeMap[item.role] || item.role));
      const isSuper = Boolean(item.is_super);
      const displayName = escapeHtml(item.first_name || `کاربر ${item.user_id}`);
      const username = escapeHtml(item.username || `ID: ${item.user_id}`);
      const roleKey = item.role || 'rookie';
      const userId = escapeHtml(String(item.user_id));

      return `
        <div class="card-atomic" style="margin:0; padding:10px 12px; cursor:default;">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <div style="display:flex; align-items:center; gap:10px;">
              <div class="avatar-frame theme-${roleKey}" style="width:38px !important; height:38px !important; min-width:38px !important; min-height:38px !important;">
                <div style="font-size:16px;">${isSuper ? '👑' : (window.AvatarRenderer ? AvatarRenderer.getRoleMiniBadge(roleKey) : '👤')}</div>
              </div>
              <div>
                <div style="font-size:12.5px; font-weight:700; color:var(--text); line-height:1.3;">
                  ${displayName}
                </div>
                <div style="font-size:10.5px; color:var(--text-muted); display:flex; align-items:center; gap:6px; margin-top:2px;">
                  <span class="mono">${username}</span>
                  <span style="opacity:0.4;">•</span>
                  <span class="mono" style="cursor:pointer; text-decoration:underline;" onclick="event.stopPropagation(); Views.copyContract('${userId}')">${userId}</span>
                </div>
              </div>
            </div>

            <div style="display:flex; align-items:center; gap:6px;">
              <span class="badge-vip" style="font-size:9.5px; padding:2px 7px;">${roleText}</span>
              ${!isSuper ? `
                <button class="btn-del-staff" style="padding:4px 8px; font-size:10px;" onclick="Modals.removeStaffAction(${item.user_id})">حذف</button>
              ` : ''}
            </div>
          </div>
        </div>
      `;
    }).join('');
  },

  submitAddStaff() {
    return this._once('staff', 'Modals.submitAddStaff(', () => this._submitAddStaff_impl());
  },

  async _submitAddStaff_impl() {
    const uid = document.getElementById('staffUserId').value.trim();
    const role = document.getElementById('staffRole').value;
    if (!uid || !/^\d+$/.test(uid)) {
      if (window.TGBridge) TGBridge.showAlert('شناسه عددی تلگرام باید صرفاً شامل ارقام باشد');
      return;
    }

    const { headers } = this.getAuthContext();

    const resp = await fetch('/site/staff', {
      method: 'POST',
      headers: headers,
      body: JSON.stringify({ user_id: parseInt(uid), role })
    });

    if (resp.ok) {
      this.haptic('success');
      if (window.TGBridge) TGBridge.showAlert('نقش با موفقیت اعمال شد');
      document.getElementById('staffUserId').value = '';
      await this.loadStaffList();
    } else {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert('خطا در اعمال نقش');
    }
  },

  async removeStaffAction(uid) {
    const conf = await this.confirmAction(`آیا از سلب دسترسی کاربر ${uid} اطمینان دارید؟`);
    if (!conf) return;

    const { headers } = this.getAuthContext();

    const resp = await fetch(`/site/staff/${uid}`, {
      method: 'DELETE',
      headers: headers
    });
    if (window.MHLog) MHLog.info('MODALS', 'staffRemoveHttp', { uid, status: resp.status, ok: resp.ok });

    if (resp.ok) {
      this.haptic('success');
      await this.loadStaffList();
    } else {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert('امکان حذف این کاربر وجود ندارد');
    }
  },

  // ================= مدیریت دستی اشتراک VIP =================
  async openManageVipModal() {
    this.haptic('selection');
    document.getElementById('modalTitle').textContent = '👑 مدیریت اشتراک VIP';
    document.getElementById('modalBody').innerHTML = `
      <div class="card-atomic" style="margin:0 0 14px; padding:14px;">
        <div style="font-size:13px; font-weight:800; margin-bottom:12px;">➕ اعطای عضویت جدید</div>
        <div class="field">
          <label for="vipGrantUserId">شناسه عددی تلگرام</label>
          <input id="vipGrantUserId" class="mono" inputmode="numeric" autocomplete="off" placeholder="مثلاً 2088114041">
        </div>
        <div class="field">
          <label for="vipGrantDays">مدت اشتراک (روز)</label>
          <input id="vipGrantDays" type="number" min="1" max="36500" step="1" inputmode="numeric" placeholder="مثلاً 30">
        </div>
        <div class="field">
          <label for="vipGrantNote">یادداشت (اختیاری)</label>
          <textarea id="vipGrantNote" rows="2" maxlength="500" placeholder="توضیح کوتاه برای سابقه عضویت"></textarea>
        </div>
        <div id="vipGrantMessage" role="alert" style="display:none; font-size:12px; line-height:1.7; margin:0 0 10px; color:var(--red);"></div>
        <button class="btn btn-primary" id="vipGrantSubmit" style="width:100%; min-height:46px;" onclick="Modals.submitVipGrant()">اعطای عضویت VIP</button>
      </div>

      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; margin:0 2px 10px;">
        <div style="font-size:13px; font-weight:800;">اعضای فعال</div>
        <button class="btn btn-secondary" style="min-height:38px; padding:7px 12px;" onclick="Modals.loadVipList()">↻ تازه‌سازی</button>
      </div>
      <div id="vipListContainer" style="display:flex; flex-direction:column; gap:9px;">
        <div style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت اعضای VIP...</div>
      </div>
    `;
    document.getElementById('modalOverlay').classList.add('show');
    await this.loadVipList();
  },

  async loadVipList() {
    const { headers } = this.getAuthContext();
    const cont = document.getElementById('vipListContainer');
    if (cont) cont.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-muted);">در حال بارگذاری...</div>';
    try {
      const resp = await fetch('/site/vip', { headers });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.error || 'دریافت فهرست VIP ناموفق بود');
      }
      this.vipList = await resp.json();
      this.renderVipRows();
    } catch (e) {
      const target = document.getElementById('vipListContainer');
      if (target) target.innerHTML = `<div role="alert" style="padding:18px; text-align:center; color:var(--red); font-size:12px;">${escapeHtml(e.message || 'خطا در دریافت فهرست VIP')}</div>`;
    }
  },

  renderVipRows() {
    const cont = document.getElementById('vipListContainer');
    if (!cont) return;
    const list = this.vipList || [];
    if (!list.length) {
      cont.innerHTML = `
        <div style="padding:24px 14px; text-align:center; background:var(--bg); border:1px dashed var(--border); border-radius:var(--radius-md); color:var(--text-muted); font-size:12px;">
          هنوز عضویت VIP فعالی ثبت نشده است.
        </div>
      `;
      return;
    }

    const planLabels = {
      trial: '🎁 آزمایشی',
      monthly: '📅 یک‌ماهه',
      quarterly: '📅 سه‌ماهه',
      yearly: '📅 یک‌ساله',
      lifetime: '♾️ مادام‌العمر',
      custom: 'اشتراک مدت‌دار'
    };
    const formatDate = value => {
      if (!value) return '—';
      const date = new Date(value);
      return Number.isNaN(date.getTime()) ? '—' : date.toLocaleDateString('fa-IR');
    };

    cont.innerHTML = list.map(item => {
      const uid = Number(item.telegram_id);
      const safeUid = Number.isSafeInteger(uid) && uid > 0 ? uid : 0;
      const name = escapeHtml(item.display_name || `کاربر ${safeUid}`);
      const username = item.username ? '@' + escapeHtml(String(item.username).replace(/^@/, '')) : '';
      const plan = escapeHtml(planLabels[item.plan_key] || item.plan_key || '—');
      const lifetime = item.expires_at === null;
      const remaining = lifetime ? 'مادام‌العمر' : `${Number(item.days_remaining) || 0} روز باقی‌مانده`;
      const expiry = lifetime ? 'بدون تاریخ انقضا' : formatDate(item.expires_at);
      const started = formatDate(item.started_at);
      return `
        <article class="card-atomic" style="margin:0; padding:13px; cursor:default;">
          <div style="display:flex; align-items:flex-start; justify-content:space-between; gap:10px;">
            <div style="min-width:0;">
              <div style="font-size:13px; font-weight:800; color:var(--text); overflow-wrap:anywhere;">${name}</div>
              <div style="font-size:11px; color:var(--text-muted); margin-top:3px;">
                <span class="mono">${username || 'کاربر تلگرام'}</span>
                <span style="opacity:.55;"> · </span>
                <span class="mono">${safeUid}</span>
              </div>
            </div>
            <span style="flex:none; padding:5px 9px; border-radius:999px; background:var(--green-subtle); color:var(--green); font-size:10px; font-weight:800;">فعال</span>
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:7px 14px; margin-top:11px; font-size:11px; line-height:1.7; color:var(--text-muted);">
            <span>پلن: <b style="color:var(--text);">${plan}</b></span>
            <span>شروع: <b style="color:var(--text);">${started}</b></span>
            <span>انقضا: <b style="color:var(--text);">${expiry}</b></span>
          </div>
          <div style="margin-top:8px; font-size:12px; font-weight:800; color:${lifetime ? 'var(--green)' : 'var(--gold)'};">⏳ ${remaining}</div>
          <div style="display:grid; grid-template-columns:minmax(80px,1fr) auto auto; gap:7px; align-items:center; margin-top:12px;">
            <input id="vipExtendDays-${safeUid}" type="number" min="1" max="36500" step="1" inputmode="numeric" placeholder="روز تمدید" aria-label="تعداد روز تمدید" style="min-width:0; min-height:42px; padding:8px; border-radius:var(--radius-sm); border:1px solid var(--border); background:var(--bg); color:var(--text);">
            <button class="btn btn-primary" id="vipExtendBtn-${safeUid}" style="min-height:42px; padding:8px 12px;" onclick="Modals.extendVipAction(${safeUid})">تمدید</button>
            <button class="btn" id="vipRevokeBtn-${safeUid}" style="min-height:42px; padding:8px 12px; background:var(--red-subtle); color:var(--red); border:1px solid rgba(244,63,95,.25);" onclick="Modals.revokeVipAction(${safeUid})">لغو</button>
          </div>
        </article>
      `;
    }).join('');
  },

  async submitVipGrant() {
    const uidText = (document.getElementById('vipGrantUserId')?.value || '').trim();
    const daysText = (document.getElementById('vipGrantDays')?.value || '').trim();
    const note = (document.getElementById('vipGrantNote')?.value || '').trim();
    const message = document.getElementById('vipGrantMessage');
    const button = document.getElementById('vipGrantSubmit');
    const uid = Number(uidText);
    const days = Number(daysText);
    if (!/^\d{1,19}$/.test(uidText) || !Number.isSafeInteger(uid) || uid <= 0 ||
        !Number.isInteger(days) || days < 1 || days > 36500) {
      if (message) {
        message.textContent = 'شناسه تلگرام و تعداد روز معتبر را وارد کنید.';
        message.style.display = 'block';
      }
      return;
    }

    const { headers } = this.getAuthContext();
    const originalButtonText = button?.textContent || 'اعطای عضویت VIP';
    if (button) {
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.textContent = 'در حال ثبت...';
    }
    try {
      const resp = await fetch('/site/vip', {
        method: 'POST',
        headers,
        body: JSON.stringify({ user_id: uid, days, note })
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'ثبت عضویت انجام نشد');
      this.haptic('success');
      const successText = body.group_invite_status === 'sent'
        ? 'عضویت ثبت شد و لینک دعوت گروه برای کاربر ارسال شد.'
        : body.group_invite_status === 'failed'
          ? 'عضویت ثبت شد، اما ارسال لینک گروه ناموفق بود؛ جاب دوباره تلاش می‌کند.'
          : 'عضویت VIP با موفقیت ثبت شد.';
      if (message) {
        message.style.display = 'block';
        message.style.color = body.group_invite_status === 'failed' ? 'var(--gold)' : 'var(--green)';
        message.textContent = successText;
      }
      document.getElementById('vipGrantUserId').value = '';
      document.getElementById('vipGrantDays').value = '';
      document.getElementById('vipGrantNote').value = '';
      await this.loadVipList();
      const refreshedMessage = document.getElementById('vipGrantMessage');
      if (refreshedMessage) {
        refreshedMessage.style.display = 'block';
        refreshedMessage.style.color = 'var(--green)';
        refreshedMessage.textContent = successText;
      }
    } catch (e) {
      this.haptic('error');
      if (message) {
        message.style.display = 'block';
        message.style.color = 'var(--red)';
        message.textContent = e.message || 'خطا در ثبت عضویت VIP';
      } else if (window.TGBridge) {
        TGBridge.showAlert(e.message || 'خطا در ثبت عضویت VIP');
      }
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute('aria-busy');
        button.textContent = originalButtonText;
      }
    }
  },

  async extendVipAction(uid) {
    const input = document.getElementById(`vipExtendDays-${uid}`);
    const button = document.getElementById(`vipExtendBtn-${uid}`);
    const days = Number(input?.value);
    if (!Number.isInteger(days) || days < 1 || days > 36500) {
      if (window.TGBridge) TGBridge.showAlert('تعداد روز تمدید باید بین ۱ تا ۳۶۵۰۰ باشد.');
      return;
    }
    if (button?.disabled) return;
    const originalText = button?.textContent || 'تمدید';
    if (button) {
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.textContent = 'در حال تمدید...';
    }
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/vip/${uid}/extend`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ days })
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'تمدید عضویت ناموفق بود');
      this.haptic('success');
      await this.loadVipList();
      const message = body.group_invite_status === 'failed'
        ? 'تمدید انجام شد، اما ارسال لینک گروه ناموفق بود؛ جاب دوباره تلاش می‌کند.'
        : body.group_invite_status === 'sent'
          ? 'عضویت تمدید و لینک دعوت جدید ارسال شد.'
          : 'عضویت با موفقیت تمدید شد.';
      if (window.TGBridge) TGBridge.showAlert(message);
    } catch (e) {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert(e.message || 'خطا در تمدید عضویت');
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute('aria-busy');
        button.textContent = originalText;
      }
    }
  },

  async revokeVipAction(uid) {
    const confirmed = await this.confirmAction(`آیا عضویت VIP کاربر ${uid} لغو شود؟`);
    if (!confirmed) return;
    const button = document.getElementById(`vipRevokeBtn-${uid}`);
    if (button?.disabled) return;
    const originalText = button?.textContent || 'لغو';
    if (button) {
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.textContent = 'در حال لغو...';
    }
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/vip/${uid}`, { method: 'DELETE', headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'لغو عضویت ناموفق بود');
      this.haptic('success');
      await this.loadVipList();
      const message = body.group_removal_status === 'failed'
        ? 'عضویت لغو شد، اما خروج از گروه ناموفق بود؛ جاب دوباره تلاش می‌کند.'
        : body.group_removal_status === 'removed'
          ? 'عضویت لغو شد و کاربر از گروه خارج شد.'
          : 'عضویت VIP لغو شد.';
      if (window.TGBridge) TGBridge.showAlert(message);
    } catch (e) {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert(e.message || 'خطا در لغو عضویت VIP');
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute('aria-busy');
        button.textContent = originalText;
      }
    }
  },

  // ================= تنظیمات پشتیبانی و گروه VIP =================
  async openSettingsModal() {
    this.haptic('selection');
    document.getElementById('modalTitle').textContent = '⚙️ تنظیمات پشتیبانی و VIP';
    document.getElementById('modalBody').innerHTML =
      '<div id="appSettingsContainer" style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت تنظیمات...</div>';
    document.getElementById('modalOverlay').classList.add('show');

    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch('/site/settings', { headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'دریافت تنظیمات ناموفق بود');
      this.renderAppSettings(body.settings || {});
    } catch (e) {
      const target = document.getElementById('appSettingsContainer');
      if (target) target.innerHTML =
        '<div role="alert" style="color:var(--red); line-height:1.8;">' +
        escapeHtml(e.message || 'خطا در دریافت تنظیمات') + '</div>';
    }
  },

  renderAppSettings(values) {
    const target = document.getElementById('appSettingsContainer');
    if (!target) return;
    const username = escapeHtml(values.support_username || '');
    const telegramId = escapeHtml(values.support_telegram_id || '');
    const message = escapeHtml(values.support_message || '');
    const groupId = escapeHtml(values.vip_group_id || '');

    target.style.textAlign = 'right';
    target.style.padding = '0';
    target.style.color = 'var(--text)';
    target.innerHTML =
      '<div style="padding:10px 12px; margin-bottom:14px; border-radius:var(--radius-md); background:var(--bg); color:var(--text-muted); font-size:11px; line-height:1.8;">' +
        'اولویت مقدارها: تنظیم ذخیره‌شده در دیتابیس، سپس متغیرهای .env و در نهایت پیش‌فرض امن. مقدار خالی به لایه بعدی برمی‌گردد.' +
      '</div>' +
      '<div class="field"><label for="appSettingUsername">یوزرنیم پشتیبانی (بدون @)</label>' +
        '<input id="appSettingUsername" dir="ltr" autocomplete="off" maxlength="32" value="' + username + '" placeholder="SupportUsername">' +
      '</div>' +
      '<div class="field"><label for="appSettingTelegramId">شناسه عددی پشتیبانی</label>' +
        '<input id="appSettingTelegramId" dir="ltr" inputmode="numeric" autocomplete="off" value="' + telegramId + '" placeholder="123456789">' +
      '</div>' +
      '<div class="field"><label for="appSettingMessage">متن پیام پشتیبانی (حداکثر ۵۰۰ نویسه)</label>' +
        '<textarea id="appSettingMessage" rows="4" maxlength="500">' + message + '</textarea>' +
      '</div>' +
      '<div class="field"><label for="appSettingVipGroupId">شناسه گروه VIP (اختیاری)</label>' +
        '<input id="appSettingVipGroupId" dir="ltr" inputmode="numeric" autocomplete="off" value="' + groupId + '" placeholder="-1001234567890">' +
      '</div>' +
      '<div id="appSettingsMessage" role="status" aria-live="polite" style="display:none; font-size:12px; line-height:1.8; margin:8px 0 12px;"></div>' +
      '<button class="btn btn-primary" id="appSettingsSave" style="width:100%; min-height:46px;" onclick="Modals.saveAppSettings()">ذخیره تنظیمات</button>';
  },

  async saveAppSettings() {
    const username = (document.getElementById('appSettingUsername')?.value || '').trim();
    const telegramId = (document.getElementById('appSettingTelegramId')?.value || '').trim();
    const messageText = document.getElementById('appSettingMessage')?.value || '';
    const groupId = (document.getElementById('appSettingVipGroupId')?.value || '').trim();
    const button = document.getElementById('appSettingsSave');
    const status = document.getElementById('appSettingsMessage');

    if (username && !/^[A-Za-z][A-Za-z0-9_]{4,31}$/.test(username)) {
      if (status) { status.textContent = 'یوزرنیم باید بدون @، بدون فاصله و بین ۵ تا ۳۲ نویسه باشد.'; status.style.display = 'block'; status.style.color = 'var(--red)'; }
      return;
    }
    if (telegramId && !/^[1-9][0-9]*$/.test(telegramId)) {
      if (status) { status.textContent = 'شناسه پشتیبانی باید عدد مثبت یا خالی باشد.'; status.style.display = 'block'; status.style.color = 'var(--red)'; }
      return;
    }
    if (messageText.length > 500) {
      if (status) { status.textContent = 'متن پشتیبانی نباید بیش از ۵۰۰ نویسه باشد.'; status.style.display = 'block'; status.style.color = 'var(--red)'; }
      return;
    }
    if (groupId && !/^-[1-9][0-9]{4,18}$/.test(groupId)) {
      if (status) { status.textContent = 'شناسه گروه VIP باید یک عدد منفی معتبر یا خالی باشد.'; status.style.display = 'block'; status.style.color = 'var(--red)'; }
      return;
    }

    const originalText = button?.textContent || 'ذخیره تنظیمات';
    if (button) {
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.textContent = 'در حال ذخیره...';
    }
    if (status) { status.style.display = 'none'; status.textContent = ''; }

    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch('/site/settings', {
        method: 'POST',
        headers,
        body: JSON.stringify({
          support_username: username,
          support_telegram_id: telegramId,
          support_message: messageText,
          vip_group_id: groupId
        })
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'ذخیره تنظیمات ناموفق بود');

      const values = body.settings || {};
      const usernameInput = document.getElementById('appSettingUsername');
      const telegramInput = document.getElementById('appSettingTelegramId');
      const messageInput = document.getElementById('appSettingMessage');
      const groupInput = document.getElementById('appSettingVipGroupId');
      if (usernameInput) usernameInput.value = values.support_username || '';
      if (telegramInput) telegramInput.value = values.support_telegram_id || '';
      if (messageInput) messageInput.value = values.support_message || '';
      if (groupInput) groupInput.value = values.vip_group_id || '';

      this.haptic('success');
      if (status) {
        status.textContent = 'تنظیمات با موفقیت ذخیره شد.';
        status.style.display = 'block';
        status.style.color = 'var(--green)';
      }
    } catch (e) {
      this.haptic('error');
      if (status) {
        status.textContent = e.message || 'خطا در ذخیره تنظیمات';
        status.style.display = 'block';
        status.style.color = 'var(--red)';
      } else if (window.TGBridge) {
        TGBridge.showAlert(e.message || 'خطا در ذخیره تنظیمات');
      }
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute('aria-busy');
        button.textContent = originalText;
      }
    }
  },

  closeModal() {
    const modal = document.getElementById('modalOverlay');
    if (modal) modal.classList.remove('show');
    // فوکوس به عنصری برمی‌گردد که مودال را باز کرد (کاربر صفحه‌کلید سر جای قبلی‌اش می‌ماند)
    const back = window.__modalTrigger;
    window.__modalTrigger = null;
    if (back && back.isConnected && typeof back.focus === 'function') { try { back.focus({ preventScroll: true }); } catch (e) {} }
    // اگه یه confirmAction معلقه و کاربر با دکمه‌ی ✕ (نه دو دکمه‌ی داخل
    // مودال) بست، Promise باید false برگرده، وگرنه برای همیشه معلق می‌مونه.
    if (this._confirmResolve) {
      const resolve = this._confirmResolve;
      this._confirmResolve = null;
      resolve(false);
    }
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
window.Modals = Modals;
if (window.MHLog) MHLog.info('BOOT', 'modals.js', { build: window.__MH_BUILD });
