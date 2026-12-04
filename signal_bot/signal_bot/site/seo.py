"""Public, server-rendered academy pages and crawl metadata.

Only published articles are exposed. URLs use stable numeric content IDs so
existing records need no slug migration. Canonical URLs are built from SITE_URL;
production validation already requires this value to be a valid HTTPS origin.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape as xml_escape

from aiohttp import web

from signal_bot.config import settings
from signal_bot.site import content, feature_controls


_MAX_SQLITE_INT = (1 << 63) - 1


def _site_base() -> str:
    raw = str(getattr(settings, "SITE_URL", "") or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if (parsed.scheme not in ("https", "http") or not parsed.netloc
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        return ""
    return raw


def webapp_root_head_tags() -> str:
    """Canonical, WebSite and feed discovery metadata for the app shell."""
    base = _site_base()
    if not base:
        return ""
    canonical = base + "/"
    feed_url = base + "/academy/feed.xml" if _academy_enabled() else None
    feed_tag = (
        f'<link rel="alternate" type="application/atom+xml" title="آکادمی MEMELAND" href="{_escape(feed_url)}">'
        if feed_url else ""
    )
    schema = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "MEMELAND",
        "description": "پلتفرم MEMELAND برای پیگیری سیگنال‌ها، بررسی نتایج و مطالعه محتوای آموزشی.",
        "inLanguage": "fa",
        "url": canonical,
    }
    return (
        f'<link rel="canonical" href="{_escape(canonical)}">' + "\n"
        + f'<meta property="og:url" content="{_escape(canonical)}">' + "\n"
        + feed_tag + "\n"
        + _json_ld_script(schema)
    )


def _academy_enabled() -> bool:
    try:
        return bool(feature_controls.is_enabled("web.nav.academy", "all"))
    except (feature_controls.FeatureControlUnavailable,
            feature_controls.FeatureControlValidationError):
        return False


def _escape(value) -> str:
    return html.escape(str(value or ""), quote=True)


def _article_path(item_id, slug=None) -> str:
    path = f"/academy/articles/{int(item_id)}"
    if slug:
        path += "/" + quote(str(slug), safe="-")
    return path


def _tag_keys(tags) -> set[str]:
    if not isinstance(tags, list):
        return set()
    return {
        key for tag in tags if isinstance(tag, str)
        if (key := content._slugify(tag))
    }


def _related_articles(item: dict, limit: int = 3) -> list[dict]:
    current_id = item.get("id")
    current_tags = _tag_keys(item.get("tags"))
    if not current_tags:
        return []
    matches = []
    for candidate in content.list_items("articles"):
        if candidate.get("id") == current_id:
            continue
        shared = current_tags & _tag_keys(candidate.get("tags"))
        if not shared:
            continue
        # Prefer the highest topical overlap; stable recency/ID break ties.
        updated = _iso_datetime(candidate.get("updated_at")) or ""
        matches.append((len(shared), updated, int(candidate.get("id") or 0), candidate))
    matches.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    return [row[3] for row in matches[:max(0, min(int(limit), 5))]]


def _iso_datetime(value) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat(timespec="seconds")


def _description(item: dict) -> str:
    editorial = re.sub(r"\s+", " ", str(item.get("seo_description") or "")).strip()
    if editorial:
        return editorial[:300]
    plain = re.sub(r"\s+", " ", str(item.get("body") or "")).strip()
    if len(plain) > 160:
        return plain[:157].rstrip() + "…"
    return plain or str(item.get("title") or "مقاله آموزشی در آکادمی مم‌لند")


def _atom_datetime(value) -> str | None:
    normalized = _iso_datetime(value)
    if not normalized:
        return None
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _xml_attr(value) -> str:
    return xml_escape(str(value or ""), {'"': "&quot;", "'": "&apos;"})


def _image_url(value, base: str) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if (parsed.scheme == "https" and parsed.netloc
            and parsed.username is None and parsed.password is None):
        return raw
    if raw.startswith("/static/") and not raw.startswith("//") and ".." not in raw.split("/") and base:
        return base + raw
    return None


def _render_document(item: dict) -> str:
    document = item.get("document")
    blocks = document.get("blocks") if isinstance(document, dict) and document.get("schema_version") == 1 else None
    rendered = []
    if isinstance(blocks, list):
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind in ("paragraph", "quote", "heading"):
                text = _escape(block.get("text", "")).replace("\n", "<br>\n")
                if not text:
                    continue
                if kind == "paragraph":
                    rendered.append(f"<p>{text}</p>")
                elif kind == "quote":
                    rendered.append(f"<blockquote>{text}</blockquote>")
                else:
                    tag = "h3" if block.get("level") == 3 else "h2"
                    rendered.append(f"<{tag}>{text}</{tag}>")
            elif kind == "faq":
                question = _escape(block.get("question", ""))
                answer = _escape(block.get("answer", "")).replace("\n", "<br>\n")
                if question and answer:
                    rendered.append(
                        f'<details class="article-faq"><summary>{question}</summary>'
                        f'<div class="article-faq-answer">{answer}</div></details>'
                    )
            elif kind == "list" and isinstance(block.get("items"), list):
                tag = "ol" if block.get("ordered") is True else "ul"
                items = "".join(f"<li>{_escape(value)}</li>" for value in block["items"])
                if items:
                    rendered.append(f"<{tag}>{items}</{tag}>")
    if rendered:
        return "\n".join(rendered)

    # Legacy plain-text records remain readable and are never interpreted as HTML.
    paragraphs = [part.strip() for part in str(item.get("body") or "").split("\n\n") if part.strip()]
    return "\n".join(
        f"<p>{_escape(paragraph).replace(chr(10), '<br>')}</p>"
        for paragraph in paragraphs
    )


def _json_ld_script(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # Prevent a content string from terminating the script element.
    safe = raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f'<script type="application/ld+json">{safe}</script>'


def _head(*, title: str, description: str, canonical: str | None,
          image: str | None, json_ld: dict | None, image_alt: str | None = None,
          feed_url: str | None = "/academy/feed.xml") -> str:
    canonical_tag = f'<link rel="canonical" href="{_escape(canonical)}">' if canonical else ""
    canonical_og = f'<meta property="og:url" content="{_escape(canonical)}">' if canonical else ""
    feed_tag = (
        f'<link rel="alternate" type="application/atom+xml" title="آکادمی MEMELAND" href="{_escape(feed_url)}">'
        if feed_url else ""
    )
    image_og = (
        f'<meta property="og:image" content="{_escape(image)}">' + "\n"
        + f'<meta property="og:image:alt" content="{_escape(image_alt or title)}">' + "\n"
        + f'<meta name="twitter:image" content="{_escape(image)}">' + "\n"
        + f'<meta name="twitter:image:alt" content="{_escape(image_alt or title)}">'
        if image else ""
    )
    schema = _json_ld_script(json_ld) if json_ld else ""
    return f"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_escape(title)}</title>
<meta name="description" content="{_escape(description)}">
<meta name="robots" content="index,follow,max-image-preview:large">
{canonical_tag}
{feed_tag}
<meta property="og:type" content="article">
<meta property="og:locale" content="fa_IR">
<meta property="og:site_name" content="MEMELAND">
<meta property="og:title" content="{_escape(title)}">
<meta property="og:description" content="{_escape(description)}">
{canonical_og}
{image_og}
<meta name="twitter:card" content="{'summary_large_image' if image else 'summary'}">
<meta name="twitter:title" content="{_escape(title)}">
<meta name="twitter:description" content="{_escape(description)}">
<link rel="stylesheet" href="/static/css/public.css?v=1">
{schema}
</head>"""


def _html_response(body: str, *, cache: str = "public, max-age=300") -> web.Response:
    return web.Response(
        text=body,
        content_type="text/html",
        charset="utf-8",
        headers={
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "index, follow",
            "Content-Language": "fa",
        },
    )


async def handle_academy_index(_request: web.Request) -> web.Response:
    if not _academy_enabled():
        raise web.HTTPNotFound()
    base = _site_base()
    canonical = f"{base}/academy" if base else None
    items = content.list_items("articles")
    cards = []
    list_items = []
    for position, item in enumerate(items, start=1):
        article_path = _article_path(item["id"], item.get("slug"))
        item_url = f"{base}{article_path}" if base else None
        link = f'<a href="{_escape(article_path)}">{_escape(item.get("title"))}</a>'
        cards.append(
            f'<article class="academy-card"><h2>{link}</h2>'
            f'<p>{_escape(_description(item))}</p>'
            f'<a class="read-link" href="{_escape(article_path)}">مطالعه مقاله</a></article>'
        )
        if item_url:
            list_items.append({
                "@type": "ListItem",
                "position": position,
                "url": item_url,
                "name": str(item.get("title") or ""),
            })

    description = "مقالات آموزشی و راهنماهای کاربردی در آکادمی MEMELAND."
    schema = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "آکادمی MEMELAND",
        "description": description,
    }
    if canonical:
        schema["@id"] = canonical
        schema["url"] = canonical
    if list_items:
        schema["mainEntity"] = {"@type": "ItemList", "itemListElement": list_items}
    head = _head(
        title="آکادمی MEMELAND | مقالات آموزشی",
        description=description,
        canonical=canonical,
        image=None,
        json_ld=schema,
    ).replace('property="og:type" content="article"', 'property="og:type" content="website"')
    empty = '<p class="empty-state">هنوز مقاله‌ای منتشر نشده است.</p>'
    body = (
        f"{head}<body><main class=\"public-shell\">"
        f"<header class=\"public-header\"><a href=\"/academy\" class=\"brand\">MEMELAND · آکادمی</a>"
        f"<a href=\"/\">ورود به وب‌اپ</a></header>"
        f"<section class=\"public-intro\"><p class=\"eyebrow\">MEMELAND ACADEMY</p>"
        f"<h1>آکادمی مم‌لند</h1><p>{_escape(description)}</p></section>"
        f"<section class=\"academy-list\" aria-label=\"مقالات منتشرشده\">"
        f"{''.join(cards) if cards else empty}</section>"
        f"<footer class=\"public-footer\"><a href=\"/\">بازگشت به MEMELAND</a></footer>"
        f"</main></body></html>"
    )
    return _html_response(body)


async def handle_article_page(request: web.Request) -> web.Response:
    if not _academy_enabled():
        raise web.HTTPNotFound()
    try:
        article_id = int(request.match_info["item_id"])
    except (KeyError, TypeError, ValueError):
        raise web.HTTPNotFound()
    if article_id <= 0 or article_id > _MAX_SQLITE_INT:
        raise web.HTTPNotFound()
    item = content.get_item("articles", article_id)
    if not item or item.get("status") != "published":
        raise web.HTTPNotFound()

    base = _site_base()
    path = _article_path(article_id, item.get("slug"))
    requested_slug = unquote(request.match_info.get("slug") or "")
    if item.get("slug") and requested_slug != item.get("slug"):
        raise web.HTTPMovedPermanently(location=path)
    canonical = f"{base}{path}" if base else None
    title_text = str(item.get("title") or "مقاله آموزشی")
    page_title = f"{title_text} | آکادمی MEMELAND"
    description = _description(item)
    image = _image_url(item.get("image"), base)
    published = _iso_datetime(item.get("published_at"))
    modified = _iso_datetime(item.get("updated_at"))
    schema = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": title_text,
        "description": description,
        "inLanguage": "fa",
        "articleSection": "آکادمی",
        "publisher": {"@type": "Organization", "name": "MEMELAND"},
    }
    if canonical:
        schema["mainEntityOfPage"] = {"@type": "WebPage", "@id": canonical}
        schema["url"] = canonical
    if published:
        schema["datePublished"] = published
    if modified:
        schema["dateModified"] = modified
    if image:
        schema["image"] = [image]
    author_name = str(item.get("author_name") or "").strip()
    author_type = item.get("author_type") if item.get("author_type") in ("Person", "Organization") else "Organization"
    sources = item.get("sources") if isinstance(item.get("sources"), list) else []
    if author_name:
        schema["author"] = {"@type": author_type, "name": author_name}
    if sources:
        schema["citation"] = [
            {"@type": "CreativeWork", "name": source["label"], "url": source["url"]}
            for source in sources
            if isinstance(source, dict) and isinstance(source.get("label"), str)
            and isinstance(source.get("url"), str) and source["url"].startswith("https://")
        ]
    tags = item.get("tags") if isinstance(item.get("tags"), list) else []
    clean_tags = [tag for tag in tags if isinstance(tag, str) and tag.strip()]
    if clean_tags:
        schema["keywords"] = clean_tags

    head = _head(
        title=page_title,
        description=description,
        canonical=canonical,
        image=image,
        json_ld=schema,
        image_alt=item.get("image_alt") or title_text,
    )
    image_html = (
        f'<figure class="article-cover"><img src="{_escape(image)}" alt="{_escape(item.get("image_alt") or title_text)}" loading="eager"></figure>'
        if image else ""
    )
    published_html = (
        f'<p class="article-date"><time datetime="{_escape(published)}">انتشار: {_escape(published[:10])}</time></p>'
        if published else ""
    )
    author_html = (
        f'<p class="article-author">نویسنده: <span>{_escape(author_name)}</span></p>'
        if author_name else ""
    )
    source_entries = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        label = source.get("label")
        url = source.get("url")
        if not isinstance(label, str) or not isinstance(url, str) or not url.startswith("https://"):
            continue
        source_entries.append(
            f'<li><a href="{_escape(url)}" rel="noopener noreferrer">{_escape(label)}</a></li>'
        )
    sources_html = (
        '<section class="article-sources" aria-labelledby="article-sources-title">'
        '<h2 id="article-sources-title">منابع و مراجع</h2><ol>'
        + "".join(source_entries)
        + '</ol></section>'
        if source_entries else ""
    )
    tags_html = (
        '<ul class="article-tags" aria-label="برچسب‌های موضوعی">'
        + "".join(f'<li><span class="article-tag">{_escape(tag)}</span></li>' for tag in clean_tags)
        + '</ul>'
        if clean_tags else ""
    )
    related_items = _related_articles(item)
    related_entries = []
    for related in related_items:
        try:
            related_id = int(related["id"])
        except (KeyError, TypeError, ValueError):
            continue
        related_path = _article_path(related_id, related.get("slug"))
        related_entries.append(
            f'<li class="related-article"><a href="{_escape(related_path)}">{_escape(related.get("title"))}</a>'
            f'<p>{_escape(_description(related))}</p></li>'
        )
    related_html = (
        '<section class="related-articles" aria-labelledby="related-articles-title">'
        '<h2 id="related-articles-title">مطالب مرتبط</h2><ul>'
        + "".join(related_entries)
        + '</ul></section>'
        if related_entries else ""
    )
    article_html = _render_document(item)
    body = (
        f"{head}<body><main class=\"public-shell\">"
        f"<header class=\"public-header\"><a href=\"/academy\" class=\"brand\">MEMELAND · آکادمی</a>"
        f"<a href=\"/\">ورود به وب‌اپ</a></header>"
        f"<article class=\"public-article\"><nav aria-label=\"مسیر صفحه\"><a href=\"/academy\">آکادمی</a>"
        f"<span aria-hidden=\"true\"> / </span><span>{_escape(title_text)}</span></nav>"
        f"<header class=\"article-heading\"><h1>{_escape(title_text)}</h1>{published_html}{author_html}</header>"
        f"{image_html}{tags_html}<div class=\"article-content\">{article_html}</div>{sources_html}{related_html}</article>"
        f"<footer class=\"public-footer\"><a href=\"/academy\">مقالات بیشتر</a> · "
        f"<a href=\"/\">بازگشت به MEMELAND</a></footer></main></body></html>"
    )
    return _html_response(body)


async def handle_atom_feed(_request: web.Request) -> web.Response:
    """Atom 1.0 feed of published academy articles only."""
    if not _academy_enabled():
        raise web.HTTPNotFound()

    base = _site_base()
    feed_url = f"{base}/academy/feed.xml" if base else None
    feed_id = feed_url or "urn:memeland:feed:academy"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    items = content.list_items("articles")
    entries = []
    for item in items:
        try:
            item_id = int(item["id"])
        except (KeyError, TypeError, ValueError):
            continue
        path = _article_path(item_id, item.get("slug"))
        article_url = f"{base}{path}" if base else None
        updated = (
            _atom_datetime(item.get("updated_at"))
            or _atom_datetime(item.get("published_at"))
            or _atom_datetime(item.get("created_at"))
            or now
        )
        published = _atom_datetime(item.get("published_at"))
        title = str(item.get("title") or "مقاله آموزشی")
        parts = [
            "<entry>",
            f"<id>{xml_escape(article_url or f'urn:memeland:article:{item_id}')}</id>",
            f"<title type=\"text\">{xml_escape(title)}</title>",
            f"<updated>{xml_escape(updated)}</updated>",
        ]
        if article_url:
            parts.append(
                f'<link rel="alternate" type="text/html" href="{_xml_attr(article_url)}"/>'
            )
        if published:
            parts.append(f"<published>{xml_escape(published)}</published>")
        parts.append(f"<summary type=\"text\">{xml_escape(_description(item))}</summary>")
        for tag in item.get("tags", []) if isinstance(item.get("tags"), list) else []:
            if isinstance(tag, str) and tag.strip():
                parts.append(f'<category term="{_xml_attr(tag)}"/>')

        author_name = str(item.get("author_name") or "").strip()
        if author_name:
            parts.append(f"<author><name>{xml_escape(author_name)}</name></author>")

        content_html = _render_document(item)
        sources = item.get("sources") if isinstance(item.get("sources"), list) else []
        source_rows = []
        for source in sources:
            if not isinstance(source, dict):
                continue
            label, url = source.get("label"), source.get("url")
            if not isinstance(label, str) or not isinstance(url, str) or not url.startswith("https://"):
                continue
            source_rows.append(
                f'<li><a href="{_escape(url)}" rel="noopener noreferrer">{_escape(label)}</a></li>'
            )
        if source_rows:
            content_html += (
                '<section><h2>منابع و مراجع</h2><ol>'
                + "".join(source_rows)
                + "</ol></section>"
            )
        parts.append(f'<content type="html">{xml_escape(content_html)}</content>')
        parts.append("</entry>")
        entries.append((updated, "".join(parts)))

    entries.sort(key=lambda pair: pair[0], reverse=True)
    feed_updated = max((updated for updated, _ in entries), default=now)
    feed_parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="fa">',
        f"<id>{xml_escape(feed_id)}</id>",
        "<title>آکادمی MEMELAND</title>",
        "<subtitle>مقالات آموزشی و راهنماهای کاربردی در آکادمی مم‌لند</subtitle>",
        f"<updated>{xml_escape(feed_updated)}</updated>",
    ]
    if feed_url:
        feed_parts.extend([
            f'<link rel="self" type="application/atom+xml" href="{_xml_attr(feed_url)}"/>',
            f'<link rel="alternate" type="text/html" href="{_xml_attr(base + "/academy")}"/>',
        ])
    feed_parts.extend(entry for _, entry in entries)
    feed_parts.append("</feed>")
    xml = "".join(feed_parts)
    return web.Response(
        text=xml,
        content_type="application/atom+xml",
        charset="utf-8",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Language": "fa",
        },
    )


async def handle_robots(_request: web.Request) -> web.Response:
    base = _site_base()
    lines = [
        "User-agent: *",
        "Disallow: /site/",
        "Disallow: /webapp-auth",
        "Disallow: /healthz",
        "Allow: /academy",
        "Allow: /static/",
    ]
    if base:
        lines.append(f"Sitemap: {base}/sitemap.xml")
    return web.Response(
        text="\n".join(lines) + "\n",
        content_type="text/plain",
        charset="utf-8",
        headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


async def handle_sitemap(request: web.Request) -> web.Response:
    base = _site_base()
    if not base:
        # Never derive canonical hosts from an untrusted request Host header.
        # An empty sitemap is safer than a 5xx response or fabricated URLs in
        # development/test environments where SITE_URL is intentionally blank.
        empty_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>'
        )
        return web.Response(
            text=empty_xml,
            status=200,
            content_type="application/xml",
            charset="utf-8",
            headers={
                "Cache-Control": "no-store",
                "X-Robots-Tag": "noindex",
                "X-Content-Type-Options": "nosniff",
            },
        )

    urls = []
    if _academy_enabled():
        urls.append((f"{base}/academy", None))
        for item in content.list_items("articles"):
            try:
                item_id = int(item["id"])
            except (KeyError, TypeError, ValueError):
                continue
            lastmod = _iso_datetime(item.get("updated_at"))
            urls.append((f"{base}{_article_path(item_id, item.get('slug'))}", lastmod))

    entries = []
    for loc, lastmod in urls:
        lastmod_xml = f"<lastmod>{xml_escape(lastmod)}</lastmod>" if lastmod else ""
        entries.append(f"<url><loc>{xml_escape(loc)}</loc>{lastmod_xml}</url>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(entries)
        + "</urlset>"
    )
    return web.Response(
        text=xml,
        content_type="application/xml",
        charset="utf-8",
        headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


def register(app: web.Application) -> None:
    app.router.add_get("/robots.txt", handle_robots)
    app.router.add_get("/sitemap.xml", handle_sitemap)
    app.router.add_get("/academy/feed.xml", handle_atom_feed)
    app.router.add_get("/academy", handle_academy_index)
    app.router.add_get(r"/academy/articles/{item_id:\d+}/{slug}", handle_article_page)
    app.router.add_get(r"/academy/articles/{item_id:\d+}", handle_article_page)
