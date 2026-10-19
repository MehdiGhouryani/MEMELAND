"""گیت سمت سرور برای ارسال مقاله: فقط مدیر ارشد می‌تواند announce=true بفرستد؛
و مقاله *قبل از* رد شدن منتشر نمی‌شود. این گیت اصلی است — گیت کلاینت فقط UX است."""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, shutil
from urllib.parse import urlencode
TMP = tempfile.mkdtemp()
SUPER, ADMIN_ONLY = 2088114041, 2088114042
BOT_TOKEN = "123456:TEST"
os.environ.update(BOT_TOKEN=BOT_TOKEN, ADMIN_IDS=str(SUPER),
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"),
                  NOTIFY_DB_FILE=os.path.join(TMP, "notify.db"))
sys.path.insert(0, ".")
from signal_bot.config import settings
settings.setup_logging(); settings.SITE_URL = "https://x.y"; settings.CHANNEL_ID = ""
from signal_bot.db import connection as bot_db, notify_db, notify_repo, users_repo
from signal_bot.site import db as site_db, routes as site_routes, content, auth as site_auth
bot_db.init_db(); site_db.init_db(); notify_db.init_db()
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
R = []
def check(n, c, d=""):
    R.append((n, bool(c))); print(("  PASS  " if c else "  FAIL  ") + n + (f"   [{d}]" if d else ""))

def init_data(uid):
    user = json.dumps({"id": uid, "first_name": "X", "username": "x"}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "A", "user": user}
    chk = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    sec = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(sec, chk.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)

async def main():
    users_repo.register_user(SUPER, "s", "S"); users_repo.register_user(ADMIN_ONLY, "a", "A")
    # ادمین عادی واقعی: در جدول staff دیتابیس سایت (همان مسیری که وب‌اپ کادر را می‌خواند)
    site_auth.add_or_update_staff(ADMIN_ONLY, "admin")
    notify_repo.set_flag("broadcast_enabled", "1")
    app = web.Application(client_max_size=10 * 1024 * 1024); site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    tok_s = (await (await cli.post("/site/auth", json={"init_data": init_data(SUPER)})).json())["token"]
    tok_a = (await (await cli.post("/site/auth", json={"init_data": init_data(ADMIN_ONLY)})).json())
    HS = {"Authorization": f"Bearer {tok_s}"}
    HA = {"Authorization": f"Bearer {tok_a.get('token')}"} if tok_a.get("token") else {}

    before = len(content.list_items("articles"))
    r = await cli.post("/site/content/articles", json={"title": "t", "body": "b", "announce": True}, headers=HS)
    check("مدیر ارشد + announce=true ⇒ ۲۰۰", r.status == 200, str(r.status))
    b = await r.json()
    check("پاسخ حاوی نتیجه‌ی اعلام", "announce" in b and b["announce"]["status"] in ("queued", "disabled", "error"), str(b.get("announce")))

    check("ادمین عادی واقعاً توکن گرفت (نقش admin، نه super)", bool(HA), str(tok_a.get("is_admin")) + "/" + str(tok_a.get("is_super_admin")))
    if HA:
        n0 = len(content.list_items("articles"))
        r = await cli.post("/site/content/articles", json={"title": "x", "body": "y", "announce": True}, headers=HA)
        check("ادمین عادی + announce=true ⇒ ۴۰۳", r.status == 403, str(r.status))
        check("ادمین عادی: مقاله هم منتشر نشد (رد قبل از ساخت)", len(content.list_items("articles")) == n0)
    n1 = len(content.list_items("articles"))
    r = await cli.post("/site/content/articles", json={"title": "t2", "body": "b", "announce": "false"}, headers=HS)
    check('announce="false" (رشته) ⇒ ارسال نمی‌شود، مقاله منتشر می‌شود', r.status == 200 and "announce" not in await r.json())
    r = await cli.post("/site/content/articles", json={"title": "t3", "body": "b", "announce": 1}, headers=HS)
    check("announce=1 (عدد) ⇒ ارسال نمی‌شود (فقط true واقعی)", "announce" not in await r.json())
    r = await cli.post("/site/content/articles", json={"title": "t4", "body": "b"}, headers=HS)
    check("بدون فیلد announce ⇒ ارسال نمی‌شود", "announce" not in await r.json())

    r = await cli.get("/site/content/announce-preview", headers=HS)
    pv = await r.json()
    check("پیش‌نمایش برای مدیر ارشد", r.status == 200 and "audience" in pv, str(r.status))
    r = await cli.get("/site/content/announce-preview")
    check("پیش‌نمایش بدون احراز هویت ⇒ ۴۰۳", r.status == 403)
    r = await cli.get("/site/content/articles")
    check("مسیر ثابت پیش‌نمایش، مسیر {key} را نمی‌دزدد", r.status == 200)

    art = (await (await cli.get("/site/content/articles")).json())[0]
    r = await cli.post(f"/site/content/articles/{art['id']}/announce")
    check("اعلام مقاله بدون احراز هویت ⇒ ۴۰۳", r.status == 403)
    r = await cli.post(f"/site/content/articles/{art['id']}/announce", headers=HS)
    check("اعلام مقاله توسط مدیر ارشد ⇒ ۲۰۰", r.status == 200, str(r.status))
    if HA:
        r = await cli.post(f"/site/content/articles/{art['id']}/announce", headers=HA)
        check("اعلام توسط ادمین عادی ⇒ ۴۰۳", r.status == 403)

    print(f"\nمجموع: {len(R)}  |  موفق: {sum(1 for _, c in R if c)}  |  ناموفق: {sum(1 for _, c in R if not c)}")
    await cli.close(); await srv.close(); shutil.rmtree(TMP, ignore_errors=True)
    return 0 if all(c for _, c in R) else 1
sys.exit(asyncio.run(main()))
