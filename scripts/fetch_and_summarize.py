#!/usr/bin/env python3
"""Twice-daily Government Job & Recruitment Tracker + Gemini Bengali Summarizer.

Reads target sites and prompt rules from config.json, fetches newly posted jobs
(with optional Playwright fallback for JS-only sites), deduplicates against
docs/data/seen_urls.json, summarizes new items into structured Bengali JSON via
the current google-genai SDK Interactions API, updates docs/data/summaries.json
and docs/data/status.json, and optionally sends ONE calm, normal-priority
notification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from zoneinfo import ZoneInfo

try:
    import requests
except ImportError:  # pragma: no cover - optional for offline unit tests
    requests = None  # type: ignore[assignment]

try:
    from bs4 import BeautifulSoup, Tag
except ImportError:  # pragma: no cover - optional for offline unit tests
    BeautifulSoup = None  # type: ignore[assignment]
    Tag = Any  # type: ignore[misc,assignment]

try:
    import trafilatura
except ImportError:  # pragma: no cover - optional fallback
    trafilatura = None  # type: ignore[assignment]

try:
    from pydantic import BaseModel, Field
except ImportError:  # pragma: no cover - optional for offline unit tests
    BaseModel = None  # type: ignore[assignment]
    Field = None  # type: ignore[assignment]


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config.json"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "docs" / "data"

IST_FALLBACK = timezone(timedelta(hours=5, minutes=30))
MAX_DETAIL_CHARS = 5500
MAX_SEEN_ENTRIES = 5000
SEEN_RETENTION_DAYS = 120
REQUEST_TIMEOUT = (10, 25)
DETAIL_TIMEOUT = (8, 18)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-IN,en;q=0.9,bn;q=0.8,hi;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Upgrade-Insecure-Requests": "1",
}

TRACKING_QUERY_PARAMS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
    "igshid",
}

NOISE_WORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "for",
    "of",
    "in",
    "on",
    "at",
    "to",
    "by",
    "with",
    "from",
    "recruitment",
    "vacancy",
    "vacancies",
    "job",
    "jobs",
    "govt",
    "government",
    "sarkari",
    "naukri",
    "result",
    "apply",
    "online",
    "offline",
    "form",
    "notification",
    "notice",
    "advt",
    "out",
    "latest",
    "new",
    "post",
    "posts",
    "limited",
    "ltd",
    "details",
    "view",
    "get",
    "more",
    "read",
    "click",
    "here",
    "pdf",
    "last",
    "date",
    "2024",
    "2025",
    "2026",
    "2027",
    "2028",
    "2029",
    "2030",
}

JOB_KEYWORDS = (
    "recruit",
    "vacancy",
    "vacancies",
    "bharti",
    "apprentice",
    "technician",
    "operator",
    "fitter",
    "electrician",
    "assistant",
    "clerk",
    "constable",
    "engineer",
    "officer",
    "notification",
    "apply online",
    "posts",
    "diploma",
    "iti",
    "ssc",
    "rrb",
    "upsc",
    "psc",
    "ibps",
    "mts",
    "group d",
    "driver",
    "nurse",
    "teacher",
    "walk-in",
    "walk in",
)

BAD_LINK_PATTERNS = re.compile(
    r"/(?:category|tag|tags|author|page|wp-login|wp-admin|wp-content|feed|comments|contact|about|privacy|terms|disclaimer|sitemap|search|login|register|signup|account)(?:/|$|\?)",
    re.I,
)

BAD_ANCHOR_TEXTS = {
    "home",
    "read more",
    "more",
    "view details",
    "get details",
    "click here",
    "apply now",
    "next",
    "previous",
    "privacy policy",
    "terms of service",
    "terms & conditions",
    "contact us",
    "about us",
    "disclaimer",
    "sitemap",
    "telegram",
    "whatsapp",
    "youtube",
    "facebook",
    "instagram",
    "twitter",
    "share",
}

logger = logging.getLogger("govt_job_tracker")


@dataclass
class RawJobItem:
    source_id: str
    source_name: str
    tag: str
    title: str
    url: str
    organization: str = ""
    qualification: str = ""
    vacancies: str = ""
    last_date: str = ""
    location: str = ""
    age_limit: str = ""
    salary: str = ""
    posted_date: str = ""
    excerpt: str = ""
    detail_text: str = ""
    extra_fields: dict[str, str] = field(default_factory=dict)

    def combined_text(self) -> str:
        parts: list[str] = [f"Title: {self.title}"]
        if self.organization:
            parts.append(f"Organization: {self.organization}")
        if self.qualification:
            parts.append(f"Qualification: {self.qualification}")
        if self.vacancies:
            parts.append(f"Vacancies: {self.vacancies}")
        if self.last_date:
            parts.append(f"Last Date: {self.last_date}")
        if self.location:
            parts.append(f"Location: {self.location}")
        if self.age_limit:
            parts.append(f"Age Limit: {self.age_limit}")
        if self.salary:
            parts.append(f"Salary: {self.salary}")
        if self.posted_date:
            parts.append(f"Posted Date: {self.posted_date}")
        for k, v in self.extra_fields.items():
            if v:
                parts.append(f"{k}: {v}")
        if self.excerpt:
            parts.append(f"Summary Excerpt: {self.excerpt}")
        if self.detail_text:
            parts.append(f"Full Notice Text:\n{self.detail_text}")
        text = "\n".join(parts)
        return text[: MAX_DETAIL_CHARS + 1200]


def get_tz(name: str = "Asia/Kolkata") -> timezone | ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        if name == "Asia/Kolkata":
            return IST_FALLBACK
        return timezone.utc


def format_ist(dt: datetime, tz_name: str = "Asia/Kolkata") -> str:
    local_dt = dt.astimezone(get_tz(tz_name))
    suffix = "IST" if tz_name == "Asia/Kolkata" else local_dt.tzname() or ""
    return f"{local_dt.strftime('%Y-%m-%d %H:%M')} {suffix}".strip()


def detect_session(now_local: datetime, override: str | None = None) -> Literal["Morning", "Afternoon"]:
    if override in ("Morning", "Afternoon"):
        return override
    # Cron runs at ~08:30 IST (Morning) and ~17:30 IST (Afternoon); split at 13:00 IST.
    return "Morning" if now_local.hour < 13 else "Afternoon"


def is_safe_http_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def canonicalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if (scheme == "http" and netloc.endswith(":80")) or (
        scheme == "https" and netloc.endswith(":443")
    ):
        netloc = netloc.rsplit(":", 1)[0]

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path[:-1]

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_PARAMS
    ]
    filtered_query.sort()
    query = urlencode(filtered_query)
    return urlunparse((scheme, netloc, path, "", query, ""))


def normalize_tokens(text: str) -> list[str]:
    if not text:
        return []
    # Preserve ASCII alphanumerics plus Devanagari and Bengali Unicode letters/digits.
    cleaned = re.sub(r"[^\w\u0900-\u097F\u0980-\u09FF]+", " ", text.lower())
    tokens: list[str] = []
    seen_tok: set[str] = set()
    for tok in cleaned.split():
        if len(tok) <= 1 or tok in NOISE_WORDS:
            continue
        if tok not in seen_tok:
            seen_tok.add(tok)
            tokens.append(tok)
    return tokens


def build_title_org_key(title: str, organization: str = "") -> str:
    combined = f"{organization} {title}".strip()
    tokens = normalize_tokens(combined)
    # Require >= 3 meaningful tokens to avoid colliding vague titles.
    if len(tokens) < 3:
        return ""
    # Sort tokens so minor word-order differences match across sources.
    return "|".join(sorted(tokens)[:12])


def make_job_id(canonical_url: str, fallback_key: str = "") -> str:
    seed = canonical_url or fallback_key
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logger.warning("Failed to read %s (%s); using default.", path, exc)
        return default


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, path)


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("sites"), list):
        raise ValueError("config.json must be a JSON object with a 'sites' array.")
    return cfg


def collect_active_tags(sites: list[dict[str, Any]]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for site in sites:
        if not isinstance(site, dict) or not site.get("enabled", True):
            continue
        tag = clean_text(str(site.get("tag", "")))
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tags


def derive_dashboard_url(config: dict[str, Any]) -> str:
    explicit = clean_text(str(config.get("dashboard_url", "")))
    if explicit and is_safe_http_url(explicit):
        return explicit if explicit.endswith("/") else explicit + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if repo and "/" in repo:
        owner, name = repo.split("/", 1)
        owner_l = owner.lower()
        if name.lower() == f"{owner_l}.github.io":
            return f"https://{owner_l}.github.io/"
        return f"https://{owner_l}.github.io/{name}/"
    return ""


def make_http_session() -> Any:
    if requests is None:
        raise RuntimeError("The 'requests' library is required for HTTP scraping.")
    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    return session


def fetch_url(
    session: Any,
    url: str,
    timeout: tuple[int, int] = REQUEST_TIMEOUT,
    retries: int = 2,
) -> tuple[str, str]:
    """Fetch HTML/XML with browser headers and transient retry backoff.

    Returns (response_text, final_url).
    """
    if not is_safe_http_url(url):
        raise ValueError(f"Unsupported URL scheme: {url}")

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=timeout, allow_redirects=True)
            if resp.status_code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text, resp.url
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def needs_playwright_fallback(html: str) -> bool:
    if not html or len(html.strip()) < 300:
        return True
    soup = make_soup(html)
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text_len = len(clean_text(soup.get_text(" ")))
    lower_html = html.lower()
    has_spa_root = any(
        marker in lower_html
        for marker in ('id="root"', 'id="__next"', 'id="app"', 'id="__nuxt"')
    )
    has_js_notice = (
        "enable javascript" in lower_html
        or "javascript is required" in lower_html
        or "please turn on javascript" in lower_html
    )
    return (text_len < 220 and (has_spa_root or has_js_notice)) or text_len < 80


def fetch_with_playwright(url: str, timeout_ms: int = 30000) -> tuple[str, str]:
    """Optional headless Chromium fetch for JS-rendered websites."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed in this environment. "
            "Set \"use_playwright\": true in config.json so GitHub Actions installs it."
        ) from exc

    if not is_safe_http_url(url):
        raise ValueError(f"Unsupported URL scheme: {url}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = None
        try:
            context = browser.new_context(
                user_agent=BROWSER_HEADERS["User-Agent"],
                locale="en-IN",
                viewport={"width": 1280, "height": 800},
            )
            page = context.new_page()

            def _route_filter(route: Any) -> None:
                if route.request.resource_type in ("image", "media", "font"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", _route_filter)
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(1200)
            return page.content(), page.url
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            try:
                browser.close()
            except Exception:
                pass


def make_soup(html: str) -> Any:
    if BeautifulSoup is None:
        raise RuntimeError("beautifulsoup4 is required for HTML parsing.")
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def _extract_table_as_text(container: Any) -> str:
    lines: list[str] = []
    for table in container.find_all("table"):
        for tr in table.find_all("tr"):
            cells = [clean_text(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
            cells = [c for c in cells if c]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def extract_detail_text(html: str, url: str = "") -> str:
    """Extract clean article + table text from a job detail page."""
    if not html:
        return ""
    body_text = ""
    if trafilatura is not None:
        try:
            extracted = trafilatura.extract(
                html,
                url=url or None,
                include_tables=True,
                include_comments=False,
                favor_precision=False,
                no_fallback=False,
            )
            if extracted:
                body_text = extracted.strip()
        except Exception:
            body_text = ""

    if len(body_text) < 250 and BeautifulSoup is not None:
        soup = make_soup(html)
        for bad in soup(
            [
                "script",
                "style",
                "noscript",
                "svg",
                "iframe",
                "nav",
                "footer",
                "header",
                "aside",
                "form",
            ]
        ):
            bad.decompose()
        for sel in (
            ".entry-content",
            ".cm-entry-summary",
            ".post-content",
            ".article-body",
            "article",
            "main",
        ):
            node = soup.select_one(sel)
            if node is not None:
                text = clean_text(node.get_text("\n"))
                table_text = _extract_table_as_text(node)
                candidate = f"{text}\n{table_text}".strip() if table_text else text
                if len(candidate) > len(body_text):
                    body_text = candidate
                if len(body_text) >= 400:
                    break
        if len(body_text) < 200 and soup.body is not None:
            body_text = clean_text(soup.body.get_text(" "))

    # Collapse excessive blank lines while preserving table readability.
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in body_text.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)[:MAX_DETAIL_CHARS]


def _strip_xml_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_feed_xml(
    xml_text: str,
    site: dict[str, Any],
    base_url: str,
    max_items: int,
) -> list[RawJobItem]:
    """Parse RSS 2.0 or Atom XML into RawJobItem objects."""
    if not xml_text or "<" not in xml_text:
        return []
    stripped = xml_text.lstrip("\ufeff \t\r\n")
    try:
        root = ET.fromstring(stripped)
    except ET.ParseError:
        return []

    root_name = _strip_xml_ns(root.tag)
    items: list[RawJobItem] = []

    if root_name == "rss" or root_name == "rdf":
        nodes = [el for el in root.iter() if _strip_xml_ns(el.tag) == "item"]
    elif root_name == "feed":
        nodes = [el for el in root.iter() if _strip_xml_ns(el.tag) == "entry"]
    else:
        return []

    for node in nodes:
        title = ""
        link = ""
        pub_date = ""
        excerpt = ""
        content_encoded = ""

        for child in list(node):
            cname = _strip_xml_ns(child.tag)
            ctext = (child.text or "").strip()
            if cname == "title" and not title:
                title = clean_text(ctext)
            elif cname == "link":
                href = child.attrib.get("href", "").strip()
                rel = child.attrib.get("rel", "alternate").lower()
                if href and (not link or rel == "alternate"):
                    link = href
                elif ctext and not link:
                    link = ctext
            elif cname in ("pubdate", "published", "updated") and not pub_date:
                pub_date = clean_text(ctext)
            elif cname in ("description", "summary") and not excerpt:
                excerpt = ctext
            elif cname in ("encoded", "content") and not content_encoded:
                content_encoded = ctext

        if not title or not link:
            continue
        abs_url = urljoin(base_url, link)
        if not is_safe_http_url(abs_url):
            continue

        # Strip HTML tags inside RSS descriptions/content cleanly.
        if BeautifulSoup is not None:
            excerpt_clean = clean_text(make_soup(excerpt).get_text(" ")) if excerpt else ""
            content_clean = extract_detail_text(content_encoded, abs_url) if content_encoded else ""
        else:
            excerpt_clean = clean_text(re.sub(r"<[^>]+>", " ", excerpt))
            content_clean = clean_text(re.sub(r"<[^>]+>", " ", content_encoded))[:MAX_DETAIL_CHARS]

        items.append(
            RawJobItem(
                source_id=str(site["id"]),
                source_name=str(site["name"]),
                tag=str(site["tag"]),
                title=title,
                url=abs_url,
                posted_date=pub_date[:32],
                excerpt=excerpt_clean[:600],
                detail_text=content_clean if len(content_clean) > 250 else "",
            )
        )
        if len(items) >= max_items:
            break

    return items


def discover_feed_urls(html: str, base_url: str) -> list[str]:
    candidates: list[str] = []
    if BeautifulSoup is not None and html:
        soup = make_soup(html)
        for link in soup.find_all("link", rel=True, href=True):
            rels = [r.lower() for r in (link.get("rel") or [])]
            ltype = str(link.get("type", "")).lower()
            if "alternate" in rels and (
                "rss" in ltype or "atom" in ltype or "xml" in ltype
            ):
                href = urljoin(base_url, str(link["href"]))
                if is_safe_http_url(href) and href not in candidates:
                    candidates.append(href)

    parsed = urlparse(base_url)
    path = parsed.path.rstrip("/")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    for suffix in (
        f"{path}/feed/" if path else "",
        f"{origin}/feed/",
        f"{origin}/rss.xml",
        f"{origin}/atom.xml",
        f"{origin}/feed.xml",
    ):
        if suffix and is_safe_http_url(suffix) and suffix not in candidates:
            candidates.append(suffix)
    return candidates[:6]


def parse_wordpress_list(
    html: str,
    site: dict[str, Any],
    base_url: str,
    max_items: int,
) -> list[RawJobItem]:
    """Parse WordPress category/archive pages such as anilsiriti.in."""
    soup = make_soup(html)
    containers = soup.find_all("article")
    if not containers:
        containers = soup.select(".post, .hentry, .entry, .blog-post")

    items: list[RawJobItem] = []
    seen_local: set[str] = set()

    for art in containers:
        anchor = None
        for sel in (
            "h1 a[href]",
            "h2 a[href]",
            "h3 a[href]",
            "h4 a[href]",
            ".entry-title a[href]",
            ".cm-entry-title a[href]",
            ".post-title a[href]",
        ):
            anchor = art.select_one(sel)
            if anchor is not None:
                break
        if anchor is None:
            for a in art.find_all("a", href=True):
                href_cand = urljoin(base_url, str(a["href"]))
                text_cand = clean_text(a.get_text(" "))
                if (
                    len(text_cand) >= 12
                    and not BAD_LINK_PATTERNS.search(href_cand)
                    and text_cand.lower() not in BAD_ANCHOR_TEXTS
                ):
                    anchor = a
                    break
        if anchor is None:
            continue

        title = clean_text(anchor.get("title") or anchor.get_text(" "))
        if not title:
            title = clean_text(anchor.get_text(" "))
        href = urljoin(base_url, str(anchor.get("href", "")))
        canon = canonicalize_url(href)
        if not title or not canon or canon in seen_local:
            continue
        if BAD_LINK_PATTERNS.search(href):
            continue

        posted_date = ""
        time_el = art.find("time")
        if time_el is not None:
            posted_date = clean_text(time_el.get("datetime") or time_el.get_text(" "))
        if not posted_date:
            date_el = art.select_one(".entry-date, .published, .post-date, .cm-post-date")
            if date_el is not None:
                posted_date = clean_text(date_el.get_text(" "))

        excerpt = ""
        exc_el = art.select_one(
            ".cm-entry-summary p, .entry-summary p, .entry-content p, .post-excerpt, p"
        )
        if exc_el is not None:
            excerpt = clean_text(exc_el.get_text(" "))[:500]

        seen_local.add(canon)
        items.append(
            RawJobItem(
                source_id=str(site["id"]),
                source_name=str(site["name"]),
                tag=str(site["tag"]),
                title=title,
                url=href,
                posted_date=posted_date[:32],
                excerpt=excerpt,
            )
        )
        if len(items) >= max_items:
            break

    return items


TABLE_HEADER_KEYWORDS = {
    "post": ("post name", "post", "title", "recruitment", "vacancy name", "job title", "role", "name of post"),
    "org": ("company", "organization", "organisation", "department", "board", "agency", "employer", "org"),
    "qual": ("qualification", "eligibility", "education", "degree"),
    "vac": ("no. of vacancy", "vacancy", "vacancies", "total post", "posts"),
    "last_date": ("last date", "closing date", "deadline", "end date", "apply before"),
    "posted_date": ("post date", "posted", "publish", "date"),
    "location": ("location", "state", "place", "city"),
    "age": ("age limit", "age"),
    "salary": ("salary", "pay scale", "stipend", "pay"),
    "more": ("more information", "details", "apply", "link", "info", "action"),
}

TABLE_CLASS_MAP = {
    "c-pdate": "posted_date",
    "c-comp": "org",
    "c-post": "post",
    "c-tags": "location",
    "c-qual": "qual",
    "c-age": "age",
    "c-sal": "salary",
    "c-vac": "vac",
    "c-last": "last_date",
    "c-more": "more",
}


def _score_job_table(table: Any) -> int:
    rows = table.find_all("tr")
    if len(rows) < 2:
        return 0
    header_cells = rows[0].find_all(["th", "td"])
    if len(header_cells) < 2:
        return 0
    header_text = " | ".join(clean_text(c.get_text(" ")).lower() for c in header_cells)
    score = 0
    for field_name, kws in TABLE_HEADER_KEYWORDS.items():
        if any(kw in header_text for kw in kws):
            score += 2 if field_name in ("post", "org", "last_date", "qual") else 1
    if score < 4:
        return 0
    return score * 10 + min(len(rows), 50)


def _map_table_columns(header_row: Any) -> dict[str, int]:
    col_map: dict[str, int] = {}
    cells = header_row.find_all(["th", "td"])
    for idx, cell in enumerate(cells):
        classes = cell.get("class") or []
        mapped = None
        for cls in classes:
            if cls in TABLE_CLASS_MAP:
                mapped = TABLE_CLASS_MAP[cls]
                break
        if mapped is None:
            txt = clean_text(cell.get_text(" ")).lower()
            for field_name, kws in TABLE_HEADER_KEYWORDS.items():
                if field_name in col_map:
                    continue
                if any(kw in txt for kw in kws):
                    mapped = field_name
                    break
        if mapped and mapped not in col_map:
            col_map[mapped] = idx
    return col_map


def _cell_text(cells: list[Any], idx: int | None) -> str:
    if idx is None or idx >= len(cells):
        return ""
    return clean_text(cells[idx].get_text(" "))


def parse_job_table(
    html: str,
    site: dict[str, Any],
    base_url: str,
    max_items: int,
) -> list[RawJobItem]:
    """Parse structured recruitment tables (e.g., FreeJobAlert and similar job boards)."""
    soup = make_soup(html)
    tables = soup.find_all("table")
    scored = sorted(
        (((_score_job_table(t)), t) for t in tables),
        key=lambda x: x[0],
        reverse=True,
    )
    if not scored or scored[0][0] <= 0:
        return []

    table = scored[0][1]
    rows = table.find_all("tr")
    if len(rows) < 2:
        return []

    col_map = _map_table_columns(rows[0])
    items: list[RawJobItem] = []
    seen_local: set[str] = set()

    for tr in rows[1:]:
        cells = tr.find_all(["td", "th"])
        if len(cells) < 2:
            continue

        # Also respect class-based mapping per cell when present (handles colspan edge cases).
        row_by_field: dict[str, Any] = {}
        for cell in cells:
            for cls in (cell.get("class") or []):
                if cls in TABLE_CLASS_MAP:
                    row_by_field[TABLE_CLASS_MAP[cls]] = cell
                    break

        def get_cell(field_name: str) -> Any:
            if field_name in row_by_field:
                return row_by_field[field_name]
            idx = col_map.get(field_name)
            if idx is not None and idx < len(cells):
                return cells[idx]
            return None

        org_cell = get_cell("org")
        post_cell = get_cell("post")
        more_cell = get_cell("more")
        qual_cell = get_cell("qual")
        vac_cell = get_cell("vac")
        last_cell = get_cell("last_date")
        pdate_cell = get_cell("posted_date")
        loc_cell = get_cell("location")
        age_cell = get_cell("age")
        sal_cell = get_cell("salary")

        org = clean_text(org_cell.get_text(" ")) if org_cell is not None else ""
        title = clean_text(post_cell.get_text(" ")) if post_cell is not None else ""
        if not title and org:
            title = org

        # Clean up FreeJobAlert's inline duplicate vacancy suffix inside post cell only if needed.
        link_el = None
        for candidate_cell in (more_cell, post_cell, tr):
            if candidate_cell is None:
                continue
            a = candidate_cell.find("a", href=True)
            if a is not None:
                cand_href = urljoin(base_url, str(a["href"]))
                if is_safe_http_url(cand_href) and not BAD_LINK_PATTERNS.search(cand_href):
                    link_el = a
                    break

        if not title or link_el is None:
            continue
        href = urljoin(base_url, str(link_el["href"]))
        canon = canonicalize_url(href)
        if not canon or canon in seen_local:
            continue

        seen_local.add(canon)
        items.append(
            RawJobItem(
                source_id=str(site["id"]),
                source_name=str(site["name"]),
                tag=str(site["tag"]),
                title=title,
                url=href,
                organization=org,
                qualification=clean_text(qual_cell.get_text(" ")) if qual_cell is not None else "",
                vacancies=clean_text(vac_cell.get_text(" ")) if vac_cell is not None else "",
                last_date=clean_text(last_cell.get_text(" ")) if last_cell is not None else "",
                location=clean_text(loc_cell.get_text(" ")) if loc_cell is not None else "",
                age_limit=clean_text(age_cell.get_text(" ")) if age_cell is not None else "",
                salary=clean_text(sal_cell.get_text(" ")) if sal_cell is not None else "",
                posted_date=clean_text(pdate_cell.get_text(" ")) if pdate_cell is not None else "",
            )
        )
        if len(items) >= max_items:
            break

    return items


def parse_auto_links(
    html: str,
    site: dict[str, Any],
    base_url: str,
    max_items: int,
) -> list[RawJobItem]:
    """Fallback heuristic extractor for generic websites without RSS, tables, or <article> tags."""
    soup = make_soup(html)
    for bad in soup(["nav", "header", "footer", "aside", "script", "style", "noscript"]):
        bad.decompose()

    root = soup.find("main") or soup.body or soup
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    base_canon = canonicalize_url(base_url)

    scored_candidates: list[tuple[int, RawJobItem]] = []
    seen_local: set[str] = set()

    for a in root.find_all("a", href=True):
        raw_href = str(a["href"]).strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, raw_href)
        canon = canonicalize_url(abs_url)
        if not canon or canon == base_canon or canon in seen_local:
            continue
        if BAD_LINK_PATTERNS.search(abs_url):
            continue

        title = clean_text(a.get("title") or a.get_text(" "))
        if len(title) < 18 or len(title) > 220:
            continue
        if title.lower() in BAD_ANCHOR_TEXTS:
            continue

        host = urlparse(abs_url).netloc.lower().removeprefix("www.")
        is_same_site = host == base_host or host.endswith("." + base_host)
        is_pdf = abs_url.lower().split("?")[0].endswith(".pdf")
        if not is_same_site and not is_pdf:
            continue

        low_t = f"{title} {abs_url}".lower()
        kw_hits = sum(1 for kw in JOB_KEYWORDS if kw in low_t)
        if kw_hits == 0 and len(title.split()) < 4:
            continue

        score = kw_hits * 3 + (2 if is_pdf else 0) + (2 if re.search(r"20\d{2}", title) else 0)
        if score <= 0:
            continue

        seen_local.add(canon)
        scored_candidates.append(
            (
                score,
                RawJobItem(
                    source_id=str(site["id"]),
                    source_name=str(site["name"]),
                    tag=str(site["tag"]),
                    title=title,
                    url=abs_url,
                ),
            )
        )

    scored_candidates.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored_candidates[:max_items]]


def scrape_site(
    site: dict[str, Any],
    session: Any,
    max_items: int,
) -> tuple[list[RawJobItem], str, str | None]:
    """Fetch and parse listings for one configured site.

    Returns (items, parser_used, warning_or_none).
    """
    site_type = str(site.get("type", "auto")).lower().strip()
    url = str(site["url"]).strip()
    use_pw = bool(site.get("use_playwright", False))
    warning: str | None = None

    if use_pw:
        html, final_url = fetch_with_playwright(url)
        fetch_mode = "playwright"
    else:
        html, final_url = fetch_url(session, url)
        fetch_mode = "http"
        if needs_playwright_fallback(html):
            try:
                html, final_url = fetch_with_playwright(url)
                fetch_mode = "playwright_fallback"
            except Exception as pw_exc:
                warning = f"Page appears JS-rendered; Playwright fallback unavailable ({pw_exc})"

    # If the URL itself is an RSS/Atom feed, parse it directly.
    if html.lstrip("\ufeff \t\r\n").startswith("<?xml") or re.match(
        r"^\s*<(?:rss|feed)\b", html, re.I
    ):
        items = parse_feed_xml(html, site, final_url, max_items)
        return items, f"{fetch_mode}:feed", warning

    items: list[RawJobItem] = []
    parser_used = f"{fetch_mode}:{site_type}"

    if site_type == "wordpress_list":
        items = parse_wordpress_list(html, site, final_url, max_items)
        if not items:
            for feed_url in discover_feed_urls(html, final_url):
                try:
                    feed_xml, _ = fetch_url(session, feed_url, timeout=DETAIL_TIMEOUT, retries=1)
                    items = parse_feed_xml(feed_xml, site, feed_url, max_items)
                    if items:
                        parser_used = f"{fetch_mode}:wordpress_rss_fallback"
                        break
                except Exception:
                    continue
    elif site_type == "job_table":
        items = parse_job_table(html, site, final_url, max_items)
        if not items:
            items = parse_wordpress_list(html, site, final_url, max_items)
            if items:
                parser_used = f"{fetch_mode}:job_table_article_fallback"
        if not items:
            items = parse_auto_links(html, site, final_url, max_items)
            if items:
                parser_used = f"{fetch_mode}:job_table_auto_fallback"
    else:  # "auto"
        for feed_url in discover_feed_urls(html, final_url):
            try:
                feed_xml, _ = fetch_url(session, feed_url, timeout=DETAIL_TIMEOUT, retries=0)
                items = parse_feed_xml(feed_xml, site, feed_url, max_items)
                if items:
                    parser_used = f"{fetch_mode}:auto_rss"
                    break
            except Exception:
                continue
        if not items:
            items = parse_job_table(html, site, final_url, max_items)
            if items:
                parser_used = f"{fetch_mode}:auto_table"
        if not items:
            items = parse_wordpress_list(html, site, final_url, max_items)
            if items:
                parser_used = f"{fetch_mode}:auto_articles"
        if not items:
            items = parse_auto_links(html, site, final_url, max_items)
            if items:
                parser_used = f"{fetch_mode}:auto_links"

    return items, parser_used, warning


def enrich_item_detail(item: RawJobItem, session: Any, use_playwright: bool = False) -> None:
    """Fetch detail page text for a new (unseen) job item. Fault-tolerant."""
    if item.detail_text and len(item.detail_text) >= 400:
        return
    if item.url.lower().split("?")[0].endswith(".pdf"):
        return
    try:
        if use_playwright:
            html, final_url = fetch_with_playwright(item.url, timeout_ms=25000)
        else:
            html, final_url = fetch_url(session, item.url, timeout=DETAIL_TIMEOUT, retries=1)
        extracted = extract_detail_text(html, final_url)
        if extracted:
            item.detail_text = extracted
        if not item.posted_date and BeautifulSoup is not None and html:
            soup = make_soup(html)
            for attr, val in (
                ("property", "article:published_time"),
                ("name", "publish-date"),
                ("itemprop", "datePublished"),
            ):
                meta = soup.find("meta", attrs={attr: val})
                content = clean_text(str(meta.get("content", ""))) if meta is not None else ""
                if content:
                    item.posted_date = content[:10]
                    break
    except Exception as exc:
        logger.info("Detail fetch skipped for %s (%s); using listing data.", item.url, exc)


def load_seen_state(path: Path) -> dict[str, Any]:
    data = load_json(path, {})
    if not isinstance(data, dict):
        data = {}
    urls = data.get("urls") if isinstance(data.get("urls"), dict) else {}
    keys = data.get("title_org_keys") if isinstance(data.get("title_org_keys"), dict) else {}
    return {"schema_version": 1, "urls": urls, "title_org_keys": keys}


def is_seen(item: RawJobItem, seen_urls: dict[str, str], seen_keys: dict[str, str]) -> bool:
    canon = canonicalize_url(item.url)
    if canon and canon in seen_urls:
        return True
    key = build_title_org_key(item.title, item.organization)
    if key and key in seen_keys:
        return True
    return False


def mark_seen(
    item: RawJobItem,
    seen_urls: dict[str, str],
    seen_keys: dict[str, str],
    stamp_date: str,
) -> None:
    canon = canonicalize_url(item.url)
    if canon:
        seen_urls[canon] = stamp_date
    key = build_title_org_key(item.title, item.organization)
    if key:
        seen_keys[key] = stamp_date


def prune_seen_state(state: dict[str, Any], today: datetime.date) -> dict[str, Any]:
    cutoff = (today - timedelta(days=SEEN_RETENTION_DAYS)).isoformat()

    def _prune_map(mapping: dict[str, str]) -> dict[str, str]:
        kept = [(k, str(v)) for k, v in mapping.items() if str(v) >= cutoff]
        kept.sort(key=lambda kv: kv[1], reverse=True)
        return dict(kept[:MAX_SEEN_ENTRIES])

    return {
        "schema_version": 1,
        "urls": _prune_map(state.get("urls", {})),
        "title_org_keys": _prune_map(state.get("title_org_keys", {})),
    }


def prune_summaries(summaries: dict[str, Any], today: datetime.date, retention_days: int) -> dict[str, Any]:
    cutoff = (today - timedelta(days=max(1, retention_days - 1))).isoformat()
    days = summaries.get("days") if isinstance(summaries.get("days"), dict) else {}
    kept_days = {
        date_str: sessions
        for date_str, sessions in sorted(days.items(), reverse=True)
        if re.match(r"^\d{4}-\d{2}-\d{2}$", date_str) and date_str >= cutoff and isinstance(sessions, dict)
    }
    summaries["schema_version"] = 1
    summaries["days"] = kept_days
    return summaries


def build_gemini_models() -> tuple[Any, Any, Any]:
    """Define Pydantic structured-output schemas for google-genai Interactions API."""
    if BaseModel is None or Field is None:
        raise RuntimeError("pydantic is required for Gemini structured output.")

    class JobSummaryItem(BaseModel):
        item_index: int = Field(description="Zero-based index matching the input job block.")
        title_bn: str = Field(
            description="Concise, clear Bengali (বাংলা) title mentioning post/organization."
        )
        organization: str = Field(
            description="Recruiting organization or department name (preserve official acronym)."
        )
        qualification: str = Field(
            description="Required qualification concisely (e.g., 10th Pass, ITI Fitter, Diploma)."
        )
        vacancies: str = Field(
            description="Total vacancy count if stated, otherwise 'উল্লেখ নেই'."
        )
        last_date: str = Field(
            description="Application last date if stated (e.g. '22-01-2027' or '16 জানুয়ারি 2027'), otherwise 'উল্লেখ নেই'."
        )
        location: str = Field(
            description="State or job location if mentioned, otherwise 'উল্লেখ নেই'."
        )
        key_points_bn: list[str] = Field(
            description="2 to 3 concise Bengali bullet points covering age limit, application fee, selection process, salary, or key dates."
        )

    class BatchJobSummaries(BaseModel):
        items: list[JobSummaryItem]

    class SessionOverview(BaseModel):
        session_overview: str = Field(
            description="2 to 3 crisp lines in Bengali summarizing the top highlights of this digest session."
        )

    return JobSummaryItem, BatchJobSummaries, SessionOverview


def _build_system_instruction(config: dict[str, Any]) -> str:
    language = clean_text(str(config.get("summary_language", "Bengali"))) or "Bengali"
    rules = config.get("extraction_instructions") or []
    rule_lines = [f"- {clean_text(str(r))}" for r in rules if clean_text(str(r))]
    if not rule_lines:
        rule_lines = [
            f"- Summarize each government job notification in concise, natural {language}.",
            "- Do not invent missing information; use 'উল্লেখ নেই' when absent.",
        ]
    return (
        f"You are an expert Indian government job & recruitment analyst writing in {language}.\n"
        "Extract factual, structured details strictly from the provided source text.\n"
        "Follow these rules:\n" + "\n".join(rule_lines)
    )


def _call_interactions_json(
    client: Any,
    models: list[str],
    system_instruction: str,
    prompt: str,
    schema_cls: Any,
) -> Any:
    last_exc: Exception | None = None
    json_schema = schema_cls.model_json_schema()

    for model_name in models:
        for attempt in range(2):
            try:
                interaction = client.interactions.create(
                    model=model_name,
                    system_instruction=system_instruction,
                    input=prompt,
                    store=False,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": json_schema,
                    },
                )
                raw_text = getattr(interaction, "output_text", None)
                if not raw_text:
                    raise ValueError("Empty output_text from Gemini Interactions API.")
                return schema_cls.model_validate_json(raw_text)
            except Exception as exc:
                last_exc = exc
                err_s = str(exc).lower()
                # If rate-limited or transient server issue, wait and retry once.
                if attempt == 0 and any(tok in err_s for tok in ("429", "503", "500", "timeout", "temporar", "rate")):
                    time.sleep(3.0)
                    continue
                break
        logger.warning("Gemini model '%s' failed (%s); trying fallback if available.", model_name, last_exc)

    raise RuntimeError(f"Gemini summarization failed across models {models}: {last_exc}")


def summarize_items_with_gemini(
    items: list[RawJobItem],
    config: dict[str, Any],
    client: Any,
) -> dict[int, dict[str, Any]]:
    """Summarize a list of RawJobItem objects into structured Bengali dicts.

    Uses batching (up to 8 jobs per call) with per-item fallback if a batch
    drops or mis-indexes any item.
    Returns mapping of input list index -> structured summary dict.
    """
    JobSummaryItem, BatchJobSummaries, _ = build_gemini_models()
    system_instruction = _build_system_instruction(config)
    primary = clean_text(str(config.get("gemini_model", "gemini-helium"))) or "gemini-helium"
    fallback = clean_text(str(config.get("gemini_fallback_model", "gemini-3.5-flash-lite")))
    models = [primary] + ([fallback] if fallback and fallback != primary else [])

    results: dict[int, dict[str, Any]] = {}
    batch_size = 8

    for start in range(0, len(items), batch_size):
        chunk = items[start : start + batch_size]
        blocks = [
            f"--- JOB item_index={local_idx} ---\n{item.combined_text()}"
            for local_idx, item in enumerate(chunk)
        ]
        prompt = (
            f"Extract structured recruitment summaries for ALL {len(chunk)} jobs below.\n"
            "Return one object per job preserving the exact `item_index` integer.\n\n"
            + "\n\n".join(blocks)
        )

        missing_local: list[int] = list(range(len(chunk)))
        try:
            batch_res = _call_interactions_json(
                client=client,
                models=models,
                system_instruction=system_instruction,
                prompt=prompt,
                schema_cls=BatchJobSummaries,
            )
            missing_local = []
            returned_by_idx = {entry.item_index: entry for entry in batch_res.items}
            for local_idx in range(len(chunk)):
                entry = returned_by_idx.get(local_idx)
                if entry is not None:
                    results[start + local_idx] = _normalize_summary_entry(entry.model_dump())
                else:
                    missing_local.append(local_idx)
        except Exception as exc:
            logger.warning("Batch summarization failed (%s); falling back to per-item calls.", exc)

        for local_idx in missing_local:
            item = chunk[local_idx]
            single_prompt = (
                f"Extract the structured recruitment summary for JOB item_index={local_idx}.\n\n"
                f"{item.combined_text()}"
            )
            try:
                single_res = _call_interactions_json(
                    client=client,
                    models=models,
                    system_instruction=system_instruction,
                    prompt=single_prompt,
                    schema_cls=JobSummaryItem,
                )
                results[start + local_idx] = _normalize_summary_entry(single_res.model_dump())
            except Exception as exc:
                logger.error("Per-item Gemini summary failed for '%s': %s", item.title, exc)

    return results


def _normalize_summary_entry(data: dict[str, Any]) -> dict[str, Any]:
    points = [clean_text(str(p)) for p in (data.get("key_points_bn") or []) if clean_text(str(p))]
    return {
        "title_bn": clean_text(str(data.get("title_bn", ""))),
        "organization": clean_text(str(data.get("organization", ""))) or "উল্লেখ নেই",
        "qualification": clean_text(str(data.get("qualification", ""))) or "উল্লেখ নেই",
        "vacancies": clean_text(str(data.get("vacancies", ""))) or "উল্লেখ নেই",
        "last_date": clean_text(str(data.get("last_date", ""))) or "উল্লেখ নেই",
        "location": clean_text(str(data.get("location", ""))) or "উল্লেখ নেই",
        "key_points_bn": points[:4],
    }


def generate_session_overview(
    jobs: list[dict[str, Any]],
    session_label: str,
    date_str: str,
    config: dict[str, Any],
    client: Any,
) -> str:
    if not jobs:
        return "আজকের এই সেশনে কোনো নতুন সরকারি চাকরির বিজ্ঞপ্তি পাওয়া যায়নি।"

    _, _, SessionOverview = build_gemini_models()
    system_instruction = _build_system_instruction(config)
    primary = clean_text(str(config.get("gemini_model", "gemini-helium"))) or "gemini-helium"
    fallback = clean_text(str(config.get("gemini_fallback_model", "gemini-3.5-flash-lite")))
    models = [primary] + ([fallback] if fallback and fallback != primary else [])

    lines = [
        f"- {j.get('title_bn', '')} | সংস্থা: {j.get('organization', '')} | "
        f"যোগ্যতা: {j.get('qualification', '')} | শূন্যপদ: {j.get('vacancies', '')} | "
        f"শেষ তারিখ: {j.get('last_date', '')} | ট্যাগ: {j.get('tag', '')}"
        for j in jobs[:30]
    ]
    prompt = (
        f"Date: {date_str}, Session: {session_label}, Total jobs: {len(jobs)}.\n"
        "Write a calm, clear 2 to 3 line Bengali overview highlighting the biggest openings, "
        "relevant qualifications (e.g., 10th/ITI/Diploma), and earliest upcoming deadlines:\n"
        + "\n".join(lines)
    )
    try:
        res = _call_interactions_json(
            client=client,
            models=models,
            system_instruction=system_instruction,
            prompt=prompt,
            schema_cls=SessionOverview,
        )
        return clean_text(res.session_overview)
    except Exception as exc:
        logger.warning("Session overview generation failed (%s); using concise fallback.", exc)
        return f"এই সেশনে মোট {len(jobs)}টি নতুন সরকারি চাকরির বিজ্ঞপ্তি যুক্ত হয়েছে।"


def send_quiet_notification(
    config: dict[str, Any],
    new_count: int,
    session_label: str,
    dashboard_url: str,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """Send at most ONE calm, normal-priority notification if enabled and new_count > 0."""
    notif = config.get("notification") if isinstance(config.get("notification"), dict) else {}
    if not notif.get("enabled", False):
        return False, "disabled"
    if new_count <= 0:
        return False, "skipped_no_new_jobs"
    if dry_run:
        return False, "skipped_dry_run"
    if requests is None:
        return False, "error_requests_unavailable"

    session_bn = "সকাল" if session_label == "Morning" else "বিকেল"
    message = f"নতুন চাকরির আপডেট: {new_count}টি নতুন বিজ্ঞপ্তি ({session_bn})"
    if dashboard_url:
        message_with_link = f"{message}\n{dashboard_url}"
    else:
        message_with_link = message

    sent_any = False
    statuses: list[str] = []

    provider = str(notif.get("provider", "ntfy")).lower().strip()
    ntfy_topic = (
        os.environ.get("NTFY_TOPIC", "").strip()
        or clean_text(str(notif.get("ntfy_topic", "")))
    )
    if provider == "ntfy" and ntfy_topic:
        server = clean_text(str(notif.get("ntfy_server", "https://ntfy.sh"))).rstrip("/")
        if not is_safe_http_url(server):
            statuses.append("ntfy:invalid_server")
        else:
            payload: dict[str, Any] = {
                "topic": ntfy_topic,
                "title": "সরকারি চাকরির আপডেট",
                "message": message,
                "priority": 3,  # Strictly default/normal priority — NEVER high/urgent/max.
            }
            if dashboard_url:
                payload["click"] = dashboard_url
            try:
                resp = requests.post(f"{server}/", json=payload, timeout=15)
                resp.raise_for_status()
                sent_any = True
                statuses.append("ntfy:sent")
            except Exception as exc:
                logger.warning("ntfy notification failed: %s", exc)
                statuses.append("ntfy:error")

    tg_enabled = bool(notif.get("telegram_enabled", False))
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_enabled and tg_token and tg_chat_id:
        tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        tg_payload = {
            "chat_id": tg_chat_id,
            "text": message_with_link,
            "disable_notification": bool(notif.get("telegram_silent", False)),
            "disable_web_page_preview": False,
        }
        try:
            resp = requests.post(tg_url, json=tg_payload, timeout=15)
            resp.raise_for_status()
            sent_any = True
            statuses.append("telegram:sent")
        except Exception as exc:
            # Never print the bot token URL in logs.
            safe_msg = str(exc).replace(tg_token, "***")
            logger.warning("Telegram notification failed: %s", safe_msg)
            statuses.append("telegram:error")

    if not statuses:
        return False, "skipped_unconfigured"
    return sent_any, ",".join(statuses)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch government job postings and summarize new items into Bengali JSON."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--session", choices=["Morning", "Afternoon"], default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--skip-ai",
        action="store_true",
        help="Scrape and report status without calling Gemini API or marking items seen.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    args = parse_args(argv)
    config = load_config(args.config)

    tz_name = clean_text(str(config.get("timezone", "Asia/Kolkata"))) or "Asia/Kolkata"
    now_local = datetime.now(get_tz(tz_name))
    date_str = now_local.date().isoformat()
    updated_ist = format_ist(now_local, tz_name)
    session_label = detect_session(now_local, args.session)
    max_items_per_site = max(1, int(config.get("max_items_per_site", 8)))
    retention_days = max(1, int(config.get("retention_days", 30)))
    dashboard_url = derive_dashboard_url(config)

    sites_cfg = [s for s in config.get("sites", []) if isinstance(s, dict)]
    active_sites = [s for s in sites_cfg if s.get("enabled", True)]
    active_tags = collect_active_tags(sites_cfg)

    output_dir: Path = args.output_dir
    summaries_path = output_dir / "summaries.json"
    status_path = output_dir / "status.json"
    seen_path = output_dir / "seen_urls.json"

    summaries = load_json(summaries_path, {"schema_version": 1, "last_updated_ist": "", "days": {}})
    seen_state = load_seen_state(seen_path)
    seen_urls: dict[str, str] = seen_state["urls"]
    seen_keys: dict[str, str] = seen_state["title_org_keys"]

    http_session = make_http_session()
    site_statuses: list[dict[str, Any]] = []
    new_items: list[RawJobItem] = []

    # Track items added during THIS run so cross-site duplicates don't slip through.
    run_seen_urls: set[str] = set()
    run_seen_keys: set[str] = set()

    logger.info(
        "Starting %s digest (%s) for %d enabled site(s)...",
        session_label,
        updated_ist,
        len(active_sites),
    )

    for site in active_sites:
        sid = clean_text(str(site.get("id", "unknown")))
        sname = clean_text(str(site.get("name", sid)))
        stag = clean_text(str(site.get("tag", "General")))
        surl = clean_text(str(site.get("url", "")))
        stype = clean_text(str(site.get("type", "auto")))
        use_pw = bool(site.get("use_playwright", False))

        entry_status: dict[str, Any] = {
            "id": sid,
            "name": sname,
            "tag": stag,
            "url": surl,
            "type": stype,
            "status": "ok",
            "parser": "",
            "fetched_count": 0,
            "new_count": 0,
            "error": None,
            "checked_at_ist": updated_ist,
        }

        try:
            if not is_safe_http_url(surl):
                raise ValueError(f"Invalid URL: {surl}")
            raw_items, parser_used, warn = scrape_site(site, http_session, max_items_per_site)
            entry_status["parser"] = parser_used
            entry_status["fetched_count"] = len(raw_items)
            if warn:
                entry_status["error"] = warn
                entry_status["status"] = "partial"

            site_new: list[RawJobItem] = []
            for item in raw_items:
                if not is_safe_http_url(item.url):
                    continue
                canon = canonicalize_url(item.url)
                tokey = build_title_org_key(item.title, item.organization)
                if is_seen(item, seen_urls, seen_keys):
                    continue
                if (canon and canon in run_seen_urls) or (tokey and tokey in run_seen_keys):
                    continue
                enrich_item_detail(item, http_session, use_playwright=use_pw)
                if canon:
                    run_seen_urls.add(canon)
                if tokey:
                    run_seen_keys.add(tokey)
                site_new.append(item)

            entry_status["new_count"] = len(site_new)
            if not raw_items and entry_status["status"] == "ok":
                entry_status["status"] = "empty"
                entry_status["error"] = "No listings matched on page."
            new_items.extend(site_new)
            logger.info(
                "[%s] fetched=%d new=%d parser=%s",
                sid,
                len(raw_items),
                len(site_new),
                parser_used,
            )
        except Exception as exc:
            entry_status["status"] = "error"
            entry_status["error"] = str(exc)[:300]
            logger.error("[%s] FAILED: %s", sid, exc)

        site_statuses.append(entry_status)

    summarized_jobs: list[dict[str, Any]] = []
    ai_status = "idle"
    ai_error: str | None = None

    if not new_items:
        ai_status = "no_new_items"
    elif args.skip_ai:
        ai_status = "skipped_flag"
    else:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            ai_status = "missing_api_key"
            ai_error = "GEMINI_API_KEY environment variable is not set; new jobs were not marked seen and will retry on the next run."
            logger.warning(ai_error)
        else:
            try:
                from google import genai

                client = genai.Client(api_key=api_key)
                ai_map = summarize_items_with_gemini(new_items, config, client)
                for idx, item in enumerate(new_items):
                    summary = ai_map.get(idx)
                    if summary is None:
                        continue
                    canon = canonicalize_url(item.url)
                    tokey = build_title_org_key(item.title, item.organization)
                    job_record = {
                        "id": make_job_id(canon, tokey),
                        "title_bn": summary["title_bn"] or item.title,
                        "organization": summary["organization"] if summary["organization"] != "উল্লেখ নেই" else (item.organization or "উল্লেখ নেই"),
                        "qualification": summary["qualification"] if summary["qualification"] != "উল্লেখ নেই" else (item.qualification or "উল্লেখ নেই"),
                        "vacancies": summary["vacancies"] if summary["vacancies"] != "উল্লেখ নেই" else (item.vacancies or "উল্লেখ নেই"),
                        "last_date": summary["last_date"] if summary["last_date"] != "উল্লেখ নেই" else (item.last_date or "উল্লেখ নেই"),
                        "location": summary["location"] if summary["location"] != "উল্লেখ নেই" else (item.location or "উল্লেখ নেই"),
                        "key_points_bn": summary["key_points_bn"],
                        "source_id": item.source_id,
                        "source_name": item.source_name,
                        "tag": item.tag,
                        "url": item.url,
                        "posted_date": item.posted_date,
                        "fetched_at_ist": updated_ist,
                        "ai_summarized": True,
                    }
                    summarized_jobs.append(job_record)
                    mark_seen(item, seen_urls, seen_keys, date_str)

                if len(summarized_jobs) == len(new_items):
                    ai_status = "ok"
                elif summarized_jobs:
                    ai_status = "partial"
                    ai_error = f"Summarized {len(summarized_jobs)} of {len(new_items)} new items; remaining will retry next run."
                else:
                    ai_status = "error"
                    ai_error = "Gemini returned no valid summaries; items will retry next run."

                # Merge into summaries.json for today's session.
                days = summaries.setdefault("days", {})
                day_bucket = days.setdefault(date_str, {})
                session_bucket = day_bucket.setdefault(
                    session_label,
                    {
                        "updated_at_ist": updated_ist,
                        "session_overview": "",
                        "new_count": 0,
                        "jobs": [],
                    },
                )
                existing_ids = {j.get("id") for j in session_bucket.get("jobs", [])}
                added_to_session = [j for j in summarized_jobs if j["id"] not in existing_ids]
                if added_to_session:
                    session_bucket["jobs"] = added_to_session + list(session_bucket.get("jobs", []))
                session_bucket["new_count"] = len(session_bucket["jobs"])
                session_bucket["updated_at_ist"] = updated_ist
                if added_to_session or not session_bucket.get("session_overview"):
                    session_bucket["session_overview"] = generate_session_overview(
                        session_bucket["jobs"],
                        session_label,
                        date_str,
                        config,
                        client,
                    )
                summaries["last_updated_ist"] = updated_ist
            except Exception as exc:
                ai_status = "error"
                ai_error = str(exc)[:300]
                logger.error("Gemini client/summarization error: %s", exc)

    summaries = prune_summaries(summaries, now_local.date(), retention_days)
    if not summaries.get("last_updated_ist"):
        summaries["last_updated_ist"] = updated_ist
    seen_state = prune_seen_state(
        {"schema_version": 1, "urls": seen_urls, "title_org_keys": seen_keys},
        now_local.date(),
    )

    notif_sent, notif_status = send_quiet_notification(
        config=config,
        new_count=len(summarized_jobs),
        session_label=session_label,
        dashboard_url=dashboard_url,
        dry_run=args.dry_run,
    )

    status_payload = {
        "schema_version": 1,
        "last_updated_ist": updated_ist,
        "last_run_iso": now_local.isoformat(timespec="seconds"),
        "date": date_str,
        "session": session_label,
        "new_count": len(summarized_jobs),
        "discovered_new_count": len(new_items),
        "summary_language": clean_text(str(config.get("summary_language", "Bengali"))) or "Bengali",
        "dashboard_url": dashboard_url,
        "tags": active_tags,
        "ai_status": ai_status,
        "ai_error": ai_error,
        "sites": site_statuses,
        "notification_sent": notif_sent,
        "notification_status": notif_status,
    }

    if args.dry_run:
        logger.info("Dry run complete — skipping writes to %s", output_dir)
        print(json.dumps(status_payload, ensure_ascii=False, indent=2))
    else:
        write_json_atomic(summaries_path, summaries)
        write_json_atomic(status_path, status_payload)
        write_json_atomic(seen_path, seen_state)
        logger.info(
            "Saved outputs to %s (new summarized=%d, ai_status=%s, notification=%s)",
            output_dir,
            len(summarized_jobs),
            ai_status,
            notif_status,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
