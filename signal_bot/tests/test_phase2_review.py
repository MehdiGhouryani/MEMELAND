"""
بازبینی فاز ۲ — رگرسیون برای: helper که ادمین نیست، هویت تأییدنشده بدون حق ثبت، جعل caller_name،
IPN (لاگ تشخیصی، بدنه‌ی خصمانه، سقف بدنه)، و تشخیص نام بات.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_review.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p2rev_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
SECRET = "ipn-secret-review-0123456789"
ADMIN, GUARD, ROOKIE, HELPER = 777, 556, 555, 558
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS=str(ADMIN), NOWPAYMENTS_IPN_SECRET=SECRET,
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.config import settings
from signal_bot.db import connection as bot_db, users_repo
from signal_bot.site import db as site_db, routes as site_routes, auth as site_auth, signals
from signal_bot.services import ipn_signature as S, bot_identity
from signal_bot.web import ipn_server
from signal_bot.logger import LOG_FILE
bot_db.init_db(); site_db.init_db()
settings.setup_logging()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}   [{detail}]")


def init_data(uid, first):
    user = json.dumps({"id": uid, "first_name": first}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "AAA", "user": user}
    chk = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    sec = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(sec, chk.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


def sign_js(payload):
    return hmac.new(SECRET.encode(), S._canon(payload, False).encode(), hashlib.sha512).hexdigest()


class _Me:
    username = "memeland_bot"


class _Bot:
    calls = 0

    async def get_me(self):
        _Bot.calls += 1
        return _Me()


async def main():
    users_repo.register_user(ROOKIE, "rookie", "Rookie")
    users_repo.register_user(GUARD, "guard", "Guard"); users_repo.set_role(GUARD, "guardian")
    users_repo.register_user(HELPER, "helper", "Helper")
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        H = {}
        for name, uid in [("admin", ADMIN), ("guard", GUARD), ("rookie", ROOKIE)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}
        r = await cli.post("/site/staff", json={"user_id": HELPER, "role": "vip_helper"}, headers=H["admin"])
        check("ادمین VIP Helper اضافه می‌کند", r.status == 200, str(r.status))
        r = await cli.post("/site/auth", json={"init_data": init_data(HELPER, "Helper")})
        H["helper"] = {"Authorization": f"Bearer {(await r.json())['token']}"}
        sid = signals.create_signal(owner_telegram_id=ROOKIE, caller_name="X", channel="dex", coin="$REV", direction="long", note="")

        print("=== helper ادمین نیست (مدیریت staff، نتیجه، تشخیص ⇒ ۴۰۳)")
        check("site_auth: helper در لایه‌ی ادمین نیست", site_auth._is_staff_admin(HELPER) is False)
        check("site_auth: ادمین واقعی (نقش admin) هنوز ادمین است",
              (site_auth.add_or_update_staff(610, "admin") or True) and site_auth._is_staff_admin(610) is True)
        r = await cli.get("/site/staff", headers=H["helper"]); check("helper: فهرست staff ⇒ ۴۰۳", r.status == 403, str(r.status))
        r = await cli.post("/site/staff", json={"user_id": 999, "role": "admin"}, headers=H["helper"])
        check("helper: ارتقای کسی به admin ⇒ ۴۰۳", r.status == 403, str(r.status))
        r = await cli.delete("/site/staff/610", headers=H["helper"]); check("helper: حذف staff ⇒ ۴۰۳", r.status == 403, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "+1%", "outcome_status": "win"}, headers=H["helper"])
        check("helper: ثبت نتیجه ⇒ ۴۰۳", r.status == 403, str(r.status))
        r = await cli.get("/site/diag", headers=H["helper"]); check("helper: diag ⇒ ۴۰۳", r.status == 403, str(r.status))
        r = await cli.post("/site/signals", json={"coin": "$HELPERPOST", "channel": "dex"}, headers=H["helper"])
        check("helper: ثبت سیگنال (تأیید) همچنان ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.get("/site/staff", headers=H["admin"]); check("ادمین واقعی: فهرست staff ⇒ ۲۰۰ (رگرسیون)", r.status == 200, str(r.status))

        print("=== هویت تأییدنشده: هرگز حق ثبت یا نشان دادن نقش ندارد")
        for uid in (ADMIN, GUARD):
            r = await cli.get("/site/session", headers={"X-Telegram-User-Id": str(uid)}); j = await r.json()
            check(f"هدر ساختگی {uid}: can_publish = False", j.get("can_publish") is False, str(j.get("can_publish")))
            check(f"هدر ساختگی {uid}: unverified", j.get("unverified") is True)
        r = await cli.post("/site/signals", json={"coin": "$FORGED", "channel": "dex"}, headers={"X-Telegram-User-Id": str(ADMIN)})
        check("هدر ساختگی ادمین: ثبت ⇒ ۴۰۳", r.status == 403, str(r.status))

        print("=== جعل نام ثبت‌کننده")
        r = await cli.post("/site/signals", json={"coin": "$NAMEG", "channel": "dex", "caller_name": "Mehdi (Admin)"}, headers=H["guard"])
        feed = await (await cli.get("/site/signals?limit=200", headers=H["admin"])).json()
        row = next((x for x in feed if x.get("coin") == "$NAMEG"), {})
        check("Guardian با نام جعلی: ذخیره نمی‌شود (نام واقعی خودش)", row.get("caller_name") == "Guard", repr(row.get("caller_name")))
        r = await cli.post("/site/signals", json={"coin": "$NAMEA", "channel": "dex", "caller_name": "Team Alpha"}, headers=H["admin"])
        feed = await (await cli.get("/site/signals?limit=200", headers=H["admin"])).json()
        row = next((x for x in feed if x.get("coin") == "$NAMEA"), {})
        check("ادمین می‌تواند نام ثبت‌کننده بدهد (رگرسیون)", row.get("caller_name") == "Team Alpha", repr(row.get("caller_name")))

        print("=== IPN: لاگ تشخیصی واقعاً نوشته می‌شود")
        ipn_app = ipn_server.create_web_app(bot=None)
        isrv = TestServer(ipn_app); await isrv.start_server(); icli = TestClient(isrv); await icli.start_server()
        try:
            body = {"payment_id": 1, "payment_status": "waiting", "order_id": "other_1", "price_amount": 1e-7}
            raw = json.dumps(body).encode()  # غیرکانونیکال (کلیدها مرتب نیستند) ⇒ باید کانونیکال js-sorted تطبیق بدهد
            before = os.path.getsize(LOG_FILE) if os.path.exists(LOG_FILE) else 0
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=raw, headers={"x-nowpayments-sig": sign_js(body)})
            check("امضای JS ⇒ ۲۰۰", r.status == 200, str(r.status))
            with open(LOG_FILE, "rb") as fh:
                fh.seek(before); fresh = fh.read().decode("utf-8", "replace")
            check("خط «IPN sig ok: variant=js-sorted» در bot.log", "IPN sig ok: variant=js-sorted" in fresh)

            print("=== IPN: بدنه‌ی خصمانه ⇒ ۴۰۱ (نه ۵۰۰)")
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=b'{"order_id":"x","d":"\\ud800"}', headers={"x-nowpayments-sig": "0" * 128})
            check("surrogate ⇒ ۴۰۱", r.status == 401, str(r.status))
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=b"[" * 5000 + b"]" * 5000, headers={"x-nowpayments-sig": "0" * 128})
            check("تودرتوی عمیق ⇒ ۴۰۱", r.status == 401, str(r.status))
            print("=== IPN: سقف بدنه ۶۴KB")
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=b'{"a":"' + b"x" * (200 * 1024) + b'"}', headers={"x-nowpayments-sig": "0" * 128})
            check("بدنه‌ی ۲۰۰KB ⇒ ۴۱۳ قبل از امضا", r.status == 413, str(r.status))
            async def _chunks():
                yield b"x" * (70 * 1024)
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=_chunks(), headers={"x-nowpayments-sig": "0" * 128})
            check("بدنه‌ی بزرگ بدون Content-Length ⇒ ۴۱۳", r.status == 413, str(r.status))
            r = await icli.post(settings.IPN_WEBHOOK_PATH, data=raw, headers={"x-nowpayments-sig": sign_js(body)})
            check("بدنه‌ی کوچک معتبر همچنان ⇒ ۲۰۰", r.status == 200, str(r.status))
        finally:
            await icli.close(); await isrv.close()

        print("=== نام بات: از Telegram خوانده می‌شود اگر .env خالی است")
        settings.TELEGRAM_BOT_USERNAME = ""
        name = await bot_identity.ensure_bot_username(_Bot())
        check("نام بات خوانده و در تنظیمات ثبت شد", name == "memeland_bot" and settings.TELEGRAM_BOT_USERNAME == "memeland_bot", name)
        settings.TELEGRAM_BOT_USERNAME = "preset_bot"; _Bot.calls = 0
        name = await bot_identity.ensure_bot_username(_Bot())
        check("نام تنظیم‌شده دست‌نخورده و بدون تماس با Telegram", name == "preset_bot" and _Bot.calls == 0, str(_Bot.calls))
        r = await cli.get("/site/session", headers=H["guard"]); j = await r.json()
        check("پاسخ نشست نام بات را می‌دهد", j.get("bot_username") == "preset_bot", str(j.get("bot_username")))
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
