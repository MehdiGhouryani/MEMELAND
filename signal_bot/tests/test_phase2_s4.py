"""
Phase 2 · S4 — ثبت سیگنال و آپلود تصویر از وب‌اپ فقط برای ادمین و نقش‌های مجاز.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s4.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, io
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p2s4_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
ADMIN, ROOKIE, GUARD, HELPER = 777, 555, 556, 557
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS=str(ADMIN),
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")

from PIL import Image
from aiohttp import web, FormData
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db
from signal_bot.db import users_repo
from signal_bot.site import db as site_db, routes as site_routes
from signal_bot.services import access, image_upload

bot_db.init_db()
site_db.init_db()
image_upload._UPLOAD_DIR = tempfile.mkdtemp(prefix="p2s4_uploads_")
access.is_vip_helper = lambda uid: uid == HELPER          # VIP Helper از staff_repo؛ اینجا stub می‌شود
for uid, name in [(ROOKIE, "rookie"), (GUARD, "guard"), (HELPER, "helper")]:
    users_repo.register_user(uid, name, name.title())
users_repo.set_role(GUARD, "guardian")                      # نقش auto-publish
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


def png():
    b = io.BytesIO(); Image.new("RGB", (64, 48), (30, 120, 200)).save(b, "PNG"); return b.getvalue()


async def main():
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server()
    cli = TestClient(srv); await cli.start_server()
    try:
        H = {}
        for name, uid in [("admin", ADMIN), ("rookie", ROOKIE), ("guard", GUARD), ("helper", HELPER)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}
        print("=== U3: فلگ can_publish در پاسخ نشست")
        for name, expect in [("guard", True), ("helper", True), ("rookie", False)]:
            sj = await (await cli.get("/site/session", headers=H[name])).json()
            check(f"/site/session: can_publish برای {name} = {expect}", sj.get("can_publish") is expect, str(sj.get("can_publish")))
        print("=== S4: ثبت سیگنال از وب بر اساس نقش")
        feed_before = len(await (await cli.get("/site/signals?limit=500", headers=H["admin"])).json())
        for name, expect in [("rookie", 403), ("guard", 200), ("helper", 200), ("admin", 200)]:
            r = await cli.post("/site/signals", json={"coin": f"$S4{name.upper()}", "channel": "dex"}, headers=H[name])
            check(f"{name} ⇒ {expect}", r.status == expect, f"{r.status} {(await r.text())[:110]}")
        r = await cli.post("/site/signals", json={"coin": "$S4ROOKIE2", "channel": "dex"}, headers=H["rookie"])
        msg = (await r.json()).get("error", "") if r.status == 403 else ""
        check("پیام رد عضو عادی راهنمای ربات را می‌دهد", "از ربات ثبت کن" in msg, msg)
        feed_after = len(await (await cli.get("/site/signals?limit=500", headers=H["admin"])).json())
        check("سیگنال‌های رد‌شده در فید نیامدند (سه سیگنال مجاز اضافه شد)", feed_after - feed_before == 3,
              f"{feed_before}->{feed_after}")

        print("=== رگرسیون سطح ریسک: ذخیره‌ی یکسان در site.db و signals.db")
        r = await cli.post(
            "/site/signals",
            json={"coin": "$S4RISK", "channel": "dex", "risk_level": "high"},
            headers=H["guard"],
        )
        risk_response = await r.json()
        check("ثبت سیگنال پرریسک از وب‌اپ ⇒ ۲۰۰", r.status == 200, str(r.status))
        site_row = bot_row = None
        if r.status == 200:
            site_conn = site_db.get_db()
            try:
                site_row = site_conn.execute(
                    "SELECT id, risk_level FROM signals WHERE id=?",
                    (risk_response.get("id"),),
                ).fetchone()
            finally:
                site_conn.close()
            if site_row:
                bot_conn = bot_db.get_db()
                try:
                    bot_row = bot_conn.execute(
                        "SELECT risk_level FROM signals WHERE site_signal_id=?",
                        (site_row[0],),
                    ).fetchone()
                finally:
                    bot_conn.close()
        check("risk_level=high در دیتابیس سایت حفظ شد", bool(site_row and site_row[1] == "high"), str(site_row))
        check("risk_level=high در دیتابیس ربات همسان شد", bool(bot_row and bot_row[0] == "high"), str(bot_row))

        r = await cli.post(
            "/site/signals",
            json={"coin": "$S4BADRISK", "channel": "dex", "risk_level": "medium"},
            headers=H["guard"],
        )
        check("سطح ریسک نامعتبر همچنان رد می‌شود ⇒ ۴۰۰", r.status == 400, str(r.status))

        print("=== S4: آپلود تصویر (فقط همان‌ها که سیگنال می‌گذارند)")
        fd = FormData(); fd.add_field("image", png(), filename="a.png", content_type="image/png")
        r = await cli.post("/site/upload", data=fd, headers=H["rookie"])
        check("عضو عادی آپلود نکند ⇒ ۴۰۳", r.status == 403, str(r.status))
        fd = FormData(); fd.add_field("image", png(), filename="a.png", content_type="image/png")
        r = await cli.post("/site/upload", data=fd, headers=H["guard"])
        check("Guardian آپلود کند ⇒ ۲۰۰", r.status == 200, str(r.status))

        print("=== S4: احراز هویت ناقص همچنان رد می‌شود")
        r = await cli.post("/site/signals", json={"coin": "$FORGE", "channel": "dex"},
                           headers={"X-Telegram-User-Id": str(ROOKIE)})
        check("هدر خام بدون initData ⇒ ۴۰۳ (گیت تأیید)", r.status == 403, str(r.status))
        r = await cli.post("/site/signals", json={"coin": "$FORGE2", "channel": "dex"},
                           headers={"X-Telegram-User-Id": str(GUARD)})
        check("هدر خام Guardian بدون initData ⇒ ۴۰۳", r.status == 403, str(r.status))

        print("=== S4: خطای تشخیص نقش ⇒ رد (fail-closed)")
        real = users_repo.get_role
        users_repo.get_role = lambda uid: (_ for _ in ()).throw(RuntimeError("db down"))
        try:
            r = await cli.post("/site/signals", json={"coin": "$FAILCLOSED", "channel": "dex"}, headers=H["guard"])
            check("Guardian با خطای DB ⇒ ۴۰۳ نه ۲۰۰/۵۰۰", r.status == 403, str(r.status))
        finally:
            users_repo.get_role = real
        r = await cli.post("/site/signals", json={"coin": "$RECOVER", "channel": "dex"}, headers=H["guard"])
        check("پس از رفع خطا Guardian دوباره ۲۰۰", r.status == 200, str(r.status))
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
