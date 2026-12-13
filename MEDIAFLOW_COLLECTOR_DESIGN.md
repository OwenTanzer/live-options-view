# MEDIAFLOW_COLLECTOR_DESIGN.md

Design for the MediaFlow news collector: a Python archive pipeline for QQQ 0DTE options research that drives the KE TypeScript Puppeteer tool as an external browser worker. This document records the settled decisions and the interfaces between modules. It is a build-only design — nothing described here is scheduled or running.

## 1. Purpose & Scope

MediaFlow collects news from the 83 configured sources plus paid wires, appends it to the live-options-view `market_data/news/` archive, and exposes it for as-of reads and the price join. It is **collection and delivery only**; classification, sentiment, bot detection, and any analysis belong to the academic collaborator. Only news sources are in scope; social sources (X, Bluesky, Reddit, YouTube) are excluded.

## 2. Settled Decisions

These are recorded as final and are not reopened.

| # | Decision | Consequence |
|---|----------|-------------|
| 1 | Enable **all 83** configured sources | `enabled` gates collection; every enabled source runs. |
| 2 | **15-minute runs** | Each run fetches every enabled source's current listing and archives only what is new or changed since the last run. Relevance = current listing minus identity state. Unchanged entries produce no record. `INTERVAL_S=900`; the `PILOT_*` values (1800s / `*/30 * * * *`) are superseded and informational only. |
| 3 | **Direct first, archive.is fallback** | Try the source directly (including its API); only when an article cannot be accessed directly use archive.is, recording archive.is origin + original URL + archive timestamp. |
| 4 | **Paid sources go straight through archive.is** | Reuters, AP, Bloomberg, Dow Jones have NO credential slots, NO env config, NO keys, NO deferred-key design. This **supersedes inventory §9/§14/§16**; OA-251 is not a dependency for paid collection. |
| 5 | **Build only** | Nothing runs; no cron/schedule is switched on. Launchers and CLIs may exist but must not be scheduled. |
| 6 | **archive.is is listing-first for API / inaccessible sources** | For a source using an API or that cannot be accessed directly, the archive.is path takes the relevant section/category link as input — not an individual article URL. From the returned section/category listing, the caller picks the specific articles relevant to the current MediaFlow focus: politics, QQQ, and the stock market in general (the focus expands to other things later). Section/category URLs are never invented: the paid wires' section URLs are still to be confirmed, so the configured/placeholder listing URLs stand until then. |

## 3. Architecture & the Python ↔ TypeScript Seam

The collector is **Python**; the browser stack is **not ported to Python**.

- **Python owns** orchestration, the registry, fetching/parsing for HTTP/API kinds, normalization, identity state, and the archive (spool → manifest → commit).
- **TypeScript (KE repo) owns** browser automation only: Puppeteer + stealth, page loading, and raw response capture.

The seam is a **thin CLI wrapper added to the KE repo**. Python invokes it as a subprocess for each browser/archive.is job; the two processes exchange NDJSON over stdio and share nothing else.

**Wrapper contract** (implemented in KE, e.g. `scripts/mediaflow-fetch`, wired as `npm run mediaflow-fetch`):

- **Input:** one JSON job per line: `{"op":"fetch_archived","url":"<original-or-archive-url>","source_id":"<id>"}`.
- **Output:** one JSON result per line: `{"source_id","status":"ok|error","archive_url","archived_at","raw_path","http_status","error"}`.
- **Behaviour:** processes jobs **serially, one browser slot**; uses `browserPool` (one browser slot, a fresh browser per job, closed afterwards) + a small snapshot capture in the wrapper that saves the raw body and reports `raw_path`. `baseInterceptor` itself is not reused: it JSON-parses every body for X GraphQL, so it cannot carry HTML; the wrapper's capture follows the same response-listener + raw-file pattern for HTML documents. Writes nothing to the database; the Python side owns all archiving.
- **Queueing:** no cross-process queue. `jobQueue`/`jobProcessor` are, at most, ephemeral in-process dispatch inside the wrapper and are never the durable layer.

Python calls this wrapper from `adapters/archiveis.py` via `subprocess`, one job at a time. It never imports browser code. If the wrapper or browser is unavailable, the job fails and is retried on the next cycle (§7).

## 4. Module Map

**New files**

| File | Responsibility |
|------|----------------|
| `market_data/news/registry.py` | Authoritative `SOURCES` catalog: the 83 RSS feeds, API kinds, and paid wires; each with `kind` and `via`. Provides `enabled_sources()`. Passed to `collect_once(source_set=...)`. |
| `market_data/news/cycle.py` | One 15-minute run: acquire lease, commit spool leftovers, verify committed runs, rebuild identity, build the source-aware `fetch` callable, invoke `collect_once`. |
| `market_data/news/adapters/archiveis.py` | `fetch_archived(url)` — subprocess bridge to the KE wrapper; returns html + archive URL + archived_at. |
| `market_data/news/adapters/paid.py` | Paid adapters: fetch Reuters/AP/Bloomberg/Dow Jones **via archive.is only**; emit raw entry dicts. |

**Changed files**

| File | Change |
|------|--------|
| `market_data/news/config.py` | Feed lists remain the definition source; expose all 83 as enabled. `registry.py` becomes the runtime catalog; `config_digest()` continues to fingerprint the effective config. `INTERVAL_S=900` rules; drop reliance on `ENABLED_SOURCE_NAMES`/`PILOT_*` for gating. |
| `market_data/news/__main__.py` | Wire `source_set=registry.enabled_sources()` into `collect-once`; `sources` lists registry with kind and via; add `cycle` entry point. No command schedules anything. |
| `market_data/news/README.md` | Document registry, cycle, archive.is/paid paths, and the build-only status. |

## 5. Interfaces

### 5.1 `registry.SOURCES`

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    streams: tuple[str, ...]        # ("oil",), ("ai_buildout",), or both
    enabled: bool = True            # all 83 enabled (decision 1)
    kind: str = "rss"               # see kind values below
    via: str = "direct"             # "direct" | "archiveis"
    lane: str = "existing"          # "existing" | "official" | "general_media" | "discovery"
    access: str = "existing"        # "existing" | "enabled" | "pending_reuse" | "unverified"
    note: str = ""                  # verification evidence / activation condition

SOURCES: dict[str, Source]  # id -> Source; a dict, because archive.collect_once(source_set=...)
                         # passes the catalog to config.enabled_sources / config_digest, which call .values() on it

def enabled_sources() -> dict[str, Source]:
    """Every enabled source, as an id -> Source dict."""
```

**`kind` values:** `"rss"`, `"federal_register"`, `"gdelt"`, `"ics"`, `"paid"`.
- `"rss"` / `"federal_register"` / `"gdelt"` / `"ics"` route to existing `rss.fetch_source` / `api.PARSERS` (pure parsers, no network/clock).
- `"paid"` routes to `adapters/paid.py`, which retrieves via `archiveis.fetch_archived` and returns raw entries.
- `"bluesky"` is intentionally absent (social, out of scope).

**Free same-day expansion (2026-12-13):** 34 sources from the shared
free-same-day-sites doc, tiered by that doc's guardrail ("before
automating: confirm reuse and allowed request rates … no feed has been
activated"). `lane="official"` (9 primary-source feeds: Fed
monetary/speeches/testimony, BoE, BoJ, ECB, TreasuryDirect MSPD, Nasdaq
Trader halts/headlines) is enabled. `lane="general_media"` (19 verified
free feeds): the 15 giving same-day full text in the feed or at the
linked article (2026-12-13 check) are enabled; the 4 whose article
returned 403 stay disabled with `access="pending_reuse"`.
`lane="discovery"` (6 routes that did not verify as feeds, or duplicate an
enabled feed) is catalogued disabled with `access="unverified"` and the
observed failure in `note`. Paywalled outlets, key-required APIs and
evaluation-only corpora are not registry lines. Full mapping, Dec 13
verification table, conflicts with the paid lane, and the activation
checklist: `MEDIAFLOW_FREE_SOURCES.md`. Registry total 124, enabled 114.

### 5.2 `archiveis.fetch_archived(url)`

```python
@dataclass
class ArchivedPage:
    html: str          # retrieved article body
    archive_url: str   # archive.is snapshot URL (the origin actually used)
    archived_at: str | None  # ISO 8601 UTC snapshot timestamp, or None (never guessed)

def fetch_archived(url: str, *, timeout: float = config.REQUEST_TIMEOUT_S,
                   wrapper=None) -> ArchivedPage:
    """Fetch an archive.is snapshot; HTTP first, browser fallback second.
    Raises FetchError if no reachable snapshot is returned."""
```

Two levels: (1) a direct HTTP snapshot via `https://archive.is/newest/<url>` (urllib, same bounds as the RSS fetcher; 403/429/503 or an empty body counts as blocked); the snapshot timestamp is parsed from the final snapshot URL and is None when the URL carries none — never guessed. (2) If HTTP fails, the KE mediaflow-fetch wrapper is invoked as a subprocess (NDJSON job/result per design §3); it is built in the KE repo (`scripts/mediaflow-fetch`, wired as `npm run mediaflow-fetch`), and if it is absent a clear FetchError is raised rather than crashing. The returned `archive_url` and `archived_at` are recorded on the entry so as-of reads can distinguish fallback-retrieved content and provenance.

For an API source or a source that cannot be accessed directly, the URL passed here is the relevant section/category listing link (decision 6): the snapshot returned is the listing page, and the caller picks the specific articles relevant to the current focus (politics, QQQ, the stock market in general) from it. Section/category URLs are never invented — the paid wires' section URLs are still to be confirmed, so the configured/placeholder listing URLs stand until then.

### 5.3 Paid adapters → raw entry dicts

`adapters/paid.py` exposes one adapter per wire; each returns a list of raw entry dicts with exactly these keys:

```python
{
    "guid": str,          # stable identity (article URL or wire id)
    "link": str,          # canonical URL (original, not archive.is)
    "title": str,
    "summary": str,
    "published_raw": str, # as supplied; never guessed
    "updated_raw": str,   # as supplied; never guessed
    "outlet": str,        # wire name (e.g. "Reuters")
    "categories": list[str],  # include via:archiveis, archive_url:<...>, archived_at:<...>,
                              # and any wire-supplied tags
}
```

Because paid sources run straight through archive.is (decision 4), every paid entry carries `via:archiveis` plus `archive_url` and `archived_at` in `categories`.

### 5.4 The source-aware fetch path

`collect_once` takes one url-level `fetch(url, timeout) -> FetchResponse` — the same contract as `rss.http_fetch` — and internally calls `rss.fetch_all`, which calls `rss.fetch_source(source, fetch, clock, sleep)` per source. Kind dispatch happens in two places:

- **Parser dispatch (existing):** `rss.parser_for(source)` routes on `source.kind` to `api.PARSERS[kind]`. Paid sources use `kind="paid"` with `PARSERS["paid"] = paid.parse_listing`, which parses the archived front-page HTML into raw entry dicts.
- **Fetch dispatch (new, in `cycle.py`):** `cycle.build_fetch(catalog)` returns a `fetch(url, timeout)` closure over the source catalog. For a URL belonging to a `kind="paid"` source it calls `archiveis.fetch_archived(url)` and returns the archived HTML as a 200 `FetchResponse` marked `via="archiveis"`. For direct kinds it calls `rss.http_fetch`; on `FetchError` or a non-200 response it falls back once to `archiveis.fetch_archived(url)` and returns the snapshot body marked `via="archiveis"`. The RSS layer's own retry loop still applies; the fallback runs inside each fetch attempt, so a direct failure is retried via the snapshot rather than re-hitting the dead origin.
- **Provenance (small change to `rss.py`):** `FetchResponse` gains `via: str = "direct"`, `archive_url: str | None = None`, `archived_at: str | None = None`. When `via == "archiveis"`, `fetch_source` stamps every parsed entry's categories with `via:archiveis`, `archive_url:<...>`, `archived_at:<...>` before returning, so the provenance survives normalization into the observation.

HTTP kinds use the RSS `FetchPool` (4 workers, 180 s budget, 20 s timeout, 2 retries). Paid kinds and fallback retrievals go through `archiveis.fetch_archived` one URL at a time (serial, one browser slot).

### 5.5 Invoking `collect_once` per run

`archive.collect_once` treats `source_set` as the catalog, replacing `config.SOURCES`:

```python
archive.collect_once(
    store=store,
    spool_root=spool_root,
    fetch=cycle.build_fetch(registry.enabled_sources()),
    clock=clock.now,
    source_set=registry.enabled_sources(),   # replaces config.SOURCES
)
```

One 15-minute run calls `collect_once` **once** with the full enabled `source_set`. Inside, `collect_once` iterates the sources, calls `fetch(url, timeout)` for each through `fetch_all`, and archives only new/changed entries (identity state dedups unchanged ones, which produce no record).

## 6. The 15-Minute Run

`cycle.run()` executes, in order:

1. **Acquire** the `WriterLease` (single writer).
2. **Commit** any spooled run left by an interrupted process.
3. **Verify** committed runs and rebuild identity state; a corrupt committed run stops collection.
4. **Resolve** `registry.enabled_sources()` — every enabled source.
5. **Fetch** each enabled source's current listing via the source-aware `fetch`.
6. **Normalize/classify/archive** through `collect_once` (classifier failure leaves revisions pending, never blocks archiving).
7. **Write** objects + draft manifest to the spool.
8. **Upload + read back** each object against its SHA-256, then write `manifest.json` — this is the commit.
9. **Stamp** `committed_at` in `commit.json` only after the manifest read-back.

The process is driven externally by a 15-minute timer when enabled; **no schedule is switched on in this build** (decision 5).

## 7. Concurrency, Retry, Durability (Settled)

**Durability.** The **archive spool + lease is the durable layer**: spool → manifest → commit, with spooled leftovers committed on the next start. The TS in-memory `jobQueue` is **ephemeral dispatch only** and is never relied on for durability.

**Retry.** No job-level retry. HTTP fetches use the RSS layer's built-in **2 retries with 2 s/4 s backoff** (20 s timeout). Anything still failing is recorded as `failed_entries`, the run becomes `partial`, and the entry is **re-attempted on the next 15-minute cycle** via identity state. Browser/archive.is failures fail their job and are retried next cycle.

**archive.is close-and-reopen retry (2026-12-07).** archive.is gates fresh
captures behind a reCAPTCHA check, and every fresh attempt draws a new
challenge — sometimes an image challenge (e.g. "Select all squares with
buses"), sometimes just the checkbox, which can pass with no image challenge
at all. Proven 2026-12-07 on the laptop: a fresh headed-Chrome attempt
captured the Bloomberg Hochul article in full (snapshot
https://archive.li/pv8Pa, 7 Dec 2026 19:35:25 UTC) after earlier attempts on
other articles drew image challenges that expired. The pipeline does NOT
solve image challenges. Instead, `cycle.py` calls
`archiveis.fetch_archived_with_retry`: a challenge page, a "No results" page,
or any fetch error counts as a failed attempt — close the browser, reopen a
fresh one, and try again, up to `config.ARCHIVE_MAX_ATTEMPTS` (5) per cycle
with backoff (2, 4, 8, 16 s). A challenge page is never returned as a
snapshot (`_is_challenge_page` / `_looks_like_snapshot`); the wrapper also
reports the challenge kind and saves a screenshot of it, and submits the URL
for a fresh capture when `newest/` has no snapshot yet. The next 15-minute
cycle retries again, so an article is retried until it lands.

**Concurrency.** HTTP work uses the **`FetchPool` of 4 workers / 180 s cycle budget**. Browser and archive.is work (paid sources, fallback retrieval) is **serial through one browser slot**, one `fetch_archived` at a time; the wrapper reuses a single browser and its in-process queue is ephemeral. Browser capacity errors (the pool throws at capacity) surface as failed jobs, retried next cycle.

## 8. Build-Only Status

- No cron, launcher, or schedule is enabled; `launch.py` and CLIs may be present but are not wired to a timer.
- The KE `mediaflow-fetch` wrapper is built and callable on demand; its `schedulerService` is not used to start MediaFlow runs.
- Nothing writes to a production archive until an operator starts a cycle.

## 9. Out of Scope

- The FROZEN ML analysis subsystem (`mlClassificationService`, annotation/labeling/bot detection) — dropped.
- The React frontend — dropped.
- Social sources and social job types — dropped.
- Analysis, sentiment, signal construction, and backtesting — the academic collaborator's responsibility.