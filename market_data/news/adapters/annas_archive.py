"""Anna's Archive search adapter — the parallel MediaFlow pipeline.

This is NOT a drop-in replacement for adapters/archiveis.py, and the
difference matters for how the pipeline may use it:

  archive.is     snapshots a web page by URL. MediaFlow uses it listing-first:
                 fetch a paid outlet's section page snapshot, then pick the
                 article links out of that listing (adapters/paid.py).
  Anna's Archive is a search index over book / paper / magazine collections.
                 It has no URL-snapshot lookup and no fresh-capture route, so
                 it cannot return today's Reuters/AP/Bloomberg/Dow Jones
                 listing or article. What it can return is magazine-issue
                 records matching a search query.

So this adapter is search-and-metadata only:

  * It builds a /search URL (content=magazine, sort=newest) and parses the
    result records (title, /md5/<hash> record link, surrounding metadata).
  * It never downloads a file, never calls the member fast-download API,
    and needs no account, key, or credential.
  * Entries carry published_raw=None and time:unverified_issue_date: a
    magazine record's issue date is not a news publication time and is
    never guessed. first_seen_at is the only point-in-time anchor.
  * A browser-check / challenge page is a failed fetch, never a result
    set, and no challenge is solved.

The archive.is pipeline is untouched. This backend runs only when a cycle
is explicitly started with backend="annas_archive" (see cycle.py), over
registry.annas_archive_sources(), where the four paid wires are swapped
for Anna's Archive searches and every direct source stays direct.
"""

from __future__ import annotations

import html as html_lib
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .. import config
from .rss import USER_AGENT, FetchError

# Jay's chosen mirror (2026-12-17). Anna's Archive domains rotate; override
# with MEDIAFLOW_ANNAS_ARCHIVE_BASE when this mirror stops answering.
ANNAS_BASE = "https://annas-archive.mx"

_MAX_ENTRIES = 50
_MD5_RE = re.compile(r"^/md5/([0-9a-f]{32})/?$")
_ANCHOR_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.IGNORECASE | re.DOTALL)
_ATTR_RE = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_TAG_RE = re.compile(r"<[^>]+>")
_YEAR_RE = re.compile(r"(?:^|·)\s*((?:19|20)\d{2})\s*(?:·|$)")


def base_url() -> str:
    return (os.environ.get("MEDIAFLOW_ANNAS_ARCHIVE_BASE") or ANNAS_BASE).rstrip("/")


def search_url(query: str, *, base: str | None = None,
               content: str = "magazine", sort: str = "newest") -> str:
    """Anna's Archive search URL for a query.

    Parameter names/values follow the search form as documented by the
    SearXNG annas_archive engine (q, content, sort, ext, lang, page);
    content=magazine is the closest match to a news outlet's issues.
    """
    params = {"q": query, "content": content, "sort": sort}
    return (base or base_url()) + "/search?" + urllib.parse.urlencode(params)


def query_from_url(url: str) -> str:
    """Search query from an article/listing URL's slug words.

    Used only if a paid-wire URL reaches the Anna's backend without a
    prepared search URL. Slug words are a title approximation, never an
    identity: results still need the unverified-date flag.
    """
    parts = urllib.parse.urlparse(url)
    tokens = [t for t in re.split(r"[^a-z0-9]+", parts.path.lower())
              if len(t) > 2 and not t.isdigit()]
    if tokens:
        return " ".join(tokens[:12])
    host = (parts.hostname or "").removeprefix("www.")
    return host.split(".")[0].replace("-", " ").strip() or url


def _is_browser_check(html_text: str) -> bool:
    low = html_text.lower()
    if "js-aarecord-list-outer" in low:
        return False
    return any(marker in low for marker in (
        "browser check", "checking your browser", "are you a robot",
        "complete the security check", "captcha",
    ))


def _clean(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment)
    return " ".join(html_lib.unescape(text).split())


def parse_search_results(content: bytes, *, base: str | None = None) -> list[dict]:
    """Parse an Anna's Archive search page into raw entry dicts.

    Pure: bytes in, entries out, no network and no clock. Result records
    are the title anchors (class js-vim-focus) pointing at /md5/<hash>,
    per the SearXNG engine's reading of the result list. A browser-check
    page raises ValueError so it is recorded as a failed fetch, not as an
    empty success.
    """
    text = content.decode("utf-8", errors="replace")
    if _is_browser_check(text):
        raise ValueError("Anna's Archive browser check page, not search results")

    root = (base or base_url()).rstrip("/")
    entries: list[dict] = []
    seen: set[str] = set()
    for match in _ANCHOR_RE.finditer(text):
        if len(entries) >= _MAX_ENTRIES:
            break
        attrs = {k.lower(): (v1 or v2) for k, v1, v2 in _ATTR_RE.findall(match.group(1))}
        href = attrs.get("href", "").strip()
        md5_match = _MD5_RE.match(urllib.parse.urlparse(href).path)
        if not md5_match or "js-vim-focus" not in attrs.get("class", ""):
            continue
        md5 = md5_match.group(1)
        title = _clean(match.group(2))
        if not title or md5 in seen:
            continue
        seen.add(md5)

        # Metadata around the record (author/publisher/tags) is context,
        # not a summary of an article; keep it bounded and labelled.
        context = _clean(text[match.end():match.end() + 3000])[:500]
        # via:annas_archive is stamped by rss.fetch_source, like archiveis.
        categories = ["content:magazine",
                      "time:unverified_issue_date", f"md5:{md5}"]
        year = _YEAR_RE.search(context)
        if year:
            categories.append(f"annas_year:{year.group(1)}")

        entries.append({
            "guid": f"annas:{md5}",
            "link": f"{root}/md5/{md5}",
            "title": title,
            "summary": context,
            "published_raw": None,
            "updated_raw": None,
            "outlet": None,
            "categories": categories,
        })
    return entries


@dataclass
class AnnasPage:
    html: str
    search_url: str  # final URL after redirects; the provenance record


def fetch_search(query_or_url: str, *, timeout: float = config.REQUEST_TIMEOUT_S,
                 base: str | None = None, opener=None) -> AnnasPage:
    """Fetch one Anna's Archive search page. Metadata only; no downloads."""
    if query_or_url.startswith(("http://", "https://")):
        url = query_or_url
    else:
        url = search_url(query_or_url, base=base)
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            body = resp.read(config.MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429, 503):
            raise FetchError(
                "Anna's Archive blocked or browser-checking the request"
            ) from None
        raise FetchError(f"Anna's Archive HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError(
            type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))[:200]
        ) from None

    if len(body) > config.MAX_RESPONSE_BYTES:
        raise FetchError(
            f"Anna's Archive response exceeds {config.MAX_RESPONSE_BYTES} bytes")
    if not body:
        raise FetchError("Anna's Archive returned an empty response")
    page = AnnasPage(html=body.decode("utf-8", errors="replace"),
                     search_url=final_url)
    if _is_browser_check(page.html):
        raise FetchError("Anna's Archive browser check")
    return page


def fetch_search_with_retry(query_or_url: str, *,
                            timeout: float = config.REQUEST_TIMEOUT_S,
                            base: str | None = None, opener=None,
                            max_attempts: int | None = None,
                            sleep=time.sleep) -> AnnasPage:
    """Fetch a search page, retrying transient failures a bounded number
    of times. Unlike archive.is, a browser check here is not re-drawn by
    reopening, so attempts stay low (config.ANNAS_MAX_ATTEMPTS) and the
    next cycle is the real retry."""
    attempts = config.ANNAS_MAX_ATTEMPTS if max_attempts is None else max_attempts
    backoffs = config.ARCHIVE_RETRY_BACKOFF_S
    outcomes: list[str] = []
    for attempt in range(1, attempts + 1):
        try:
            return fetch_search(query_or_url, timeout=timeout, base=base,
                                opener=opener)
        except FetchError as exc:
            outcomes.append(f"attempt {attempt}: {exc}")
        if attempt < attempts:
            sleep(backoffs[min(attempt - 1, len(backoffs) - 1)])
    raise FetchError(
        f"Anna's Archive gave no search page after {attempts} attempts: "
        + "; ".join(outcomes))
