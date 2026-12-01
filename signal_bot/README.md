# Signal Master Bot + Memeland Hub

بات تلگرام مدیریت سیگنال ترید و وب‌اپ Memeland Hub؛ سرویس بات و وب‌اپ در یک
پروژه اجرا می‌شوند و از SQLite استفاده می‌کنند. تاریخچه تصمیم‌های معماری در
`CHANGELOG.md` ثبت شده است.

## ساختار پروژه

```text
signal_bot/
├── main.py
├── requirements.txt
├── .env.example
└── signal_bot/
    ├── config/            تنظیمات مرکزی (settings.py)
    ├── db/                دسترسی به دیتابیس و repositoryها
    ├── site/              بک‌اند وب‌اپ (auth, signals, ratings, routes, ...)
    ├── handlers/          هندلرهای تلگرام
    ├── keyboards/         کیبوردهای inline
    ├── services/          همگام‌سازی، اعلان و آپلود
    ├── formatters/        متن‌های نمایشی
    ├── jobs/              کارهای زمان‌بندی‌شده
    └── web/               سرور aiohttp؛ زیرساخت IPN در این فاز غیرفعال است

memeland_site/              ← هم‌سطح signal_bot/، نه داخل آن
├── index.html
└── static/
    ├── css/
    ├── js/
    └── uploads/
```

`memeland_site/` باید **هم‌سطح** پوشه‌ی `signal_bot/` باشد؛ بک‌اند مسیر
`index.html` و فایل‌های استاتیک را بر اساس همین چیدمان پیدا می‌کند.

## نصب و اجرا

```bash
cd signal_bot
pip install -r requirements.txt
cp .env.example .env
# حداقل BOT_TOKEN را تنظیم کن
python main.py
```

با اجرا، بات تلگرام (polling) و سرور وب بالا می‌آیند. سرور روی
`IPN_WEBHOOK_HOST:IPN_WEBHOOK_PORT` (پیش‌فرض `0.0.0.0:8443`) گوش می‌دهد،
صفحه‌ی وب‌اپ را از `GET /` و API را از مسیر `/site/...` سرو می‌کند.
خرید اشتراک VIP و درخواست پشتیبانی از طریق دکمه‌ی «پشتیبانی» و گفت‌وگوی مستقیم
با ادمین انجام می‌شود؛ صدور فاکتور کاربر و وب‌هوک NOWPayments در این نسخه غیرفعال‌اند.

## همگام‌سازی سیگنال‌ها

`/sync_all` فقط اختلاف دوطرفه‌ی ربات و وب‌اپ را گزارش می‌کند.
`/sync_all apply` موارد جاافتاده را در هر دو جهت همگام می‌کند و Outboxهای قابل‌تحویل را نیز تخلیه می‌کند.

### Durable Outbox / Inbox

- تغییر مبدأ و رویداد Outbox در همان تراکنش SQLite ثبت می‌شوند؛ مسیرهای پوشش‌داده‌شده شامل تأیید/انتشار، ایجاد، ویرایش، نتیجه، تصویر و حذف سیگنال هستند.
- یک worker دوره‌ای هر ۲ ثانیه دو صف را بررسی می‌کند. رویدادهای در حال پردازش lease شصت‌ثانیه‌ای دارند تا پس از توقف فرایند دوباره قابل‌دریافت شوند؛ خطاها با backoff نمایی و سقف پنج دقیقه retry می‌شوند.
- ترتیب رویدادهای هر سیگنال حفظ می‌شود. در دیتابیس مقصد، تغییر تجاری و رسید Inbox در یک تراکنش commit می‌شوند؛ ارسال دوباره‌ی همان event_id نباید رکورد یا امتیاز تکراری بسازد.
- حذف ابتدا Tombstone و رویداد پایدار را در دیتابیس مبدأ commit می‌کند. اگر مقصد موقتاً در دسترس نباشد، وب‌اپ پاسخ `202` با `sync_pending=true` می‌دهد و worker حذف را دوباره تلاش می‌کند. Tombstone مانع زنده‌شدن سیگنال با رویداد Create قدیمی می‌شود.
- `/diag` تعداد Outboxهای منتظر، لینک‌های معیوب/یتیم و اختلاف فیلدهای مشترک را نمایش می‌دهد. برای گزارش بدون تغییر از `/sync_all` و برای تخلیه صف و backfill از `/sync_all apply` استفاده کنید.

این طراحی **تحویل حداقل یک‌بار با اعمال idempotent در مقصد** فراهم می‌کند، نه تراکنش توزیع‌شده‌ی واحد بین دو فایل SQLite. فیلدهای مشترک نسخه‌ی آخرین تغییر را نگه می‌دارند؛ برای تغییرات نتیجه که ممکن است از هر دو رابط ثبت شوند، سیاست تعارض **آخرین رویداد بر اساس زمان UTC ثبت‌شده در Outbox برنده است** و در برابری زمان، `event_id` ترتیب قطعی می‌دهد. رویداد قدیمی‌تر فقط Inbox receipt می‌گیرد و نتیجه یا امتیاز را تغییر نمی‌دهد. این سیاست با فرض یک Instance عملیاتی روی یک میزبان طراحی شده و جایگزین تراکنش توزیع‌شده یا ساعت منطقی سراسری برای چند Instance نیست. Outbox، Inbox و Tombstoneها فعلاً retention خودکار ندارند.

### دفتر رویداد و اعلان پرداخت NOWPayments

زیرساخت IPN همچنان **غیرفعال** است؛ `NOWPAYMENTS_IPN_ENABLED = False` باقی
می‌ماند و مسیر Webhook فقط با فعال‌سازی صریح Feature Flag و Secret ثبت می‌شود.
کد زیر برای سخت‌سازی و تست مستقل آماده شده، نه برای فعال‌کردن پرداخت خودکار
در محصول فعلی.

- امضای IPN پیش از هر تغییر دیتابیس اعتبارسنجی می‌شود.
- رویداد در `payment_ipn_events` با کلید یکتای مشتق‌شده از
  `order_id + payment_id + payment_status` ثبت می‌شود؛ دریافت تکراری همان
  رویداد اثر تجاری یا اعلان جدید ایجاد نمی‌کند.
- تغییر وضعیت پرداخت و درج اعلان‌های موردنیاز در یک تراکنش SQLite انجام
  می‌شوند. اگر تراکنش ثبت نشود، Webhook پاسخ خطای موقت می‌دهد؛ اگر ثبت شود،
  قطع Telegram دیگر ثبت پرداخت را از بین نمی‌برد.
- فقط `finished` به `paid` تبدیل می‌شود. `waiting`، `confirming`,
  `confirmed`، `sending` و `partially_paid` وضعیت میانی‌اند؛
  `failed` و `expired` به `failed` و `refunded` به وضعیت مستقل
  `refunded` تبدیل می‌شود.
- callback قدیمیِ ناموفق نمی‌تواند پرداخت `paid` را به `failed` برگرداند؛
  تنها انتقال خودکار از `paid` در این مرحله `refunded` است.
- Payment ID مفقود/ناسازگار، مبلغ مفقود/نامنطبق، Order ID مبهم/ناموجود و
  وضعیت ناشناخته در دفتر رویداد برای بررسی ثبت می‌شوند و وضعیت پرداخت را تغییر نمی‌دهند.
- اعلان‌های کاربر/ادمین در `payment_notification_outbox` ذخیره می‌شوند؛
  Worker هر ۵ ثانیه آن‌ها را با Lease، Retry و Backoff پردازش می‌کند. قرارداد
  تحویل Telegram حداقل یک‌بار است؛ اگر Telegram پیام را بپذیرد و فرایند پیش
  از ثبت محلی `sent` متوقف شود، ارسال دوباره ممکن است تکراری باشد.
- `/diag` تعداد رویدادها، اعلان‌های منتظر/ارسال‌شده/شکست‌خورده و رویدادهای
  نیازمند بررسی را نشان می‌دهد.

**کنترل مبلغ در این مرحله:** پیش از انتقال به `paid`، `price_amount` امضاشده
با مبلغ ذخیره‌شده‌ی همان سفارش (با تلورانس بسیار محدود ۱ ppm و حداقل
10^-8) تطبیق داده می‌شود؛ مبلغ مفقود یا نامنطبق به‌جای تأیید در دفتر برای
بررسی ثبت می‌شود. ارز قیمت و مبلغ/ارز واقعاً دریافت‌شده
(`price_currency`، `actually_paid`، `outcome_amount/outcome_currency`) هنوز
برای مدل دقیق Invoice این محصول به تطبیق نهایی نیاز دارند. پیش از تغییر Feature
Flag باید آزمون End-to-End در Sandbox، تأیید تنظیمات کیف پول/Callback/TLS و
رسیدگی دستی سفارش‌های قرنطینه‌شده نیز انجام شود. این Commitها Feature Flag را
تغییر نمی‌دهند و هیچ پرداخت یا IPN واقعی را فعال نمی‌کنند.

### صف پایدار قیمت ورود (`entry_price_jobs`)

واکشی اولیه‌ی قیمت دیگر با `asyncio.create_task` در مسیر HTTP انجام نمی‌شود.
وقتی سیگنال تازه با CA و بدون قیمت ورود ساخته شود، ردیف
`entry_price_jobs` در **همان تراکنش SQLite** با سیگنال ثبت می‌شود؛ افزودن یا
تغییر CA در ویرایش نیز همین کار را اتمیک انجام می‌دهد.

- Worker هر ۱۵ ثانیه حداکثر ۱۰ کار را پردازش می‌کند.
- هر Claim یک Lease صدوبیست‌ثانیه‌ای و شمارنده‌ی تلاش دارد؛ Lease منقضی یا
  ناقص پس از Restart بازیابی می‌شود.
- خطای Provider یا پیدا نشدن قیمت با Backoff نمایی از ۱۵ ثانیه تا سقف ۱۵ دقیقه
  دوباره تلاش می‌شود؛ پس از ۸ تلاش ناموفق کار به `dead` می‌رود.
- قیمت ورود دستی Job معلق را لغو می‌کند. با عوض‌شدن CA، قیمت/شبکه‌ی وابسته به
  قرارداد قبلی پاک می‌شود و پاسخ دیررس Worker فقط در صورت تطبیق CA فعلی قابل‌ثبت است.
- سیگنال‌های واردشده با تاریخ قدیمی‌تر از ۱۵ دقیقه خودکار به صف اضافه نمی‌شوند؛
  قیمت لحظه‌ای امروز نباید به‌اشتباه به‌عنوان قیمت تاریخی زمان ثبت نمایش داده شود.

**محدودیت دقت زمانی:** Providerها قیمت فعلی را می‌دهند، نه Snapshot تاریخیِ لحظه‌ی
ثبت سیگنال. در صورت Retry یا اختلال شبکه، `price_updated_at` زمان واقعی تکمیل
واکشی را نشان می‌دهد و ممکن است از زمان ایجاد سیگنال دیرتر باشد. دستور `/diag`
وضعیت pending/processing/done/dead و بازیابی‌های ۲۴ ساعت اخیر را نمایش می‌دهد.

### صف اعلان تلگرام (`notification_outbox`)

این صف از Durable Sync Outbox جداست. قید یکتای `(kind, ref_id, chat_id)` از
ساخت چند ردیف صف برای یک اعلان جلوگیری می‌کند، اما پیام ارسالی به Telegram را
idempotent نمی‌کند. چون فراخوانی Telegram و ثبت `sent` در SQLite تراکنش مشترک
ندارند، قرارداد تحویل **حداقل یک‌بار** است و تکرار در پنجرهٔ پاسخ مبهم ممکن است.

هر بار Claim شدن یک پیام در `send_attempts` ثبت می‌شود. اگر ردیف بیش از
`STUCK_AFTER_SEC` در وضعیت `sending` بماند، worker آن را به‌عنوان نتیجهٔ نامعلوم
علامت می‌زند، `recovery_count` و زمان بازیابی را ثبت می‌کند و هشدار می‌دهد که
ارسال مجدد ممکن است تکراری باشد. پس از رسیدن تلاش‌های واقعی به سقف
`MAX_ATTEMPTS`، ردیف stale به `dead` می‌رود تا چرخهٔ ارسال مبهم بی‌نهایت نشود.
مقدارهای این بخش به‌صورت افزایشی و بدون حذف ردیف‌های قبلی به دیتابیس‌های موجود
مهاجرت می‌کنند. گزارش `/diag` تعداد بازیابی‌های نامعلوم ۲۴ ساعت و مجموع آن‌ها
را نشان می‌دهد؛ موارد `dead` ناشی از این وضعیت باید پیش از retry دستی بررسی شوند.

### ممیزی Retention و سیاست فعلی

ابزار tools/audit_sync_retention.py فقط‌خواندنی است و هر دو دیتابیس را بدون اجرای Migration بررسی می‌کند. تعداد و سن Outbox/Inbox/Tombstone/FieldVersion، رسید متناظر در دیتابیس مقصد، رویدادهای قدیمیِ صرفاً قابل بازبینی، صف‌های معوق و Leaseهای منقضی را گزارش می‌دهد:

~~~bash
python tools/audit_sync_retention.py --candidate-age-days 30 --json
~~~

آستانه ۳۰ روز فقط معیار گزارش اولیه است و سیاست حذف نیست. هیچ عملیات آرشیو یا حذف در ابزار وجود ندارد. تا پیش از ایجاد آرشیو Verifyشدنی و آزمون Restore، Outbox نباید حذف شود؛ Inbox و نسخه‌های فیلد برای جلوگیری از اجرای مجدد/اعمال تغییر قدیمی حفظ می‌شوند؛ Tombstoneها نیز تا زمان وجود پروتکل امن generation/watermark باید باقی بمانند.

## تنظیمات کلیدی (.env)

| متغیر | لازم؟ | توضیح |
|---|---|---|
| `BOT_TOKEN` | بله | توکن ربات از BotFather |
| `ADMIN_IDS` | توصیه‌شده | شناسه‌های عددی ادمین، جداشده با کاما |
| `SUPPORT_USERNAME` | توصیه‌شده | یوزرنیم پشتیبانی؛ اولویت اول لینک تماس |
| `SUPPORT_TELEGRAM_ID` | اختیاری | آیدی اختصاصی پشتیبانی؛ جایگزین یوزرنیم |
| `SUPPORT_MESSAGE` | اختیاری | متن راهنمای تماس و خرید دستی VIP |
| `NOWPAYMENTS_IPN_SECRET` + `IPN_CALLBACK_URL` | غیرفعال در این فاز | زیرساخت نگه داشته شده، اما مسیر IPN ثبت نمی‌شود |
| `SITE_URL` | برای دکمه‌ی WebApp | آدرس HTTPS وب‌اپ؛ مقدار خالی دکمه را پنهان می‌کند |
| `SITE_SUPABASE_URL` + `SITE_SUPABASE_SERVICE_KEY` | برای آپلود عکس | دسترسی سرور به Supabase Storage |
| `DB_FILE` | اختیاری | دیتابیس بات؛ پیش‌فرض `signal_bot/signals.db` |
| `SITE_DB_FILE` | اختیاری | دیتابیس وب‌اپ؛ پیش‌فرض `signal_bot/site.db` |
| `NOTIFY_DB_FILE` | اختیاری | دیتابیس اعلان؛ پیش‌فرض `signal_bot/notify.db` |
| `PERSISTENCE_FILE` | اختیاری | وضعیت مکالمه‌ها؛ پیش‌فرض `signal_bot/bot_state.pkl` |
| `UPLOAD_STORAGE_DIR` | اختیاری | پوشه‌ی آپلود؛ پیش‌فرض `signal_bot/uploads` |

مقادیر پیش‌فرض تنظیمات شبکه، پروکسی مورد اعتماد، محدودیت آپلود و CSP نیز در
`.env.example` آمده‌اند. کلید Service Role فقط در سمت سرور استفاده می‌شود و
نباید در فایل‌ها یا کدهای مرورگر قرار بگیرد.

## مسیرهای پایدار و فایل‌های کاربران

مسیرهای نسبی دیتابیس‌ها و Persistence از پوشه‌ی حاوی `main.py` (پوشه‌ی
`signal_bot/`) resolve می‌شوند؛ بنابراین اجرای برنامه از WorkingDirectory
متفاوت، به‌صورت پیش‌فرض دیتابیس تازه‌ای در یک مسیر تصادفی نمی‌سازد. فایل‌های
قدیمی موجود در WorkingDirectory نیز برای سازگاری شناسایی می‌شوند. اگر دو نسخه
از یک فایل داده هم‌زمان وجود داشته باشد، Startup عمداً متوقف می‌شود تا مسیر
درست با یک مقدار مطلق در `.env` مشخص شود.

آپلودهای جدید در `UPLOAD_STORAGE_DIR` ذخیره می‌شوند (پیش‌فرض
`signal_bot/uploads`) و همچنان از URLهای `/static/uploads/<filename>`
قابل دسترسی هستند. مسیر قدیمی `memeland_site/static/uploads` فقط برای
خواندن فایل‌های قبلی حفظ شده است. انتقال غیرمخرب فایل‌ها:

```bash
cd signal_bot
python3 tools/migrate_upload_storage.py          # فقط پیش‌نمایش
python3 tools/migrate_upload_storage.py --apply  # کپی امن؛ مبدأ حذف نمی‌شود
python3 tools/check_uploads.py --dir uploads
```

در Production مسیر آپلود را ترجیحاً خارج از Release و به‌صورت مطلق، مثلاً
`/var/lib/memeland/uploads`، تنظیم کنید. پس از بررسی انتقال و بکاپ، پوشه‌ی
قدیمی را فقط طی عملیات نگهداری جداگانه حذف کنید؛ برنامه آن را خودکار پاک نمی‌کند.

## بکاپ کامل داده‌های Production

نسخهٔ جدید ابزار، بکاپ آفلاین و قابل Verify از هر سه دیتابیس، فایل Persistence
و پوشه‌های Upload جدید و Legacy و در صورت پیکربندی، تمام فایل‌های باکت Supabase Storage با نام signal-images می‌گیرد. برای Snapshot یکپارچه، سرویس باید
متوقف باشد؛ اسکریپت به گزینهٔ --service-stopped نیاز دارد و اگر systemctl
در دسترس باشد، فعال‌بودن Unit را رد می‌کند. در غیر این صورت این گزینه صرفاً
تأیید اپراتور است و توقف سرویس باید دستی انجام شده باشد.

~~~bash
sudo systemctl stop memeland.service
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env MEMELAND_LEGACY_UPLOAD_DIR=/opt/memeland/current/memeland_site/static/uploads /opt/memeland/current/.venv/bin/python /opt/memeland/current/signal_bot/tools/backup_sqlite.py backup --destination /var/backups/memeland --service-stopped
sudo systemctl start memeland.service
~~~

برای بررسی Hashها و شبیه‌سازی Restore در مسیر موقت:

~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env /opt/memeland/current/.venv/bin/python /opt/memeland/current/signal_bot/tools/backup_sqlite.py verify --backup-dir /var/backups/memeland/<backup-folder>
~~~

Manifest نسخهٔ ۳ سه Snapshot با SQLite integrity_check، فایل
bot_state.pkl (در صورت وجود)، و تمام فایل‌های پوشهٔ Upload جاری و
Legacy را با SHA-256 و اندازه ثبت می‌کند. محتوای pickle Deserialize نمی‌شود؛
فقط byte-for-byte کپی و Verify می‌شود. بکاپ‌های قدیمی نسخهٔ ۱ و ۲ نیز همچنان قابل Verify هستند؛ نسخهٔ ۱ فقط دیتابیس‌ها را دارد و نسخهٔ ۲ شامل فایل‌های محلی است، اما Export باکت Supabase را ندارد.

Restore عملیاتی عمداً خودکار نیست: ابتدا سرویس را متوقف کنید، از وضعیت فعلی
کپی جداگانه بگیرید، Backup را Verify کنید، سپس همهٔ فایل‌ها را به مسیرهای
دقیق .env برگردانید، مالکیت را به کاربر سرویس بدهید و /healthz، /diag،
Bot Polling و دسترسی به عکس‌های قدیمی را بررسی کنید. Backup محلی به‌صورت پیش‌فرض
رمزگذاری نمی‌شود؛ مقصد باید روی دیسک رمزگذاری‌شده باشد و یک نسخهٔ خارج از همان
سرور با دسترسی محدود نگهداری شود.


## سخت‌سازی محیط Production

پیش از اجرای سرویس روی سرور عمومی، در فایل `.env` مقدارهای واقعی را تنظیم کنید:

```dotenv
MEMELAND_ENV=production
BOT_TOKEN=<توکن واقعی بات>
ADMIN_IDS=<آیدی عددی ادمین‌ها با کاما>
SITE_URL=https://your-domain.example
IPN_WEBHOOK_HOST=127.0.0.1
IPN_WEBHOOK_PORT=8443
TRUSTED_PROXY_IPS=127.0.0.1,::1
DB_FILE=/var/lib/memeland/data/signals.db
SITE_DB_FILE=/var/lib/memeland/data/site.db
NOTIFY_DB_FILE=/var/lib/memeland/data/notify.db
PERSISTENCE_FILE=/var/lib/memeland/data/bot_state.pkl
UPLOAD_STORAGE_DIR=/var/lib/memeland/uploads
WEBAPP_AUTH_MAX_AGE_SECONDS=3600
```

در حالت Production، Startup بدون `ADMIN_IDS` یا `SITE_URL` معتبر HTTPS متوقف
می‌شود. همچنین IPهای `TRUSTED_PROXY_IPS`، پورت وب‌سرور و محدودیت‌های آپلود
اعتبارسنجی می‌شوند. `WEBAPP_AUTH_MAX_AGE_SECONDS` باید بین ۶۰ ثانیه و ۲۴ ساعت
باشد؛ مقدار ۳۶۰۰ ثانیه در نمونه‌ی بالا یک ساعت است و می‌تواند با توجه به چرخه‌ی
بازشدن Mini App تنظیم شود.

در Production چهار فایل `DB_FILE`، `SITE_DB_FILE`، `NOTIFY_DB_FILE` و
`PERSISTENCE_FILE` و همین‌طور `UPLOAD_STORAGE_DIR` باید مسیر مطلقِ پایدار
خارج از پوشه‌ی Release باشند. نمونه‌ی بالا این مسیرها را زیر
`/var/lib/memeland` قرار می‌دهد؛ مالکیت و دسترسی این پوشه را به کاربر سرویس
محدود کنید. Startup در صورت استفاده از مسیر نسبی/داخل Release، Bind عمومی
(`0.0.0.0` یا `::`)، یا هم‌پوشانی مسیر دیتابیس با پوشه‌ی آپلود، fail-closed
متوقف می‌شود. مسیرهای واقعی سرور را قبل از Restart با دقت تنظیم کنید؛ این تغییر
فایل‌های موجود را جابه‌جا یا حذف نمی‌کند.

### Reverse Proxy و TLS

TLS باید در Nginx یا Caddy terminate شود. نمونه‌ی حداقلی Nginx (داخل
server block مربوط به HTTPS و پس از تنظیم certificateها):

```nginx
location / {
    proxy_pass http://127.0.0.1:8443;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 60s;
}

add_header Strict-Transport-Security "max-age=31536000" always;
```

پورت ۸۴۴۳ را در Firewall فقط برای Loopback/Reverse Proxy قابل‌دسترسی کنید؛
نباید مستقیماً به اینترنت باز باشد. مقدار `TRUSTED_PROXY_IPS` باید دقیقاً
شامل IP مبدأ اتصال پروکسی به برنامه باشد. در صورت استفاده از چند Proxy، زنجیره‌ی
آن‌ها را بررسی کنید؛ به هدرهای Forwarded از کلاینت ناشناس اعتماد نکنید.

Rate Limitهای برنامه درون‌پردازه‌ای و به‌ازای IP هستند؛ در صورت اجرای چند
Worker یا چند Instance، محدودیت تکمیلی در Reverse Proxy یا یک Store مشترک
مانند Redis لازم است. HSTS در نمونه‌ی بالا در لایه‌ی HTTPS Proxy تنظیم می‌شود،
نه روی اتصال HTTP داخلی برنامه.

### Health Check

مسیر عمومی و کم‌جزئیات `GET /healthz` برای مانیتورینگ و Reverse Proxy در دسترس
است. این endpoint اتصال Read-only به هر سه دیتابیس بات، سایت و اعلان‌ها را
آزمایش می‌کند؛ در سلامت کامل `200` و در صورت در دسترس نبودن هر دیتابیس
`503` می‌دهد. پاسخ فقط نام منطقی Checkها را برمی‌گرداند و مسیر فایل، خطای
داخلی یا اطلاعات کاربر را افشا نمی‌کند. این مسیر جایگزین `/site/diag` نیست؛
Diag همچنان فقط برای ادمین احراز هویت‌شده است.

**محدودیت این مرحله:** توکن Session فعلی برای سازگاری با نشست‌های صادرشده‌ی
قبلی همچنان در ستون موجود ذخیره می‌شود؛ تغییر آن به Hash نیازمند مهاجرت و
سیاست چرخش/ابطال نشست جداگانه است و در این فاز بدون برنامه‌ی مهاجرت انجام نشده.


## Worker heartbeat و آمادگی انتشار

چهار Worker اصلی صف‌ها (`notification_outbox`، `durable_sync`، `entry_price` و `announce_sweep`) در زمان پیکربندی JobQueue ثبت می‌شوند. هر callback موفق، زمان آخرین موفقیت، مدت اجرا و شمارندهٔ اجرا را به‌روزرسانی می‌کند؛ سه استثنای مدیریت‌نشدهٔ پیاپی یا از دست‌رفتن heartbeat برای بیش از `max(60 seconds, 3 × interval)` وضعیت readiness را ناسالم می‌کند.

`GET /healthz` علاوه بر خواندن سه SQLite، وضعیت Workerهای الزامی و در دسترس بودن JobQueue را می‌سنجد. در زمان شروع، تا قبل از اولین اجرای موفق Workerهای اصلی، پاسخ `503` با وضعیت `starting` برمی‌گردد؛ پس از آماده‌شدن همهٔ آن‌ها پاسخ `200` می‌شود. تأخیر اولین اجرای چهار Worker الزامی حداکثر ۲۰ ثانیه است و با مهلت ۳۰ ثانیه‌ای `activate_release.sh` سازگار نگه داشته می‌شود.

جزئیات آخرین اجرا، سن heartbeat، تعداد شکست‌ها و آخرین خطای محدودشده فقط از طریق `/diag` ربات یا `/site/diag` احراز هویت‌شدهٔ ادمین قابل مشاهده است؛ `/healthz` هیچ نام Worker یا جزئیات داخلی/مسیر فایل را افشا نمی‌کند. این heartbeat سلامت چرخهٔ اجرای callback را می‌سنجد، نه موفقیت تک‌تک عملیات تجاری؛ معیارهای pending/retry/dead صف‌ها همچنان باید در کنار آن بررسی شوند.

### Queue backlog observability (S2-B)

گزارش مدیریتی /diag علاوه بر heartbeat، سن قدیمی‌ترین کار فعال، تعداد کارهای
دارای Retry، بیشترین تعداد تلاش و آخرین خطای ثبت‌شده را برای صف اعلان و
Outbox همگام‌سازی بات/سایت نمایش می‌دهد. سن صف اعلان از created_ts عددی و
سن رویدادهای Durable Sync از created_at با قالب ISO محاسبه می‌شود.
API سازگاری pending_counts() دست‌نخورده باقی مانده است.

این شاخص‌ها صرفاً تشخیصی‌اند؛ تا زمانی که SLA و آستانهٔ تجاری مشخص نشده،
backlog به‌تنهایی readiness عمومی /healthz را قرمز نمی‌کند و هیچ retry،
ارسال اعلان یا تعمیر خودکاری را آغاز نمی‌کند.

### Worker health alerting (S2-C)

یک watchdog داخلی هر ۳۰ ثانیه وضعیت Workerهای حیاتی را بررسی می‌کند. فقط
وضعیت degraded یا ثبت‌نشدن Worker الزامی به مدیران هشدار می‌دهد؛ سه خطای
پیاپی یا heartbeat کهنه از قواعد health monitor است. هشدار هر وضعیت با
cooldown پایدار ۱۵ دقیقه‌ای در flags کنترل می‌شود و پس از بازیابی سلامت یک
پیام recovery ارسال می‌گردد. وضعیت هشدار پس از Restart نیز باقی می‌ماند.

این watchdog در همان فرآیند و JobQueue اجرا می‌شود؛ بنابراین خاموشی کامل
فرآیند، توقف event loop یا ازکارافتادن خود JobQueue را نمی‌تواند گزارش کند.
برای این حالت‌ها systemd restart و پایش بیرونی سرویس همچنان لازم است.
