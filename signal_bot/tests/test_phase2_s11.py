"""
Phase 2 · S11 — سقف آپلود: هم‌زمانی کل سرور، سهمیه‌ی روزانه‌ی غیرادمین، آزادشدن اسلات در خطا.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s11.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, io
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p2s11_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
ADMIN, GUARD = 777, 556
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS=str(ADMIN),
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")

from PIL import Image
from aiohttp import web, FormData
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db
from signal_bot.db import users_repo
from signal_bot.site import db as site_db, routes as site_routes
from signal_bot.site.upload_limits import UploadLimiter
from signal_bot.services import image_upload

bot_db.init_db(); site_db.init_db()
image_upload._UPLOAD_DIR = tempfile.mkdtemp(prefix="p2s11_uploads_")
users_repo.register_user(GUARD, "guard", "Guard"); users_repo.set_role(GUARD, "guardian")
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


def form():
    fd = FormData(); fd.add_field("image", png(), filename="a.png", content_type="image/png"); return fd


def unit_checks():
    print("=== S11 واحد: هم‌زمانی")
    now = [0.0]
    lim = UploadLimiter(max_inflight=2, clock=lambda: now[0])
    check("دو اسلات پذیرفته می‌شود", lim.try_acquire(1, None)[0] and lim.try_acquire(2, None)[0])
    ok, why = lim.try_acquire(3, None)
    check("سومی رد می‌شود با پیام فارسی", (not ok) and "هم‌زمان" in why, str(why))
    lim.release()
    check("پس از آزادسازی یک اسلات برمی‌گردد", lim.try_acquire(3, None)[0])
    lim.release(); lim.release()
    check("release اضافه تعداد را منفی نمی‌کند", lim.inflight == 0)

    print("=== S11 واحد: سهمیه‌ی روزانه")
    now[0] = 0.0
    lim = UploadLimiter(max_inflight=99, clock=lambda: now[0])
    results = []
    for _ in range(4):
        results.append(lim.try_acquire(9, 3)); lim.release()
    check("سه تای اول پذیرفته، چهارمی رد", [r[0] for r in results] == [True, True, True, False], str([r[0] for r in results]))
    check("پیام سقف روزانه شامل عدد سقف است", "سقف آپلود امروز (3" in results[-1][1], str(results[-1]))
    check("کاربر دیگر تحت تأثیر نیست", lim.try_acquire(10, 3)[0])
    now[0] = 86401.0
    check("پس از ۲۴ ساعت سهمیه باز می‌شود", lim.try_acquire(9, 3)[0])
    lim.release()
    lim2 = UploadLimiter(max_inflight=1, clock=lambda: 0.0)
    lim2.try_acquire(5, None)                      # اسلات را اشغال می‌کند
    refused = lim2.try_acquire(7, 1)               # رد به‌خاطر هم‌زمانی
    lim2.release()
    check("رد به‌خاطر هم‌زمانی را از سهمیه‌ی روزانه کم نمی‌کند", (not refused[0]) and lim2.try_acquire(7, 1)[0])


    print("=== S11 واحد: مرز دقیق پنجره و پاک‌سازی کاربرهای منقضی")
    now[0] = 0.0
    lim3 = UploadLimiter(max_inflight=99, window_s=10, clock=lambda: now[0])
    check("اولین آپلود ثبت می‌شود", lim3.try_acquire(77, 1)[0])
    lim3.release()
    now[0] = 10.0
    check("در مرز دقیق ۱۰ ثانیه سهمیه آزاد می‌شود",
          lim3.try_acquire(77, 1)[0], str(list(lim3._by_user.get(77, []))))
    lim3.release()
    now[0] = 0.0
    lim4 = UploadLimiter(max_inflight=2000, window_s=10, clock=lambda: now[0])
    for uid in range(1024):
        acquired, _ = lim4.try_acquire(uid, 1)
        if acquired:
            lim4.release()
    check("باکت کاربران فعال جمع شده است", len(lim4._by_user) == 1024, str(len(lim4._by_user)))
    now[0] = 10.0
    acquired, _ = lim4.try_acquire(5000, 1)
    check("پاک‌سازی دوره‌ای، باکت‌های ۲۴ساعت/پنجره‌منقضی را آزاد می‌کند",
          acquired and len(lim4._by_user) == 1, str(len(lim4._by_user)))
    lim4.release()


async def http_main():
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server()
    cli = TestClient(srv); await cli.start_server()
    try:
        H = {}
        for name, uid in [("admin", ADMIN), ("guard", GUARD)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}

        print("=== S11 HTTP: سهمیه‌ی روزانه برای غیرادمین (سقف آزمایشی ۲)")
        orig_cap = site_routes._upload_daily_cap
        site_routes._upload_daily_cap = lambda s: 2
        try:
            codes = []
            for _ in range(3):
                r = await cli.post("/site/upload", data=form(), headers=H["guard"]); codes.append(r.status)
            check("Guardian: دو تا ۲۰۰ و سومی ۴۲۹", codes == [200, 200, 429], str(codes))
            body = await r.json()
            check("پاسخ ۴۲۹ پیام فارسی سقف دارد", "سقف آپلود امروز" in body.get("error", ""), str(body))
            codes = []
            for _ in range(4):
                r = await cli.post("/site/upload", data=form(), headers=H["admin"]); codes.append(r.status)
            check("ادمین بدون سقف روزانه: همه ۲۰۰", codes == [200] * 4, str(codes))
        finally:
            site_routes._upload_daily_cap = orig_cap

        print("=== S11 HTTP: هم‌زمانی کل (سقف ۱، آپلود کند)")
        real_upload = image_upload.upload_web_image
        async def slow(bts, name):
            await asyncio.sleep(0.4)
            return await real_upload(bts, name)
        image_upload.upload_web_image = slow
        site_routes._UPLOAD_LIMITER = UploadLimiter(max_inflight=1)
        try:
            rs = await asyncio.gather(cli.post("/site/upload", data=form(), headers=H["admin"]),
                                      cli.post("/site/upload", data=form(), headers=H["admin"]))
            statuses = sorted([x.status for x in rs])
            check("دو درخواست هم‌زمان با سقف ۱: یکی ۲۰۰ و یکی ۴۲۹", statuses == [200, 429], str(statuses))
            check("پس از پایان، اسلات آزاد است", site_routes._UPLOAD_LIMITER.inflight == 0)
        finally:
            image_upload.upload_web_image = real_upload
            site_routes._UPLOAD_LIMITER = None

        print("=== S11: اسلات در خطای پردازش هم آزاد می‌شود")
        async def boom(bts, name):
            raise RuntimeError("simulated failure")
        image_upload.upload_web_image = boom
        site_routes._UPLOAD_LIMITER = UploadLimiter(max_inflight=1)
        try:
            r = await cli.post("/site/upload", data=form(), headers=H["admin"])
            check("خطای داخلی ⇒ ۵۰۰ (بدون ۴۲۹ اشتباهی)", r.status == 500, str(r.status))
            check("اسلات بعد از خطا برگشت", site_routes._UPLOAD_LIMITER.inflight == 0, str(site_routes._UPLOAD_LIMITER.inflight))
            image_upload.upload_web_image = real_upload
            r = await cli.post("/site/upload", data=form(), headers=H["admin"])
            check("درخواست بعدی موفق است", r.status == 200, str(r.status))
        finally:
            image_upload.upload_web_image = real_upload
            site_routes._UPLOAD_LIMITER = None
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    unit_checks()
    asyncio.run(http_main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
