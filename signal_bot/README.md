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
`/sync_all apply` موارد جاافتاده را در هر دو جهت همگام می‌کند.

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
| `DB_FILE` / `PERSISTENCE_FILE` | اختیاری | مسیر دیتابیس بات و فایل وضعیت مکالمه‌ها |
| `SITE_DB_FILE` | اختیاری | پیش‌فرض `site.db` برای دیتابیس وب‌اپ |

مقادیر پیش‌فرض تنظیمات شبکه، پروکسی مورد اعتماد، محدودیت آپلود و CSP نیز در
`.env.example` آمده‌اند. کلید Service Role فقط در سمت سرور استفاده می‌شود و
نباید در فایل‌ها یا کدهای مرورگر قرار بگیرد.

## پیش از استقرار

آپلود تصاویر وب‌اپ به تنظیمات معتبر Supabase Storage نیاز دارد. در صورت خالی
بودن تنظیمات، آپلود غیرفعال می‌ماند؛ سایر بخش‌های بات و وب‌اپ مستقل از آن هستند.
