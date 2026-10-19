#!/usr/bin/env bash
# اعمال پچ «فاز ۱» روی پروژه‌ی MEMELAND (روی پایه‌ی memeland-patch.zip).
# فقط فایل‌های تغییرکرده در این zip هستند.
# اجرا:  ./APPLY.sh /path/to/MEMELAND-main
set -euo pipefail
TARGET="${1:?استفاده: ./APPLY.sh /path/to/MEMELAND-main}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[ -d "$TARGET/memeland_site" ] && [ -d "$TARGET/signal_bot" ] || {
  echo "❌ مسیر معتبر نیست: $TARGET"; exit 1; }

BACKUP="${TARGET%/}-backup-$(date +%F-%H%M)"
echo "📦 بکاپ → $BACKUP"
cp -r "$TARGET" "$BACKUP"

echo "🔧 کپی فایل‌های وب‌اپ..."
cp -r "$HERE/memeland_site/." "$TARGET/memeland_site/"
echo "🔧 کپی فایل‌های سرور..."
cp -r "$HERE/signal_bot/." "$TARGET/signal_bot/"
echo "🔧 کپی تست‌ها..."
cp -r "$HERE/tests" "$TARGET/signal_bot/"

echo "🧪 بررسی نحوی..."
for f in "$TARGET"/memeland_site/static/js/*.js; do
  node --check "$f" >/dev/null 2>&1 && echo "   ✅ $(basename "$f")" || echo "   ⚠️  $(basename "$f") (node نصب نیست یا خطا دارد)"
done
python3 - "$TARGET" <<'PY'
import ast, sys, pathlib
root = pathlib.Path(sys.argv[1]) / "signal_bot"
bad = 0
for p in root.rglob("*.py"):
    try: ast.parse(p.read_text(encoding="utf-8"))
    except SyntaxError as e:
        print(f"   ❌ {p.relative_to(root)}: {e}"); bad += 1
print("   ✅ همه‌ی فایل‌های پایتون سالم" if not bad else f"   ❌ {bad} فایل مشکل دارد")
PY

echo "🔎 اسکن آپلودهای قدیمی (فقط گزارش، چیزی تغییر نمی‌کند)..."
if [ -d "$TARGET/memeland_site/static/uploads" ]; then
  (cd "$TARGET/signal_bot" && python3 tools/check_uploads.py) || echo "   ⚠️  اسکن فایل غیرتصویر پیدا کرد یا اجرا نشد (پایین را ببینید)"
fi

cat <<'MSG'

✅ پچ فاز ۲ اعمال شد (S3, S4, S5, S7, S10, S11, U3).

گام بعدی:
  ۱. وابستگی‌ها:   pip install -r signal_bot/requirements.txt
       (python-telegram-bot باید ≥ 21.7 و پایتون ≥ 3.10 باشد)
  ۲. اگر پروکسی (nginx/Caddy) روی همین سرور نیست، در .env بگذارید:
       TRUSTED_PROXY_IPS=<IP پروکسی>      (پیش‌فرض: 127.0.0.1,::1)
  ۳. ربات را ری‌استارت کنید و در ربات بزنید:  /diag
  ۳ب. فاز ۲ — تنظیمات اختیاری: CSP_ENFORCE=1 (بعد از ۳ روز گزارش تمیز)، UPLOAD_MAX_INFLIGHT=4، UPLOAD_DAILY_MIN=20
  ۳ج. خودآزمون IPN (بدون پرداخت): NOWPAYMENTS_IPN_SECRET=... python3 tools/ipn_selftest.py https://<domain>/<IPN_WEBHOOK_PATH>
  ۴. تست دستی (سه دقیقه):
       • یک عکس معمولی در وب‌اپ آپلود کنید        ← باید موفق شود
       • یک فایل متنی با پسوند .jpg آپلود کنید     ← باید «فایل تصویر معتبر نیست» بدهد
       • سیگنالی را که لینک خرید دارای & دارد داخل تلگرام باز کنید ← لینک باید کامل باز شود
  ۵. اگر اسکن بالا فایل غیرتصویر نشان داد (حذف نمی‌کند، فقط منتقل می‌کند):
       cd signal_bot && python3 tools/check_uploads.py --move-to /tmp/quarantine

تست‌ها (اختیاری، روی دیتابیس موقت اجرا می‌شوند و به داده‌ی واقعی دست نمی‌زنند):
  cd signal_bot && python3 tests/test_phase1.py && node tests/test_phase1_ui.js

اگر چیزی خراب شد، بکاپ بالا را برگردانید.
جزئیات: PHASE2_REPORT.md
MSG
