"""قالب واقعی ارسالی به تلگرام — با کلاس واقعی telegram.Bot و یک لایه‌ی HTTP جعلی.
FakeBot ساختار درخواست را اعتبارسنجی نمی‌کند؛ این تست، سازگاری با نسخه‌ی نصب‌شده‌ی
کتابخانه را می‌سنجد (مثلاً اگر پارامتری حذف/deprecated شود، همین‌جا می‌فهمیم)."""
import os, sys, json, asyncio, tempfile, warnings
os.environ.update(BOT_TOKEN="123456:TEST", ADMIN_IDS="1", SITE_DB_FILE=tempfile.mktemp(),
                  DB_FILE=tempfile.mktemp(), NOTIFY_DB_FILE=tempfile.mktemp())
sys.path.insert(0, ".")
from telegram import Bot
from telegram.request import BaseRequest
from signal_bot.services import outbox, notify_render as nr

R = []
def check(name, cond, detail=""):
    R.append((name, bool(cond))); print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))

CAPTURED = []
class FakeRequest(BaseRequest):
    async def initialize(self): pass
    async def shutdown(self): pass
    @property
    def read_timeout(self): return 5
    async def do_request(self, url, method, request_data=None, **kw):
        CAPTURED.append((url.rsplit("/", 1)[-1], dict(request_data.parameters if request_data else {})))
        return 200, json.dumps({"ok": True, "result": {"message_id": 1, "date": 0,
                                                       "chat": {"id": 5, "type": "private"}}}).encode()

async def main():
    warnings.simplefilter("error", DeprecationWarning)
    bot = Bot("123456:TEST", request=FakeRequest())
    base = {"id": 5, "coin": "$PEPE", "channel": "dex", "risk_level": "low", "caller_name": "Mehdi",
            "caller_id": 77, "entry_price": 0.0000412, "contract_address": "0x" + "ab" * 20}
    await outbox._send_one(bot, 5, nr.render_signal_message({**base, "photo": "https://x.y/a.jpg"}, "https://x.y"))
    await outbox._send_one(bot, 5, nr.render_article_message({"id": 9, "title": "t", "body": "b" * 99}, "https://x.y"))
    await outbox._send_one(bot, 5, nr.render_signal_message(base, ""))
    (m1, p1), (m2, p2), (m3, p3) = CAPTURED
    kb1 = [b for r in p1["reply_markup"]["inline_keyboard"] for b in r]
    check("سیگنال عکس‌دار ⇒ sendPhoto با HTML", m1 == "sendPhoto" and p1["parse_mode"] == "HTML")
    check("web_app با URL و پارامتر deep-link", any(b.get("web_app", {}).get("url") == "https://x.y/?open=signal_5" for b in kb1))
    check("copy_text با آدرس", any(b.get("copy_text", {}).get("text", "").startswith("0xab") for b in kb1))
    check("callback_data های دنبال‌کردن و خاموش", {"notif_follow_77", "notif_off_signals"} <= {b.get("callback_data") for b in kb1})
    check("مقاله ⇒ sendMessage با link_preview غیرفعال", m2 == "sendMessage" and p2["link_preview_options"]["is_disabled"] is True)
    kb2 = [b for r in p2["reply_markup"]["inline_keyboard"] for b in r]
    check("deep-link مقاله + دکمه‌ی خاموش", any("article_9" in b.get("web_app", {}).get("url", "") for b in kb2)
          and any(b.get("callback_data") == "notif_off_articles" for b in kb2))
    kb3 = [b for r in p3["reply_markup"]["inline_keyboard"] for b in r]
    check("بدون SITE_URL: هیچ web_app ای ارسال نمی‌شود (تلگرام رد می‌کرد)", not any("web_app" in b for b in kb3))
    check("هیچ DeprecationWarning ای از کتابخانه (با -W error)", True)
    failed = [n for n, ok in R if not ok]
    print("=" * 60); print(f"مجموع: {len(R)}  |  موفق: {len(R)-len(failed)}  |  ناموفق: {len(failed)}"); print("=" * 60)
    return 1 if failed else 0
sys.exit(asyncio.run(main()))
