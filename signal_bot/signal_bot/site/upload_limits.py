"""
S11 — سقف آپلود تصویر از وب‌اپ.

دو سقف:
  • هم‌زمانی کل سرور (UPLOAD_MAX_INFLIGHT): پردازش عکس سنگین است؛ بیشتر از این یعنی رم و CPU پر.
  • سهمیه‌ی روزانه برای هر کاربر غیرادمین (در ۲۴ ساعت گذشته): جلوی پر شدن دیسک با یک حساب.
هر تلاش پذیرفته‌شده (حتی اگر بعداً عکس نامعتبر باشد) یک بار حساب می‌شود.
وضعیت در حافظه است؛ با ری‌استارت صفر می‌شود (برای این مقیاس قابل قبول است).
"""
import threading
import time
from collections import deque


class UploadLimiter:
    def __init__(self, max_inflight: int, window_s: int = 86400, clock=time.monotonic):
        self._max = max(1, int(max_inflight))
        self._window = float(window_s)
        self._clock = clock
        self._inflight = 0
        self._by_user = {}
        self._next_cleanup_at = 0.0
        self._lock = threading.Lock()

    @property
    def inflight(self) -> int:
        with self._lock:
            return self._inflight

    def try_acquire(self, uid, daily_cap):
        """(True, None) اگر پذیرفته شد؛ (False, پیام فارسی) اگر سقف پر است. daily_cap=None ⇒ بدون سقف روزانه."""
        now = self._clock()
        with self._lock:
            if self._inflight >= self._max:
                return False, "تعداد آپلودهای هم‌زمان زیاد است؛ چند لحظه بعد دوباره تلاش کن"
            if daily_cap is not None:
                # Buckets are only in memory; purge expired users periodically so
                # one-off uploads do not leave an ever-growing user-id map.
                if len(self._by_user) >= 1024 and now >= self._next_cleanup_at:
                    for stale_uid, events in list(self._by_user.items()):
                        while events and now - events[0] >= self._window:
                            events.popleft()
                        if not events:
                            self._by_user.pop(stale_uid, None)
                    self._next_cleanup_at = now + min(self._window, 300.0)

                q = self._by_user.setdefault(uid, deque())
                while q and now - q[0] >= self._window:
                    q.popleft()
                if len(q) >= daily_cap:
                    return False, f"سقف آپلود امروز ({daily_cap} تصویر) پر شده است"
                q.append(now)
            self._inflight += 1
            return True, None

    def release(self) -> None:
        with self._lock:
            self._inflight = max(0, self._inflight - 1)
