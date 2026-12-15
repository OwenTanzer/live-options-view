"""Non-RSS source parsers for the MediaFlow registry (registry.py).

Each parser turns one response body into the raw entry dicts that
normalize.normalize_entry already accepts from the RSS adapter:

  guid, link, title, summary, published_raw, updated_raw, outlet, categories

Times are passed through only when the source states a zone (or UTC);
normalize.parse_source_time never guesses one. Parsers are pure: no network,
no clock. Fetching, retries and budgets stay in adapters/rss.py.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

# Paid wires (Reuters, AP, Bloomberg, Dow Jones) are archive.is-backed and
# pure-parsed here; paid.py imports only the stdlib, so this stays a pure
# parser module with no fetch dependency.
from .paid import parse_listing as parse_paid_listing

MAX_TEXT_TITLE = 300


def _json(content: bytes):
    text = content.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed JSON: {exc}") from None


def _names(items, key="name") -> list[str]:
    return [str(i.get(key)).strip() for i in (items or []) if isinstance(i, dict) and i.get(key)]


# ── Federal Register (documents and public inspection) ─────────────────────────────

def parse_federal_register(content: bytes) -> list[dict]:
    """federalregister.gov API v1: /documents.json and /public-inspection-documents/*.json.

    Public-inspection documents carry filed_at (a zoned timestamp, before
    publication); published documents carry only publication_date (date only,
    so published_at stays null and first_seen_at is the point-in-time anchor).
    """
    data = _json(content)
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("results", []), list):
        raise ValueError("unexpected Federal Register payload")
    out = []
    for doc in data.get("results") or []:
        if not isinstance(doc, dict):
            continue
        agencies = _names(doc.get("agencies"))
        title = doc.get("title") or doc.get("toc_subject") or doc.get("toc_doc") or ""
        cats = [c for c in (doc.get("type"), doc.get("subtype")) if c]
        cats += [f"agency:{a}" for a in agencies]
        if doc.get("publication_date"):
            cats.append(f"publication_date:{doc['publication_date']}")
        if doc.get("filed_at"):
            cats.append("public_inspection")
        out.append({
            "guid": doc.get("document_number"),
            "link": doc.get("html_url") or doc.get("pdf_url"),
            "title": str(title),
            "summary": doc.get("abstract") or "",
            "published_raw": doc.get("filed_at") or doc.get("publication_date"),
            "updated_raw": None,
            "outlet": "; ".join(agencies) or None,
            "categories": cats,
        })
    return out


# ── GDELT DOC 2.0 API (mode=artlist, format=json) ────────────────────────────────────

_GDELT_SEEN = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$")


def gdelt_seendate(raw: str | None) -> str | None:
    """'20261204T153000Z' -> '2026-12-04T15:30:00Z' (GDELT states UTC)."""
    m = _GDELT_SEEN.match((raw or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"


def parse_gdelt(content: bytes) -> list[dict]:
    """GDELT artlist. seendate is when GDELT first saw the article, not the
    outlet's publication time; it is kept as published_raw and flagged in
    categories so readers can tell the two apart."""
    text = content.decode("utf-8", errors="replace").strip()
    if not text:
        return []
    if not text.startswith("{"):
        # GDELT answers some bad queries with a plain-text message and HTTP 200.
        raise ValueError(f"GDELT returned a non-JSON message: {text[:200]}")
    data = _json(content)
    out = []
    for art in (data or {}).get("articles") or []:
        if not isinstance(art, dict) or not art.get("url"):
            continue
        cats = ["time:gdelt_seendate"]
        cats += [f"{k}:{art[k]}" for k in ("language", "sourcecountry") if art.get(k)]
        out.append({
            "guid": art["url"],
            "link": art["url"],
            "title": art.get("title") or "",
            "summary": "",
            "published_raw": gdelt_seendate(art.get("seendate")),
            "updated_raw": None,
            "outlet": art.get("domain") or None,
            "categories": cats,
        })
    return out


# ── Bluesky public author feed (app.bsky.feed.getAuthorFeed) ────────────────────────

def parse_bluesky(content: bytes) -> list[dict]:
    data = _json(content)
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("feed", []), list):
        raise ValueError("unexpected Bluesky payload")
    out = []
    for item in data.get("feed") or []:
        post = (item or {}).get("post") or {}
        record = post.get("record") or {}
        author = post.get("author") or {}
        uri, handle = post.get("uri"), author.get("handle")
        if not uri:
            continue
        rkey = uri.rsplit("/", 1)[-1]
        text = record.get("text") or ""
        cats = ["repost"] if (item or {}).get("reason") else []
        out.append({
            "guid": uri,
            "link": f"https://bsky.app/profile/{handle}/post/{rkey}" if handle else None,
            "title": text[:MAX_TEXT_TITLE],
            "summary": text,
            "published_raw": record.get("createdAt"),
            "updated_raw": None,
            "outlet": handle,
            "categories": cats,
        })
    return out


# ── iCalendar release schedules (e.g. BLS) ───────────────────────────────────────────

_TZ_ALIASES = {"US-Eastern": "America/New_York", "Eastern Standard Time": "America/New_York",
               "US/Eastern": "America/New_York"}


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _ics_unescape(v: str) -> str:
    return v.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def ics_time(params: dict, value: str) -> tuple[str | None, str]:
    """(UTC ISO or None, quality) for a DTSTART. Floating times are not guessed."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return None, "date_only"
    m = re.fullmatch(r"(\d{8}T\d{6})(Z?)", value)
    if not m:
        return None, "unparseable"
    local = datetime.strptime(m.group(1), "%Y%m%dT%H%M%S")
    if m.group(2):
        return local.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "explicit"
    tzid = params.get("TZID")
    if not tzid:
        return None, "no_timezone"
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(_TZ_ALIASES.get(tzid, tzid))
    except Exception:
        return None, "unknown_zone"
    return local.replace(tzinfo=zone).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "explicit"


def parse_ics(content: bytes) -> list[dict]:
    """VEVENTs as scheduled items. The scheduled time is not a publication
    time: it goes into categories as scheduled_at:<UTC ISO> and published_raw
    stays empty (first_seen_at records when the schedule was known)."""
    text = content.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text[:2000]:
        raise ValueError("not an iCalendar body")
    out, ev = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            ev = {}
            continue
        if line == "END:VEVENT":
            if ev is not None and ev.get("SUMMARY"):
                when, quality = ics_time(*ev.get("DTSTART", ({}, "")))
                cats = ["scheduled", f"scheduled_time_quality:{quality}"]
                if when:
                    cats.append(f"scheduled_at:{when}")
                elif ev.get("DTSTART"):
                    cats.append(f"scheduled_raw:{ev['DTSTART'][1]}")
                out.append({
                    "guid": ev.get("UID") or None,
                    "link": ev.get("URL") or None,
                    "title": _ics_unescape(ev["SUMMARY"][1]),
                    "summary": _ics_unescape(ev.get("DESCRIPTION", ({}, ""))[1]),
                    "published_raw": None,
                    "updated_raw": None,
                    "outlet": None,
                    "categories": cats,
                })
            ev = None
            continue
        if ev is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, *pairs = head.split(";")
        params = dict(p.split("=", 1) for p in pairs if "=" in p)
        name = name.upper()
        if name in ("UID", "URL"):
            ev[name] = value.strip()
        elif name in ("SUMMARY", "DESCRIPTION", "DTSTART"):
            ev[name] = (params, value)
    return out


PARSERS = {
    "federal_register": parse_federal_register,
    "gdelt": parse_gdelt,
    "bluesky": parse_bluesky,
    "ics": parse_ics,
    "paid": parse_paid_listing,
}
