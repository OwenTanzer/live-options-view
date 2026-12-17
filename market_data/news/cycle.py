"""One MediaFlow collection run on a 15-minute cadence.

Each run fetches every enabled source's current listing and archives only
what is new or changed since the last run (relevance = current listing minus
identity state; unchanged entries produce no record). There is no terms
gate: all enabled sources run. Durability comes from the archive spool + lease (collect_once
owns lease, spool recovery, history verification, and commit). Retry is the RSS
2-retry backoff plus the next cycle; concurrency is FetchPool 4/180s for HTTP
and serial one-browser-slot for archive.is work.

Two pipelines share this cycle, selected by backend:

  archiveis     The original pipeline. Paid wires go straight through
                archive.is; everything else is direct-first with an
                archive.is snapshot fallback.
  annas_archive The parallel pipeline (2026-12-17). The paid wires are
                Anna's Archive magazine searches instead
                (registry.annas_archive_sources(), adapters/annas_archive.py);
                direct sources stay direct, with NO Anna's fallback — search
                results are not feed/listing HTML, and substituting stale
                magazine records for a failed feed would pollute the archive.
                Anna's entries are metadata only, issue date unverified.

BUILD ONLY: no schedule is switched on for either pipeline.
"""

from __future__ import annotations

import time

from . import archive, config, registry
from .adapters import rss
from .adapters.annas_archive import fetch_search_with_retry, query_from_url
from .adapters.archiveis import ArchivedPage, fetch_archived_with_retry
from .adapters.rss import FetchError

# 15-minute cadence. Defined for operators; NOT installed - this is build only.
CYCLE_INTERVAL_S = config.INTERVAL_S  # 900
CYCLE_CRON = "*/15 * * * *"

BACKENDS = ("archiveis", "annas_archive")


def build_fetch(catalog: dict[str, registry.Source], backend: str = "archiveis",
                *, archive_fetch=None, annas_fetch=None, direct_fetch=None):
    """Return fetch(url, timeout) over the given catalog.

    Builds url -> source; if two sources ever share a URL, the first wins.
    The *_fetch arguments inject the archive.is / Anna's Archive / direct
    transports for tests; production uses the real helpers.
    """
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}; expected one of {BACKENDS}")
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
        page: ArchivedPage = (archive_fetch or fetch_archived_with_retry)(url)
        return rss.FetchResponse(
            200,
            page.html.encode("utf-8"),
            via="archiveis",
            archive_url=page.archive_url,
            archived_at=page.archived_at,
        )

    def _annas_response(url: str) -> rss.FetchResponse:
        # The source URL is already an Anna's Archive search URL in the
        # annas catalog; a bare outlet URL (paid kind reaching this
        # backend) is turned into a slug search instead of fetched.
        target = url if "annas-archive" in url or "/search?" in url \
            else query_from_url(url)
        page = (annas_fetch or fetch_search_with_retry)(target)
        return rss.FetchResponse(
            200,
            page.html.encode("utf-8"),
            via="annas_archive",
            archive_url=page.search_url,
            archived_at=None,  # a search page has no archive timestamp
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

        if backend == "annas_archive":
            # Anna's sources (and any paid wire that reaches this backend)
            # go straight to Anna's Archive search; no direct attempt.
            if kind in ("annas_archive", "paid"):
                return _annas_response(url)
            # Direct sources stay direct. No Anna's fallback (see module
            # docstring): a failed feed is recorded as failed.
            return (direct_fetch or rss.http_fetch)(url, timeout)

        # Paid wires go straight through archive.is (no direct attempt).
        if kind == "paid":
            return _archive_response(url)

        # Direct-first for everything else.
        try:
            resp = (direct_fetch or rss.http_fetch)(url, timeout)
        except FetchError as exc:
            return _fallback(url, exc)

        if resp.status != 200:
            return _fallback(url, FetchError(f"http status {resp.status}"))
        return resp

    return fetch


def run(store, spool_root, clock, *, sleep=time.sleep,
        break_stale_lease: bool = False,
        budget_s: float = config.CYCLE_BUDGET_S,
        use_checkpoint: bool = True,
        backend: str = "archiveis",
        catalog: dict[str, registry.Source] | None = None):
    """Execute one 15-minute run on the chosen pipeline.

    Delegates the lease, spool recovery, history verification and commit
    protocol entirely to archive.collect_once. With no explicit catalog,
    backend="annas_archive" runs registry.annas_archive_sources() and
    backend="archiveis" runs the enabled registry, as before.
    """
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}; expected one of {BACKENDS}")
    if catalog is not None:
        sources = catalog
    elif backend == "annas_archive":
        sources = registry.annas_archive_sources()
    else:
        sources = registry.enabled_sources()
    if not sources:
        raise ValueError("no enabled sources; nothing to collect")

    fetch = build_fetch(sources, backend=backend)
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
