#!/usr/bin/env python3
"""
اسکن پوشه‌ی آپلود وب‌اپ برای فایل‌هایی که تصویر معتبر نیستند (پیگیری S2).

چرا: قبل از رفع S2 هر بایتی با پسوند .jpg ذخیره می‌شد؛ فایل غیرتصویر (HTML، اسکریپت، آرشیو، ...)
ممکن است از قبل روی دامنه‌ی شما مانده باشد. این ابزار به‌طور پیش‌فرض فقط‌خواندنی است و فقط گزارش می‌دهد.

استفاده (از پوشه‌ی signal_bot):
    python3 tools/check_uploads.py                           # گزارش
    python3 tools/check_uploads.py --dir /path/to/uploads    # پوشه‌ی دیگر
    python3 tools/check_uploads.py --move-to /tmp/quarantine # انتقال فایل‌های غیرتصویر (حذف نمی‌کند)
کد خروج: ۰ = همه سالم · ۱ = فایل غیرتصویر پیدا شد.
"""
import argparse
import os
import shutil
import sys

from PIL import Image

DEFAULT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "memeland_site", "static", "uploads"))
MAX_PIXELS = 25_000_000  # هم‌سقف services/watermark.py
# بایت‌های تقلبی که test_round4_audit قدیمی در static/uploads جا گذاشت (در zip قبلی هم بود)
KNOWN_TEST_ARTIFACT = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


def classify(path: str):
    """('ok' | 'not_image' | 'oversize', جزئیات)"""
    try:
        with Image.open(path) as im:
            fmt, (w, h) = im.format, im.size
            if w * h > MAX_PIXELS:
                return "oversize", f"{fmt} {w}x{h}"
            im.verify()
    except Exception as e:
        try:
            with open(path, "rb") as fh:
                if fh.read(64) == KNOWN_TEST_ARTIFACT:
                    return "not_image", "بقایای تست پچ قبلی (۱۹ بایت تقلبی؛ بی‌خطر)"
        except OSError:
            pass
        return "not_image", type(e).__name__
    return "ok", fmt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="اسکن آپلودهای غیرتصویر")
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--move-to", default=None, help="فایل‌های غیرتصویر به این پوشه منتقل شوند")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.dir):
        print(f"پوشه پیدا نشد: {args.dir}")
        return 2
    counts = {"ok": 0, "not_image": 0, "oversize": 0}
    flagged = []
    for name in sorted(os.listdir(args.dir)):
        path = os.path.join(args.dir, name)
        if name.startswith(".") or not os.path.isfile(path):
            continue
        verdict, detail = classify(path)
        counts[verdict] += 1
        if verdict != "ok":
            print(f"  {verdict:10s} {name}  ({os.path.getsize(path)} B, {detail})")
            if verdict == "not_image":
                flagged.append(path)
    print(f"سالم: {counts['ok']} · غیرتصویر: {counts['not_image']} · بزرگ‌تر از سقف: {counts['oversize']}")
    if args.move_to and flagged:
        os.makedirs(args.move_to, exist_ok=True)
        for path in flagged:
            shutil.move(path, os.path.join(args.move_to, os.path.basename(path)))
        print(f"{len(flagged)} فایل غیرتصویر به {args.move_to} منتقل شد")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main())
