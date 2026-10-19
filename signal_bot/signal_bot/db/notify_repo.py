"""ترجیحات اعلان، دنبال‌کردن کالر، کلیدهای ایمنی، و انتخاب مخاطب."""
from datetime import datetime

from signal_bot.db import notify_db, users_repo

DEFAULT_PREFS = {"signals": 0, "articles": 1, "mode": "all", "daily_cap": 15, "bot_blocked": 0}
VALID_MODES = ("all", "followed")
_PREF_COLUMNS = ("signals", "articles", "mode", "daily_cap", "bot_blocked")
_CHUNK = 500   # زیر سقف ۹۹۹ متغیرِ SQLite


def _now_iso() -> str:
    return datetime.utcnow().isoformat()


# ── ترجیحات ───────────────────────────────────────────────────────────────
def get_prefs(user_id: int) -> dict:
    conn = notify_db.get_db()
    try:
        row = conn.execute(
            "SELECT signals, articles, mode, daily_cap, bot_blocked FROM notify_prefs WHERE user_id=?",
            (int(user_id),),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return dict(DEFAULT_PREFS)
    return dict(zip(_PREF_COLUMNS, row))


def _upsert(user_id: int, **fields) -> None:
    bad = [k for k in fields if k not in _PREF_COLUMNS]
    if bad:
        raise ValueError(f"ستون نامعتبر: {bad}")
    conn = notify_db.get_db()
    try:
        conn.execute("INSERT OR IGNORE INTO notify_prefs (user_id, updated_at) VALUES (?, ?)",
                     (int(user_id), _now_iso()))
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE notify_prefs SET {sets}, updated_at=? WHERE user_id=?",
                         (*fields.values(), _now_iso(), int(user_id)))
        conn.commit()
    finally:
        conn.close()


def set_signals(user_id: int, on: bool) -> None:
    _upsert(user_id, signals=1 if on else 0)


def set_articles(user_id: int, on: bool) -> None:
    _upsert(user_id, articles=1 if on else 0)


def set_mode(user_id: int, mode: str) -> None:
    if mode not in VALID_MODES:
        raise ValueError(f"mode نامعتبر: {mode!r}")
    _upsert(user_id, mode=mode)


def mark_bot_blocked(user_id: int, blocked: bool = True) -> None:
    _upsert(user_id, bot_blocked=1 if blocked else 0)


# ── دنبال‌کردن کالر ───────────────────────────────────────────────────────
def follow(follower_id: int, caller_id: int) -> bool:
    if int(follower_id) == int(caller_id):
        return False
    conn = notify_db.get_db()
    try:
        conn.execute("INSERT OR IGNORE INTO caller_follows (follower_id, caller_id, created_at) VALUES (?,?,?)",
                     (int(follower_id), int(caller_id), _now_iso()))
        conn.commit()
        return True
    finally:
        conn.close()


def unfollow(follower_id: int, caller_id: int) -> None:
    conn = notify_db.get_db()
    try:
        conn.execute("DELETE FROM caller_follows WHERE follower_id=? AND caller_id=?",
                     (int(follower_id), int(caller_id)))
        conn.commit()
    finally:
        conn.close()


def is_following(follower_id: int, caller_id: int) -> bool:
    conn = notify_db.get_db()
    try:
        return conn.execute("SELECT 1 FROM caller_follows WHERE follower_id=? AND caller_id=?",
                            (int(follower_id), int(caller_id))).fetchone() is not None
    finally:
        conn.close()


def count_follows(follower_id: int) -> int:
    conn = notify_db.get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM caller_follows WHERE follower_id=?",
                            (int(follower_id),)).fetchone()[0]
    finally:
        conn.close()


# ── کلیدهای ایمنی ─────────────────────────────────────────────────────────
def get_flag(key: str, default: str = "0") -> str:
    conn = notify_db.get_db()
    try:
        row = conn.execute("SELECT value FROM flags WHERE key=?", (key,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else default


def set_flag(key: str, value: str) -> None:
    conn = notify_db.get_db()
    try:
        conn.execute("INSERT INTO flags (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        conn.commit()
    finally:
        conn.close()


def broadcast_enabled() -> bool:
    """⚠️ پیش‌فرض خاموش (fail-safe): تا ادمین صریح `/notifyctl on` نزده، هیچ
    اعلانی ساخته یا فرستاده نمی‌شود. انتشار مرحله‌ای همین‌جا شروع می‌شود."""
    return get_flag("broadcast_enabled", "0") == "1"


def dry_run() -> bool:
    return get_flag("dry_run", "0") == "1"


# ── انتخاب مخاطب ──────────────────────────────────────────────────────────
def _excluded_for_articles() -> set:
    conn = notify_db.get_db()
    try:
        rows = conn.execute("SELECT user_id FROM notify_prefs WHERE bot_blocked=1 OR articles=0").fetchall()
    finally:
        conn.close()
    return {r[0] for r in rows}


def audience_article_all() -> list:
    """«همه» طبق تصمیم شما: هر کسی که بات را استارت کرده، و نه بن ادمین است، نه بات را
    بلاک کرده، نه صریحاً اعلان مقاله را خاموش کرده. مستقل از opt-in سیگنال."""
    excluded = _excluded_for_articles()
    return [uid for uid in users_repo.list_unblocked_user_ids() if uid not in excluded]


def audience_signal_subscribers(caller_id: int = None) -> list:
    """فقط کسانی که opt-in کرده‌اند؛ در حالت «followed» فقط دنبال‌کنندگان همین کالر."""
    conn = notify_db.get_db()
    try:
        rows = conn.execute(
            """SELECT p.user_id FROM notify_prefs p
               WHERE p.signals=1 AND p.bot_blocked=0
                 AND (p.mode='all' OR EXISTS (
                        SELECT 1 FROM caller_follows f
                        WHERE f.follower_id=p.user_id AND f.caller_id=?))""",
            (int(caller_id) if caller_id is not None else -1,),
        ).fetchall()
    finally:
        conn.close()
    ok = set(users_repo.list_unblocked_user_ids())      # بن ادمین را هم کنار بگذار
    return [r[0] for r in rows if r[0] in ok]
