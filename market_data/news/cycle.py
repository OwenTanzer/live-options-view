"""One MediaFlow collection run on a 15-minute cadence.

Each run fetches every enabled source's current listing and archives only
what is new or changed since the last run (relevance = current listing minus
identity state; unchanged entries produce no record). There is no terms
gate: all enabled sources run. Durability comes from the archive spool + lease (collect_once
owns lease, spool recovery, history verification, and commit). Retry is the RSS
2-retry backoff plus the next cycle; concurrency is FetchPool 4/180s for HTTP
and serial one-browser-slot for archive.is work.

BUILD ONLY: no schedule is switched on.
"""

from __future__ import annotations

import time

from . import archive, config, registry
from .adapters import rss
from .adapters.archiveis import ArchivedPage, fetch_archived_with_retry
from .adapters.rss import FetchError

# 15-minute cadence. Defined for operators; NOT installed - this is build only.
CYCLE_INTERVAL_S = config.INTERVAL_S  # 900
CYCLE_CRON = "*/15 * * * *"


def build_fetch(catalog: dict[str, registry.Source]):
    """Return fetch(url, timeout) over the given catalog.

    Builds url -> source; if two sources ever share a URL, the first wins.
    """
    url_map: dict[str, registry.Source] = {}
    for src in catalog.values():
        if src.url and src.url not in url_map:
            url_map[src.url] = src
        # else: duplicate URL - first registration wins, later ones ignored.

    def _archive_response(url: str) -> rss.FetchResponse:
        # Close-and-reopen retry (2026-12-07): if archive.is shows a
        # challenge page or has no snapshot yet, close the browser, reopen
        # a fresh one, and try again — up to ARCHIVE_MAX_ATTEMPTS this
        # cycle, then the next cycle retries again until the article lands.
        # No image challenge is solved; each fresh attempt draws a new
        # challenge, and some pass with the checkbox alone.
        page: ArchivedPage = fetch_archived_with_retry(url)
        # FetchResponse gains via/archive_url/archived_at in the rss.py change
        # that lands with the archive.is helper; construct with those kwargs.
        return rss.FetchResponse(
            200,
            page.html.encode("utf-8"),
            via="archiveis",
            archive_url=page.archive_url,
            archived_at=page.archived_at,
        )

    def _fallback(url: str, original: FetchError) -> rss.FetchResponse:
        try:
            return _archive_response(url)
        except Exception:
            # Fallback failed: re-raise the original FetchError so fetch_source
            # records fetch_error and the RSS retry loop applies.
            raise original from None

    def fetch(url: str, timeout: float) -> rss.FetchResponse:
        src = url_map.get(url)
        kind = src.kind if src is not None else "rss"

        # Paid wires go straight through archive.is (no direct attempt).
        if kind == "paid":
            return _archive_response(url)

        # Direct-first for everything else.
        try:
            resp = rss.http_fetch(url, timeout)
        except FetchError as exc:
            return _fallback(url, exc)

        if resp.status != 200:
            return _fallback(url, FetchError(f"http status {resp.status}"))
        return resp

    return fetch


def run(store, spool_root, clock, *, sleep=time.sleep,
        break_stale_lease: bool = False,
        budget_s: float = config.CYCLE_BUDGET_S,
        use_checkpoint: bool = True):
    """Execute one 15-minute run.

    Delegates the lease, spool recovery, history verification and commit
    protocol entirely to archive.collect_once.
    """
    sources = registry.enabled_sources()
    if not sources:
        raise ValueError("no enabled sources; nothing to collect")

    fetch = build_fetch(sources)
    return archive.collect_once(
        store,
        spool_root,
        fetch,
        clock,
        source_set=sources,
        sleep=sleep,
        break_stale_lease=break_stale_lease,
        budget_s=budget_s,
        use_checkpoint=use_checkpoint,
    )
