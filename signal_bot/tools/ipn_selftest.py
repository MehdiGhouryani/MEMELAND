#!/usr/bin/env python3
"""
خودآزمون IPN (S7) — بدون هیچ پرداخت یا تغییر دیتابیسی.

یک callback امضاشده‌ی NOWPayments را با order_id با پیشوند ناشناخته به آدرس وب‌هوک شما
می‌فرستد. پاسخ ۲۰۰ با «ignored: unknown order_id prefix» یعنی:
  ✅ آدرس، پروکسی، راز IPN و امضا درست‌اند؛ هیچ سفارشی هم تغییر نکرد.
پاسخ ۴۰۱ یعنی راز یا آدرس اشتباه است.

استفاده (همان NOWPAYMENTS_IPN_SECRET سرور را در محیط بگذارید):
    NOWPAYMENTS_IPN_SECRET=... python3 tools/ipn_selftest.py https://your.domain/<IPN_WEBHOOK_PATH>
"""
import hashlib
import hmac
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from signal_bot.services.ipn_signature import _canon  # noqa: E402


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    url = argv[0]
    secret = os.environ.get("NOWPAYMENTS_IPN_SECRET", "")
    if not secret:
        print("❌ NOWPAYMENTS_IPN_SECRET در محیط تنظیم نشده است"); return 2
    payload = {"payment_id": 0, "payment_status": "waiting", "order_id": "selftest_000",
               "price_amount": 1e-7, "order_description": "خودآزمون — بی‌اثر"}
    body = _canon(payload, ensure_ascii=False).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha512).hexdigest()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "x-nowpayments-sig": sig})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            code, text = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"❌ اتصال ناموفق: {e}"); return 3
    if code == 200 and "ignored" in text:
        print("✅ امضا پذیرفته شد؛ مسیر و راز درست‌اند (هیچ سفارشی تغییر نکرد)"); return 0
    if code == 401:
        print("❌ امضا رد شد: راز IPN سرور با این مقدار یکی نیست یا آدرس اشتباه است"); return 1
    print(f"⚠️ پاسخ غیرمنتظره: {code} {text[:120]}"); return 1


if __name__ == "__main__":
    sys.exit(main())
