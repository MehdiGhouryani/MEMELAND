"""
Phase 2 · S5 — پرونده‌ی عمومی تریدر فقط برای شرکت‌کنندگان عمومی.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s5.py
"""
import os, sys, tempfile, asyncio
TMP = tempfile.mkdtemp(prefix="p2s5_")
os.environ.update(BOT_TOKEN="123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION", ADMIN_IDS="777",
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db, users_repo
from signal_bot.site import db as site_db, routes as site_routes, signals
bot_db.init_db(); site_db.init_db()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}   [{detail}]")


ADMIN_IDLE, NOBODY, SIGNALER, POINTER, PLAIN = 777, 999999, 601, 602, 600
for uid, n in [(ADMIN_IDLE, "admin"), (SIGNALER, "signaler"), (POINTER, "pointer"), (PLAIN, "plain")]:
    users_repo.register_user(uid, n, n.title())
signals.create_signal(owner_telegram_id=SIGNALER, caller_name="Signaler", channel="dex", coin="$S5", direction="long", note="")
users_repo.add_points(POINTER, 10)


async def main():
    app = web.Application(); site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        print("=== S5: ناشناس و بی‌فعالیت ⇒ ۴۰۴ (بدون افشای نقش)")
        r = await cli.get(f"/site/traders/{NOBODY}")
        check("آیدی ناموجود ⇒ ۴۰۴", r.status == 404, str(r.status))
        r = await cli.get(f"/site/traders/{ADMIN_IDLE}")
        body = await r.text()
        check("ادمین بی‌فعالیت ⇒ ۴۰۴", r.status == 404, str(r.status))
        check("پاسخ ۴۰۴ نقش یا is_admin ندارد", "is_admin" not in body and "Super" not in body and "Admin" not in body, body[:120])
        r = await cli.get(f"/site/traders/{PLAIN}")
        check("ثبت‌نام‌شده‌ی بی‌فعالیت ⇒ ۴۰۴", r.status == 404, str(r.status))

        print("=== S5: شرکت‌کنندگان عمومی ⇒ ۲۰۰ (بدون هدر احراز)")
        r = await cli.get(f"/site/traders/{SIGNALER}")
        check("دارای سیگنال ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.get(f"/site/traders/{POINTER}")
        check("دارای امتیاز ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.get("/site/traders/notanumber")
        check("شناسه‌ی نامعتبر ⇒ ۴۰۰ (رفتار قبلی)", r.status == 400, str(r.status))
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
