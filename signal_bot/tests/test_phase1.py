"""
Phase 1 — تست‌های رگرسیون: S1، S2 (آپلود و پردازش تصویر)، S6، S8، R1 و ابزار اسکن آپلود.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase1.py
(U1 در tests/test_phase1_ui.js پوشش داده می‌شود.)
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, io, struct, zlib, subprocess, textwrap, threading
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p1_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS="777",
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
SB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageDraw
from aiohttp import web, FormData
from aiohttp.test_utils import TestServer, TestClient

from signal_bot.config import settings
from signal_bot.db import connection as bot_db
from signal_bot.site import db as site_db, routes as site_routes, auth as site_auth
from signal_bot.site.kv import kv_set
from signal_bot.services import webapp_auth, ipn_signature, image_upload
from signal_bot.services import watermark as wm
from signal_bot.services.watermark import apply_watermark, ImageRejected, MAX_IMAGE_PIXELS

# هیچ تستی (حتی در حالت خراب‌شده) نباید در static/uploads واقعی بنویسد
image_upload._UPLOAD_DIR = tempfile.mkdtemp(prefix="p1_uploads_")

bot_db.init_db()
site_db.init_db()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}   [{detail}]")


def enc(img, fmt="PNG", **kw):
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def png(size=(64, 48), mode="RGB", color=(30, 120, 200)):
    return enc(Image.new(mode, size, color))


def jpeg_exif(orientation, size=(64, 48)):
    ex = Image.Exif()
    ex[0x0112] = orientation
    return enc(Image.new("RGB", size, (200, 30, 30)), "JPEG", exif=ex)


def png_header_only(w, h):
    """PNG ۶۵ بایتی که فقط ابعاد (IHDR) را اعلام می‌کند؛ بدون decode واقعی، برای تست سقف و bomb."""
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + ch(b"IDAT", zlib.compress(b"")) + ch(b"IEND", b""))


def init_data(uid, first="Eve", h_override=None):
    user = json.dumps({"id": uid, "first_name": first}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "AAA", "user": user}
    chk = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    sec = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = h_override or hmac.new(sec, chk.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


class _Req:
    def __init__(self, remote, xff=None):
        self.remote = remote
        self.headers = {"X-Forwarded-For": xff} if xff is not None else {}


class _FakeTgFile:
    def __init__(self, data):
        self._data = data

    async def download_as_bytearray(self):
        return bytearray(self._data)


class _FakeBot:
    def __init__(self, data):
        self._data = data

    async def get_file(self, file_id):
        return _FakeTgFile(self._data)


def _reference_apply(image_bytes, text=None):
    """
    oracle: الگوریتم قدیمی (لایه‌ی هم‌اندازه‌ی کل عکس + alpha_composite روی کل عکس).
    فقط انتخاب فونت از ماژول می‌آید؛ هندسه‌ی کپسول عیناً از نسخه‌ی baseline کپی شده است.
    پیاده‌سازی جدید فقط ناحیه‌ی کپسول را ترکیب می‌کند و باید بایت‌به‌بایت همین خروجی را بدهد.
    """
    base_img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    width, height = base_img.size
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_size = max(16, int(width * 0.035))
    font, _ = wm._load_font(font_size)
    watermark_text = text or wm.get_configured_watermark_text()
    bbox = draw.textbbox((0, 0), watermark_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    pad_x = int(font_size * 0.6)
    pad_y = int(font_size * 0.35)
    pill_w = text_w + (pad_x * 2)
    pill_h = text_h + (pad_y * 2)
    margin_x = int(width * 0.025)
    margin_y = int(height * 0.025)
    pos_x = margin_x
    pos_y = height - pill_h - margin_y
    pill_box = [pos_x, pos_y, pos_x + pill_w, pos_y + pill_h]
    draw.rounded_rectangle(pill_box, radius=int(pill_h / 2), fill=(15, 23, 42, 160),
                           outline=(255, 255, 255, 50), width=1)
    text_pos = (pos_x + pad_x, pos_y + pad_y - int(bbox[1]))
    draw.text(text_pos, watermark_text, font=font, fill=(255, 255, 255, 240))
    composed = Image.alpha_composite(base_img, overlay).convert("RGB")
    out = io.BytesIO()
    composed.save(out, format="JPEG", quality=90, optimize=True)
    return out.getvalue()


def sync_checks():
    print("=== S6: hash/امضای غیر-ASCII باید رد شود، نه استثنا")
    try:
        r = webapp_auth.verify_webapp_data("auth_date=1&user=%7B%22id%22%3A1%7D&hash=%C3%A9", TOKEN)
        check("verify_webapp_data: hash غیر-ASCII ⇒ None", r is None, repr(r))
    except Exception as e:
        check("verify_webapp_data: hash غیر-ASCII ⇒ None", False, type(e).__name__)
    try:
        r = ipn_signature.verify_signature({"a": 1}, "é", "secret")
        check("verify_signature: امضای غیر-ASCII ⇒ False", r is False, repr(r))
    except Exception as e:
        check("verify_signature: امضای غیر-ASCII ⇒ False", False, type(e).__name__)
    # Even a correctly signed payload with duplicate user keys is ambiguous:
    # reject it rather than allowing dict() to silently pick the last value.
    duplicate_pairs = [
        ("auth_date", str(int(time.time()))),
        ("query_id", "AAA"),
        ("user", json.dumps({"id": 1, "first_name": "A"}, separators=(",", ":"))),
        ("user", json.dumps({"id": 2, "first_name": "B"}, separators=(",", ":"))),
    ]
    duplicate_check = "\n".join(f"{k}={v}" for k, v in sorted(duplicate_pairs))
    duplicate_secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    duplicate_hash = hmac.new(duplicate_secret, duplicate_check.encode(), hashlib.sha256).hexdigest()
    duplicate_init = urlencode(duplicate_pairs) + "&hash=" + duplicate_hash
    check("initData امضاشده با کلید تکراری ⇒ رد", webapp_auth.verify_webapp_data(duplicate_init, TOKEN) is None)
    too_many_pairs = [("auth_date", str(int(time.time()))), ("user", '{"id":1}')]
    too_many_pairs.extend((f"extra{i}", str(i)) for i in range(64))
    too_many_check = "\n".join(f"{k}={v}" for k, v in sorted(too_many_pairs))
    too_many_hash = hmac.new(duplicate_secret, too_many_check.encode(), hashlib.sha256).hexdigest()
    check("initData با بیش از ۶۴ پارامتر ⇒ رد",
          webapp_auth.verify_webapp_data(urlencode(too_many_pairs) + "&hash=" + too_many_hash, TOKEN) is None)
    check("verify_login_widget_payload حذف شده است", not hasattr(site_auth, "verify_login_widget_payload"))

    print("=== S8: X-Forwarded-For فقط از پروکسی مورد اعتماد، راست‌ترین مقدار، و فقط IP معتبر")
    ip = site_routes._client_ip
    check("remote عمومی + XFF جعلی ⇒ همان remote", ip(_Req("203.0.113.9", "1.1.1.1")) == "203.0.113.9")
    check("loopback + XFF ⇒ راست‌ترین مقدار", ip(_Req("127.0.0.1", "1.1.1.1, 198.51.100.7")) == "198.51.100.7")
    check("loopback بدون XFF ⇒ remote", ip(_Req("127.0.0.1")) == "127.0.0.1")
    check("loopback IPv4-mapped (::ffff:127.0.0.1) هم مورد اعتماد است",
          ip(_Req("::ffff:127.0.0.1", "203.0.113.5")) == "203.0.113.5")
    check("XFF متن دلخواه ⇒ نادیده (کلید سطل نمی‌شود)", ip(_Req("127.0.0.1", "not-an-ip")) == "127.0.0.1")
    check("XFF با ویرگول انتهایی ⇒ نادیده", ip(_Req("127.0.0.1", "1.1.1.1,")) == "127.0.0.1")
    check("XFF بسیار بلند ⇒ نادیده", ip(_Req("127.0.0.1", "x" * 8000)) == "127.0.0.1")
    check("کلاینت IPv6 درست برمی‌گردد", ip(_Req("127.0.0.1", "10.0.0.1, 2001:db8::1")) == "2001:db8::1")
    saved = settings.TRUSTED_PROXY_IPS
    settings.TRUSTED_PROXY_IPS = []
    check("بدون پروکسی مورد اعتماد، XFF نادیده", ip(_Req("127.0.0.1", "9.9.9.9")) == "127.0.0.1")
    settings.TRUSTED_PROXY_IPS = saved

    print("=== S1/S2: فقط عکس واقعی، سقف مساحت، خروجی همیشه JPEG")
    for name, payload in [("HTML به‌جای عکس", b"<html><script>x</script></html>"),
                          ("بایت‌های تقلبی JPEG", b"\xff\xd8\xff\xe0fake-jpeg-bytes"),
                          ("فایل خالی", b"")]:
        try:
            apply_watermark(payload)
            check(f"{name} ⇒ ImageRejected", False, "no exception")
        except ImageRejected:
            check(f"{name} ⇒ ImageRejected", True)
        except Exception as e:
            check(f"{name} ⇒ ImageRejected", False, type(e).__name__)
    check("سقف پیش‌فرض ۲۵ مگاپیکسل است", MAX_IMAGE_PIXELS == 25_000_000)
    for w_, h_, needle in [(5100, 5100, "25"), (20000, 20000, "بزرگ")]:
        try:
            apply_watermark(png_header_only(w_, h_))
            check(f"{w_}x{h_} ⇒ ImageRejected (قبل از decode)", False, "no exception")
        except ImageRejected as e:
            check(f"{w_}x{h_} ⇒ ImageRejected (قبل از decode)", needle in str(e), str(e))
    out = apply_watermark(png())
    check("PNG معتبر ⇒ JPEG (magic FFD8)", out[:2] == b"\xff\xd8")
    kv_set("settings:watermark_enabled", "0")
    out_off = apply_watermark(png())
    off_exif = apply_watermark(jpeg_exif(6))
    kv_set("settings:watermark_enabled", "1")
    check("واترمارک خاموش: باز هم JPEG بازنویسی‌شده (نه بایت خام)", out_off[:2] == b"\xff\xd8" and out_off != png())
    poly = enc(Image.new("RGB", (64, 48)), "JPEG") + b"<html><script>alert(1)</script></html>"
    check("polyglot (JPEG+HTML): خروجی بدون <script", b"<script" not in apply_watermark(poly))

    print("=== جهت EXIF (عکس گوشی بعد از re-encode نباید بچرخد)")
    for ori, expect in [(1, (64, 48)), (3, (64, 48)), (6, (48, 64)), (8, (48, 64))]:
        size = Image.open(io.BytesIO(apply_watermark(jpeg_exif(ori)))).size
        check(f"EXIF orientation={ori} ⇒ ابعاد {expect}", size == expect, str(size))
    check("EXIF orientation=6 با واترمارک خاموش هم اعمال می‌شود",
          Image.open(io.BytesIO(off_exif)).size == (48, 64))

    print("=== oracle: خروجی جدید بایت‌به‌بایت برابر الگوریتم قدیمی (لایه‌ی تمام‌اندازه)")
    grad = lambda w_, h_: Image.linear_gradient("L").resize((w_, h_)).convert("RGB")
    semi = Image.new("RGBA", (640, 480), (255, 0, 0, 80))
    semi.paste(Image.new("RGBA", (300, 200), (0, 0, 255, 200)), (300, 260))
    cases = {f"rgb {w_}x{h_}": enc(grad(w_, h_)) for (w_, h_) in
             [(800, 600), (1, 1), (16, 16), (40, 40), (100, 30), (3000, 200), (200, 3000)]}
    cases.update({"jpeg 1200x900": enc(grad(1200, 900), "JPEG", quality=92), "rgba نیمه‌شفاف": enc(semi),
                  "rgba مات (اندروید)": enc(grad(1080, 1000).convert("RGBA")), "L خاکستری": enc(grad(900, 700).convert("L")),
                  "P پالت": enc(grad(500, 400).convert("P")),
                  "P با transparency": enc(Image.new("P", (200, 200), 0), "PNG", transparency=0),
                  "LA": enc(Image.new("LA", (300, 300), (128, 100))),
                  "CMYK jpeg": enc(Image.new("CMYK", (300, 300), (10, 20, 30, 40)), "JPEG")})
    texts = [None, "ممیلند Hub", "A very long watermark text that is wider than small images"]
    bad = []
    for name, data in cases.items():
        for t in texts:
            if apply_watermark(data, t) != _reference_apply(data, t):
                bad.append((name, (t or "default")[:12]))
    check(f"{len(cases)} تصویر × {len(texts)} متن = {len(cases) * len(texts)} مقایسه، بدون اختلاف", not bad, str(bad[:4]))

    print("=== رد شدن عکس در مسیرهای آپلود")
    try:
        asyncio.run(image_upload.upload_web_image(b"not an image", "a.jpg"))
        check("upload_web_image: غیرعکس ⇒ ImageRejected", False, "no exception")
    except ImageRejected:
        check("upload_web_image: غیرعکس ⇒ ImageRejected", True)
    res = asyncio.run(image_upload.upload_telegram_photo(_FakeBot(b"not an image"), "fid", 4242))
    check("upload_telegram_photo: غیرعکس ⇒ None (سیگنال بدون عکس، بدون ۵۰۰)", res is None, repr(res))
    check("هیچ فایلی از تست‌های رد‌شده نوشته نشد", not os.listdir(image_upload._UPLOAD_DIR), str(os.listdir(image_upload._UPLOAD_DIR)))

    print("=== R1: کف نسخه‌ی PTB و پایتون")
    req = open(os.path.join(SB_DIR, "requirements.txt"), encoding="utf-8").read()
    check("requirements: python-telegram-bot>=21.7", "python-telegram-bot[job-queue]>=21.7,<23.0" in req)
    check("requirements: کف پایتون ۳٫۱۰ ذکر شده", "Python >= 3.10" in req.split("\n")[0])
    try:
        from telegram import CopyTextButton
        check("CopyTextButton قابل import است", CopyTextButton is not None)
    except ImportError as e:
        check("CopyTextButton قابل import است", False, str(e))

    print("=== حافظه‌ی پردازش عکس (پروسه‌ی تازه): ۲۵ مگاپیکسل باید زیر ۳۰۰MB بماند")
    if sys.platform.startswith("linux"):
        gen = textwrap.dedent('''
            import sys
            from PIL import Image
            Image.linear_gradient("L").resize((5000, 5000)).convert("RGB").save(sys.argv[1], "PNG", compress_level=1)
        ''')
        measure = textwrap.dedent('''
            import os, sys, resource, tempfile
            T = tempfile.mkdtemp()
            os.environ.update(BOT_TOKEN="1:T", SITE_DB_FILE=T + "/s.db", DB_FILE=T + "/b.db", ADMIN_IDS="1")
            sys.path.insert(0, ".")
            from signal_bot.site import db as sdb; sdb.init_db()
            from signal_bot.services.watermark import apply_watermark
            data = open(sys.argv[1], "rb").read()
            base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            apply_watermark(data)
            print((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - base) / 1024)
        ''')
        p25 = os.path.join(TMP, "p25mp.png")
        subprocess.run([sys.executable, "-c", gen, p25], check=True, cwd=SB_DIR)
        r = subprocess.run([sys.executable, "-c", measure, p25], capture_output=True, text=True, cwd=SB_DIR)
        try:
            delta = float(r.stdout.strip().splitlines()[-1])
        except Exception:
            delta = -1
        check(f"۲۵MP RGB: +{delta:.0f}MB < 300MB (قبل از بهبود ≈ +457MB)", 0 < delta < 300, r.stderr[-200:])
    else:
        print("  (رد شد: اندازه‌گیری رم فقط روی لینوکس)")

    print("=== ابزار اسکن آپلودهای قدیمی (tools/check_uploads.py)")
    d = tempfile.mkdtemp(prefix="p1_scan_")
    open(os.path.join(d, "good.jpg"), "wb").write(enc(Image.new("RGB", (40, 30)), "JPEG"))
    open(os.path.join(d, "junk.jpg"), "wb").write(b"not an image")
    open(os.path.join(d, "page.jpg"), "wb").write(b"<html><script>alert(1)</script></html>")
    open(os.path.join(d, "signal-4242-aaaa1111.jpg"), "wb").write(b"\xff\xd8\xff\xe0fake-jpeg-bytes")
    run = lambda *a: subprocess.run([sys.executable, "tools/check_uploads.py", *a], capture_output=True, text=True, cwd=SB_DIR)
    r1 = run("--dir", d)
    check("اسکن: سه فایل غیرتصویر پیدا و کد خروج ۱", r1.returncode == 1 and "junk.jpg" in r1.stdout and "page.jpg" in r1.stdout
          and "good.jpg" not in r1.stdout, r1.stdout[-160:])
    check("اسکن: بقایای تست پچ قبلی صریحاً برچسب می‌خورد (با فایل مهاجم اشتباه نشود)",
          "signal-4242-aaaa1111.jpg" in r1.stdout and "بقایای تست" in r1.stdout and r1.stdout.count("بقایای تست") == 1, r1.stdout[-260:])
    q = os.path.join(d, "quarantine")
    r2 = run("--dir", d, "--move-to", q)
    check("اسکن --move-to: فایل‌ها منتقل شدند (حذف نه)", sorted(os.listdir(q)) == ["junk.jpg", "page.jpg", "signal-4242-aaaa1111.jpg"]
          and os.path.exists(os.path.join(d, "good.jpg")) and "منتقل شد" in r2.stdout,
          str(os.listdir(q) if os.path.isdir(q) else "no quarantine"))
    check("اسکن مجدد: همه سالم، کد خروج ۰", run("--dir", d).returncode == 0)


async def http_and_concurrency_checks():
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app)
    await srv.start_server()
    cli = TestClient(srv)
    await cli.start_server()
    try:
        print("=== S6 (HTTP): hash غیر-ASCII در /site/auth ⇒ پاسخ کنترل‌شده، نه ۵۰۰")
        r = await cli.post("/site/auth", json={"init_data": init_data(555, h_override="é")})
        check("/site/auth با hash غیر-ASCII ⇒ 4xx", 400 <= r.status < 500, str(r.status))
        r = await cli.post("/site/auth", json={"init_data": init_data(555)})
        check("/site/auth با initData سالم ⇒ ۲۰۰ (رگرسیون)", r.status == 200, str(r.status))

        print("=== محدودیت اندازه‌ی لاگ کلاینت، پیش از JSON parsing")
        oversized_log = b"x" * (site_routes._CLIENT_LOG_MAX_BODY + 1)
        r = await cli.post("/site/client-log", data=oversized_log, headers={"Content-Type": "application/json"})
        check("بدنه‌ی لاگ بیش از ۱۶ KiB ⇒ ۴۱۳", r.status == 413, str(r.status))

        print("=== S1/S2 (HTTP): /site/upload")
        admin = await cli.post("/site/auth", json={"init_data": init_data(777, first="Admin")})
        H = {"Authorization": f"Bearer {(await admin.json())['token']}"}
        bad = FormData()
        bad.add_field("image", b"<html>not an image</html>", filename="a.jpg", content_type="image/jpeg")
        r = await cli.post("/site/upload", data=bad, headers=H)
        err = (await r.json()).get("error", "")
        check("آپلود غیرعکس ⇒ ۴۰۰ با پیام فارسی", r.status == 400 and "معتبر نیست" in err, f"{r.status} {err}")
        big = FormData()
        big.add_field("image", png_header_only(5100, 5100), filename="b.png", content_type="image/png")
        r = await cli.post("/site/upload", data=big, headers=H)
        err = (await r.json()).get("error", "")
        check("آپلود بزرگ‌تر از سقف ⇒ ۴۰۰ با راهنمای اقدام", r.status == 400 and "25" in err and "کوچک‌تر" in err, f"{r.status} {err}")
        good = FormData()
        good.add_field("image", png(), filename="a.png", content_type="image/png")
        r = await cli.post("/site/upload", data=good, headers=H)
        body = await r.text()
        check("آپلود PNG معتبر ⇒ ۲۰۰ و مسیر /static/uploads/", r.status == 200 and "/static/uploads/" in body, f"{r.status} {body[:90]}")
        saved = [f for f in os.listdir(image_upload._UPLOAD_DIR)]
        head = open(os.path.join(image_upload._UPLOAD_DIR, saved[0]), "rb").read(2) if saved else b""
        check("فایل ذخیره‌شده JPEG واقعی است", len(saved) == 1 and head == b"\xff\xd8", f"{saved} {head!r}")
        r = await cli.post("/site/upload", data=b"--x\r\nbroken", headers={**H, "Content-Type": "multipart/form-data; boundary=x"})
        err = (await r.json()).get("error", "")
        check("بدنه‌ی multipart خراب ⇒ ۴۰۰ فقط با یکی از پیام‌های عمومی (بدون متن استثنا)",
              r.status == 400 and err in ("خواندن فایل ناموفق بود؛ دوباره تلاش کن", "فیلد image یافت نشد"), f"{r.status} {err}")

        print("=== S1: پردازش عکس در ترد جدا و یکی‌یکی (حلقه‌ی رویداد بلاک نمی‌شود)")
        state = {"cur": 0, "max": 0}
        lock = threading.Lock()

        def slow_fake(_bytes):
            with lock:
                state["cur"] += 1
                state["max"] = max(state["max"], state["cur"])
            time.sleep(0.25)
            with lock:
                state["cur"] -= 1
            return b"\xff\xd8fake"

        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        real = image_upload.apply_watermark
        image_upload.apply_watermark = slow_fake
        t = asyncio.create_task(ticker())
        t0 = time.time()
        try:
            await asyncio.gather(*(image_upload._process_image(b"x") for _ in range(3)))
        finally:
            image_upload.apply_watermark = real
            t.cancel()
        dt = time.time() - t0
        check("حداکثر یک پردازش هم‌زمان (semaphore)", state["max"] == 1, str(state))
        check(f"حلقه‌ی رویداد بلاک نشد: {ticks} تیک در {dt:.2f}ث", ticks >= 30, f"ticks={ticks}")

        print("=== S1: لغو درخواست نباید اسلات ترد واترمارک را زود آزاد کند")
        cancel_state = {"cur": 0, "max": 0}
        worker_started = threading.Event()

        def cancellation_slow_fake(_bytes):
            with lock:
                cancel_state["cur"] += 1
                cancel_state["max"] = max(cancel_state["max"], cancel_state["cur"])
            worker_started.set()
            time.sleep(0.20)
            with lock:
                cancel_state["cur"] -= 1
            return b"\\xff\\xd8fake"

        image_upload.apply_watermark = cancellation_slow_fake
        try:
            first_task = asyncio.create_task(image_upload._process_image(b"first"))
            started = await asyncio.to_thread(worker_started.wait, 1.0)
            check("ترد اول واقعاً شروع شد", started)
            first_task.cancel()
            try:
                await first_task
            except asyncio.CancelledError:
                pass
            await image_upload._process_image(b"second")
            check("لغو درخواست هم‌زمانی تردها را از ۱ بیشتر نکرد",
                  cancel_state["max"] == 1, str(cancel_state))
        finally:
            image_upload.apply_watermark = real
    finally:
        await cli.close()
        await srv.close()


if __name__ == "__main__":
    sync_checks()
    asyncio.run(http_and_concurrency_checks())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
