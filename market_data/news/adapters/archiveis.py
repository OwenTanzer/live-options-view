"""archive.is fallback helper.

Two levels: try a direct HTTP snapshot first, then the KE browser wrapper as a
follow-up. This is used only as a fallback under the direct-first rule (direct
source fetch first; archive.is only when an article cannot be accessed directly).
The archive.is origin, original URL, and archive timestamp are returned so as-of
reads can tell fallback-retrieved content from direct retrieval.

The KE browser wrapper (a thin CLI in the KE repo, scripts/mediaflow-fetch)
is built; if it is absent this module raises a clear FetchError rather than
crashing.

For an API source or a source that cannot be accessed directly, the URL
passed here is the relevant section/category listing link, not an individual
article: the flow is section/category link first, then the relevant articles
picked from the returned listing on the Python side (adapters/paid.py), by
relevance to the current MediaFlow focus (politics, QQQ, the stock market in
general).

Close-and-reopen retry (2026-12-07): archive.is gates fresh captures behind a
reCAPTCHA check, and every fresh attempt draws a new challenge — sometimes an
image challenge, sometimes just the checkbox. Proven 2026-12-07: a fresh
headed-Chrome attempt captured the Bloomberg Hochul article in full
(snapshot https://archive.li/pv8Pa, 7 Dec 2026 19:35:25 UTC). The pipeline
does NOT solve image challenges; ``fetch_archived_with_retry`` treats a
challenge page as a failed attempt, closes the browser, reopens a fresh one,
and tries again — up to ``config.ARCHIVE_MAX_ATTEMPTS`` per cycle, and the
next cycle retries again, so an article is retried until it lands.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from .. import config
from .rss import USER_AGENT, FetchError

# Mirrors: archive.ph, archive.li, archive.md are equivalents of archive.is.
ARCHIVE_BASE = "https://archive.is"

_TS_RE = re.compile(r"(?<!\d)(\d{14})(?!\d)")
_SHORT_ID_RE = re.compile(r"^https?://archive\.(?:is|ph|li|md|today)/[A-Za-z0-9]{4,10}/?$")


def _is_challenge_page(html: str) -> bool:
    """True when the body is archive.is's security-check page, not a snapshot."""
    low = html.lower()
    if "are you a robot" in low:
        return True
    if "recaptcha" in low and (
        "one more step" in low
        or "complete the security check" in low
        or "verification challenge expired" in low
    ):
        return True
    return False


def _is_no_snapshot_page(html: str) -> bool:
    """True when archive.is says it has no snapshot for the URL yet."""
    return "No results" in html and "archive this url" in html.lower()


def _looks_like_snapshot(page: "ArchivedPage") -> bool:
    """A usable snapshot: a snapshot URL, real content, no challenge page."""
    if _is_challenge_page(page.html) or _is_no_snapshot_page(page.html):
        return False
    if len(page.html) < 1_000:
        return False
    url = page.archive_url or ""
    if _TS_RE.search(url):
        return True
    if _SHORT_ID_RE.match(url):
        return True
    return False


@dataclass
class ArchivedPage:
    html: str
    archive_url: str
    archived_at: str | None  # ISO 8601 UTC, or None (never guessed)


def _snapshot_url(url: str) -> str:
    return ARCHIVE_BASE + "/newest/" + url


def _archived_at(final_url: str) -> str | None:
    path = urllib.parse.urlparse(final_url).path
    m = _TS_RE.search(path)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.isoformat()


def _http_snapshot(url: str, timeout: float) -> ArchivedPage:
    req = urllib.request.Request(
        _snapshot_url(url),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            body = resp.read(config.MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429, 503):
            raise FetchError("archive.is blocked or unavailable") from None
        raise FetchError(f"archive.is HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError(
            type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))[:200]
        ) from None

    if len(body) > config.MAX_RESPONSE_BYTES:
        raise FetchError(f"archive.is response exceeds {config.MAX_RESPONSE_BYTES} bytes")
    if not body:
        raise FetchError("archive.is blocked or unavailable")

    return ArchivedPage(
        html=body.decode("utf-8", errors="replace"),
        archive_url=final_url,
        archived_at=_archived_at(final_url),
    )


def _browser_snapshot(url: str, timeout: float, wrapper=None) -> ArchivedPage:
    if wrapper is not None:
        cmd = list(wrapper)
    else:
        ke_repo = os.environ.get("MEDIAFLOW_KE_REPO")
        if not ke_repo:
            raise FetchError("browser wrapper unavailable")
        script = os.path.join(ke_repo, "scripts", "mediaflow-fetch")
        if not os.path.isfile(script):
            raise FetchError("browser wrapper unavailable")
        cmd = ["node", script]

    job = json.dumps({"op": "fetch_archived", "url": url, "source_id": "archiveis"})
    try:
        proc = subprocess.run(
            cmd,
            input=job + "\n",
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise FetchError("browser wrapper timed out") from None
    except (FileNotFoundError, OSError) as exc:
        raise FetchError("browser wrapper unavailable: " + str(exc)[:200]) from None

    line = next((ln for ln in proc.stdout.splitlines() if ln.strip()), "")
    if not line:
        raise FetchError("browser wrapper returned no result")
    try:
        result = json.loads(line)
    except json.JSONDecodeError:
        raise FetchError("browser wrapper returned invalid JSON") from None

    if result.get("status") != "ok":
        raise FetchError(str(result.get("error") or "browser wrapper error")[:200])

    raw_path = result.get("raw_path")
    if not raw_path or not os.path.isfile(raw_path):
        raise FetchError("browser wrapper produced no raw_path")
    with open(raw_path, "rb") as fh:
        html = fh.read().decode("utf-8", errors="replace")

    # A challenge page is a failed attempt, never a snapshot.
    if _is_challenge_page(html):
        kind = str(result.get("challenge") or "challenge")
        raise FetchError(f"archive.is challenge: {kind}")
    if _is_no_snapshot_page(html):
        raise FetchError("archive.is has no snapshot for this url yet")

    return ArchivedPage(
        html=html,
        archive_url=str(result.get("archive_url") or ""),
        archived_at=result.get("archived_at"),
    )


def fetch_archived(url: str, *, timeout: float = config.REQUEST_TIMEOUT_S,
                   wrapper=None) -> ArchivedPage:
    """Fetch an archive.is snapshot for url; HTTP first, browser fallback second.

    Single attempt only. Challenge pages and "no snapshot" pages raise
    FetchError; see ``fetch_archived_with_retry`` for the close-and-reopen
    loop the pipeline uses.
    """
    try:
        page = _http_snapshot(url, timeout)
    except FetchError as http_exc:
        try:
            page = _browser_snapshot(url, timeout, wrapper=wrapper)
        except FetchError:
            raise FetchError("archive.is unavailable via http and browser") from http_exc
    if _is_challenge_page(page.html):
        raise FetchError("archive.is challenge")
    if _is_no_snapshot_page(page.html):
        raise FetchError("archive.is has no snapshot for this url yet")
    return page


def fetch_archived_with_retry(url: str, *, timeout: float = config.REQUEST_TIMEOUT_S,
                              wrapper=None, max_attempts: int | None = None,
                              sleep=time.sleep) -> ArchivedPage:
    """Fetch an archive.is snapshot, closing and reopening on every failure.

    Each attempt is one ``fetch_archived`` call (HTTP, then a fresh browser
    from the wrapper). A challenge page, a "no snapshot" page, or any fetch
    error counts as a failed attempt: wait the next backoff and try again
    with a new browser. Returns the first page that looks like a real
    snapshot; after ``max_attempts`` (default ``config.ARCHIVE_MAX_ATTEMPTS``)
    raises FetchError listing every attempt's outcome. The next cycle retries
    again, so an article is retried until it lands. No image challenge is
    ever solved.
    """
    attempts = config.ARCHIVE_MAX_ATTEMPTS if max_attempts is None else max_attempts
    backoffs = config.ARCHIVE_RETRY_BACKOFF_S
    outcomes: list[str] = []
    for attempt in range(1, attempts + 1):
        try:
            page = fetch_archived(url, timeout=timeout, wrapper=wrapper)
            if _looks_like_snapshot(page):
                return page
            outcomes.append(f"attempt {attempt}: not a snapshot")
        except FetchError as exc:
            outcomes.append(f"attempt {attempt}: {exc}")
        if attempt < attempts:
            sleep(backoffs[min(attempt - 1, len(backoffs) - 1)])
    raise FetchError(
        "archive.is gave no snapshot after "
        f"{attempts} attempts: " + "; ".join(outcomes)
    )