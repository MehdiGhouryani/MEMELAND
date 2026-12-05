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

  _articleTextToDocument(value) {
    const lines = String(value || '').replace(/\r\n?/g, '\n').split('\n');
    const blocks = [];
    let paragraph = [];
    let listItems = [];
    let listOrdered = false;
    let faqQuestion = null;
    let faqAnswer = null;

    const flushParagraph = () => {
      const text = paragraph.join('\n').trim();
      if (text) blocks.push({ type: 'paragraph', text });
      paragraph = [];
    };
    const flushList = () => {
      if (listItems.length) blocks.push({ type: 'list', ordered: listOrdered, items: listItems });
      listItems = [];
    };
    const flushText = () => { flushParagraph(); flushList(); };
    const flushFaq = () => {
      if (!faqQuestion) return;
      if (faqAnswer && faqAnswer.trim()) {
        blocks.push({ type: 'faq', question: faqQuestion.trim(), answer: faqAnswer.trim() });
      } else {
        blocks.push({ type: 'paragraph', text: 'پرسش: ' + faqQuestion.trim() });
      }
      faqQuestion = null;
      faqAnswer = null;
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        flushFaq();
        flushText();
        continue;
      }

      const faqQ = line.match(/^(?:پرسش|سوال|سؤال|Q)\s*[:：]\s*(.+)$/i);
      const faqA = line.match(/^(?:پاسخ|جواب|A)\s*[:：]\s*(.+)$/i);
      const faqAEmpty = line.match(/^(?:پاسخ|جواب|A)\s*[:：]\s*$/i);
      if (faqQ) {
        flushFaq();
        flushText();
        faqQuestion = faqQ[1].trim();
        faqAnswer = '';
        continue;
      }
      if (faqA && faqQuestion && !faqAnswer) {
        faqAnswer = faqA[1].trim();
        continue;
      }
      if (faqAEmpty && faqQuestion && !faqAnswer) {
        continue;
      }

      const heading = line.match(/^(#{2,3})\s+(.+)$/);
      const bullet = line.match(/^[-*]\s+(.+)$/);
      const numbered = line.match(/^\d+[.)]\s+(.+)$/);
      const quote = line.startsWith('> ');
      if (faqQuestion) {
        if (faqAnswer && !heading && !bullet && !numbered && !quote) {
          faqAnswer += '\n' + rawLine;
          continue;
        }
        if (!faqAnswer && !heading && !bullet && !numbered && !quote) {
          faqAnswer = rawLine.trim();
          continue;
        }
        flushFaq();
      }

      if (heading) {
        flushText();
        blocks.push({ type: 'heading', level: heading[1].length, text: heading[2].trim() });
        continue;
      }
      if (quote) {
        flushText();
        blocks.push({ type: 'quote', text: line.slice(2).trim() });
        continue;
      }
      if (bullet || numbered) {
        flushParagraph();
        const ordered = Boolean(numbered);
        if (listItems.length && listOrdered !== ordered) flushList();
        if (!listItems.length) listOrdered = ordered;
        listItems.push((bullet || numbered)[1].trim());
        continue;
      }
      flushList();
      paragraph.push(rawLine);
    }
    flushFaq();
    flushText();
    return { schema_version: 1, blocks };
  },

  _articleDocumentToText(document, fallback = '') {
    if (!document || document.schema_version !== 1 || !Array.isArray(document.blocks)) {
      return String(fallback || '');
    }
    return document.blocks.map(block => {
      if (!block || typeof block !== 'object') return '';
      if (block.type === 'heading') return '#'.repeat(block.level === 3 ? 3 : 2) + ' ' + (block.text || '');
      if (block.type === 'quote') return '> ' + (block.text || '');
      if (block.type === 'faq') return 'پرسش: ' + (block.question || '') + '\nپاسخ: ' + (block.answer || '');
      if (block.type === 'list') {
        return (Array.isArray(block.items) ? block.items : []).map((item, index) =>
          block.ordered ? (index + 1) + '. ' + item : '- ' + item).join('\n');
      }
      if (block.type === 'paragraph') return String(block.text || '');
      return '';
    }).filter(Boolean).join('\n\n');
  },

  _articleEditorToolbarHtml() {
    return [
      '<div id="articleEditorToolbar" class="article-editor-toolbar" role="toolbar" aria-label="قالب‌بندی متن مقاله">',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;h2&quot;)">تیتر</button>',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;h3&quot;)">زیرتیتر</button>',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;quote&quot;)">نقل‌قول</button>',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;ul&quot;)">فهرست</button>',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;ol&quot;)">شماره‌گذاری</button>',
      '<button type="button" class="btn btn-secondary" onclick="Modals.applyArticleFormat(&quot;faq&quot;)">پرسش/پاسخ</button>',
      '<button type="button" id="articlePreviewToggle" class="btn btn-secondary" onclick="Modals.toggleArticlePreview()">پیش‌نمایش</button>',
      '</div>',
      '<small id="articleEditorHelp" class="article-editor-help">متن را انتخاب کنید و قالب دلخواه را بزنید؛ برای FAQ از «پرسش: ...» و خط بعد «پاسخ: ...» استفاده کنید.</small>',
      '<div id="articlePreview" class="article-editor-preview" hidden aria-live="polite">',
      '<div class="article-editor-preview-heading"><strong>پیش‌نمایش مقاله</strong><span>نمایش امن قبل از ذخیره</span></div>',
      '<div id="articlePreviewContent" class="article-reader-body"></div>',
      '</div>'
    ].join('');
  },

  applyArticleFormat(kind) {
    const textarea = document.getElementById('articleBody');
    if (!textarea) return;
    const value = String(textarea.value || '');
    const start = Number.isInteger(textarea.selectionStart) ? textarea.selectionStart : value.length;
    const end = Number.isInteger(textarea.selectionEnd) ? textarea.selectionEnd : start;
    const blockStart = value.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
    const newlineAt = value.indexOf('\n', Math.max(start, end));
    const blockEnd = newlineAt < 0 ? value.length : newlineAt;
    const selected = value.slice(blockStart, blockEnd);
    if (kind === 'faq') {
      const question = selected.replace(/\s+/g, ' ').trim();
      const formattedFaq = question
        ? 'پرسش: ' + question + '\nپاسخ: پاسخ را اینجا بنویسید'
        : 'پرسش: سوال خود را وارد کنید\nپاسخ: پاسخ را اینجا بنویسید';
      textarea.value = value.slice(0, blockStart) + formattedFaq + value.slice(blockEnd);
      textarea.focus();
      textarea.setSelectionRange(blockStart, blockStart + formattedFaq.length);
      return;
    }
    const lines = selected.split('\n');
    const stripPrefix = line => line.replace(/^(?:#{1,3}\s+|>\s+|[-*]\s+|\d+[.)]\s+)/, '');
    const formattedLines = lines.map((line, index) => {
      const text = stripPrefix(line);
      if (kind === 'h2') return '## ' + text;
      if (kind === 'h3') return '### ' + text;
      if (kind === 'quote') return '> ' + text;
      if (kind === 'ul') return '- ' + text;
      if (kind === 'ol') return (index + 1) + '. ' + text;
      if (kind === 'paragraph') return text;
      return line;
    });
    const formatted = formattedLines.join('\n');
    textarea.value = value.slice(0, blockStart) + formatted + value.slice(blockEnd);
    textarea.focus();
    textarea.setSelectionRange(blockStart, blockStart + formatted.length);
  },

  toggleArticlePreview() {
    const textarea = document.getElementById('articleBody');
    const toolbar = document.getElementById('articleEditorToolbar');
    const help = document.getElementById('articleEditorHelp');
    const preview = document.getElementById('articlePreview');
    const previewContent = document.getElementById('articlePreviewContent');
    const toggle = document.getElementById('articlePreviewToggle');
    if (!textarea || !preview || !previewContent || !toggle) return;

    if (preview.hidden) {
      const model = this._articleTextToDocument(textarea.value);
      previewContent.innerHTML = Views.renderArticleContent(model, '');
      preview.hidden = false;
      textarea.hidden = true;
      if (help) help.hidden = true;
      if (toolbar) toolbar.querySelectorAll('button:not(#articlePreviewToggle)').forEach(button => { button.disabled = true; });
      toggle.textContent = 'بازگشت به ویرایش';
    } else {
      preview.hidden = true;
      textarea.hidden = false;
      if (help) help.hidden = false;
      if (toolbar) toolbar.querySelectorAll('button:not(#articlePreviewToggle)').forEach(button => { button.disabled = false; });
      toggle.textContent = 'پیش‌نمایش';
      textarea.focus();
    }
  },

  _articleSeoSnippetPreviewHtml(articleId = null) {
    return [
      '<section class="article-seo-snippet" aria-label="پیش‌نمایش تقریبی نتیجه جست‌وجو">',
      '<div class="article-seo-snippet__header"><strong>پیش‌نمایش نتیجهٔ جست‌وجو</strong><span>تقریبی</span></div>',
      '<div class="article-seo-snippet__result">',
      '<div id="articleSeoPreviewSite" class="article-seo-snippet__site">آدرس صفحهٔ عمومی</div>',
      '<div id="articleSeoPreviewTitle" class="article-seo-snippet__title">عنوان مقاله</div>',
      '<div id="articleSeoPreviewDescription" class="article-seo-snippet__description">خلاصهٔ مقاله اینجا نمایش داده می‌شود.</div>',
      '</div>',
      '<div class="article-seo-snippet__footer">',
      '<span id="articleSeoDescriptionCounter">۰ از ۳۰۰ نویسه</span>',
      '<span>گوگل ممکن است snippet دیگری انتخاب کند.</span>',
      '</div>',
      '</section>'
    ].join('');
  },

  _articleSourcesToText(sources) {
    return (Array.isArray(sources) ? sources : [])
      .map(source => String(source.label || '') + ' | ' + String(source.url || ''))
      .join('\n');
  },

  _articleSourcesFromText(value) {
    const lines = String(value || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    if (lines.length > 10) return { error: 'حداکثر ۱۰ منبع قابل ثبت است.' };
    const sources = [];
    const seen = new Set();
    for (const [index, line] of lines.entries()) {
      const separator = line.indexOf('|');
      if (separator <= 0 || separator === line.length - 1) {
        return { error: 'قالب منبع شمارهٔ ' + (index + 1) + ' باید «عنوان | https://…» باشد.' };
      }
      const label = line.slice(0, separator).trim();
      const rawUrl = line.slice(separator + 1).trim();
      if (!label || label.length > 180 || rawUrl.length > 2048) {
        return { error: 'عنوان یا نشانی منبع شمارهٔ ' + (index + 1) + ' نامعتبر است.' };
      }
      let parsed;
      try { parsed = new URL(rawUrl); } catch (_) {
        return { error: 'نشانی منبع شمارهٔ ' + (index + 1) + ' معتبر نیست.' };
      }
      if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password) {
        return { error: 'منبع شمارهٔ ' + (index + 1) + ' باید URL معتبر HTTPS باشد.' };
      }
      if (seen.has(parsed.href)) return { error: 'یک نشانی منبع بیش از یک بار وارد شده است.' };
      seen.add(parsed.href);
      sources.push({ label, url: parsed.href });
    }
    return { sources };
  },

  _articleSourcesHtml(sources) {
    if (!Array.isArray(sources) || !sources.length) return '';
    return '<ul class="article-source-history">' + sources.map(source =>
      '<li>' + escapeHtml(source.label || '') + ' — <span dir="ltr">' +
      escapeHtml(source.url || '') + '</span></li>'
    ).join('') + '</ul>';
  },

  _articleTagsToText(tags) {
    return (Array.isArray(tags) ? tags : []).join('\n');
  },

  _articleTagsFromText(value) {
    const lines = String(value || '').split(/\r?\n/).map(tag => tag.trim()).filter(Boolean);
    if (lines.length > 8) return { error: 'هر مقاله می‌تواند حداکثر ۸ برچسب داشته باشد.' };
    const seen = new Set();
    for (const [index, tag] of lines.entries()) {
      if (tag.length > 40 || !/[\p{L}\p{N}]/u.test(tag) ||
          !/^[\p{L}\p{N}\p{M} _\-\u200c\u200d]+$/u.test(tag)) {
        return { error: 'برچسب شمارهٔ ' + (index + 1) + ' نامعتبر است؛ حداکثر ۴۰ نویسه.' };
      }
      const key = this._articleSlugPreview(tag);
      if (seen.has(key)) return { error: 'یک برچسب تکراری وارد شده است.' };
      seen.add(key);
    }
    return { tags: lines };
  },

  _articleSlugPreview(value) {
    return String(value || '').normalize('NFKC').toLowerCase()
      .replace(/[يى]/g, 'ی').replace(/ك/g, 'ک').replace(/[ۀة]/g, 'ه')
      .replace(/\p{M}/gu, '')
      .replace(/[^\p{L}\p{N}]+/gu, '-')
      .replace(/^-+|-+$/g, '').slice(0, 100) || 'article';
  },

  updateArticleSeoPreview(articleId = null) {
    const title = document.getElementById('articleTitle')?.value?.trim() || '';
    const description = document.getElementById('articleSeoDescription')?.value?.trim() || '';
    const body = document.getElementById('articleBody')?.value || '';
    const slugInput = document.getElementById('articleSlug')?.value?.trim() || '';
    const previewSlug = slugInput || (title ? this._articleSlugPreview(title) : '');
    const fallback = body.replace(/\s+/g, ' ').trim().slice(0, 160);
    const titleNode = document.getElementById('articleSeoPreviewTitle');
    const descriptionNode = document.getElementById('articleSeoPreviewDescription');
    const siteNode = document.getElementById('articleSeoPreviewSite');
    const counter = document.getElementById('articleSeoDescriptionCounter');

    if (titleNode) titleNode.textContent = title || 'عنوان مقاله';
    if (descriptionNode) {
      descriptionNode.textContent = description || fallback || 'خلاصهٔ مقاله اینجا نمایش داده می‌شود.';
    }
    if (siteNode) {
      const slugPath = previewSlug ? '/' + encodeURIComponent(previewSlug) : '';
      siteNode.textContent = articleId
        ? '/academy/articles/' + Number(articleId) + slugPath
        : '/academy/articles/{شناسه پس از ذخیره}' + slugPath;
    }
    if (counter) {
      const length = String(document.getElementById('articleSeoDescription')?.value || '').length;
      counter.textContent = length.toLocaleString('fa-IR') + ' از ۳۰۰ نویسه';
      counter.classList.toggle('is-near-limit', length >= 270);
    }
  },

  updateArticleSubmitLabel(originalStatus = null) {
    const status = document.getElementById('articleStatus')?.value || 'draft';
    const button = document.getElementById('btnSubmitArticle');
    const help = document.getElementById('articleStatusHelp');

    if (button) {
      if (originalStatus === null) {
        button.textContent = status === 'published' ? 'انتشار برای همهٔ کاربران' : 'ذخیرهٔ پیش‌نویس';
      } else if (status === 'draft') {
        button.textContent = originalStatus === 'published' ? 'ذخیره به‌صورت پیش‌نویس' : 'ذخیرهٔ پیش‌نویس';
      } else {
        button.textContent = originalStatus === 'draft' ? 'انتشار برای همهٔ کاربران' : 'ذخیرهٔ تغییرات';
      }
    }
    if (help) {
      help.textContent = status === 'draft'
        ? 'پیش‌نویس فقط برای مدیران نمایش داده می‌شود؛ هر زمان آماده بودید، آن را منتشر کنید.'
        : 'پس از ذخیره، مقاله برای همهٔ کاربران آکادمی نمایش داده می‌شود.';
    }
  },


  openAddArticleModal() {
    this.haptic('selection');
    document.getElementById('modalTitle').textContent = 'نوشتن مقاله جدید';
    document.getElementById('modalBody').innerHTML = `
      <div class="field">
        <label for="articleTitle">عنوان مقاله</label>
        <input id="articleTitle" maxlength="300" oninput="Modals.updateArticleSeoPreview()" placeholder="عنوان روشن و دقیق مقاله را بنویسید">
      </div>
      <div class="field">
        <label for="articleBody">متن مقاله</label>
        <div class="article-editor-toolbar-anchor">${this._articleEditorToolbarHtml()}</div>
        <textarea id="articleBody" rows="9" maxlength="60000" oninput="Modals.updateArticleSeoPreview()" placeholder="محتوای مقاله را اینجا بنویسید..." aria-required="true"></textarea>
      </div>
      <details id="articleAdvancedFields" class="article-editor-advanced">
        <summary><span class="article-editor-advanced__summary"><strong>تنظیمات تکمیلی (اختیاری)</strong><small>تصویر، نشانی، توضیح جست‌وجو، نویسنده، منابع و برچسب‌ها</small></span></summary>
        <div class="article-editor-advanced__content">
          <div class="field">
            <label for="articlePhotoInput">تصویر شاخص مقاله</label>
            <input type="file" id="articlePhotoInput" accept="image/*" onchange="Modals.handleImageUpload(this, 'articleHeaderImg', 'articleUploadStatus')">
            <input type="hidden" id="articleHeaderImg">
            <div id="articleUploadStatus" class="article-editor-help">افزودن تصویر اختیاری است.</div>
            <label for="articleImageAlt" style="margin-top:10px;">توضیح تصویر (ALT)</label>
            <input id="articleImageAlt" maxlength="300" placeholder="توصیف کوتاه تصویر برای دسترس‌پذیری">
          </div>
          <div class="field">
            <label for="articleSlug">نشانی خوانای مقاله</label>
            <input id="articleSlug" maxlength="100" oninput="Modals.updateArticleSeoPreview()" placeholder="خالی بگذارید تا از عنوان ساخته شود">
            <small class="article-editor-help">در صورت خالی‌بودن، نشانی از عنوان ساخته می‌شود.</small>
          </div>
          <div class="field">
            <label for="articleSeoDescription">خلاصه برای موتورهای جست‌وجو</label>
            <textarea id="articleSeoDescription" rows="2" maxlength="300" oninput="Modals.updateArticleSeoPreview()" placeholder="خلاصهٔ دقیق مقاله (حداکثر ۳۰۰ نویسه)"></textarea>
            <small class="article-editor-help">اختیاری است؛ در صورت خالی‌بودن، بخشی از متن مقاله استفاده می‌شود.</small>
            ${this._articleSeoSnippetPreviewHtml()}
          </div>
          <div class="field">
            <label for="articleAuthorName">نویسنده / ناشر</label>
            <input id="articleAuthorName" maxlength="120" placeholder="نام شخص یا سازمان">
            <label for="articleAuthorType" style="margin-top:8px;">نوع نویسنده</label>
            <select id="articleAuthorType"><option value="Organization" selected>سازمان</option><option value="Person">شخص</option></select>
          </div>
          <div class="field">
            <label for="articleSources">منابع و مراجع (حداکثر ۱۰ مورد)</label>
            <textarea id="articleSources" rows="3" maxlength="23000" placeholder="عنوان منبع | https://example.com/article"></textarea>
            <small class="article-editor-help">هر منبع در یک خط؛ فقط نشانی HTTPS پذیرفته می‌شود.</small>
          </div>
          <div class="field">
            <label for="articleTags">برچسب‌های موضوعی (حداکثر ۸ مورد)</label>
            <textarea id="articleTags" rows="2" maxlength="400" placeholder="مدیریت ریسک&#10;روان‌شناسی معامله‌گری"></textarea>
            <small class="article-editor-help">هر برچسب در یک خط نوشته شود.</small>
          </div>
        </div>
      </details>
      <div class="field article-publish-state">
        <label for="articleStatus">وضعیت مقاله</label>
        <select id="articleStatus" onchange="Modals.updateArticleSubmitLabel()">
          <option value="draft" selected>پیش‌نویس — فقط مدیران می‌بینند</option>
          <option value="published">انتشار برای همهٔ کاربران</option>
        </select>
        <small id="articleStatusHelp" class="article-editor-help" role="status" aria-live="polite">پیش‌نویس فقط برای مدیران نمایش داده می‌شود؛ هر زمان آماده بودید، آن را منتشر کنید.</small>
      </div>
      ${this.isSuperAdmin() ? `
      <label style="display:flex; gap:8px; align-items:flex-start; margin:4px 0 12px; font-size:12px; cursor:pointer;">
        <input type="checkbox" id="articleAnnounce" style="margin-top:2px; width:22px; height:22px; flex-shrink:0; accent-color:var(--accent);">
        <span>📣 ارسال به همه‌ی کاربران بات در پیام خصوصی<br><small style="color:var(--text-muted);">پیش‌فرض خاموش است؛ پیش از ارسال، تعداد کاربران و تأییدیه نمایش داده می‌شود.</small></span>
      </label>` : ''}
      <div id="artFormMsg" role="alert" style="display:none; font-size:12px; line-height:1.7; padding:8px 10px; border-radius:var(--radius-sm); background:var(--red-subtle); color:var(--red); margin-bottom:10px;"></div>
      <button class="btn btn-primary" id="btnSubmitArticle" onclick="Modals.submitNewArticle()">ذخیرهٔ پیش‌نویس</button>
    `;
    this._enhanceFileInputs();
    document.getElementById('modalOverlay').classList.add('show');
    this.updateArticleSeoPreview();
    this.updateArticleSubmitLabel();
  },

  openEditArticleModal(articleId) {
    const article = (App.state.articles || []).find(item => Number(item.id) === Number(articleId));
    if (!article) return;
    this.haptic('selection');
    const originalStatus = article.status === 'published' ? 'published' : 'draft';
    document.getElementById('modalTitle').textContent = 'ویرایش مقاله';
    document.getElementById('modalBody').innerHTML = `
      <div class="field">
        <label for="articleTitle">عنوان مقاله</label>
        <input id="articleTitle" value="${escapeHtml(article.title || '')}" maxlength="300" oninput="Modals.updateArticleSeoPreview(${Number(article.id)})">
      </div>
      <div class="field">
        <label for="articleBody">متن مقاله</label>
        <div class="article-editor-toolbar-anchor">${this._articleEditorToolbarHtml()}</div>
        <textarea id="articleBody" rows="9" maxlength="60000" oninput="Modals.updateArticleSeoPreview(${Number(article.id)})" aria-required="true">${escapeHtml(this._articleDocumentToText(article.document, article.body || ''))}</textarea>
      </div>
      <details id="articleAdvancedFields" class="article-editor-advanced">
        <summary><span class="article-editor-advanced__summary"><strong>تنظیمات تکمیلی (اختیاری)</strong><small>تصویر، نشانی، توضیح جست‌وجو، نویسنده، منابع و برچسب‌ها</small></span></summary>
        <div class="article-editor-advanced__content">
          <div class="field">
            <label for="articlePhotoInput">تصویر شاخص مقاله</label>
            <input type="file" id="articlePhotoInput" accept="image/*" onchange="Modals.handleImageUpload(this, 'articleHeaderImg', 'articleUploadStatus')">
            <input type="hidden" id="articleHeaderImg" value="${escapeHtml(article.image || '')}">
            <div id="articleUploadStatus" class="article-editor-help">در صورت انتخاب تصویر جدید، تصویر فعلی جایگزین می‌شود.</div>
            <label for="articleImageAlt" style="margin-top:10px;">توضیح تصویر (ALT)</label>
            <input id="articleImageAlt" maxlength="300" value="${escapeHtml(article.image_alt || '')}" placeholder="توصیف کوتاه تصویر برای دسترس‌پذیری">
          </div>
          <div class="field">
            <label for="articleSlug">نشانی خوانای مقاله</label>
            <input id="articleSlug" value="${escapeHtml(article.slug || '')}" maxlength="100" oninput="Modals.updateArticleSeoPreview(${Number(article.id)})" placeholder="نشانی یکتا">
            <small class="article-editor-help">نشانی قبلی پس از تغییر خودکار به نشانی جدید هدایت می‌شود.</small>
          </div>
          <div class="field">
            <label for="articleSeoDescription">خلاصه برای موتورهای جست‌وجو</label>
            <textarea id="articleSeoDescription" rows="2" maxlength="300" oninput="Modals.updateArticleSeoPreview(${Number(article.id)})">${escapeHtml(article.seo_description || '')}</textarea>
            <small class="article-editor-help">در صورت خالی‌بودن، بخشی از متن مقاله استفاده می‌شود.</small>
            ${this._articleSeoSnippetPreviewHtml(article.id)}
          </div>
          <div class="field">
            <label for="articleAuthorName">نویسنده / ناشر</label>
            <input id="articleAuthorName" maxlength="120" value="${escapeHtml(article.author_name || '')}" placeholder="نام شخص یا سازمان">
            <label for="articleAuthorType" style="margin-top:8px;">نوع نویسنده</label>
            <select id="articleAuthorType">
              <option value="Organization" ${!article.author_type || article.author_type === 'Organization' ? 'selected' : ''}>سازمان</option>
              <option value="Person" ${article.author_type === 'Person' ? 'selected' : ''}>شخص</option>
            </select>
          </div>
          <div class="field">
            <label for="articleSources">منابع و مراجع (حداکثر ۱۰ مورد)</label>
            <textarea id="articleSources" rows="3" maxlength="23000" placeholder="عنوان منبع | https://example.com/article">${escapeHtml(this._articleSourcesToText(article.sources))}</textarea>
            <small class="article-editor-help">هر منبع در یک خط؛ فقط نشانی HTTPS پذیرفته می‌شود.</small>
          </div>
          <div class="field">
            <label for="articleTags">برچسب‌های موضوعی (حداکثر ۸ مورد)</label>
            <textarea id="articleTags" rows="2" maxlength="400" placeholder="مدیریت ریسک&#10;روان‌شناسی معامله‌گری">${escapeHtml(this._articleTagsToText(article.tags))}</textarea>
            <small class="article-editor-help">هر برچسب در یک خط نوشته شود.</small>
          </div>
        </div>
      </details>
      <div class="field article-publish-state">
        <label for="articleStatus">وضعیت مقاله</label>
        <select id="articleStatus" onchange="Modals.updateArticleSubmitLabel('${originalStatus}')">
          <option value="draft" ${originalStatus === 'draft' ? 'selected' : ''}>پیش‌نویس — فقط مدیران می‌بینند</option>
          <option value="published" ${originalStatus === 'published' ? 'selected' : ''}>انتشار برای همهٔ کاربران</option>
        </select>
        <small id="articleStatusHelp" class="article-editor-help" role="status" aria-live="polite">${originalStatus === 'draft' ? 'پیش‌نویس فقط برای مدیران نمایش داده می‌شود؛ هر زمان آماده بودید، آن را منتشر کنید.' : 'این مقاله برای همهٔ کاربران آکادمی نمایش داده می‌شود.'}</small>
      </div>
      <input type="hidden" id="articleExpectedVersion" value="${Number(article.version) || 1}">
      <div id="artFormMsg" role="alert" style="display:none;font-size:12px;line-height:1.7;padding:8px 10px;border-radius:var(--radius-sm);background:var(--red-subtle);color:var(--red);margin-bottom:10px;"></div>
      <button class="btn btn-primary" id="btnSubmitArticle" onclick="Modals.submitEditArticle(${Number(article.id)})">ذخیرهٔ تغییرات</button>
    `;
    this._enhanceFileInputs();
    document.getElementById('modalOverlay').classList.add('show');
    this.updateArticleSeoPreview(article.id);
    this.updateArticleSubmitLabel(originalStatus);
  },

  submitEditArticle(articleId) {
    return this._once(`edit-article-${articleId}`, `Modals.submitEditArticle(${articleId})`,
      () => this._submitEditArticle_impl(articleId));
  },

  async _submitEditArticle_impl(articleId) {
    const title = document.getElementById('articleTitle')?.value.trim() || '';
    const body = document.getElementById('articleBody')?.value.trim() || '';
    const documentModel = this._articleTextToDocument(body);
    const image = document.getElementById('articleHeaderImg')?.value || null;
    const seoDescription = document.getElementById('articleSeoDescription')?.value.trim() || '';
    const imageAlt = document.getElementById('articleImageAlt')?.value.trim() || '';
    const slug = document.getElementById('articleSlug')?.value.trim() || '';
    const authorName = document.getElementById('articleAuthorName')?.value.trim() || '';
    const authorType = document.getElementById('articleAuthorType')?.value || 'Organization';
    const sourcesResult = this._articleSourcesFromText(document.getElementById('articleSources')?.value || '');
    const tagsResult = this._articleTagsFromText(document.getElementById('articleTags')?.value || '');
    const status = document.getElementById('articleStatus')?.value || 'draft';
    const expectedVersion = Number(document.getElementById('articleExpectedVersion')?.value);

    if (!title || !body) {
      this._formMsg('artFormMsg', 'عنوان و متن مقاله الزامی است');
      return;
    }
    if (sourcesResult.error || tagsResult.error) {
      this._formMsg('artFormMsg', sourcesResult.error || tagsResult.error);
      return;
    }
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/content/articles/${articleId}`, {
        method: 'PATCH', headers,
        body: JSON.stringify({
          title, body, document: documentModel, image, status,
          seo_description: seoDescription, image_alt: imageAlt, slug,
          author_name: authorName, author_type: authorType, sources: sourcesResult.sources,
          tags: tagsResult.tags,
          expected_version: expectedVersion
        })
      });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        this.haptic('error');
        this._formMsg('artFormMsg', resp.status === 409
          ? 'این مقاله در جای دیگری تغییر کرده است. پنجره را ببندید و نسخهٔ تازه را دوباره باز کنید.'
          : (result.error || 'ذخیرهٔ تغییرات ناموفق بود'));
        return;
      }
      this.haptic('success');
      this.closeModal();
      App.state.articles = [];
      await Views.renderAcademy();
      Views.openArticleReader(articleId);
    } catch (error) {
      this.haptic('error');
      this._formMsg('artFormMsg', 'اتصال به سرور برقرار نشد؛ تغییرات دوباره ارسال نشده‌اند.');
    }
  },

  publishArticleAction(articleId, expectedVersion) {
    return this._once(`publish-article-${articleId}`,
      `Modals.publishArticleAction(${articleId}, ${expectedVersion})`,
      () => this._publishArticleAction_impl(articleId, expectedVersion));
  },

  async _publishArticleAction_impl(articleId, expectedVersion) {
    const confirmed = await this.confirmAction('این پیش‌نویس برای همهٔ کاربران آکادمی منتشر شود؟');
    if (!confirmed) return;
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/content/articles/${articleId}/publish`, {
        method: 'POST', headers,
        body: JSON.stringify({ expected_version: Number(expectedVersion) })
      });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        await this.notice(resp.status === 409
          ? 'نسخهٔ مقاله تغییر کرده است؛ فهرست را تازه‌سازی کنید.'
          : (result.error || 'انتشار مقاله ناموفق بود'));
        return;
      }
      this.haptic('success');
      Views.closeBottomSheet();
      App.state.articles = [];
      await Views.renderAcademy();
      Views.openArticleReader(articleId);
      await this.notice('مقاله با موفقیت منتشر شد.');
    } catch (error) {
      await this.notice('ارتباط با سرور برقرار نشد.');
    }
  },

  async showArticleVersions(articleId) {
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch(`/site/content/articles/${articleId}/versions`, { headers });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        await this.notice(data.error || 'دریافت تاریخچه ناموفق بود');
        return;
      }
      const sheetContent = document.getElementById('sheetContent');
      if (!sheetContent) return;
      const versions = Array.isArray(data.items) ? data.items : [];
      sheetContent.innerHTML = `
        <div class="article-reader-container">
          <h2 class="article-reader-title">تاریخچهٔ نسخه‌های مقاله</h2>
          <p style="font-size:11px;color:var(--text-muted);margin:8px 0 14px;">نسخه‌ها فقط‌خواندنی هستند و محتوای ذخیره‌شده را نشان می‌دهند.</p>
          ${versions.map(item => `
            <details style="border:1px solid var(--border);border-radius:12px;padding:10px;margin-bottom:8px;">
              <summary style="cursor:pointer;font-size:12px;font-weight:700;">
                نسخهٔ ${Number(item.version)} · ${item.status === 'published' ? 'منتشرشده' : 'پیش‌نویس'}
                <span style="display:block;font-size:10px;color:var(--text-muted);font-weight:400;margin-top:4px;">${escapeHtml(item.created_at || '')}</span>
              </summary>
              <h4 style="margin:12px 0 6px;">${escapeHtml(item.title || '')}</h4>
              ${item.slug ? `<p style="font-size:11px;line-height:1.8;color:var(--text-muted);"><b>Slug:</b> <span dir="ltr">${escapeHtml(item.slug)}</span></p>` : ''}
              ${item.seo_description ? `<p style="font-size:11px;line-height:1.8;color:var(--text-muted);"><b>توضیح SEO:</b> ${escapeHtml(item.seo_description)}</p>` : ''}
              ${item.image_alt ? `<p style="font-size:11px;line-height:1.8;color:var(--text-muted);"><b>متن ALT:</b> ${escapeHtml(item.image_alt)}</p>` : ''}
              ${item.author_name ? `<p style="font-size:11px;line-height:1.8;color:var(--text-muted);"><b>نویسنده:</b> ${escapeHtml(item.author_name)} (${item.author_type === 'Person' ? 'شخص' : 'سازمان'})</p>` : ''}
              ${Array.isArray(item.tags) && item.tags.length ? `<p class="article-history-tags"><b>برچسب‌ها:</b> ${item.tags.map(tag => '<span>' + escapeHtml(tag) + '</span>').join(' ')}</p>` : ''}
              ${this._articleSourcesHtml(item.sources)}
              <div class="article-reader-body">${Views.renderArticleContent(item.document, item.body || '')}</div>
            </details>
          `).join('') || '<p style="font-size:12px;color:var(--text-muted);">نسخه‌ای ثبت نشده است.</p>'}
        </div>`;
      const sheet = document.getElementById('bottomSheet');
      if (sheet) sheet.classList.add('show');
      if (window.TGBridge) TGBridge.syncBackButton(true);
    } catch (error) {
      await this.notice('دریافت تاریخچه با خطا مواجه شد.');
    }
  },

  submitNewArticle() {
    return this._once('article', 'Modals.submitNewArticle()', () => this._submitNewArticle_impl());
  },

  async _submitNewArticle_impl() {
    const title = document.getElementById('articleTitle').value.trim();
    const body = document.getElementById('articleBody').value.trim();
    const documentModel = this._articleTextToDocument(body);
    const image = document.getElementById('articleHeaderImg').value || null;
    const seoDescription = document.getElementById('articleSeoDescription')?.value.trim() || '';
    const imageAlt = document.getElementById('articleImageAlt')?.value.trim() || '';
    const slug = document.getElementById('articleSlug')?.value.trim() || '';
    const authorName = document.getElementById('articleAuthorName')?.value.trim() || '';
    const authorType = document.getElementById('articleAuthorType')?.value || 'Organization';
    const sourcesResult = this._articleSourcesFromText(document.getElementById('articleSources')?.value || '');
    const tagsResult = this._articleTagsFromText(document.getElementById('articleTags')?.value || '');
    const status = document.getElementById('articleStatus')?.value || 'draft';

    if (!title || !body) {
      this._formMsg('artFormMsg', 'عنوان و متن مقاله الزامی است');
      return;
    }
    if (sourcesResult.error || tagsResult.error) {
      this._formMsg('artFormMsg', sourcesResult.error || tagsResult.error);
      return;
    }

    // تیک ارسال همگانی: فقط مدیر ارشد؛ و فقط بعد از تأییدیه‌ی صریح با تعداد دقیق.
    let announce = false;
    const tick = document.getElementById('articleAnnounce');
    if (status === 'published' && tick && tick.checked && this.isSuperAdmin()) {
      const decision = await this._confirmAnnounce();
      if (decision === 'no') return;            // کاربر منصرف شد/شمارش ممکن نشد ⇒ هیچ‌چیز منتشر نمی‌شود
      announce = decision === 'yes';
    }

    const { token, initData, telegramId, headers } = this.getAuthContext();

    const payload = {
      title: title,
      body: body,
      document: documentModel,
      image: image,
      seo_description: seoDescription,
      image_alt: imageAlt,
      slug: slug || null,
      author_name: authorName,
      author_type: authorType,
      sources: sourcesResult.sources,
      tags: tagsResult.tags,
      status: status,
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
      else if (status === 'draft') await this.notice('پیش‌نویس ذخیره شد و هنوز برای کاربران نمایش داده نمی‌شود.');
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

  // ================= مدیریت اشتراک VIP =================
  async openManageVipModal() {
    this.haptic('selection');
    this.vipPage = 1;
    document.getElementById('modalTitle').textContent = '👑 مدیریت اشتراک VIP';
    document.getElementById('modalBody').innerHTML = `
      <section class="vip-grant-panel">
        <div class="vip-section-heading">
          <div>
            <div class="vip-section-title">اعطای عضویت جدید</div>
            <div class="vip-section-caption">فعال‌سازی دستی پس از تأیید پشتیبانی</div>
          </div>
          <span class="vip-crown-mark" aria-hidden="true">♛</span>
        </div>
        <div class="vip-form-grid">
          <div class="field">
            <label for="vipGrantUserId">شناسه عددی تلگرام</label>
            <input id="vipGrantUserId" class="mono" inputmode="numeric" autocomplete="off" placeholder="مثلاً 2088114041">
          </div>
          <div class="field">
            <label for="vipGrantDays">مدت اشتراک (روز)</label>
            <input id="vipGrantDays" type="number" min="1" max="36500" step="1" inputmode="numeric" placeholder="مثلاً 30">
          </div>
        </div>
        <div class="field">
          <label for="vipGrantNote">یادداشت مدیریتی (اختیاری)</label>
          <textarea id="vipGrantNote" rows="2" maxlength="500" placeholder="شماره رسید یا توضیح کوتاه"></textarea>
        </div>
        <div id="vipGrantMessage" role="alert" class="vip-inline-message" hidden></div>
        <button class="btn btn-primary vip-full-button" id="vipGrantSubmit" onclick="Modals.submitVipGrant()">اعطای عضویت VIP</button>
      </section>

      <section class="vip-admin-list">
        <div class="vip-list-heading">
          <div>
            <div class="vip-section-title">سوابق عضویت</div>
            <div class="vip-section-caption">وضعیت اشتراک و آخرین وضعیت ثبت‌شده در گروه</div>
          </div>
          <button class="btn btn-secondary vip-refresh-button" onclick="Modals.loadVipList(1)" aria-label="تازه‌سازی فهرست">↻ تازه‌سازی</button>
        </div>
        <div id="vipSummaryContainer" class="vip-summary-grid" aria-live="polite"></div>
        <div class="vip-filter-row">
          <label class="vip-search-field" for="vipSearchQuery">
            <span aria-hidden="true">⌕</span>
            <input id="vipSearchQuery" class="mono" inputmode="numeric" maxlength="32"
              placeholder="جست‌وجوی شناسه تلگرام"
              onkeydown="if(event.key==='Enter') Modals.loadVipList(1)">
          </label>
          <select id="vipStatusFilter" class="vip-status-filter" aria-label="فیلتر وضعیت عضویت"
            onchange="Modals.loadVipList(1)">
            <option value="all">همه وضعیت‌ها</option>
            <option value="active">فعال</option>
            <option value="expired">منقضی</option>
            <option value="revoked">لغوشده</option>
            <option value="pending">در انتظار</option>
          </select>
          <button class="btn btn-secondary vip-search-button" onclick="Modals.loadVipList(1)">جست‌وجو</button>
        </div>
        <div id="vipListContainer" class="vip-list-container" aria-live="polite">
          <div class="vip-empty-state">در حال دریافت سوابق VIP...</div>
        </div>
        <div id="vipPagination" class="vip-pagination"></div>
      </section>
    `;
    document.getElementById('modalOverlay').classList.add('show');
    await this.loadVipList(1);
  },

  async loadVipList(page = this.vipPage || 1) {
    const { headers } = this.getAuthContext();
    const cont = document.getElementById('vipListContainer');
    const pagination = document.getElementById('vipPagination');
    const status = document.getElementById('vipStatusFilter')?.value || 'all';
    const query = (document.getElementById('vipSearchQuery')?.value || '').trim();
    if (!/^\d{0,32}$/.test(query)) {
      if (cont) cont.innerHTML = '<div class="vip-empty-state vip-error-state">جست‌وجو فقط با شناسه عددی تلگرام انجام می‌شود.</div>';
      return;
    }
    if (cont) cont.innerHTML = '<div class="vip-empty-state">در حال بارگذاری سوابق...</div>';
    if (pagination) pagination.innerHTML = '';
    try {
      const params = new URLSearchParams({ status, page: String(page), limit: '10' });
      if (query) params.set('q', query);
      const resp = await fetch(`/site/vip?${params.toString()}`, { headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'دریافت فهرست VIP ناموفق بود');
      this.vipList = Array.isArray(body.items) ? body.items : [];
      this.vipPagination = body.pagination || {
        page: body.page || page, page_size: body.page_size || 10,
        total: body.total || 0, pages: body.pages || 0
      };
      this.vipSummary = body.summary || {};
      this.vipPage = this.vipPagination.page || page;
      this.renderVipRows();
    } catch (e) {
      if (cont) cont.innerHTML = `<div role="alert" class="vip-empty-state vip-error-state">${escapeHtml(e.message || 'خطا در دریافت سوابق VIP')}</div>`;
    }
  },

  renderVipRows() {
    const cont = document.getElementById('vipListContainer');
    if (!cont) return;
    const list = this.vipList || [];
    const summary = this.vipSummary || {};
    const summaryNode = document.getElementById('vipSummaryContainer');
    if (summaryNode) {
      const stats = [
        ['active', 'فعال', 'vip-stat-active'],
        ['expired', 'منقضی', 'vip-stat-expired'],
        ['revoked', 'لغوشده', 'vip-stat-revoked'],
        ['all', 'کل دوره‌ها', 'vip-stat-total']
      ];
      summaryNode.innerHTML = stats.map(([key, label, cls]) => `
        <div class="vip-stat-card ${cls}">
          <span>${label}</span><strong>${Number(summary[key]) || 0}</strong>
        </div>
      `).join('');
    }

    if (!list.length) {
      cont.innerHTML = `
        <div class="vip-empty-state">
          <span class="vip-empty-icon" aria-hidden="true">♛</span>
          <strong>موردی پیدا نشد</strong>
          <span>فیلتر وضعیت یا شناسه تلگرام را تغییر دهید.</span>
        </div>
      `;
      this.renderVipPagination();
      return;
    }

    const planLabels = {
      trial: 'آزمایشی', monthly: 'یک‌ماهه', quarterly: 'سه‌ماهه',
      yearly: 'یک‌ساله', lifetime: 'مادام‌العمر', custom: 'مدت‌دار'
    };
    const statusLabels = {
      active: 'فعال', expired: 'منقضی', revoked: 'لغوشده', pending: 'در انتظار'
    };
    const groupLabels = {
      member: 'عضو گروه', left: 'خروج داوطلبانه', removed: 'حذف از گروه',
      invited: 'دعوت ارسال شده', not_joined: 'هنوز وارد نشده'
    };
    const formatDate = value => {
      if (!value) return '—';
      const date = new Date(value);
      return Number.isNaN(date.getTime()) ? '—' : date.toLocaleDateString('fa-IR');
    };
    const safeNumber = value => {
      const num = Number(value);
      return Number.isSafeInteger(num) && num > 0 ? num : 0;
    };

    cont.innerHTML = list.map(item => {
      const uid = safeNumber(item.telegram_id);
      const mid = safeNumber(item.id);
      const name = escapeHtml(item.display_name || `کاربر ${uid}`);
      const username = item.username
        ? '@' + escapeHtml(String(item.username).replace(/^@/, ''))
        : 'کاربر تلگرام';
      const plan = escapeHtml(planLabels[item.plan_key] || item.plan_key || '—');
      const status = statusLabels[item.status] || item.status || 'نامشخص';
      const groupStatus = groupLabels[item.group_status] || 'نامشخص';
      const lifetime = item.expires_at === null;
      const remaining = lifetime
        ? 'بدون انقضا'
        : `${Number(item.days_remaining) || 0} روز باقی‌مانده`;
      const groupClass = item.group_status === 'member'
        ? 'is-member' : item.group_status === 'left' ? 'is-left' : 'is-away';
      const isActive = item.status === 'active';
      return `
        <article class="vip-member-card">
          <div class="vip-member-top">
            <div class="vip-member-identity">
              <div class="vip-member-name">${name}</div>
              <div class="vip-member-subline">
                <span>${username}</span><span class="vip-identity-separator">·</span>
                <span class="mono" dir="ltr">${uid}</span>
              </div>
            </div>
            <span class="vip-status-pill vip-status-${escapeHtml(item.status)}">${escapeHtml(status)}</span>
          </div>
          <div class="vip-member-meta">
            <span>پلن <b>${plan}</b></span>
            <span>شروع <b>${formatDate(item.started_at)}</b></span>
            <span>انقضا <b>${lifetime ? 'نامحدود' : formatDate(item.expires_at)}</b></span>
          </div>
          <div class="vip-member-state">
            <span class="vip-group-state ${groupClass}">● ${escapeHtml(groupStatus)}</span>
            ${isActive ? `<strong class="vip-remaining">${remaining}</strong>` : ''}
            <span class="vip-member-id">دوره #${mid}</span>
          </div>
          <div class="vip-member-actions">
            ${isActive ? `
              <input id="vipExtendDays-${mid}" type="number" min="1" max="36500" step="1"
                inputmode="numeric" placeholder="روز تمدید" aria-label="تعداد روز تمدید">
              <button class="btn btn-primary" id="vipExtendBtn-${mid}"
                onclick="Modals.extendVipAction(${uid}, ${mid})">تمدید</button>
              <button class="btn btn-secondary vip-invite-action" id="vipInviteBtn-${mid}"
                onclick="Modals.reissueVipInvite(${uid}, ${mid})">ارسال دعوت</button>
              <button class="btn vip-revoke-action" id="vipRevokeBtn-${mid}"
                onclick="Modals.revokeVipAction(${uid}, ${mid})">لغو اشتراک</button>
            ` : ''}
            <button class="btn btn-secondary vip-history-action" id="vipHistoryBtn-${mid}"
              aria-expanded="false" onclick="Modals.toggleVipHistory(${mid})">تاریخچه</button>
          </div>
          <div class="vip-event-list" id="vipEvents-${mid}" hidden></div>
        </article>
      `;
    }).join('');
    this.renderVipPagination();
  },

  renderVipPagination() {
    const node = document.getElementById('vipPagination');
    if (!node) return;
    const page = Number(this.vipPagination?.page) || 1;
    const pages = Number(this.vipPagination?.pages) || 0;
    const total = Number(this.vipPagination?.total) || 0;
    if (!total) {
      node.innerHTML = '<span class="vip-pagination-total">۰ دوره</span>';
      return;
    }
    node.innerHTML = `
      <span class="vip-pagination-total">${total.toLocaleString('fa-IR')} دوره · صفحه ${page.toLocaleString('fa-IR')} از ${pages.toLocaleString('fa-IR')}</span>
      <div class="vip-pagination-actions">
        <button class="btn btn-secondary" ${page <= 1 ? 'disabled' : ''}
          onclick="Modals.loadVipList(${page - 1})">قبلی</button>
        <button class="btn btn-secondary" ${page >= pages ? 'disabled' : ''}
          onclick="Modals.loadVipList(${page + 1})">بعدی</button>
      </div>
    `;
  },

  async toggleVipHistory(membershipId) {
    const mid = Number(membershipId);
    const box = document.getElementById(`vipEvents-${mid}`);
    const button = document.getElementById(`vipHistoryBtn-${mid}`);
    if (!box || !button) return;
    if (!box.hidden) {
      box.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      return;
    }
    box.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    if (box.dataset.loaded === 'true') return;
    box.innerHTML = '<div class="vip-event-loading">در حال دریافت تاریخچه...</div>';
    try {
      const { headers } = this.getAuthContext();
      const resp = await fetch(`/site/vip/${mid}/events`, { headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'دریافت تاریخچه ناموفق بود');
      const labels = {
        granted: 'اعطای اشتراک', renewed: 'تمدید', expired: 'انقضا',
        revoked: 'لغو توسط ادمین', joined: 'ورود به گروه',
        rejoined: 'ورود مجدد به گروه', left: 'خروج داوطلبانه',
        removed: 'حذف از گروه', invite_issued: 'ارسال لینک دعوت',
        group_action_failed: 'خطای عملیات گروه', notify_failed: 'خطای اعلان',
        warn_3d: 'هشدار سه‌روزه', expiry_notification_pending: 'صف اعلان انقضا',
        expired_notified: 'اعلان انقضا ارسال شد',
        expiry_notifications_complete: 'اعلان‌ها تکمیل شد',
        expiry_notifications_superseded: 'اعلان انقضا به‌دلیل تمدید جدید لغو شد'
      };
      const events = Array.isArray(body.items) ? body.items : [];
      box.innerHTML = events.length ? events.map(event => `
        <div class="vip-event-row">
          <span class="vip-event-dot" aria-hidden="true"></span>
          <div class="vip-event-content">
            <strong>${escapeHtml(labels[event.event] || event.event || 'رویداد')}</strong>
            <span>${new Date(event.created_at).toLocaleString('fa-IR')}</span>
            ${event.detail ? `<small>${escapeHtml(event.detail)}</small>` : ''}
          </div>
        </div>
      `).join('') : '<div class="vip-event-loading">برای این دوره رویدادی ثبت نشده است.</div>';
      box.dataset.loaded = 'true';
    } catch (e) {
      box.innerHTML = `<div class="vip-event-loading vip-error-state">${escapeHtml(e.message || 'خطا در دریافت تاریخچه')}</div>`;
      button.setAttribute('aria-expanded', 'false');
      box.hidden = true;
    }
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
        message.hidden = false;
        message.textContent = 'شناسه تلگرام و تعداد روز معتبر را وارد کنید.';
      }
      return;
    }
    const { headers } = this.getAuthContext();
    const originalText = button?.textContent || 'اعطای عضویت VIP';
    if (button) { button.disabled = true; button.textContent = 'در حال ثبت...'; }
    try {
      const resp = await fetch('/site/vip', {
        method: 'POST', headers, body: JSON.stringify({ user_id: uid, days, note })
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'ثبت عضویت انجام نشد');
      const messageText = body.group_invite_status === 'sent'
        ? 'عضویت ثبت شد و لینک دعوت ارسال شد.'
        : body.group_invite_status === 'failed'
          ? 'عضویت ثبت شد، اما ارسال دعوت ناموفق بود؛ جاب دوباره تلاش می‌کند.'
          : body.group_invite_status === 'already_member'
            ? 'عضویت ثبت شد؛ کاربر از قبل داخل گروه است.'
            : 'عضویت VIP با موفقیت ثبت شد.';
      if (message) {
        message.hidden = false;
        message.classList.toggle('is-success', body.group_invite_status !== 'failed');
        message.textContent = messageText;
      }
      document.getElementById('vipGrantUserId').value = '';
      document.getElementById('vipGrantDays').value = '';
      document.getElementById('vipGrantNote').value = '';
      this.haptic('success');
      await this.loadVipList(1);
      if (window.TGBridge) TGBridge.showAlert(messageText);
    } catch (e) {
      this.haptic('error');
      if (message) { message.hidden = false; message.textContent = e.message || 'خطا در ثبت عضویت VIP'; }
      else if (window.TGBridge) TGBridge.showAlert(e.message || 'خطا در ثبت عضویت VIP');
    } finally {
      if (button) { button.disabled = false; button.textContent = originalText; }
    }
  },

  async extendVipAction(uid, membershipId) {
    const input = document.getElementById(`vipExtendDays-${membershipId}`);
    const button = document.getElementById(`vipExtendBtn-${membershipId}`);
    const days = Number(input?.value);
    if (!Number.isInteger(days) || days < 1 || days > 36500) {
      if (window.TGBridge) TGBridge.showAlert('تعداد روز تمدید باید بین ۱ تا ۳۶۵۰۰ باشد.');
      return;
    }
    if (button?.disabled) return;
    const originalText = button?.textContent || 'تمدید';
    if (button) { button.disabled = true; button.textContent = 'در حال تمدید...'; }
    try {
      const { headers } = this.getAuthContext();
      const resp = await fetch(`/site/vip/${uid}/extend`, {
        method: 'POST', headers, body: JSON.stringify({ days })
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'تمدید عضویت ناموفق بود');
      this.haptic('success');
      await this.loadVipList();
      const message = body.group_invite_status === 'failed'
        ? 'تمدید انجام شد، اما ارسال دعوت ناموفق بود؛ جاب دوباره تلاش می‌کند.'
        : body.group_invite_status === 'already_member'
          ? 'تمدید انجام شد؛ کاربر از قبل عضو گروه است.'
          : body.group_invite_status === 'sent'
            ? 'تمدید شد و لینک دعوت ارسال شد.'
            : 'عضویت با موفقیت تمدید شد.';
      if (window.TGBridge) TGBridge.showAlert(message);
    } catch (e) {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert(e.message || 'خطا در تمدید عضویت');
    } finally {
      if (button) { button.disabled = false; button.textContent = originalText; }
    }
  },

  async revokeVipAction(uid, membershipId) {
    const confirmed = await this.confirmAction(`آیا عضویت VIP کاربر ${uid} لغو شود؟`);
    if (!confirmed) return;
    const button = document.getElementById(`vipRevokeBtn-${membershipId}`);
    if (button?.disabled) return;
    const originalText = button?.textContent || 'لغو اشتراک';
    if (button) { button.disabled = true; button.textContent = 'در حال لغو...'; }
    try {
      const { headers } = this.getAuthContext();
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
      if (button) { button.disabled = false; button.textContent = originalText; }
    }
  },

  async reissueVipInvite(uid, membershipId) {
    const button = document.getElementById(`vipInviteBtn-${membershipId}`);
    if (button?.disabled) return;
    const originalText = button?.textContent || 'ارسال دعوت';
    if (button) { button.disabled = true; button.textContent = 'در حال ارسال...'; }
    try {
      const { headers } = this.getAuthContext();
      const resp = await fetch(`/site/vip/${uid}/invite`, { method: 'POST', headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'بازصدور دعوت ناموفق بود');
      const messages = {
        sent: 'لینک دعوت تازه به‌صورت خصوصی ارسال شد.',
        already_member: 'کاربر همین حالا عضو گروه است.',
        disabled: 'شناسه گروه VIP تنظیم نشده است.',
        failed: 'ارسال دعوت ناموفق بود؛ خطا در لاگ ثبت شد.',
        inactive: 'این دوره دیگر فعال نیست.'
      };
      this.haptic(body.invite_status === 'sent' || body.invite_status === 'already_member' ? 'success' : 'error');
      await this.loadVipList();
      if (window.TGBridge) TGBridge.showAlert(messages[body.invite_status] || 'وضعیت دعوت نامشخص است.');
    } catch (e) {
      this.haptic('error');
      if (window.TGBridge) TGBridge.showAlert(e.message || 'خطا در بازصدور دعوت');
    } finally {
      if (button) { button.disabled = false; button.textContent = originalText; }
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
    const isSuperAdmin = window.App?.state?.session?.is_super_admin === true;
    const operationsButton = isSuperAdmin
      ? '<button class="btn btn-secondary" id="operationsDashboardOpen" style="width:100%; min-height:46px; margin-top:10px;" onclick="Modals.openOperationsDashboard()">📊 وضعیت عملیاتی سیستم</button>'
      : '';
    const webFeatureButton = isSuperAdmin
      ? '<button class="btn btn-secondary" id="webFeatureControlsOpen" style="width:100%; min-height:46px; margin-top:10px;" onclick="Modals.openWebFeatureControls()">🧭 مدیریت تب‌های وب‌اپ</button>'
      : '';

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
      '<button class="btn btn-primary" id="appSettingsSave" style="width:100%; min-height:46px;" onclick="Modals.saveAppSettings()">ذخیره تنظیمات</button>' +
      operationsButton +
      webFeatureButton;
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


  async openOperationsDashboard() {
    if (window.App?.state?.session?.is_super_admin !== true) {
      if (window.TGBridge) TGBridge.showAlert('این بخش فقط برای سوپرادمین است.');
      return false;
    }
    this.haptic('selection');
    document.getElementById('modalTitle').textContent = '📊 وضعیت عملیاتی سیستم';
    document.getElementById('modalBody').innerHTML =
      '<div id="operationsDashboardContainer" style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت وضعیت سرویس‌ها...</div>';
    document.getElementById('modalOverlay').classList.add('show');
    await this.loadOperationsDashboard();
    return true;
  },

  async loadOperationsDashboard(notice = '') {
    if (window.App?.state?.session?.is_super_admin !== true) return false;
    const target = document.getElementById('operationsDashboardContainer');
    if (!target) return false;
    target.innerHTML = '<div style="padding:24px; color:var(--text-muted);">در حال بررسی دیتابیس‌ها، Workerها و صف‌ها...</div>';
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch('/site/operations/health', { headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'دریافت وضعیت عملیاتی ناموفق بود');
      this.renderOperationsDashboard(body, notice);
      return true;
    } catch (e) {
      target.innerHTML =
        '<div role="alert" style="color:var(--red); line-height:1.9; padding:8px 0;">' +
        escapeHtml(e.message || 'خطا در دریافت وضعیت عملیاتی') +
        '</div><button class="btn btn-secondary" style="width:100%; min-height:44px; margin-top:12px;" onclick="Modals.loadOperationsDashboard()">تلاش دوباره</button>' +
        '<button class="btn btn-secondary" style="width:100%; min-height:44px; margin-top:8px;" onclick="Modals.openSettingsModal()">بازگشت به تنظیمات</button>';
      return false;
    }
  },

  renderOperationsDashboard(data, notice = '') {
    const target = document.getElementById('operationsDashboardContainer');
    if (!target) return;
    const number = (value) => {
      const parsed = Number(value);
      return Number.isFinite(parsed) ? parsed.toLocaleString('fa-IR') : '—';
    };
    const age = (value) => value === null || value === undefined ? '—' : number(value) + ' ثانیه';
    const statusLabel = (value) => ({
      ok: 'سالم',
      starting: 'در انتظار اولین اجرا',
      stale: 'Heartbeat قدیمی',
      degraded: 'مختل',
      unavailable: 'در دسترس نیست',
      unconfigured: 'پیکربندی نشده',
      error: 'خطا',
    }[value] || 'نامشخص');
    const statusColor = (value) => value === 'ok'
      ? 'var(--green)'
      : ['stale', 'degraded', 'unavailable', 'error'].includes(value)
        ? 'var(--red)' : 'var(--gold)';
    const metric = (label, value) =>
      '<span style="display:inline-flex; gap:4px; padding:5px 8px; border-radius:8px; background:var(--bg); font-size:11px;">' +
      escapeHtml(label) + ': <b>' + escapeHtml(String(value === null || value === undefined ? '—' : value)) + '</b></span>';
    const card = (title, inner) =>
      '<section class="card" style="padding:13px; margin:0 0 10px; text-align:right;">' +
      '<h3 style="font-size:13px; margin-bottom:10px;">' + escapeHtml(title) + '</h3>' +
      inner + '</section>';

    const dbLabels = [
      ['bot_db', 'دیتابیس ربات'],
      ['site_db', 'دیتابیس وب‌اپ'],
      ['notify_db', 'دیتابیس اعلان‌ها'],
    ];
    const databases = data.databases || {};
    const dbHtml = dbLabels.map(([key, label]) => {
      const state = databases[key] || 'error';
      return '<div style="display:flex; align-items:center; justify-content:space-between; gap:8px; padding:7px 0; border-bottom:1px solid var(--border);">' +
        '<span style="font-size:12px;">' + label + '</span>' +
        '<b style="font-size:11px; color:' + statusColor(state) + ';">' + statusLabel(state) + '</b></div>';
    }).join('');

    const workerData = data.workers || {};
    const workers = Array.isArray(workerData.workers) ? workerData.workers : [];
    const workerRows = workers.map((worker) => {
      const workerName = escapeHtml(String(worker.name || 'worker'));
      const workerState = worker.status || 'unavailable';
      const importance = worker.required ? 'حیاتی' : 'پشتیبان';
      const lastSuccess = worker.last_success_age_sec === null || worker.last_success_age_sec === undefined
        ? 'هنوز اجرای موفق ثبت نشده' : 'آخرین موفق: ' + age(worker.last_success_age_sec) + ' قبل';
      const failure = Number(worker.consecutive_failures || 0);
      return '<article style="padding:9px 0; border-bottom:1px solid var(--border);">' +
        '<div style="display:flex; align-items:center; justify-content:space-between; gap:8px;">' +
          '<b style="font-size:12px; direction:ltr; text-align:left;">' + workerName + '</b>' +
          '<span style="font-size:10px; color:' + statusColor(workerState) + ';">' + statusLabel(workerState) + '</span>' +
        '</div>' +
        '<div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:7px;">' +
          metric(importance, worker.required ? 'بله' : 'خیر') +
          metric('اجرا', number(worker.run_count)) +
          metric('شکست پیاپی', number(failure)) +
          metric('فاصله اجرا', number(worker.interval_sec) + ' ثانیه') +
        '</div>' +
        '<div style="margin-top:5px; font-size:10px; color:var(--text-muted);">' + escapeHtml(lastSuccess) +
          (worker.running ? ' · در حال اجرا' : '') +
          (worker.has_last_error ? ' · آخرین اجرا خطا داشته' : '') +
        '</div></article>';
    }).join('') || '<div style="color:var(--text-muted); font-size:12px;">Worker ثبت‌شده‌ای موجود نیست.</div>';

    const queues = data.queues || {};
    const renderQueue = (title, key, fields) => {
      const item = queues[key] || { status: 'error' };
      const body = item.status !== 'ok'
        ? '<div role="alert" style="color:var(--red); font-size:11px;">آمار این صف قابل‌خواندن نیست.</div>'
        : '<div style="display:flex; flex-wrap:wrap; gap:6px;">' +
          fields.map(([label, field]) => metric(label, number(item[field]))).join('') +
          '</div>';
      return card(title, body);
    };
    const durable = queues.durable_sync || { status: 'error' };
    const durableBody = durable.status !== 'ok'
      ? '<div role="alert" style="color:var(--red); font-size:11px;">آمار صف همگام‌سازی قابل‌خواندن نیست.</div>'
      : ['bot', 'site'].map((source) => {
          const item = durable[source] || {};
          const label = source === 'bot' ? 'سمت ربات' : 'سمت وب‌اپ';
          return '<div style="padding:7px 0; border-bottom:1px solid var(--border);">' +
            '<b style="font-size:11px;">' + label + '</b>' +
            '<div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:7px;">' +
              metric('منتظر', number(item.pending)) +
              metric('درحال پردازش', number(item.processing)) +
              metric('Retry', number(item.retrying)) +
              metric('قدیمی‌ترین', age(item.oldest_active_age_sec)) +
              metric('آخرین خطا ثبت شده', item.has_last_error ? 'بله' : 'خیر') +
            '</div></div>';
        }).join('');
    const logData = data.logs || { status: 'error' };
    const logBody = logData.status !== 'ok'
      ? '<div style="color:var(--red); font-size:11px;">آمار لاگ در دسترس نیست.</div>'
      : '<div style="display:flex; flex-wrap:wrap; gap:6px;">' +
        metric('حجم (KB)', number(logData.size_kb)) +
        metric('خطاها', number(logData.errors)) +
        metric('هشدارها', number(logData.warnings)) + '</div>';

    const backups = data.backups || {};
    const backupBody =
      '<div style="font-size:11px; line-height:2; color:var(--text-muted);">' +
      '<div>پشتیبان‌گیری دوره‌ای خودکار: <b style="color:var(--gold);">زمان‌بندی نشده</b></div>' +
      '<div>پیش از انتشار نسخه: <b style="color:var(--green);">' +
        (backups.pre_release_backup ? 'Backup در اسکریپت انتشار فعال است' : 'تأیید نشده') + '</b></div>' +
      '<div>انتقال Offsite: <b>' + (backups.offsite_publish === 'manual' ? 'دستی' : 'نامشخص') + '</b></div>' +
      '<div>Retention: <b>' + (backups.retention === 'manual' ? 'دستی' : 'نامشخص') + '</b></div>' +
      '<div>زمان آخرین Backup از این داشبورد قابل‌تأیید نیست.</div></div>';

    const overall = data.status || 'unavailable';
    let generated = 'نامشخص';
    try {
      if (data.generated_at) generated = new Date(data.generated_at).toLocaleString('fa-IR');
    } catch (e) {}
    target.style.textAlign = 'right';
    target.style.padding = '0';
    target.innerHTML =
      (notice ? '<div role="status" style="padding:9px 11px; margin-bottom:10px; border-radius:var(--radius-md); background:var(--bg); color:var(--text-muted); font-size:11px;">' + escapeHtml(notice) + '</div>' : '') +
      '<section class="card" style="padding:13px; margin:0 0 10px; text-align:right;">' +
        '<div style="display:flex; justify-content:space-between; align-items:center; gap:10px;">' +
          '<b style="font-size:14px;">' + (overall === 'ok' ? 'وضعیت کلی: سالم' : 'وضعیت کلی: نیازمند بررسی') + '</b>' +
          '<span style="font-size:11px; color:' + statusColor(overall) + ';">' + statusLabel(overall) + '</span>' +
        '</div><div style="margin-top:6px; color:var(--text-muted); font-size:10px;">آخرین به‌روزرسانی: ' + escapeHtml(generated) + '</div>' +
      '</section>' +
      card('دیتابیس‌ها', dbHtml) +
      card('Workerهای زمان‌بندی‌شده', '<div style="font-size:11px; color:var(--text-muted); margin-bottom:8px;">Worker حیاتی سالم: ' +
        number(workerData.required_healthy) + ' از ' + number(workerData.required_total) +
        ' · شکست Workerهای اختیاری readiness را از کار نمی‌اندازد.</div>' + workerRows) +
      renderQueue('صف اعلان‌ها', 'notification_outbox', [
        ['منتظر', 'pending'], ['ارسال', 'sending'], ['Retry', 'retrying'],
        ['شکست نهایی', 'dead'], ['ارسال موفق ۲۴ساعت', 'sent_24h'],
        ['قدیمی‌ترین فعال', 'oldest_active_age_sec'],
      ]) +
      card('صف همگام‌سازی ربات و وب‌اپ', durableBody) +
      renderQueue('صف قیمت ورود', 'entry_price', [
        ['منتظر', 'pending'], ['درحال پردازش', 'processing'], ['تکمیل', 'done'],
        ['شکست نهایی', 'dead'], ['قدیمی‌ترین فعال', 'oldest_active_age_sec'],
      ]) +
      renderQueue('دفتر اعلان پرداخت', 'payment_ipn', [
        ['رویدادها', 'events'], ['منتظر', 'pending'], ['درحال ارسال', 'sending'],
        ['ارسال موفق', 'sent'], ['شکست نهایی', 'dead'], ['نیازمند بررسی', 'review'],
      ]) +
      card('لاگ سیستم', logBody) +
      card('وضعیت پشتیبان‌گیری', backupBody) +
      '<button class="btn btn-primary" style="width:100%; min-height:46px; margin-top:4px;" onclick="Modals.loadOperationsDashboard()">↻ تازه‌سازی وضعیت</button>' +
      '<button class="btn btn-secondary" style="width:100%; min-height:44px; margin-top:8px;" onclick="Modals.openSettingsModal()">بازگشت به تنظیمات</button>';
  },

  async openWebFeatureControls() {
    if (window.App?.state?.session?.is_super_admin !== true) {
      if (window.TGBridge) TGBridge.showAlert('این بخش فقط برای سوپرادمین است.');
      return false;
    }
    this.haptic('selection');
    document.getElementById('modalTitle').textContent = '🧭 مدیریت تب‌های وب‌اپ';
    document.getElementById('modalBody').innerHTML =
      '<div id="webFeatureControlsContainer" style="text-align:center; padding:24px; color:var(--text-muted); font-size:12px;">در حال دریافت وضعیت تب‌ها...</div>';
    document.getElementById('modalOverlay').classList.add('show');
    await this.loadWebFeatureControls();
    return true;
  },

  async loadWebFeatureControls(notice = '') {
    const target = document.getElementById('webFeatureControlsContainer');
    if (!target) return false;
    target.innerHTML = '<div style="padding:24px; color:var(--text-muted);">در حال دریافت وضعیت تب‌ها...</div>';
    const { headers } = this.getAuthContext();
    try {
      const resp = await fetch('/site/features?audience=all', { headers });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.error || 'دریافت تنظیمات تب‌ها ناموفق بود');
      const items = (Array.isArray(body.features) ? body.features : [])
        .filter(item => item && item.surface === 'web' && /^web\.nav\.(signals|leaderboard|academy|profile)$/.test(item.key));
      this.renderWebFeatureControls(items, notice);
      return true;
    } catch (e) {
      target.innerHTML =
        '<div role="alert" style="color:var(--red); line-height:1.9; padding:8px 0;">' +
        escapeHtml(e.message || 'خطا در دریافت تنظیمات تب‌ها') +
        '</div><button class="btn btn-secondary" style="width:100%; margin-top:12px;" onclick="Modals.openSettingsModal()">بازگشت به تنظیمات</button>';
      return false;
    }
  },

  renderWebFeatureControls(items, notice = '') {
    const target = document.getElementById('webFeatureControlsContainer');
    if (!target) return;
    const tabRows = items.map((item) => {
      const key = String(item.key || '');
      if (!/^web\.nav\.(signals|leaderboard|academy|profile)$/.test(key)) return '';
      const safeKey = escapeHtml(key);
      const title = escapeHtml(item.title || key);
      const description = escapeHtml(item.description || '');
      const version = Number.isInteger(item.version) && item.version >= 0 ? item.version : 0;
      const visible = item.visible !== false;
      const enabled = item.enabled !== false;
      return `
        <article class="card" style="padding:14px; margin:0 0 10px; text-align:right;">
          <div style="display:flex; align-items:flex-start; justify-content:space-between; gap:10px;">
            <div style="min-width:0;">
              <div style="font-size:13px; font-weight:700;">${title}</div>
              <div style="margin-top:5px; color:var(--text-muted); font-size:11px; line-height:1.8;">${description}</div>
            </div>
            <span style="font-size:10px; color:var(--text-muted); white-space:nowrap;">v${version}</span>
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:7px; margin-top:12px;">
            <button class="btn btn-secondary" style="flex:1; min-width:112px; min-height:42px;"
              onclick="Modals.toggleWebFeatureControl('${safeKey}','visible',${!visible},${version})">
              ${visible ? '👁 مخفی‌کردن تب' : '👁 نمایش تب'}
            </button>
            <button class="btn ${enabled ? 'btn-secondary' : 'btn-primary'}" style="flex:1; min-width:112px; min-height:42px;"
              onclick="Modals.toggleWebFeatureControl('${safeKey}','enabled',${!enabled},${version})">
              ${enabled ? '⏸ غیرفعال‌کردن' : '▶ فعال‌کردن'}
            </button>
          </div>
          <div style="margin-top:8px; font-size:11px; color:var(--text-muted);">
            نمایش: ${visible ? '✅ قابل‌مشاهده' : '🚫 پنهان'} · عملکرد: ${enabled ? '🟢 فعال' : '⏸ متوقف'}
          </div>
        </article>`;
    }).join('');

    target.style.textAlign = 'right';
    target.style.padding = '0';
    target.innerHTML =
      (notice ? '<div role="status" style="padding:9px 11px; margin-bottom:10px; border-radius:var(--radius-md); background:var(--bg); color:var(--text-muted); font-size:11px; line-height:1.8;">' + escapeHtml(notice) + '</div>' : '') +
      '<div style="padding:10px 12px; margin-bottom:12px; border-radius:var(--radius-md); background:var(--bg); color:var(--text-muted); font-size:11px; line-height:1.9;">' +
        'مخفی‌کردن فقط تب را از نوار پایین برمی‌دارد. غیرفعال‌کردن، داده‌ی آن بخش را در API سمت سرور هم مسدود می‌کند. حداقل یک تب فعال و قابل‌نمایش باید باقی بماند.' +
      '</div>' +
      (tabRows || '<div style="padding:18px; color:var(--text-muted);">تب قابل مدیریتی پیدا نشد.</div>') +
      '<button class="btn btn-secondary" style="width:100%; min-height:44px; margin-top:6px;" onclick="Modals.openSettingsModal()">🔙 بازگشت به تنظیمات</button>';
  },

  async toggleWebFeatureControl(featureKey, field, desiredValue, expectedVersion) {
    const allowedKeys = new Set([
      'web.nav.signals', 'web.nav.leaderboard', 'web.nav.academy', 'web.nav.profile'
    ]);
    if (
      window.App?.state?.session?.is_super_admin !== true
      || !allowedKeys.has(featureKey)
      || !['visible', 'enabled'].includes(field)
      || typeof desiredValue !== 'boolean'
      || !Number.isInteger(expectedVersion)
      || expectedVersion < 0
    ) {
      if (window.TGBridge) TGBridge.showAlert('درخواست مدیریت تب نامعتبر است یا دسترسی ندارید.');
      return false;
    }

    if (field === 'enabled' && desiredValue === false) {
      const accepted = await this.confirmAction(
        'با غیرفعال‌کردن این تب، درخواست مستقیم داده‌های آن نیز در سرور مسدود می‌شود. ادامه می‌دهی؟',
        { title: 'تأیید توقف تب', confirmText: 'غیرفعال کن', danger: true }
      );
      if (!accepted) {
        await this.loadWebFeatureControls();
        return false;
      }
    }

    const { headers } = this.getAuthContext();
    try {
      const payload = { key: featureKey, audience: 'all', expected_version: expectedVersion };
      payload[field] = desiredValue;
      const resp = await fetch('/site/features', {
        method: 'POST',
        headers,
        body: JSON.stringify(payload)
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        await this.loadWebFeatureControls(body.error || 'ذخیره تنظیمات تب ناموفق بود.');
        this.haptic('error');
        return false;
      }

      if (window.App && typeof App.loadFeatureControls === 'function') {
        await App.loadFeatureControls();
      }
      this.haptic('success');
      await this.loadWebFeatureControls('تنظیم تب با موفقیت ذخیره شد.');
      return true;
    } catch (e) {
      this.haptic('error');
      await this.loadWebFeatureControls(e.message || 'ذخیره تنظیمات تب ناموفق بود.');
      return false;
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
