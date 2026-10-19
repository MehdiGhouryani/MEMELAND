"""
تأیید امضای IPN نوپیمنتس (NOWPayments) — فاز ۲ (S7).

مشکل قبلی: امضا روی json.dumps پیش‌فرض پایتون محاسبه می‌شد و با فرستنده‌ی IPN (JS) دو جا فرق داشت:
  • عدد: پایتون 1e-07 و 10.0 می‌نویسد؛ JS می‌نویسد 1e-7 و 10. امضا نمی‌خورد ⇒ IPN معتبر ۴۰۱ ⇒ پرداخت ثبت نمی‌شود.
  • غیر-ASCII: پایتون \\uXXXX می‌نویسد؛ JS مستقیم می‌نویسد (مثلاً توضیحات فارسی).

راه‌حل: چند کانونیکال‌سازی از همان محتوا را با همان راز HMAC-SHA512 امتحان می‌کنیم و اولین
تطابق پذیرفته می‌شود. هیچ‌کدام بدون راز قابل جعل نیست؛ نام تطابق برای لاگ برگردانده می‌شود.
  1) raw:              بدنه‌ی خام همان‌طور که رسیده
  2) js-sorted:        مرتب‌سازی بازگشتی + سریالایز سازگار با JSON.stringify (اعداد و یونیکد)
  3) py-sorted-utf8:   مرتب‌سازی بازگشتی + پایتون با ensure_ascii=False
  4) legacy-py-sorted: رفتار قبلی (برای سازگاری)
"""
import hashlib
import hmac
import json
import math
from decimal import Decimal


def js_number(x: float) -> str:
    """نمایش عدد مطابق Number::toString در ECMAScript (همان چیزی که JSON.stringify می‌نویسد)."""
    if not math.isfinite(x):
        return "null"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    d = Decimal(repr(abs(x))).normalize()
    t = d.as_tuple()
    digits = "".join(str(v) for v in t.digits)
    k = len(digits)
    n = t.exponent + k  # نقطه‌ی اعشار نسبت به ابتدای ارقام
    if k <= n <= 21:
        body = digits + "0" * (n - k)
    elif 0 < n <= 21:
        body = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        body = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mant = digits[0] + ("." + digits[1:] if k > 1 else "")
        body = mant + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + body


def _canon(v, ensure_ascii: bool) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return js_number(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=ensure_ascii)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_canon(x, ensure_ascii) for x in v) + "]"
    if isinstance(v, dict):
        parts = [json.dumps(str(k), ensure_ascii=ensure_ascii) + ":" + _canon(v[k], ensure_ascii)
                 for k in sorted(v, key=str)]
        return "{" + ",".join(parts) + "}"
    raise TypeError(f"نوع ناشناخته در امضا: {type(v).__name__}")


def _candidates(payload: dict, raw_body):
    if raw_body is not None:
        yield "raw", raw_body
    yield "js-sorted", _canon(payload, ensure_ascii=False).encode("utf-8")
    yield "py-sorted-utf8", json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=False).encode("utf-8")
    yield "legacy-py-sorted", json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compute_signature(payload: dict, ipn_secret: str) -> str:
    """امضای پیش‌فرض (JS-compatible) — برای ابزار خودآزمون و تست‌ها."""
    body = _canon(payload, ensure_ascii=False).encode("utf-8")
    return hmac.new(ipn_secret.encode("utf-8"), body, hashlib.sha512).hexdigest()


def matched_variant(payload: dict, received_signature, ipn_secret: str, raw_body=None):
    """نام کانونیکال‌سازی که امضا با آن می‌خورد، یا None."""
    if not received_signature or not ipn_secret or not isinstance(received_signature, str):
        return None
    if not received_signature.isascii():  # compare_digest روی غیر-ASCII خطا می‌دهد؛ امضای غیر-ASCII جعلی است
        return None
    matched = None
    for name, body in _candidates(payload, raw_body):
        expected = hmac.new(ipn_secret.encode("utf-8"), body, hashlib.sha512).hexdigest()
        if hmac.compare_digest(expected, received_signature) and matched is None:
            matched = name
    return matched


def verify_signature(payload: dict, received_signature, ipn_secret: str, raw_body=None) -> bool:
    return matched_variant(payload, received_signature, ipn_secret, raw_body) is not None
