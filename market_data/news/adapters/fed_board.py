"""Source-specific metadata and conditional fetch for the staged Board RSS profile."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import re
import urllib.error
import urllib.request
import warnings
from urllib.parse import urlsplit

from .. import config
from ..normalize import clean_text, parse_source_time
from .rss import FetchDeferred, FetchError, FetchResponse, USER_AGENT, _local

_BOARD = "Board of Governors of the Federal Reserve System"
_PATHS = {
    "fed_press_monetary": re.compile(r"/newsevents/pressreleases/monetary\d{8}[a-z0-9]*\.htm"),
    "fed_speeches": re.compile(r"/newsevents/speech/[a-z]+\d{8}[a-z0-9]*\.htm"),
    "fed_testimony": re.compile(r"/newsevents/testimony/[a-z]+\d{8}[a-z0-9]*\.htm"),
}
_HOLD_PREFIX = "news/v1/_fed_board_poll"
_HTTP_ACCEPT = "application/rss+xml, application/xml, text/xml"


# Refuse a marked channel rather than assigning Board attribution after its
# provenance or rights envelope has been stripped by item parsing.
_CHANNEL_RIGHTS = {"rights", "copyright", "license", "licence", "rightsstatement"}
_BOARD_NAMES = {_BOARD.casefold(), "federal reserve board", "federal reserve board of governors"}


def _board_origin(link: str) -> bool:
    try:
        u = urlsplit(link)
    except ValueError:
        return False
    return (u.scheme == "https" and u.netloc in ("www.federalreserve.gov", "federalreserve.gov"))


def check_board_channel(root):
    """Admit only unmarked, first-party Board RSS channels, before parsing items."""
    channels = [c for c in root if _local(c.tag) == "channel"]
    if _local(root.tag) != "rss" or len(channels) != 1:
        raise ValueError("expected one official Board RSS channel")
    channel = channels[0]
    titles = [(c.text or "").strip().casefold() for c in channel if _local(c.tag) == "title"]
    if len(titles) != 1 or not titles[0].startswith(("frb:", "federal reserve board")):
        raise ValueError("RSS channel does not identify Board provenance")
    origins = [(c.text or "").strip() for c in channel
               if _local(c.tag) == "link" and (c.text or "").strip()]
    if not origins or not all(_board_origin(link) for link in origins):
        raise ValueError("RSS channel does not identify a secure Board origin")
    # Keep rights metadata at root/channel scope until this check. Item subtrees
    # are checked by their own stricter metadata-and-original-path policy.
    metadata = [c for c in root if c is not channel] + [c for c in channel if _local(c.tag) != "item"]
    nodes = [root, channel]
    nodes.extend(n for c in metadata for n in c.iter())
    check_board_metadata(nodes)
    return channel


def check_board_metadata(nodes) -> None:
    """Reject marked rights or third-party attribution at the supplied XML scope."""
    for n in nodes:
        tag = _local(n.tag).casefold()
        attrs = {_local(k).casefold(): v.strip() for k, v in n.attrib.items()}
        descriptor = (attrs.get("name", "") or attrs.get("property", "")).casefold().rsplit(":", 1)[-1]
        relations = attrs.get("rel", "").casefold().split()
        if (tag in _CHANNEL_RIGHTS or _CHANNEL_RIGHTS.intersection(attrs)
                or descriptor in _CHANNEL_RIGHTS or _CHANNEL_RIGHTS.intersection(relations)):
            raise ValueError("Board RSS metadata declares rights restrictions")
        if tag in ("source", "publisher", "author", "creator"):
            credited = " ".join(" ".join(n.itertext()).split()).casefold()
            reference = attrs.get("url") or attrs.get("href")
            if (credited not in _BOARD_NAMES or (reference and not _board_origin(reference))):
                raise ValueError("Board RSS metadata has non-Board provenance")


def board_entries(source_id: str, entries: list[dict]) -> list[dict]:
    """Never retain or request linked content, off-Board links, descriptions, or media."""
    pattern = _PATHS[source_id]
    selected = []
    for entry in entries:
        outlet = entry.get("outlet")
        if (entry.get("board_metadata_blocked") or entry.get("rights_marked")
                or (outlet and outlet.casefold() not in _BOARD_NAMES)):
            continue
        link = (entry.get("link") or "").strip()
        try:
            url = urlsplit(link)
        except ValueError:
            continue
        if (url.scheme != "https" or url.netloc != "www.federalreserve.gov"
                or url.query or url.fragment or not pattern.fullmatch(url.path)):
            continue
        title = clean_text(entry.get("title"))
        if not title or not parse_source_time(entry.get("published_raw"))[0]:
            continue
        selected.append({"link": link, "title": title, "published_raw": entry["published_raw"],
                         "outlet": _BOARD})
    return selected


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = parsedate_to_datetime(value)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _relative_or_date(value: str | None, now: datetime) -> datetime | None:
    if value and value.isascii() and value.isdecimal():
        try:
            return now + timedelta(seconds=int(value))
        except (ValueError, OverflowError):
            return datetime.max.replace(tzinfo=timezone.utc)
    return _http_date(value)


def _fetch_window(headers, status: int, now: datetime, earliest: datetime) -> datetime:
    retry = _relative_or_date((headers.get("Retry-After") or "").strip(), now)
    cache = re.search(r"(?:^|,)\s*max-age\s*=\s*\"?([0-9]+)", headers.get("Cache-Control") or "", re.I)
    age = (headers.get("Age") or "").strip()
    cached_until = None
    if cache:
        try:
            remaining = max(0, int(cache.group(1)) - (int(age) if age.isascii() and age.isdecimal() else 0))
            cached_until = now + timedelta(seconds=remaining)
        except (ValueError, OverflowError):
            cached_until = datetime.max.replace(tzinfo=timezone.utc)
    backoff = timedelta(hours=24) if status in (403, 429, 503) and retry is None else timedelta()
    return max(stamp for stamp in (earliest, retry, cached_until, _http_date(headers.get("Expires")),
                                    now + backoff) if stamp is not None)


def board_fetcher(private, clock=lambda: datetime.now(timezone.utc), opener=None, legacy_fetch=None):
    """Use the existing writer lease and private store to fence each Board URL across cycles.

    Only the verified profile calls this transport. No redirects, in-cycle retries,
    linked article loads, or search/archive alternatives. Conditional validators
    are reused only for a feed that has parsed successfully.
    """
    opener = urllib.request.build_opener(_NoRedirect()) if opener is None else opener
    if config.FED_BOARD_SOURCE_IDS != _PATHS.keys():
        raise ValueError("Fed Board profile does not match the approved original-path rules")
    sources = {config.SOURCES[sid].url: sid for sid in config.FED_BOARD_SOURCE_IDS}
    legacy_urls = {s.url for s in config.enabled_sources()}
    ready, pending = {}, {}

    def persist(key, until, etag, modified):
        private.put(key, json.dumps({"not_before": until.isoformat(), "etag": etag,
                                     "modified": modified}, sort_keys=True).encode(),
                    content_type="application/json")

    def before_sources(selected):
        # The writer/SDK-accounting thread owns the private store. Fetch
        # workers only use prepared metadata and perform the bounded HTTP GET.
        for source in selected:
            if source.id not in _PATHS:
                continue
            sid = source.id
            key = f"{_HOLD_PREFIX}/{sid}.json"
            now = clock()
            try:
                raw = private.get(key)
                prior = json.loads(raw) if raw is not None else {}
                if raw is not None and now < datetime.fromisoformat(prior["not_before"]):
                    ready[sid] = FetchDeferred(f"Board feed held until {prior['not_before']}")
                    continue
                etag, modified = prior.get("etag"), prior.get("modified")
                if any(not isinstance(x, (str, type(None))) for x in (etag, modified)):
                    raise ValueError("invalid stored validator")
                # A crashed process leaves a conservative one-day preflight
                # hold; a settled response later reduces or extends it.
                persist(key, now + timedelta(days=1), etag, modified)
                ready[sid] = (key, etag, modified)
            except Exception as exc:
                ready[sid] = FetchError(f"Board polling receipt unavailable: {type(exc).__name__}")

    def after_archive(rows):
        # An uncommitted 200 must not become an authoritative 304 after restart.
        for row in rows:
            sid = row["source_id"]
            if sid not in pending or row.get("status") == "budget_exceeded":
                continue
            key, until, status, etag, modified = pending.pop(sid)
            if status == 200 and (row["status"] != "ok" or row.get("failed_entries") != 0):
                etag = modified = None
            try:
                persist(key, until, etag, modified)
            except Exception as exc:
                # Private accounting failure cannot reopen a Board request:
                # the preflight hold remains. Do not suppress healthy legacy
                # publication because this one Board receipt did not settle.
                warnings.warn(f"{sid}: Board receipt update failed; preflight hold retained ({type(exc).__name__})")

    def fetch(url, timeout):
        if url not in sources:
            if legacy_fetch is not None and url in legacy_urls:
                return legacy_fetch(url, timeout)
            raise FetchError("URL outside the staged Fed Board feeds")
        source_id = sources[url]
        claim = ready.get(source_id)
        if claim is None:
            raise FetchError("Board feed did not receive a private polling receipt")
        if isinstance(claim, FetchError):
            raise claim
        key, etag, modified = claim
        earliest = clock() + timedelta(seconds=config.FED_BOARD_INTERVAL_S)
        headers = {"User-Agent": USER_AGENT, "Accept": _HTTP_ACCEPT}
        if etag is not None:
            headers["If-None-Match"] = etag
        if modified is not None:
            headers["If-Modified-Since"] = modified
        req = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(req, timeout=timeout) as response:
                status, response_headers = response.status, response.headers
                body = response.read(config.MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            status, response_headers, body = exc.code, exc.headers or {}, b""
            exc.close()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"Board feed transport: {type(exc).__name__}") from None
        until = _fetch_window(response_headers, status, clock(), earliest)
        if status == 304 and not (etag or modified):
            raise FetchError("unsolicited Board 304 response")
        if len(body) > config.MAX_RESPONSE_BYTES:
            raise FetchError(f"Board response exceeds {config.MAX_RESPONSE_BYTES} bytes")
        if status == 200:
            etag = response_headers.get("ETag")
            modified = response_headers.get("Last-Modified")
        pending[source_id] = (key, until, status, etag, modified)
        return FetchResponse(status, body)

    fetch.before_sources = before_sources
    fetch.after_archive = after_archive
    return fetch
