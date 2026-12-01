"""
بازبینی سوم — رگرسیون‌ها: پرونده‌ی کالر رتبه‌دار، بازکردن دوباره‌ی نتیجه، chain امن، تصویر بیرونی، هدر روی ۴۰۴.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase3_review.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p3rv_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS="777", SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"),
                  NOTIFY_DB_FILE=os.path.join(TMP, "notify.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.config import settings
from signal_bot.db import connection as bot_db, users_repo, signals_repo, notify_db
from signal_bot.site import db as site_db, routes as site_routes, ratings, signals, validation as V
from signal_bot.services import price_feed, worker_monitor
bot_db.init_db(); site_db.init_db(); notify_db.init_db()
for uid, n in [(600, "rated"), (601, "rater"), (602, "botonly"), (603, "idle"), (556, "guard")]:
    users_repo.register_user(uid, n, n.title())
users_repo.set_role(556, "guardian")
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


async def main():
    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    for worker_name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.register_worker(worker_name, interval_sec=1, first_delay_sec=0)
        worker_monitor.record_started(worker_name)
        worker_monitor.record_success(worker_name)
    app = web.Application(client_max_size=10 * 1024 * 1024); site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        H = {}
        for name, uid in [("admin", 777), ("guard", 556)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}

        print("=== پرونده‌ی کالرهایی که روی لیدربورد عمومی‌اند (قبلاً ۴۰۴)")
        ok, _ = ratings.submit_rating(rater_telegram_id=601, rating=5, caller_telegram_id=600, caller_name="Rated", comment="x")
        check("رتبه ثبت شد و کالر روی لیدربورد است", ok and any(c.get("caller_telegram_id") == 600 for c in ratings.get_top_callers(10)))
        print("=== سهمیه‌ی امتیازدهی: اتمیک و سخت‌گیرانه")
        rating_actor = 6601
        def submit_concurrent_rating(i):
            return ratings.submit_rating(
                rater_telegram_id=rating_actor, rating=(i % 5) + 1,
                caller_telegram_id=7000 + i, caller_name=f"Caller{i}",
            )[0]

        with ThreadPoolExecutor(max_workers=12) as pool:
            rating_results = list(pool.map(
                submit_concurrent_rating, range(ratings.RATING_MAX_PER_HOUR + 3)
            ))
        rating_conn = site_db.get_db()
        try:
            attempt_count = rating_conn.execute(
                "SELECT COUNT(*) FROM attempt_log WHERE kind='rating' AND actor_telegram_id=?",
                (rating_actor,),
            ).fetchone()[0]
            rating_count = rating_conn.execute(
                "SELECT COUNT(*) FROM caller_ratings WHERE rater_telegram_id=?",
                (rating_actor,),
            ).fetchone()[0]
        finally:
            rating_conn.close()
        check("فقط ۲۰ تلاش نخست پذیرفته می‌شود",
              sum(rating_results) == ratings.RATING_MAX_PER_HOUR, str(rating_results))
        check("هر امتیاز پذیرفته‌شده دقیقاً یک attempt دارد",
              attempt_count == ratings.RATING_MAX_PER_HOUR == rating_count,
              f"attempts={attempt_count} ratings={rating_count}")
        invalid_rating = ratings.submit_rating(
            rater_telegram_id=7701, rating=True, caller_telegram_id=7702
        )
        check("بولین به‌عنوان امتیاز ۱ پذیرفته نمی‌شود", invalid_rating[0] is False, str(invalid_rating))
        r = await cli.get("/site/traders/600"); check("کالر فقط-رتبه‌دار ⇒ ۲۰۰", r.status == 200, str(r.status))
        signals_repo.insert_from_site(site_signal_id=9001, user_id=602, coin="$BOT")
        r = await cli.get("/site/traders/602"); check("سیگنال‌دهنده‌ی فقط-بات (تأییدشده، امتیاز ۰) ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.get("/site/traders/603"); check("ثبت‌نام‌شده‌ی بی‌فعالیت همچنان ⇒ ۴۰۴", r.status == 404, str(r.status))
        r = await cli.get("/site/traders/777"); check("ادمین بی‌فعالیت همچنان ⇒ ۴۰۴", r.status == 404, str(r.status))

        print("=== بازکردن دوباره‌ی نتیجه (قبلاً ۴۰۰ بعد از S3)")
        sid = signals.create_signal(owner_telegram_id=556, caller_name="Guard", channel="dex", coin="$RE", direction="long", note="")
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "+10%", "outcome_status": "win"}, headers=H["admin"]); check("ثبت برد", r.status == 200)
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "", "outcome_status": "open"}, headers=H["admin"]); check("بازکردن با متن خالی ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "", "outcome_status": "win"}, headers=H["admin"]); check("برد بدون درصد ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "a\x00b", "outcome_status": "win"}, headers=H["admin"]); check("کاراکتر کنترلی ⇒ ۴۰۰", r.status == 400, str(r.status))

        print("=== chain: slug امن، نه مسیر")
        for bad in ["../../x?y#", "a/b", "sol ana", "x" * 21, "sol%2Fx"]:
            r = await cli.post("/site/signals", json={"coin": "$CH", "channel": "dex", "chain": bad}, headers=H["admin"])
            check(f"chain={bad[:12]!r} ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post("/site/signals", json={"coin": "$CH2", "channel": "dex", "chain": "Solana"}, headers=H["admin"])
        feed = await (await cli.get("/site/signals?limit=200", headers=H["admin"])).json()
        row = next((x for x in feed if x.get("coin") == "$CH2"), {})
        check("chain='Solana' پذیرفته و کوچک ذخیره می‌شود", r.status == 200 and row.get("chain") == "solana", f"{r.status} {row.get('chain')!r}")

        print("=== آدرس درخواست قیمت‌گیری حتی با مقدار قدیمی خراب هم مسیر را عوض نمی‌کند")
        seen = []

        async def fake_get(session, url):
            seen.append(url); return {}
        real = price_feed._get_json
        price_feed._get_json = fake_get
        try:
            await price_feed._geckoterminal_prices(None, "../../x?y#", ["0xabc", "a/b?c"])
        finally:
            price_feed._get_json = real
        u = seen[0] if seen else ""
        check("URL: مسیر شبکه escape شده، بدون ../ و ? و #", "../" not in u and "?" not in u and "#" not in u and "networks/..%2F..%2Fx%3Fy%23/" in u, u)
        check("URL: آدرس‌ها هم escape شده‌اند", "a%2Fb%3Fc" in u, u)

        print("=== تصویر بیرونی")
        for name, admin, val, want in [("غیرادمین، https خارجی", False, "https://evil.example/p.png", False),
                                       ("غیرادمین، آپلود محلی", False, "/static/uploads/web_ab12.jpg", True),
                                       ("ادمین، https", True, "https://cdn.example/p.png", True),
                                       ("ادمین، http", True, "http://cdn.example/p.png", False)]:
            try:
                V.validate_signal_payload({"coin": "$X", "before_img": val}, is_admin=admin); got = True
            except V.SignalValidationError:
                got = False
            check(f"{name} ⇒ {'پذیرفته' if want else 'رد'}", got is want)
        settings.SITE_SUPABASE_URL = "https://proj.supabase.co"
        try:
            own = "https://proj.supabase.co/storage/v1/object/public/signals/web_1.jpg"
            try:
                V.validate_signal_payload({"coin": "$X", "before_img": own}, is_admin=False); got = True
            except V.SignalValidationError:
                got = False
            check("غیرادمین: URL ذخیره‌ساز Supabase پیکربندی‌شده پذیرفته", got)
            try:
                V.validate_signal_payload({"coin": "$X", "before_img": "https://other.supabase.co/storage/v1/object/public/x.jpg"}, is_admin=False); got = True
            except V.SignalValidationError:
                got = False
            check("غیرادمین: میزبان دیگر رد", got is False)
        finally:
            settings.SITE_SUPABASE_URL = ""

        print("=== هدر امنیتی روی خطاهای router")
        r = await cli.get("/no/such/route"); check("۴۰۴: nosniff هست", r.status == 404 and r.headers.get("X-Content-Type-Options") == "nosniff", f"{r.status}")
        r = await cli.delete("/site/auth"); check("۴۰۵: nosniff هست", r.status in (404, 405) and r.headers.get("X-Content-Type-Options") == "nosniff", f"{r.status}")
        print("=== هدر روی استثنای HTTP که خود هندلر می‌اندازد (بدون بلوک except از دست می‌رفت)")

        async def forbid(request):
            raise web.HTTPForbidden(text="no")
        happ = web.Application(middlewares=[site_routes._security_headers_mw]); happ.router.add_get("/f", forbid)
        hsrv = TestServer(happ); await hsrv.start_server(); hc = TestClient(hsrv); await hc.start_server()
        try:
            r = await hc.get("/f")
            check("HTTPForbidden از هندلر ⇒ ۴۰۳ با nosniff", r.status == 403 and r.headers.get("X-Content-Type-Options") == "nosniff", f"{r.status} {r.headers.get('X-Content-Type-Options')}")
        finally:
            await hc.close(); await hsrv.close()

        print("=== ریشه‌ی ایمنی شناسه: بدون پشتیبان هم ۴۰۰ (پشتیبان نباید نقص ریشه را بپوشاند)")
        rapp = web.Application(); site_routes.register(rapp)
        rapp.middlewares[:] = [m for m in rapp.middlewares if m is not site_routes._error_backstop_mw]
        rsrv = TestServer(rapp); await rsrv.start_server(); rc = TestClient(rsrv); await rc.start_server()
        try:
            r = await rc.get("/site/traders/99999999999999999999999")
            check("traders با شناسه‌ی غول‌آسا بدون پشتیبان ⇒ ۴۰۰", r.status == 400, str(r.status))
            r = await rc.patch("/site/signals/1", json={"user_id": 10 ** 30})
            check("ناشناس با user_id غول‌آسا بدون پشتیبان ⇒ ۴xx", 400 <= r.status < 500, str(r.status))
            r = await rc.post("/site/signals/99999999999999999999999/result", json={"result": "+1%", "outcome_status": "win"}, headers=H["admin"])
            check("شناسه‌ی سیگنال غول‌آسا بدون پشتیبان ⇒ ۴xx", 400 <= r.status < 500, str(r.status))
        finally:
            await rc.close(); await rsrv.close()

        print("=== پشتیبان خطا: JSON تمیز، بدون نشت جزئیات داخلی، traceback لاگ می‌شود، خطای HTTP دست‌نخورده")
        from signal_bot.logger import LOG_FILE
        bapp = web.Application(middlewares=[site_routes._error_backstop_mw])

        async def boom_overflow(request):
            raise OverflowError("Python int too large to convert to SQLite INTEGER")

        async def boom_runtime(request):
            raise RuntimeError("secret-internal-detail-xyz")

        async def nf(request):
            raise web.HTTPNotFound(text="nf")

        bapp.router.add_get("/o", boom_overflow); bapp.router.add_get("/r", boom_runtime)
        bapp.router.add_get("/n", nf)
        bsrv = TestServer(bapp); await bsrv.start_server(); bc = TestClient(bsrv); await bc.start_server()
        try:
            before = os.path.getsize(LOG_FILE) if os.path.exists(LOG_FILE) else 0
            r = await bc.get("/o"); j = await r.json()
            check("OverflowError ⇒ ۴۰۰ با JSON", r.status == 400 and "error" in j, f"{r.status} {j}")
            r = await bc.get("/r"); txt = await r.text()
            check("استثنای ناشناخته ⇒ ۵۰۰ JSON", r.status == 500 and r.content_type == "application/json", f"{r.status} {r.content_type}")
            check("پاسخ جزئیات داخلی را نشت نمی‌دهد", "secret-internal-detail-xyz" not in txt and "Traceback" not in txt, txt[:80])
            with open(LOG_FILE, "rb") as fh:
                fh.seek(before); fresh = fh.read().decode("utf-8", "replace")
            check("اما در لاگ با نوع و پیام ثبت می‌شود (چیزی پنهان نمی‌ماند)", "Backstop500" in fresh and "secret-internal-detail-xyz" in fresh)
            r = await bc.get("/n"); check("HTTPNotFound ⇒ ۴۰۴ دست‌نخورده (۵۰۰ نمی‌شود)", r.status == 404, str(r.status))
        finally:
            await bc.close(); await bsrv.close()
    finally:
        await cli.close(); await srv.close()
        worker_monitor.reset_for_tests()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
