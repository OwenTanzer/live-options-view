"""Paid-wire adapters (Reuters, AP, Bloomberg, Dow Jones), archive.is-backed.

Paid sources go straight through archive.is - no credential slots, no env config,
no API keys. This module is a PURE parser: bytes in, entry dicts out, no network
and no clock (same rule as adapters/api.py, which must be able to import it).

Provenance categories (via:archiveis, archive_url, archived_at) are stamped
later by rss.fetch_source, not here.

Per-wire URL shapes this generic parser is built for:
  Reuters    /world/... and /markets/...
  AP         /article/...
  Bloomberg  /news/articles/...
  Dow Jones  front-page links
Wire-specific refinements (e.g. tighter path rules, teaser extraction) are a
documented follow-up.
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse

_EXCLUDED_PATHS = ("/search", "/login", "/subscribe", "/account",
                   "/privacy", "/terms", "/sitemap")
_MAX_ENTRIES = 200

_SITENAMES = {
    "reuters": ("Reuters", "reuters"),
    "ap news": ("AP", "ap"),
    "ap": ("AP", "ap"),
    "bloomberg": ("Bloomberg", "bloomberg"),
    "dow jones": ("Dow Jones", "dow_jones"),
    "dowjones": ("Dow Jones", "dow_jones"),
}
_TITLE_HINTS = ("reuters", "ap news", "bloomberg", "dow jones")


def _registrable(host: str | None) -> str | None:
    if not host:
        return None
    host = host.lower().strip(".")
    parts = host.split(".")
    if len(parts) < 2:
        return host
    return ".".join(parts[-2:])


def _excluded(path: str) -> bool:
    p = path.rstrip("/") or "/"
    return any(p == e or p.startswith(e + "/") for e in _EXCLUDED_PATHS)


class _ListingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.site_name = ""
        self.og_url = ""
        self.canonical = ""
        self.title_parts: list[str] = []
        self.anchors: list[tuple[str, str]] = []
        self._in_title = False
        self._in_anchor = False
        self._href = ""
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key == "og:site_name" and not self.site_name:
                self.site_name = a.get("content", "").strip()
            elif key == "og:url" and not self.og_url:
                self.og_url = a.get("content", "").strip()
        elif tag == "link":
            if "canonical" in a.get("rel", "").lower().split() and not self.canonical:
                self.canonical = a.get("href", "").strip()
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and not self._in_anchor:
            href = a.get("href")
            if href:
                self._in_anchor = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        if self._in_anchor:
            self._text.append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._in_anchor:
            self.anchors.append((self._href, "".join(self._text)))
            self._in_anchor = False
            self._href = ""
            self._text = []


def _outlet(parser: _ListingParser):
    site = parser.site_name.strip()
    if site:
        return site, _SITENAMES.get(site.lower(), (None, None))[1]

    title = " ".join("".join(parser.title_parts).split()).lower()
    for hint in _TITLE_HINTS:
        if hint in title:
            return _SITENAMES[hint]
    return None, None


def parse_listing(content: bytes) -> list[dict]:
    parser = _ListingParser()
    parser.feed(content.decode("utf-8", errors="replace"))

    outlet, outlet_slug = _outlet(parser)
    base = parser.og_url or parser.canonical or ""
    domain = _registrable(urlparse(base).hostname)
    if not domain:
        return []

    categories = [f"wire:{outlet_slug}"] if outlet_slug else []

    entries: list[dict] = []
    seen: set[str] = set()
    for href, text in parser.anchors:
        if len(entries) >= _MAX_ENTRIES:
            break
        href = href.strip()
        if not href or href.lower().startswith(("#", "mailto:", "javascript:")):
            continue

        link = urljoin(base, href)
        parts = urlparse(link)
        if parts.scheme not in ("http", "https"):
            continue
        if _registrable(parts.hostname) != domain:
            continue

        link = urldefrag(link).url
        path = urlparse(link).path
        if _excluded(path):
            continue
        segments = [s for s in path.split("/") if s]
        if not (len(segments) >= 2 or path.startswith("/article/")):
            continue

        title = " ".join(text.split())
        if len(title) < 10 or link in seen:
            continue
        seen.add(link)

        entries.append({
            "guid": link,
            "link": link,
            "title": title,
            "summary": "",
            "published_raw": None,
            "updated_raw": None,
            "outlet": outlet,
            "categories": list(categories),
        })

    return entries