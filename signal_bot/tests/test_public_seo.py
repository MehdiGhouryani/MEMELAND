#!/usr/bin/env python3
"""Public academy HTML, robots/sitemap, draft exclusion, and XSS tests."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

TMP = tempfile.TemporaryDirectory(prefix="memeland-public-seo-")
ADMIN_ID = 993000099
os.environ.setdefault("BOT_TOKEN", "123456:PUBLIC-SEO-TEST")
os.environ["ADMIN_IDS"] = str(ADMIN_ID)
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["NOTIFY_DB_FILE"] = str(Path(TMP.name) / "notify.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signal_bot.config import settings
from signal_bot.site import content, db as site_db, routes


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


async def main_async() -> None:
    site_db.init_db()
    content.init_table()
    article = content.add_item(
        "articles",
        "راهنمای مدیریت ریسک",
        "",
        image="https://cdn.example.test/articles/risk-cover.webp",
        seo_description="راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت.",
        image_alt="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر",
        slug="old-article-slug",
        author_name="تیم مم‌لند <script>alert('author')</script>",
        author_type="Organization",
        sources=[
            {"label": "راهنمای معتبر ریسک", "url": "https://example.org/risk"},
            {"label": "مقاله مرجع <img src=x onerror=alert(1)>", "url": "https://research.example.net/report"},
        ],
        document={
            "schema_version": 1,
            "blocks": [
                {"type": "heading", "level": 2, "text": "اصل اول"},
                {"type": "paragraph", "text": "متن امن <script>alert('x')</script>"},
                {"type": "quote", "text": "اول از سرمایه محافظت کن"},
                {"type": "list", "ordered": False, "items": ["حد ضرر مشخص", "اندازه موقعیت محدود"]},
                {"type": "faq", "question": "آیا تعیین حد ضرر ضروری است؟",
                 "answer": "بله؛ ریسک معامله باید قبل از ورود مشخص باشد <script>alert('faq')</script>."},
            ],
        },
    )
    article = content.update_item(
        "articles", article["id"], article["title"], article["body"], article["image"],
        expected_version=1, document=article["document"],
        seo_description=article["seo_description"], image_alt=article["image_alt"],
        slug="new-article-slug",
    )
    draft = content.add_item(
        "articles", "مقاله محرمانه", "این متن نباید عمومی شود", status="draft"
    )

    app = web.Application()
    routes.register(app)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        with (
            patch.object(settings, "SITE_URL", "https://www.memeland.example"),
            patch("signal_bot.site.seo.feature_controls.is_enabled", return_value=True),
        ):
            root = await client.get("/")
            root_html = await root.text()
            check("app shell has a descriptive title and Persian description",
                  "MEMELAND Hub | سیگنال‌ها و آکادمی" in root_html
                  and 'name="description"' in root_html)
            check("app shell injects canonical URL and WebSite JSON-LD from SITE_URL",
                  '<link rel="canonical" href="https://www.memeland.example/">' in root_html
                  and '"@type":"WebSite"' in root_html
                  and "<!-- SEO_HEAD_TAGS -->" not in root_html)

            academy = await client.get("/academy")
            academy_html = await academy.text()
            check("academy listing returns indexable server-rendered HTML",
                  academy.status == 200 and '<html lang="fa" dir="rtl">' in academy_html)
            article_path = f"/academy/articles/{article['id']}/{quote(article['slug'], safe='-')}"
            check("academy listing exposes the readable canonical article URL",
                  f'href="{article_path}"' in academy_html)
            check("academy listing has a canonical URL",
                  '<link rel="canonical" href="https://www.memeland.example/academy">' in academy_html)
            check("academy page has CollectionPage structured data",
                  '"@type":"CollectionPage"' in academy_html)

            page = await client.get(article_path)
            page_html = await page.text()
            legacy_page = await client.get(
                f"/academy/articles/{article['id']}", allow_redirects=False
            )
            previous_slug = await client.get(
                f"/academy/articles/{article['id']}/old-article-slug", allow_redirects=False
            )
            check("published article is available at its readable URL",
                  page.status == 200 and f'<h1>{article["title"]}</h1>' in page_html)
            check("legacy numeric article URLs permanently redirect to the readable URL",
                  legacy_page.status == 301 and legacy_page.headers.get("Location") == article_path)
            check("an old slug permanently redirects to the current canonical slug",
                  previous_slug.status == 301 and previous_slug.headers.get("Location") == article_path)
            check("article contains canonical, Open Graph and Twitter metadata",
                  f'https://www.memeland.example{article_path}' in page_html
                  and 'property="og:title"' in page_html
                  and 'name="twitter:card"' in page_html)
            check("custom SEO description is used instead of body excerpt",
                  'name="description" content="راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت."' in page_html
                  and '"description":"راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت."' in page_html)
            check("custom image ALT is used in social metadata and visible image",
                  'property="og:image:alt" content="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html
                  and 'name="twitter:image:alt" content="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html
                  and 'alt="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html)
            check("article JSON-LD contains BlogPosting and publication dates",
                  '"@type":"BlogPosting"' in page_html
                  and '"datePublished":' in page_html
                  and '"dateModified":' in page_html)
            check("structured article blocks render as semantic HTML",
                  "<h2>اصل اول</h2>" in page_html
                  and "<blockquote>" in page_html
                  and "<ul>" in page_html)
            check("FAQ is visible as native disclosure content and safely escaped",
                  '<details class="article-faq">' in page_html
                  and "<summary>آیا تعیین حد ضرر ضروری است؟</summary>" in page_html
                  and "بله؛ ریسک معامله باید قبل از ورود مشخص باشد &lt;script&gt;" in page_html
                  and "<script>alert('faq')</script>" not in page_html)
            check("editorial FAQ does not emit FAQPage structured data",
                  '"@type":"FAQPage"' not in page_html and "FAQPage" not in page_html)
            check("article body text is escaped and cannot inject a script element",
                  "&lt;script&gt;" in page_html and "<script>alert('x')</script>" not in page_html)
            check("admin-provided author is visible and represented in BlogPosting schema",
                  'نویسنده: <span>تیم مم‌لند &lt;script&gt;alert(&#x27;author&#x27;)&lt;/script&gt;</span>' in page_html
                  and '"author":{"@type":"Organization","name":' in page_html
                  and r'\u003cscript\u003e' in page_html)
            check("HTTPS sources are visible and safely escaped in HTML and JSON-LD",
                  'href="https://example.org/risk"' in page_html
                  and 'راهنمای معتبر ریسک' in page_html
                  and 'مقاله مرجع &lt;img' in page_html
                  and '"citation":[' in page_html
                  and '"url":"https://research.example.net/report"' in page_html
                  and '<img src=x onerror=alert(1)>' not in page_html)
            check("article uses only an HTTPS image URL in social metadata",
                  'content="https://cdn.example.test/articles/risk-cover.webp"' in page_html)

            hidden_draft = await client.get(
                f"/academy/articles/{draft['id']}/{quote(draft['slug'], safe='-')}"
            )
            check("draft article returns HTTP 404", hidden_draft.status == 404)
            oversized_id = await client.get("/academy/articles/9223372036854775808")
            check("article IDs outside SQLite integer range return 404",
                  oversized_id.status == 404)

            sitemap = await client.get("/sitemap.xml")
            sitemap_xml = await sitemap.text()
            check("sitemap returns XML with absolute canonical URLs",
                  sitemap.status == 200 and "https://www.memeland.example/academy" in sitemap_xml)
            check("sitemap includes only the encoded canonical article URL",
                  f"https://www.memeland.example{article_path}" in sitemap_xml
                  and f"/academy/articles/{article['id']}</loc>" not in sitemap_xml
                  and f"/academy/articles/{draft['id']}" not in sitemap_xml)

            robots = await client.get("/robots.txt")
            robots_text = await robots.text()
            check("robots.txt disallows API surfaces and points to sitemap",
                  robots.status == 200 and "Disallow: /site/" in robots_text
                  and "Sitemap: https://www.memeland.example/sitemap.xml" in robots_text)

        with patch.object(settings, "SITE_URL", ""):
            no_host_sitemap = await client.get("/sitemap.xml")
            no_host_xml = await no_host_sitemap.text()
            check("sitemap stays healthy but emits no URLs when SITE_URL is absent",
                  no_host_sitemap.status == 200 and "<urlset" in no_host_xml
                  and "<loc>" not in no_host_xml
                  and no_host_sitemap.headers.get("X-Robots-Tag") == "noindex")

        with patch("signal_bot.site.seo.feature_controls.is_enabled", return_value=False):
            disabled_page = await client.get(article_path)
            disabled_sitemap = await client.get("/sitemap.xml")
            disabled_listing = await client.get("/academy")
            sitemap_xml = await disabled_sitemap.text()
            check("disabled academy feature hides public article and listing",
                  disabled_page.status == 404 and disabled_listing.status == 404)
            check("disabled academy does not publish academy URLs in sitemap",
                  disabled_sitemap.status == 200 and "/academy" not in sitemap_xml)
    finally:
        await client.close()
        TMP.cleanup()


if __name__ == "__main__":
    asyncio.run(main_async())
