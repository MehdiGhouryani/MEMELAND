"""
Phase 2 · S10 — هدرهای امنیتی و گزارش CSP.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s10.py
"""
import os, sys, tempfile, asyncio
TMP = tempfile.mkdtemp(prefix="p2s10_")
os.environ.update(BOT_TOKEN="123456:TEST", ADMIN_IDS="777",
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.config import settings
from signal_bot.db import connection as bot_db
from signal_bot.site import db as site_db, routes as site_routes
bot_db.init_db(); site_db.init_db()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}   [{detail}]")


async def main():
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        r = await cli.get("/")
        check("Legacy Mini App retired", r.status == 410, str(r.status))
        check("nosniff", r.headers.get("X-Content-Type-Options") == "nosniff")
        check("Referrer-Policy", r.headers.get("Referrer-Policy") == "no-referrer")
        check("no-store", "no-store" in r.headers.get("Cache-Control", ""))
        for path in ("/static/js/app.js", "/academy", "/sitemap.xml"):
            r = await cli.get(path)
            check("Retired route " + path, r.status == 404, str(r.status))
        r = await cli.get("/site/leaderboard")
        check("API: nosniff", r.headers.get("X-Content-Type-Options") == "nosniff")
        check("API: no page CSP", "Content-Security-Policy-Report-Only" not in r.headers)

        print("=== S10: گزارش‌گیر")
        r = await cli.post("/site/csp-report", data=b'{"csp-report":{"violated-directive":"script-src","blocked-uri":"https://evil.example/x.js"}}',
                           headers={"Content-Type": "application/csp-report"})
        check("گزارش معتبر ⇒ ۲۰۴", r.status == 204, str(r.status))
        r = await cli.post("/site/csp-report", data=b"x" * 9000, headers={"Content-Type": "application/csp-report"})
        check("بدنه‌ی بیش از ۸KB ⇒ ۴۱۳", r.status == 413, str(r.status))
        r = await cli.post("/site/csp-report", data=b"not json at all")
        check("JSON خراب ⇒ ۲۰۴ (بدون افشای خطا)", r.status == 204, str(r.status))
        r = await cli.post("/site/csp-report", data=b"[1,2,3]")
        check("JSON غیرشیء ⇒ ۲۰۴", r.status == 204, str(r.status))
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
