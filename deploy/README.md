# MEMELAND Production Deployment Runbook

این مسیر استقرار برای یک سرویس واحد Telegram Long Polling + aiohttp + SQLite طراحی شده است. اجرای چند Instance مجاز نیست: polling، قفل‌های درون‌پردازه‌ای و SQLite محلی برای چند Replica هماهنگ نشده‌اند.

## 1. Layout سرور

نمونهٔ استاندارد مسیرها:

~~~text
/opt/memeland/
├── current -> /opt/memeland/releases/<active-release>
└── releases/
    ├── <release-id-1>/
    └── <release-id-2>/

/etc/memeland/memeland.env              # Secret/config; خارج از Git
/var/lib/memeland/data/                 # سه SQLite + bot_state.pkl
/var/lib/memeland/uploads/              # UPLOAD_STORAGE_DIR
/var/log/memeland/                      # bot.log و rotation
/var/backups/memeland/                  # بکاپ‌های کامل و خارج از Release
~~~

کاربر سیستم‌عامل را بسازید و دسترسی‌ها را محدود کنید:

~~~bash
sudo useradd --system --home /opt/memeland --shell /usr/sbin/nologin memeland
sudo install -d -o memeland -g memeland -m 0750 \
  /opt/memeland/releases /var/lib/memeland/data \
  /var/lib/memeland/uploads /var/log/memeland /var/backups/memeland
sudo install -d -o root -g memeland -m 0750 /etc/memeland
sudo install -o root -g memeland -m 0640 /dev/null /etc/memeland/memeland.env
~~~

مقادیر واقعی را با ویرایشگر امن در فایل **/etc/memeland/memeland.env** بنویسید. فایل باید شامل حداقل **MEMELAND_ENV=production**، **BOT_TOKEN**، **ADMIN_IDS**، **SITE_URL**، **IPN_WEBHOOK_HOST=127.0.0.1** و مسیرهای مطلق زیر باشد:

~~~dotenv
MEMELAND_ENV=production
BOT_TOKEN=<secret>
ADMIN_IDS=<numeric ids>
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
~~~

مجوز فایل را کنترل کنید: **sudo chown root:memeland /etc/memeland/memeland.env && sudo chmod 0640 /etc/memeland/memeland.env**. هرگز فایل .env واقعی یا Token را در Release، Git یا لاگ قرار ندهید.

## 2. ساخت Release

هر نسخه باید پوشهٔ مستقل و تغییرناپذیر داشته باشد. حداقل این اجزا باید کنار هم باشند:

- **signal_bot/**
- **memeland_site/**
- **PREDEPLOY_CHECK.sh**
- **APPLY.sh**
- **deploy/**

نمونهٔ شناسهٔ Release می‌تواند SHA کامل Commit باشد. فایل‌های داده و .env را از Release کپی نکنید. بعد از انتقال سورس، مالکیت Release را طوری تنظیم کنید که کاربر سرویس فقط بخواند:

~~~bash
sudo chown -R root:root /opt/memeland/releases/<release-id>
sudo chmod -R u=rwX,go=rX /opt/memeland/releases/<release-id>
~~~

CI باید برای همان Commit موفق باشد. روی سرور نیز Python 3.10 یا بالاتر، python3-venv، curl و systemd لازم‌اند. Node فقط برای اجرای کامل PREDEPLOY_CHECK.sh لازم است؛ CI پیش از انتشار همین بررسی را انجام می‌دهد.

## 3. اولین نصب (Bootstrap)

این رویه فقط برای اولین نصب است؛ برای Release بعدی از اسکریپت مرحلهٔ 4 استفاده کنید.

1. وابستگی‌ها را در همان Release نصب کنید:

~~~bash
cd /opt/memeland/releases/<release-id>
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r signal_bot/requirements.txt
~~~

2. Environment و تنظیمات را پیش از شروع سرویس اعتبارسنجی کنید:

~~~bash
sudo -u memeland env \
  MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  MEMELAND_LOG_DIR=/var/log/memeland \
  PYTHONPATH=/opt/memeland/releases/<release-id>/signal_bot \
  /opt/memeland/releases/<release-id>/.venv/bin/python \
  -c 'from signal_bot.config import settings; settings.validate()'
~~~

3. **داده‌های موجود را مهاجرت کورکورانه نکنید.** ابتدا تمام پردازش‌های قبلی بات را متوقف کنید. مسیر دقیق هر سه SQLite، فایل bot_state.pkl، پوشهٔ signal_bot/uploads و پوشهٔ memeland_site/static/uploads را از نصب قبلی مشخص کنید؛ فرض نکنید همه در یک محل‌اند.
   - برای SQLite از Online Backup API نسخهٔ قدیمی/جدید ابزار استفاده کنید؛ کپی مستقیم فایل .db در حالی‌که WAL فعال است قابل اتکا نیست. فایل‌های Snapshot را پس از Verify به مسیرهای نهایی کپی کنید.
   - فایل bot_state.pkl را فقط وقتی بات متوقف است کپی کنید. Pickle را در مرحلهٔ مهاجرت Deserialize نکنید؛ فقط اندازه و SHA-256 منبع/مقصد را مقایسه کنید.
   - هر دو پوشهٔ Upload محلی را با ابزار زیر به مسیر پایدار کپی کنید. این ابزار فایل‌ها را اعتبارسنجی می‌کند، روی Conflict متوقف می‌شود و Source را حذف نمی‌کند:
~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/releases/<release-id>/.venv/bin/python \
  /opt/memeland/releases/<release-id>/signal_bot/tools/migrate_upload_storage.py \
  --source /path/to/old-release/signal_bot/uploads \
  --destination /var/lib/memeland/uploads --apply

sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/releases/<release-id>/.venv/bin/python \
  /opt/memeland/releases/<release-id>/signal_bot/tools/migrate_upload_storage.py \
  --source /path/to/old-release/memeland_site/static/uploads \
  --destination /var/lib/memeland/uploads --apply
~~~
   بعد از Copy، تعداد فایل‌ها و Hash چند نمونه و سپس خروجی check_uploads را بررسی کنید. مبدأهای قدیمی را تا پایان دورهٔ اطمینان حذف نکنید.
4. لینک اولیه را بسازید:

~~~bash
sudo ln -s /opt/memeland/releases/<release-id> /opt/memeland/current
~~~

5. Unit را نصب کنید:

~~~bash
sudo install -o root -g root -m 0644 \
  /opt/memeland/current/deploy/systemd/memeland.service \
  /etc/systemd/system/memeland.service
sudo systemctl daemon-reload
sudo systemctl enable --now memeland.service
sudo systemctl status memeland.service --no-pager
curl --fail http://127.0.0.1:8443/healthz
~~~

Nginx/Caddy باید TLS را terminate کند و فقط به 127.0.0.1:8443 Proxy کند. پورت 8443 را مستقیماً در اینترنت باز نکنید.

## 4. فعال‌سازی Release بعدی

اسکریپت زیر فقط روی سرور Production، به‌عنوان root، با --confirm اجرا می‌شود. این اسکریپت:
- Release جدید را در مسیر مستقل می‌سازد و Virtualenv مخصوص همان Release ایجاد می‌کند.
- تنظیمات Production را پیش از توقف سرویس اعتبارسنجی می‌کند.
- سرویس را متوقف می‌کند، آپلودهای Legacy را با اعتبارسنجی و بدون حذف مبدأ به پوشهٔ Upload پایدار کپی می‌کند، سپس Full Backup می‌گیرد: سه SQLite، فایل Persistence، آپلودهای جاری و Legacy و در صورت پیکربندی Supabase.
اگر فایل خراب یا تعارض نام در پوشهٔ Legacy پیدا شود، مهاجرت با خطا متوقف می‌شود و Release جدید فعال نمی‌شود؛ مبدأ حذف یا بازنویسی نمی‌شود.
- لینک current را اتمیک عوض می‌کند، سرویس را راه می‌اندازد و /healthz را بررسی می‌کند.
- در شکست Health Check، فقط Pointer کد را به Release قبلی برمی‌گرداند؛ داده‌ها را خودکار Restore نمی‌کند.
- Release و Backupهای قبلی را خودکار حذف نمی‌کند.

~~~bash
sudo /opt/memeland/current/deploy/scripts/activate_release.sh \
  /opt/memeland/releases/<new-release-id> --confirm
~~~

برای جلوگیری از ابهام، اسکریپت به فعال‌بودن سرویس قبلی نیاز دارد و فعلاً IPN_WEBHOOK_HOST=127.0.0.1 را برای Health Check مستقیم می‌خواهد.

## 5. Backup و Restore

برای Full Backup باید بات متوقف باشد؛ SQLite Online Backup API سازگاری دیتابیس را حفظ می‌کند و فایل Persistence و پوشه‌های Upload محلی و در صورت پیکربندی تمام اشیای باکت Supabase Storage (signal-images) نیز Export و Hash می‌شوند. نمونهٔ دستی (در حالی که سرویس متوقف است):

~~~bash
sudo systemctl stop memeland.service
sudo -u memeland env \
  MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  MEMELAND_LEGACY_UPLOAD_DIR=/opt/memeland/current/memeland_site/static/uploads \
  /opt/memeland/current/.venv/bin/python \
  /opt/memeland/current/signal_bot/tools/backup_sqlite.py \
  backup --destination /var/backups/memeland --service-stopped
sudo systemctl start memeland.service
~~~

سپس Verify را اجرا کنید:

~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/current/.venv/bin/python \
  /opt/memeland/current/signal_bot/tools/backup_sqlite.py \
  verify --backup-dir /var/backups/memeland/<backup-folder>
~~~

نسخهٔ فعلی Manifest با format_version=3 ساخته می‌شود و Export اشیای Supabase Storage را هم در صورت پیکربندی انجام می‌دهد. نسخه‌های قدیمی‌تر v1 (فقط دیتابیس) و v2 (دیتابیس + Persistence و Upload محلی) نیز برای Verify پشتیبانی می‌شوند؛ این دو نسخه شامل Export باکت Supabase نیستند.

**Restore عملیاتی خودکار نیست.** قبل از Restore، سرویس را متوقف کنید، از وضعیت فعلی یک کپی جدا بگیرید، محتویات Backup را Verify کنید، سپس هر ۳ دیتابیس، bot_state.pkl و پوشه‌های Upload را به مسیرهای دقیق .env برگردانید. پس از Restore مجوزها را به کاربر memeland بدهید و /healthz، /diag، Bot Polling و بازشدن عکس‌های قدیمی را بررسی کنید. هیچ‌گاه یک دیتابیس قدیمی را روی نسخهٔ جدید بدون تطبیق Schema/Compatibility بازگردانی نکنید.

## 5.1 ممیزی Retention همگام‌سازی

برای مشاهدهٔ رشد صف‌ها و سنجش اولیهٔ سوابقی که شاید در آینده ارزش آرشیو داشته باشند، ابزار زیر را اجرا کنید. این فرمان به توقف سرویس نیاز ندارد و هر دو SQLite را به‌صورت فقط‌خواندنی باز می‌کند:

~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/current/.venv/bin/python \
  /opt/memeland/current/signal_bot/tools/audit_sync_retention.py \
  --candidate-age-days 30 --json
~~~

**این ابزار فقط گزارش می‌دهد.** هیچ Schemaای را نمی‌سازد یا مهاجرت نمی‌دهد، هیچ رکوردی را تغییر نمی‌دهد و هیچ فایل یا رویدادی را حذف/آرشیو نمی‌کند. آستانهٔ ۳۰ روز صرفاً برای فهرست بازبینی است و سیاست Retention مصوب نیست.

رویداد Outbox تنها زمانی در شمارش «قابل بازبینی» قرار می‌گیرد که تحویل‌شده باشد، Inbox متناظر در دیتابیس مقصد وجود داشته باشد، زمان تحویل از آستانه قدیمی‌تر باشد و برای همان سیگنال رویداد pending/processing وجود نداشته باشد. حتی این شرط نیز مجوز حذف نیست؛ قبل از هر آرشیو باید کپی آرشیوی قابل Verify در Full Backup قرار گیرد و سناریوی Restore آن آزموده شود.

Inbox فعلاً باید حفظ شود؛ چون Watermark سراسری برای اثبات بی‌نیازی از رسیدهای قدیمی وجود ندارد. Tombstoneها باید تا زمان طراحی و اثبات پروتکل generation/watermark حفظ شوند تا Create قدیمی رکورد حذف‌شده را زنده نکند. نسخه‌های فیلد نیز برای جلوگیری از اعمال Edit/Result قدیمی لازم‌اند. این ابزار هیچ گزینهٔ اجرای تغییر یا حذف ندارد.

ممیزی در حالی‌که سرویس فعال است، Snapshot اتمیک بین دو فایل SQLite ایجاد نمی‌کند؛ ممکن است نوشتن هم‌زمان بین دو خواندن رخ دهد. برای تصمیم‌گیری عملیاتی، خروجی را دوباره در یک پنجرهٔ بدون نوشتن یا روی کپی Backup تأیید کنید.


## 5.2 Restore به پوشهٔ ایزوله (S3-A)

برای تمرین استخراج واقعی، پس از Verify می‌توان نسخه را در یک پوشهٔ تازه و
خارج از مسیر Release/داده‌های عملیاتی بازیابی کرد. این فرمان هرگز فایل‌های
تنظیم‌شده در .env را جایگزین نمی‌کند و در صورت وجود مقصد، بدون Merge/Overwrite
متوقف می‌شود:

~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/current/.venv/bin/python \
  /opt/memeland/current/signal_bot/tools/backup_sqlite.py \
  restore --backup-dir /var/backups/memeland/<backup-folder> \
  --destination /var/tmp/memeland-restore-drill/<unique-run-id>
~~~

خروجی شامل سه دیتابیس در db/، فایل state در صورت وجود، آپلودهای current/legacy،
اشیای Supabase و RESTORE_REPORT.json است. پس از استخراج، SHA-256 فایل‌ها و
SQLite integrity دوباره بررسی می‌شود؛ مقصد باید از ابتدا وجود نداشته باشد و
با مسیر Backup هم‌پوشانی نداشته باشد.

این فرمان فقط مرحلهٔ استخراج و یکپارچگی فایل‌ها را تمرین می‌کند؛ به‌تنهایی
معادل Boot کامل برنامه نیست. برای Boot rehearsal باید روی VM/Container جدا،
یک فایل env آزمایشی با مسیرهای همین staging بسازید، secretها و endpointهای
واقعی را حذف/جایگزین کنید، سپس Bot polling را غیرفعال نگه دارید و فقط startup،
/healthz، /diag و بازشدن تصاویر را بررسی کنید. Restore به مسیر عملیاتی همچنان
دستی، با توقف سرویس و پس از گرفتن Backup جداگانه از وضعیت فعلی است.

## 5.3 انتشار Offsite رمزگذاری‌شده (S3-B)

برای انتقال نسخهٔ Verify‌شده به فضای ذخیره‌سازی خارج از سرور، rclone باید
نصب و یک Remote از نوع crypt از قبل پیکربندی شده باشد. این فرمان پیش از Upload
نوع remote را بررسی می‌کند، از copy immutable استفاده می‌کند و سپس با دانلود
مجدد محتوا تطبیق می‌دهد. مقصد قبلی حذف نمی‌شود و فایل موجودِ متفاوت overwrite
نخواهد شد.

نمونه:

~~~bash
sudo -u memeland env MEMELAND_ENV_FILE=/etc/memeland/memeland.env \
  /opt/memeland/current/.venv/bin/python \
  /opt/memeland/current/signal_bot/tools/backup_sqlite.py \
  publish --backup-dir /var/backups/memeland/<backup-folder> \
  --remote memeland-crypt:offsite/backups
~~~

Remote باید type=crypt، رمز محتوا و رمزگذاری نام فایل/دایرکتوری فعال داشته
باشد. خود rclone.conf هم باید با قابلیت encryption داخلی rclone رمزگذاری
شود؛ فرمان publish پیش از مشاهدهٔ remote، دستور rclone config encryption check
را اجرا می‌کند و بدون فایل رمزگذاری‌شده یا secret بازکردن آن Upload را متوقف
می‌کند. رمز را از یک secret manager و با RCLONE_PASSWORD_COMMAND به سرویس
بدهید؛ از ذخیرهٔ plaintext آن در repository یا فایل .env خودداری کنید.
فرمان publish فقط Backup را Verify و منتشر می‌کند؛ retention/delete خودکار،
مدیریت کلید و Restore از remote را انجام نمی‌دهد. برای بازیابی، ابتدا remote
را با rclone به یک مسیر محلی ایزوله دریافت و سپس فرمان restore را اجرا کنید.

## 6. Rollback

Rollback کد، تغییرات دیتابیس را برنمی‌گرداند. قبل از هر Deployment، Backup کامل گرفته می‌شود؛ اگر Release جدید Schema را تغییر داده باشد، راه‌اندازی Release قدیمی ممکن است بدون Restore داده سازگار نباشد. ابتدا به‌صورت دستی با توقف سرویس، Pointer را به Release قبلی برگردانید و سپس Start/Health Check کنید. Restore داده فقط پس از Verify نسخهٔ پشتیبان و توقف سرویس انجام شود.

در خطاها، وضعیت را از این نقاط بگیرید:

~~~bash
sudo systemctl status memeland.service --no-pager
sudo journalctl -u memeland.service -n 200 --no-pager
curl -i http://127.0.0.1:8443/healthz
~~~

هیچ retention/delete خودکاری برای Release، Backup یا فایل Upload در این فاز فعال نشده است.

## 7. محدودیت‌های معماری فعلی

- فقط **یک** Instance از بات مجاز است (Telegram Long Polling + SQLite + حافظهٔ فرایند).
- نسخهٔ محلی این اسکریپت به‌صورت خام ذخیره می‌شود؛ دیسک/Volume بکاپ باید رمزگذاری شود. فرمان publish می‌تواند نسخهٔ Verify‌شده را به یک rclone crypt remote خارج از سرور منتقل و دانلود مجدد آن را بررسی کند.
Export باکت Supabase در زمان توقف بات، فهرست‌برداری و دانلود ترتیبی اشیا است و از سوی Supabase Snapshot اتمیک/قفل نوشتن تضمین‌شده‌ای دریافت نمی‌کند. هنگام Backup، همهٔ Writerهای خارج از این سرویس به باکت را موقتاً متوقف کنید؛ پس از Export، تعداد اشیا و اندازه/Hashها را در Manifest بازبینی کنید.
- سرویس و Runbook جایگزین Staging واقعی، تست Telegram end-to-end، بررسی CSP و تمرین Restore روی ماشین جدا نیستند.
- قبل از اجبار Branch Protection، باید نام دقیق Check مربوط به **MEMELAND CI / Syntax and regression tests** در GitHub ثبت و Required Status Check فعال شود.


## 7. Readiness و Worker heartbeat

`GET /healthz` علاوه بر دسترسی خواندنی به هر سه SQLite، آماده‌بودن JobQueue و heartbeat چهار Worker حیاتی را نیز می‌سنجد. پاسخ `503` در وضعیت `starting` طبیعی است تا اولین اجرای موفق هر Worker ثبت شود؛ پس از آماده‌شدن همهٔ آن‌ها پاسخ `200` صادر می‌شود. `activate_release.sh` در حال حاضر ۳۰ بار با فاصلهٔ یک ثانیه این endpoint را بررسی می‌کند. اولین اجرای Workerهای الزامی حداکثر ۲۰ ثانیه پس از شروع برنامه تنظیم شده است.

پس از راه‌اندازی، نبود اجرای موفق برای بیش از `max(60s, 3 × interval)` یا سه استثنای مدیریت‌نشدهٔ پیاپی readiness را ناسالم می‌کند و Release جدید نباید فعال تلقی شود. جزئیات Workerها فقط برای ادمین در `/diag` و `/site/diag` نمایش داده می‌شود. خروجی عمومی `/healthz` فقط وضعیت منطقی را برمی‌گرداند و مسیر فایل، stack trace یا متن خطا را افشا نمی‌کند.

Heartbeat تضمین تحویل پیام یا موفقیت قیمت‌گیری/همگام‌سازی نیست؛ آمار عملیاتی صف‌ها و وضعیت‌های `pending`، `retry` و `dead` باید همچنان بررسی شوند. این مرحله فقط پایش و جلوگیری از پذیرش Release با Worker متوقف را اضافه می‌کند؛ Restart خودکار، تعمیر دیتابیس یا Retry خارج از سیاست صف انجام نمی‌دهد.

## 8. Worker health alerts

یک Job مستقل در JobQueue هر ۳۰ ثانیه وضعیت Workerهای حیاتی را می‌سنجد و در
صورت degraded شدن آن‌ها به مدیران هشدار می‌دهد. هشدار برای یک امضای خطا
حداکثر هر ۱۵ دقیقه تکرار می‌شود و پس از رفع مشکل پیام بازیابی می‌آید؛ state
در جدول flags پایدار است. این watchdog جایگزین uptime monitoring بیرونی نیست:
در زمان خاموشی کامل ربات امکان ارسال هشدار از همان فرآیند وجود ندارد.


## 9. داشبورد وضعیت عملیاتی وب‌اپ

سوپرادمین تأییدشده می‌تواند از تنظیمات وب‌اپ، «وضعیت عملیاتی سیستم» را باز کند.
این پنل فقط‌خواندنی است و وضعیت سه SQLite، heartbeat همهٔ Jobهای ثبت‌شده،
آمار صف اعلان، همگام‌سازی، قیمت ورود، IPN و شمارنده‌های لاگ را نشان می‌دهد.
API آن با مسیر GET /site/operations/health در دسترس است و فقط برای is_super_admin
پاسخ می‌دهد؛ مسیر فایل دیتابیس، متن خطاها، لاگ خام، secretها و دادهٔ کاربران به
مرورگر ارسال نمی‌شوند. وضعیت عمومی /healthz نیز همچنان حداقلی باقی می‌ماند.

پنل، خرابی دیتابیس یا Workerهای حیاتی را در وضعیت کلی منعکس می‌کند. Workerهای
اختیاری برای عیب‌یابی نمایش داده می‌شوند، اما شکست آن‌ها readiness را خراب
نمی‌کند. شمارندهٔ dead یا pending به‌تنهایی به‌عنوان قطعی سرویس تفسیر
نمی‌شود؛ این مقادیر برای بازبینی اپراتور هستند و آستانهٔ تجاری جدیدی تعریف
نمی‌کنند. تازه‌سازی داشبورد دستی است و هیچ Restart، Retry اجباری، حذف داده یا
Restore عملیاتی از رابط وب انجام نمی‌دهد.

وضعیت Backup در این نسخه عمداً صریح است: Backup قبل از انتشار در اسکریپت
فعال‌سازی Release وجود دارد، اما زمان‌بندی دوره‌ای، انتقال Offsite و
Retention خودکار در این مخزن/پیکربندی تعریف نشده‌اند. داشبورد زمان آخرین
Backup را حدس نمی‌زند و آن را قابل‌تأیید اعلام می‌کند. اجرای خودکار Backup
دوره‌ای نیازمند طراحی و نصب جداگانهٔ systemd timer/service با توقف و راه‌اندازی
امن سرویس است؛ این تغییر را نباید از داخل Worker فعال ربات اجرا کرد.
