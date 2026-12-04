"""SQLite-backed academy content with draft/publish lifecycle and immutable revisions.

Existing items are migrated as published version 1. Existing callers of add_item()
remain backwards compatible: omitted status means published.
"""
from __future__ import annotations

import json
import sqlite3
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlsplit

from signal_bot.logger import logger
from signal_bot.site.db import get_db
from signal_bot.utils import fmt_iran

_ALLOWED_KEYS = {"articles", "strategies"}
_ALLOWED_STATUSES = {"draft", "published"}
_DOCUMENT_SCHEMA_VERSION = 1
_MAX_DOCUMENT_BLOCKS = 200
_MAX_DOCUMENT_TEXT = 60000
_MAX_BLOCK_TEXT = 5000
_MAX_EDITORIAL_METADATA = 300
_FIELD_UNSET = object()
_MAX_SLUG_LENGTH = 100
_MAX_AUTHOR_NAME = 120
_MAX_SOURCES = 10
_MAX_SOURCE_LABEL = 180
_MAX_SOURCE_URL = 2048
_MAX_TAGS = 8
_MAX_TAG_NAME = 40
_ALLOWED_AUTHOR_TYPES = {"Person", "Organization"}

_CREATE = """CREATE TABLE IF NOT EXISTS content_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           TEXT NOT NULL,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    image         TEXT,
    created_at    TEXT NOT NULL,
    created_label TEXT,
    announced_at  TEXT
)"""


class ContentError(Exception):
    """Base class for expected content-domain failures."""


class ContentNotFound(ContentError):
    pass


class ContentVersionConflict(ContentError):
    pass


class ContentValidationError(ContentError):
    pass


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_key(key: str) -> str:
    value = str(key or "").strip()
    if value not in _ALLOWED_KEYS:
        raise ContentValidationError("کلید محتوا نامعتبر است")
    return value


def _validate_status(status: str) -> str:
    if status not in _ALLOWED_STATUSES:
        raise ContentValidationError("وضعیت محتوا نامعتبر است")
    return status


def _validate_editorial_metadata(value, label: str):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ContentValidationError(f"{label} باید متن باشد")
    value = value.strip()
    if len(value) > _MAX_EDITORIAL_METADATA:
        raise ContentValidationError(f"{label} حداکثر {_MAX_EDITORIAL_METADATA} نویسه می‌تواند باشد")
    return value or None


def _normalize_author(name, author_type):
    if author_type is not None and not isinstance(author_type, str):
        raise ContentValidationError("نوع نویسنده باید متن باشد")
    if name is None:
        clean_name = None
    elif not isinstance(name, str):
        raise ContentValidationError("نام نویسنده باید متن باشد")
    else:
        clean_name = name.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in clean_name):
            raise ContentValidationError("نام نویسنده شامل نویسهٔ کنترلی نامعتبر است")
        if len(clean_name) > _MAX_AUTHOR_NAME:
            raise ContentValidationError(f"نام نویسنده حداکثر {_MAX_AUTHOR_NAME} نویسه می‌تواند باشد")
        clean_name = clean_name or None

    if not clean_name:
        if author_type and author_type not in _ALLOWED_AUTHOR_TYPES:
            raise ContentValidationError("نوع نویسنده نامعتبر است")
        return None, None
    kind = (author_type or "Organization").strip()
    if kind not in _ALLOWED_AUTHOR_TYPES:
        raise ContentValidationError("نوع نویسنده نامعتبر است")
    return clean_name, kind


def _normalize_sources(sources):
    if sources is None:
        return []
    if not isinstance(sources, list) or len(sources) > _MAX_SOURCES:
        raise ContentValidationError(f"تعداد منابع باید حداکثر {_MAX_SOURCES} مورد باشد")
    normalized = []
    seen_urls = set()
    for source in sources:
        if not isinstance(source, dict) or set(source) != {"label", "url"}:
            raise ContentValidationError("ساختار هر منبع باید شامل عنوان و URL باشد")
        label = source.get("label")
        url = source.get("url")
        if not isinstance(label, str) or not isinstance(url, str):
            raise ContentValidationError("عنوان و URL منبع باید متن باشند")
        label = label.strip()
        url = url.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in label):
            raise ContentValidationError("عنوان منبع شامل نویسهٔ کنترلی نامعتبر است")
        if not label or len(label) > _MAX_SOURCE_LABEL:
            raise ContentValidationError(f"عنوان منبع باید بین ۱ تا {_MAX_SOURCE_LABEL} نویسه باشد")
        if not url or len(url) > _MAX_SOURCE_URL or any(char.isspace() or ord(char) < 32 for char in url):
            raise ContentValidationError("URL منبع نامعتبر است")
        try:
            parsed = urlsplit(url)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError:
            raise ContentValidationError("URL منبع نامعتبر است")
        if (parsed.scheme.lower() != "https" or not parsed.netloc or not hostname
                or parsed.username is not None or parsed.password is not None):
            raise ContentValidationError("منابع باید URL معتبر HTTPS داشته باشند")
        normalized_url = parsed._replace(
            scheme="https",
            netloc=parsed.netloc.lower(),
            path=parsed.path or "/",
        ).geturl()
        if normalized_url in seen_urls:
            raise ContentValidationError("URL تکراری در فهرست منابع وجود دارد")
        seen_urls.add(normalized_url)
        normalized.append({"label": label, "url": normalized_url})
    return normalized


def _decode_sources(raw):
    if not raw:
        return []
    try:
        return _normalize_sources(json.loads(raw))
    except (ValueError, TypeError, ContentValidationError):
        logger.warning("ContentSourcesInvalid: stored sources could not be decoded")
        return []


def _normalize_tags(tags):
    if tags is None:
        return []
    if not isinstance(tags, list) or len(tags) > _MAX_TAGS:
        raise ContentValidationError(f"هر مقاله می‌تواند حداکثر {_MAX_TAGS} برچسب داشته باشد")
    normalized = []
    seen = set()
    for tag in tags:
        if not isinstance(tag, str):
            raise ContentValidationError("هر برچسب باید متن باشد")
        label = unicodedata.normalize("NFKC", tag).strip()
        if not label or len(label) > _MAX_TAG_NAME:
            raise ContentValidationError(f"هر برچسب باید بین ۱ تا {_MAX_TAG_NAME} نویسه باشد")
        if not any(char.isalnum() for char in label):
            raise ContentValidationError("برچسب باید حداقل یک حرف یا عدد داشته باشد")
        for char in label:
            category = unicodedata.category(char)
            if not (char.isalnum() or category.startswith("M")
                    or char in {" ", "-", "_", "\\u200c", "\\u200d"}):
                raise ContentValidationError("برچسب شامل نویسهٔ نامعتبر است")
            if ord(char) < 32 or ord(char) == 127:
                raise ContentValidationError("برچسب شامل نویسهٔ کنترلی نامعتبر است")
        key = _slugify(label)
        if key in seen:
            raise ContentValidationError("برچسب تکراری وجود دارد")
        seen.add(key)
        normalized.append(label)
    return normalized


def _decode_tags(raw):
    if not raw:
        return []
    try:
        return _normalize_tags(json.loads(raw))
    except (ValueError, TypeError, ContentValidationError):
        logger.warning("ContentTagsInvalid: stored tags could not be decoded")
        return []


def _slugify(value) -> str:
    """Create a stable, readable Unicode slug for Persian and Latin titles."""
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = value.translate(str.maketrans({
        "ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه",
    }))
    parts = []
    pending_separator = False
    for char in value:
        if unicodedata.category(char).startswith("M"):
            continue
        if char.isalnum():
            if pending_separator and parts:
                parts.append("-")
            parts.append(char)
            pending_separator = False
        else:
            pending_separator = True
    slug = "".join(parts).strip("-")[:_MAX_SLUG_LENGTH].rstrip("-")
    return slug or "article"


def _validate_slug(value) -> str:
    if not isinstance(value, str):
        raise ContentValidationError("نشانی مقاله باید متن باشد")
    value = unicodedata.normalize("NFKC", value).strip()
    if not value:
        return None
    if len(value) > _MAX_SLUG_LENGTH:
        raise ContentValidationError(f"نشانی مقاله حداکثر {_MAX_SLUG_LENGTH} نویسه می‌تواند باشد")
    for char in value:
        category = unicodedata.category(char)
        if not (char.isalnum() or category.startswith("M")
                or char in {"-", "_", " ", "\u200c", "\u200d"}):
            raise ContentValidationError("نشانی مقاله فقط می‌تواند شامل حروف، اعداد و خط تیره باشد")
    return _slugify(value)


def _allocate_slug(conn, key: str, title: str, requested=_FIELD_UNSET, exclude_id=None) -> str:
    explicit = requested is not _FIELD_UNSET and requested not in (None, "")
    base = _validate_slug(requested) if explicit else _slugify(title)
    candidate = base
    suffix_number = 2
    while True:
        sql = "SELECT 1 FROM content_items WHERE key=? AND slug=?"
        args = [key, candidate]
        if exclude_id is not None:
            sql += " AND id<>?"
            args.append(int(exclude_id))
        if conn.execute(sql + " LIMIT 1", args).fetchone() is None:
            return candidate
        if explicit:
            raise ContentValidationError("این نشانی قبلاً برای محتوای دیگری استفاده شده است")
        suffix = f"-{suffix_number}"
        candidate = base[:_MAX_SLUG_LENGTH - len(suffix)].rstrip("-") + suffix
        suffix_number += 1


def _backfill_slugs(conn) -> None:
    rows = conn.execute(
        "SELECT id, key, title FROM content_items WHERE slug IS NULL OR slug='' ORDER BY id ASC"
    ).fetchall()
    for item_id, key, title in rows:
        slug = _allocate_slug(conn, key, title, exclude_id=item_id)
        conn.execute("UPDATE content_items SET slug=? WHERE id=?", (slug, item_id))


def _desc(text: str) -> str:
    value = str(text or "")
    return value[:140] + ("..." if len(value) > 140 else "")


def _normalize_document(document):
    """Validate constrained blocks; arbitrary HTML is never accepted."""
    if document is None:
        return None, None
    if not isinstance(document, dict) or set(document) != {"schema_version", "blocks"}:
        raise ContentValidationError("ساختار سند محتوا نامعتبر است")
    version = document.get("schema_version")
    if type(version) is not int or version != _DOCUMENT_SCHEMA_VERSION:
        raise ContentValidationError("نسخه ساختار سند پشتیبانی نمی‌شود")
    blocks = document.get("blocks")
    if not isinstance(blocks, list) or not blocks or len(blocks) > _MAX_DOCUMENT_BLOCKS:
        raise ContentValidationError("تعداد بلوک‌های محتوا نامعتبر است")

    normalized, plain_blocks = [], []
    total_chars = 0
    for block in blocks:
        if not isinstance(block, dict):
            raise ContentValidationError("بلوک محتوا نامعتبر است")
        kind = block.get("type")
        if kind in ("paragraph", "quote"):
            if set(block) != {"type", "text"} or not isinstance(block.get("text"), str):
                raise ContentValidationError("متن بلوک نامعتبر است")
            text = block["text"].strip()
            if not text:
                continue
            if len(text) > _MAX_BLOCK_TEXT:
                raise ContentValidationError("هر بلوک حداکثر ۵۰۰۰ نویسه می‌تواند داشته باشد")
            normalized.append({"type": kind, "text": text})
            plain_blocks.append(text)
            total_chars += len(text)
        elif kind == "heading":
            if set(block) != {"type", "level", "text"} or not isinstance(block.get("text"), str):
                raise ContentValidationError("بلوک تیتر نامعتبر است")
            level = block.get("level")
            if type(level) is not int or level not in (2, 3):
                raise ContentValidationError("سطح تیتر باید ۲ یا ۳ باشد")
            text = block["text"].strip()
            if not text:
                continue
            if len(text) > _MAX_BLOCK_TEXT:
                raise ContentValidationError("هر بلوک حداکثر ۵۰۰۰ نویسه می‌تواند داشته باشد")
            normalized.append({"type": "heading", "level": level, "text": text})
            plain_blocks.append(text)
            total_chars += len(text)
        elif kind == "faq":
            if set(block) != {"type", "question", "answer"}:
                raise ContentValidationError("بلوک پرسش و پاسخ نامعتبر است")
            question = block.get("question")
            answer = block.get("answer")
            if not isinstance(question, str) or not isinstance(answer, str):
                raise ContentValidationError("پرسش و پاسخ باید متن باشند")
            question = question.strip()
            answer = answer.strip()
            if not question or len(question) > 500:
                raise ContentValidationError("پرسش باید بین ۱ تا ۵۰۰ نویسه باشد")
            if not answer or len(answer) > _MAX_BLOCK_TEXT:
                raise ContentValidationError("پاسخ باید بین ۱ تا ۵۰۰۰ نویسه باشد")
            normalized.append({"type": "faq", "question": question, "answer": answer})
            plain_blocks.append(f"پرسش: {question}\nپاسخ: {answer}")
            total_chars += len(question) + len(answer)
        elif kind == "list":
            if set(block) != {"type", "ordered", "items"} or type(block.get("ordered")) is not bool:
                raise ContentValidationError("بلوک فهرست نامعتبر است")
            items = block.get("items")
            if not isinstance(items, list) or not items or len(items) > 100:
                raise ContentValidationError("فهرست باید بین ۱ تا ۱۰۰ مورد داشته باشد")
            clean_items = []
            for item in items:
                if not isinstance(item, str):
                    raise ContentValidationError("متن مورد فهرست نامعتبر است")
                item = item.strip()
                if not item:
                    continue
                if len(item) > _MAX_BLOCK_TEXT:
                    raise ContentValidationError("هر مورد فهرست حداکثر ۵۰۰۰ نویسه می‌تواند داشته باشد")
                clean_items.append(item)
                total_chars += len(item)
            if clean_items:
                normalized.append({"type": "list", "ordered": block["ordered"], "items": clean_items})
                plain_blocks.append("\n".join(
                    f"{index + 1}. {item}" if block["ordered"] else f"• {item}"
                    for index, item in enumerate(clean_items)
                ))
        else:
            raise ContentValidationError("نوع بلوک محتوا پشتیبانی نمی‌شود")
        if total_chars > _MAX_DOCUMENT_TEXT:
            raise ContentValidationError("حجم متن سند بیش از حد مجاز است")

    if not normalized:
        raise ContentValidationError("متن محتوا الزامی است")
    plain_text = "\n\n".join(plain_blocks)
    if len(plain_text) > _MAX_DOCUMENT_TEXT:
        raise ContentValidationError("حجم متن سند بیش از حد مجاز است")
    return {"schema_version": _DOCUMENT_SCHEMA_VERSION, "blocks": normalized}, plain_text


def _decode_document(raw):
    if not raw:
        return None
    try:
        value = json.loads(raw)
        normalized, _ = _normalize_document(value)
        return normalized
    except (ValueError, TypeError, ContentValidationError):
        logger.warning("ContentDocumentInvalid: stored document could not be decoded")
        return None


def _select_item(conn, key: str, item_id: int):
    return conn.execute(
        """SELECT id, key, title, body, image, created_at, created_label,
                  announced_at, status, version, updated_at, published_at, document_json,
                  seo_description, image_alt, slug, author_name, author_type, sources_json, tags_json
             FROM content_items WHERE key=? AND id=?""",
        (key, int(item_id)),
    ).fetchone()


def _row_to_item(row) -> dict:
    if row is None:
        return None
    return {
        "id": row[0],
        "title": row[2],
        "body": row[3],
        "desc": _desc(row[3]),
        "image": row[4],
        "created_at": row[6] or row[5] or "",
        "announced": bool(row[7]),
        "status": row[8],
        "version": int(row[9] or 1),
        "updated_at": row[10] or row[5] or "",
        "published_at": row[11],
        "document": _decode_document(row[12]) if len(row) > 12 else None,
        "seo_description": row[13] if len(row) > 13 else None,
        "image_alt": row[14] if len(row) > 14 else None,
        "slug": row[15] if len(row) > 15 else None,
        "author_name": row[16] if len(row) > 16 else None,
        "author_type": row[17] if len(row) > 17 else None,
        "sources": _decode_sources(row[18]) if len(row) > 18 else [],
        "tags": _decode_tags(row[19]) if len(row) > 19 else [],
    }


def _record_version(conn, row, actor_id=None, reason="content_update") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO content_versions
           (content_id, content_key, version, title, body, image, status,
            changed_by, change_reason, created_at, document_json, seo_description, image_alt, slug,
            author_name, author_type, sources_json, tags_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            row[0], row[1], row[9], row[2], row[3], row[4], row[8],
            int(actor_id) if actor_id is not None else None, reason,
            row[10] or row[5] or _utc_iso(),
            row[12] if len(row) > 12 else None,
            row[13] if len(row) > 13 else None,
            row[14] if len(row) > 14 else None,
            row[15] if len(row) > 15 else None,
            row[16] if len(row) > 16 else None,
            row[17] if len(row) > 17 else None,
            row[18] if len(row) > 18 else "[]",
            row[19] if len(row) > 19 else "[]",
        ),
    )


def _backfill_versions(conn, key=None) -> None:
    sql = """SELECT id, key, title, body, image, created_at, created_label,
                    announced_at, status, version, updated_at, published_at, document_json,
                    seo_description, image_alt, slug, author_name, author_type, sources_json, tags_json
               FROM content_items"""
    args = ()
    if key is not None:
        sql += " WHERE key=?"
        args = (key,)
    rows = conn.execute(sql, args).fetchall()
    for row in rows:
        _record_version(conn, row, reason="legacy_import")


def init_table(conn=None) -> None:
    own = conn is None
    conn = conn or get_db()
    try:
        conn.execute(_CREATE)
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(content_items)").fetchall()
        }
        migrations = (
            ("status", "TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('draft','published'))"),
            ("version", "INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1)"),
            ("updated_at", "TEXT"),
            ("published_at", "TEXT"),
            ("document_json", "TEXT"),
            ("seo_description", "TEXT"),
            ("image_alt", "TEXT"),
            ("slug", "TEXT"),
            ("author_name", "TEXT"),
            ("author_type", "TEXT"),
            ("sources_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("tags_json", "TEXT NOT NULL DEFAULT '[]'"),
        )
        for name, definition in migrations:
            if name not in columns:
                conn.execute(f"ALTER TABLE content_items ADD COLUMN {name} {definition}")
        conn.execute(
            "UPDATE content_items SET updated_at=COALESCE(updated_at, created_at)"
        )
        conn.execute(
            """UPDATE content_items SET published_at=COALESCE(published_at, created_at)
                 WHERE status='published'"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_content_key_status_id ON content_items(key, status, id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS content_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content_id INTEGER NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
                content_key TEXT NOT NULL,
                version INTEGER NOT NULL CHECK(version >= 1),
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                image TEXT,
                status TEXT NOT NULL CHECK(status IN ('draft','published')),
                changed_by INTEGER,
                change_reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(content_id, version)
            )"""
        )
        version_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(content_versions)").fetchall()
        }
        for column_name in ("document_json", "seo_description", "image_alt", "slug",
                            "author_name", "author_type", "sources_json"):
            if column_name not in version_columns:
                conn.execute(f"ALTER TABLE content_versions ADD COLUMN {column_name} TEXT")
        if "tags_json" not in version_columns:
            conn.execute("ALTER TABLE content_versions ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'")
        _backfill_slugs(conn)
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_content_key_slug ON content_items(key, slug) WHERE slug IS NOT NULL AND slug<>''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_content_versions_item ON content_versions(content_key, content_id, version DESC)"
        )
        _backfill_versions(conn)
        conn.execute(
            """UPDATE content_versions
                  SET slug=(SELECT content_items.slug FROM content_items
                             WHERE content_items.id=content_versions.content_id)
                WHERE slug IS NULL"""
        )
        conn.execute(
            """UPDATE content_versions
                  SET author_name=(SELECT content_items.author_name FROM content_items
                                    WHERE content_items.id=content_versions.content_id),
                      author_type=(SELECT content_items.author_type FROM content_items
                                    WHERE content_items.id=content_versions.content_id),
                      sources_json=COALESCE(
                        (SELECT content_items.sources_json FROM content_items
                          WHERE content_items.id=content_versions.content_id), '[]'
                      )
                WHERE author_name IS NULL AND author_type IS NULL AND sources_json IS NULL"""
        )
        conn.execute("UPDATE content_items SET sources_json='[]' WHERE sources_json IS NULL")
        conn.execute("UPDATE content_items SET tags_json='[]' WHERE tags_json IS NULL")
        conn.execute("UPDATE content_versions SET tags_json='[]' WHERE tags_json IS NULL")
        conn.commit()
    finally:
        if own:
            conn.close()


def list_items(key: str, *, include_unpublished: bool = False) -> list:
    key = _validate_key(key)
    conn = get_db()
    try:
        sql = """SELECT id, key, title, body, image, created_at, created_label,
                        announced_at, status, version, updated_at, published_at, document_json,
                        seo_description, image_alt, slug, author_name, author_type, sources_json, tags_json
                   FROM content_items WHERE key=?"""
        args = [key]
        if not include_unpublished:
            sql += " AND status='published'"
        sql += " ORDER BY id DESC"
        rows = conn.execute(sql, args).fetchall()
        return [_row_to_item(row) for row in rows]
    finally:
        conn.close()


def add_item(key: str, title: str, body: str, image=None, *,
             status: str = "published", actor_id=None, document=None,
             seo_description=None, image_alt=None, slug=None,
             author_name=None, author_type=None, sources=None, tags=None) -> dict:
    key = _validate_key(key)
    status = _validate_status(status)
    title = str(title or "").strip()[:300]
    normalized_document, document_text = _normalize_document(document)
    body = (document_text if document_text is not None else str(body or "").strip())[:60000]
    document_json = json.dumps(normalized_document, ensure_ascii=False, separators=(",", ":")) if normalized_document else None
    seo_description = _validate_editorial_metadata(seo_description, "توضیح SEO")
    image_alt = _validate_editorial_metadata(image_alt, "متن جایگزین تصویر")
    author_name, author_type = _normalize_author(author_name, author_type)
    normalized_sources = _normalize_sources(sources)
    sources_json = json.dumps(normalized_sources, ensure_ascii=False, separators=(",", ":"))
    normalized_tags = _normalize_tags(tags)
    tags_json = json.dumps(normalized_tags, ensure_ascii=False, separators=(",", ":"))
    image = str(image)[:2000] if image else None
    if not title or not body:
        raise ContentValidationError("عنوان و متن محتوا الزامی است")
    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="seconds")
    label = fmt_iran(now.replace(tzinfo=None))
    published_at = created_at if status == "published" else None
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        slug = _allocate_slug(conn, key, title, requested=slug)
        cur = conn.execute(
            """INSERT INTO content_items
               (key, title, body, image, created_at, created_label, status,
                version, updated_at, published_at, document_json, seo_description, image_alt, slug,
                author_name, author_type, sources_json, tags_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, title, body, image, created_at, label, status, created_at, published_at,
             document_json, seo_description, image_alt, slug, author_name, author_type,
             sources_json, tags_json),
        )
        item_id = cur.lastrowid
        row = _select_item(conn, key, item_id)
        _record_version(conn, row, actor_id=actor_id, reason="created")
        conn.commit()
        return _row_to_item(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_item(key: str, item_id: int):
    key = _validate_key(key)
    conn = get_db()
    try:
        return _row_to_item(_select_item(conn, key, item_id))
    finally:
        conn.close()


def update_item(key: str, item_id: int, title: str, body: str, image=None, *,
                actor_id=None, expected_version: int, status=None, document=None,
                seo_description=_FIELD_UNSET, image_alt=_FIELD_UNSET,
                slug=_FIELD_UNSET, author_name=_FIELD_UNSET,
                author_type=_FIELD_UNSET, sources=_FIELD_UNSET,
                tags=_FIELD_UNSET) -> dict:
    key = _validate_key(key)
    title = str(title or "").strip()[:300]
    normalized_document, document_text = _normalize_document(document)
    body = (document_text if document_text is not None else str(body or "").strip())[:60000]
    document_json = json.dumps(normalized_document, ensure_ascii=False, separators=(",", ":")) if normalized_document else None
    if seo_description is not _FIELD_UNSET:
        seo_description = _validate_editorial_metadata(seo_description, "توضیح SEO")
    if image_alt is not _FIELD_UNSET:
        image_alt = _validate_editorial_metadata(image_alt, "متن جایگزین تصویر")
    image = str(image)[:2000] if image else None
    if not title or not body:
        raise ContentValidationError("عنوان و متن محتوا الزامی است")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        raise ContentValidationError("نسخه مورد انتظار نامعتبر است")
    if status is not None:
        status = _validate_status(status)

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        current = _select_item(conn, key, item_id)
        if current is None:
            raise ContentNotFound("محتوا یافت نشد")
        current_version = int(current[9] or 1)
        if current_version != expected_version:
            raise ContentVersionConflict(
                f"این محتوا در نسخه {current_version} تغییر کرده است؛ فهرست را تازه‌سازی کنید"
            )
        next_status = status or current[8]
        next_seo_description = current[13] if seo_description is _FIELD_UNSET else seo_description
        next_image_alt = current[14] if image_alt is _FIELD_UNSET else image_alt
        next_slug = current[15] if slug is _FIELD_UNSET else _allocate_slug(
            conn, key, title, requested=slug, exclude_id=item_id
        )
        next_author_name, next_author_type = _normalize_author(
            current[16] if author_name is _FIELD_UNSET else author_name,
            current[17] if author_type is _FIELD_UNSET else author_type,
        )
        next_sources = (
            _decode_sources(current[18]) if sources is _FIELD_UNSET
            else _normalize_sources(sources)
        )
        sources_json = json.dumps(next_sources, ensure_ascii=False, separators=(",", ":"))
        next_tags = _decode_tags(current[19]) if tags is _FIELD_UNSET else _normalize_tags(tags)
        tags_json = json.dumps(next_tags, ensure_ascii=False, separators=(",", ":"))
        now = _utc_iso()
        if next_status == "published":
            published_at = current[11] or now
        else:
            published_at = None
        next_version = current_version + 1
        cursor = conn.execute(
            """UPDATE content_items
                  SET title=?, body=?, image=?, status=?, version=?, updated_at=?, published_at=?,
                      document_json=?, seo_description=?, image_alt=?, slug=?,
                      author_name=?, author_type=?, sources_json=?, tags_json=?
                WHERE id=? AND key=? AND version=?""",
            (title, body, image, next_status, next_version, now, published_at, document_json,
             next_seo_description, next_image_alt, next_slug,
             next_author_name, next_author_type, sources_json, tags_json, item_id, key, current_version),
        )
        if cursor.rowcount != 1:
            raise ContentVersionConflict("محتوا هم‌زمان تغییر کرده است؛ دوباره بارگذاری کنید")
        updated = _select_item(conn, key, item_id)
        _record_version(conn, updated, actor_id=actor_id, reason="updated")
        conn.commit()
        return _row_to_item(updated)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def publish_item(key: str, item_id: int, *, actor_id=None, expected_version: int) -> dict:
    item = get_item(key, item_id)
    if item is None:
        raise ContentNotFound("محتوا یافت نشد")
    return update_item(
        key, item_id, item["title"], item["body"], item.get("image"),
        actor_id=actor_id, expected_version=expected_version, status="published",
        document=item.get("document"),
        seo_description=item.get("seo_description"),
        image_alt=item.get("image_alt"),
        slug=item.get("slug", _FIELD_UNSET),
        author_name=item.get("author_name"),
        author_type=item.get("author_type"),
        sources=item.get("sources"),
        tags=item.get("tags"),
    )


def list_versions(key: str, item_id: int) -> list:
    key = _validate_key(key)
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT version, title, body, image, status, changed_by,
                      change_reason, created_at, document_json, seo_description, image_alt, slug,
                      author_name, author_type, sources_json, tags_json
                 FROM content_versions
                WHERE content_key=? AND content_id=?
                ORDER BY version DESC""",
            (key, int(item_id)),
        ).fetchall()
        return [
            {
                "version": row[0], "title": row[1], "body": row[2], "image": row[3],
                "status": row[4], "changed_by": row[5], "change_reason": row[6],
                "created_at": row[7],
                "document": _decode_document(row[8]),
                "seo_description": row[9],
                "image_alt": row[10],
                "slug": row[11],
                "author_name": row[12],
                "author_type": row[13],
                "sources": _decode_sources(row[14]),
                "tags": _decode_tags(row[15]),
            }
            for row in rows
        ]
    finally:
        conn.close()


def delete_item(key: str, item_id: int) -> bool:
    key = _validate_key(key)
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM content_items WHERE key=? AND id=?", (key, int(item_id)))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def mark_announced(item_id: int) -> bool:
    """Atomically mark a published article as queued for announcement."""
    conn = get_db()
    try:
        cur = conn.execute(
            """UPDATE content_items SET announced_at=?
                 WHERE id=? AND key='articles' AND status='published' AND announced_at IS NULL""",
            (_utc_iso(), int(item_id)),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def migrate_legacy_kv(keys=("articles", "strategies")) -> dict:
    """One-time, idempotent migration from legacy JSON kv; old values remain intact."""
    from signal_bot.site import kv
    out = {}
    conn = get_db()
    try:
        for key in keys:
            if key not in _ALLOWED_KEYS:
                continue
            if kv.kv_get(f"content_migrated:{key}"):
                continue
            raw = kv.kv_get(key)
            if not raw:
                kv.kv_set(f"content_migrated:{key}", "1")
                continue
            try:
                items = json.loads(raw)
                if not isinstance(items, list):
                    raise ValueError("آرایه نیست")
            except (ValueError, TypeError) as error:
                logger.error("ContentMigrateBad: key=%s err=%s — مقدار قدیمی دست‌نخورده ماند", key, error)
                continue
            moved = 0
            for item in reversed(items):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title", "")).strip()
                body = str(item.get("body", "") or item.get("desc", "")).strip()
                if not title or not body:
                    continue
                label = str(item.get("created_at") or "")
                try:
                    wanted = int(item.get("id"))
                except (TypeError, ValueError, OverflowError):
                    wanted = None
                try:
                    conn.execute(
                        """INSERT INTO content_items
                           (id, key, title, body, image, created_at, created_label,
                            status, version, updated_at, published_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 'published', 1, ?, ?)""",
                        (wanted, key, title[:300], body[:60000], item.get("image") or None,
                         _utc_iso(), label, _utc_iso(), _utc_iso()),
                    )
                except sqlite3.IntegrityError:
                    conn.execute(
                        """INSERT INTO content_items
                           (key, title, body, image, created_at, created_label,
                            status, version, updated_at, published_at)
                           VALUES (?, ?, ?, ?, ?, ?, 'published', 1, ?, ?)""",
                        (key, title[:300], body[:60000], item.get("image") or None,
                         _utc_iso(), label, _utc_iso(), _utc_iso()),
                    )
                moved += 1
            _backfill_versions(conn, key)
            conn.commit()
            kv.kv_set(f"content_migrated:{key}", "1")
            out[key] = moved
            logger.info("ContentMigrate: key=%s moved=%s", key, moved)
    finally:
        conn.close()
    return out
