# MEDIAFLOW_TOOL_INVENTORY.md

*Built from the KE social data scraper (KingEnderdragon/KE-social-data-scraper) inventory on 2026-12-05, section by section via DeepSeek (OpenCode, deepseek-flash, session ses_db6931297ffe9GiDyf4uRVVPNz).*

## 1. Purpose & Scope

This document inventories the reusable components of the KE social data scraper repo — its TypeScript + Express services, Puppeteer-with-stealth browser layer, raw GraphQL response archiver, async job queue, seed-list collection, cron scheduling, and Postgres + pgvector persistence — and assesses how each can be repurposed for MediaFlow, a multi-source news archive built to support QQQ 0DTE options research.

The scope of the catalogue is deliberately narrow. MediaFlow's target is the live-options-view `market_data/news/` archive and its contract: append-only storage, first-seen timestamps, revision detection, as-of reads, and price joins back to the options data. The inventory therefore evaluates each KE component against that target contract rather than against the social-scraper's original requirements, and it records a reuse verdict (reuse, adapt, replace, or drop) for every tool.

Two boundaries define what is included. First, MediaFlow is a data collection and delivery system only; it is not an analytics or research platform. Any analysis of the archived news — event studies, sentiment modelling, signal construction, backtesting — belongs to the academic collaborator and is explicitly out of scope here. Second, only news sources are in scope; social sources and the social-specific KE modules that served them are excluded from consideration.

The intended reader is the engineer building the MediaFlow collector, who needs to know which existing pieces carry over intact, which need adaptation, and which must be built from scratch.

## 2. Source Repo Snapshot

The KE social data scraper is the private package `twitter-api-ts` (version 0.0.0), a TypeScript + Express service whose `src/app.ts` is the Express entry point, organised into `src/services/`, `src/routes/`, and `src/types/`, with a `scripts/` directory holding one CLI script per collection task. Its npm scripts define the operating model: `dev` runs `nodemon --exec ts-node src/app.ts`, `build` runs `tsc`, `start` runs `node dist/app.js`, and the per-task scripts are `load-tweets`, `collect-seeds`, `backfill-edges`, `annotate`, `claims`, `sync-subjects`, `collect-youtube`, `collect-reddit`, `login`, and `import-cookies`. The runtime stack assumes Express 5.1.0 for the API layer; Puppeteer 24.20.0 with `puppeteer-extra` 3.3.6 and `puppeteer-extra-plugin-stealth` 2.11.2 for stealth browser collection; Postgres via `pg` 8.16.3 with `pgvector` 0.2.1 for storage and vector embeddings; `cron` 3.1.7 for scheduled collection; `dotenv` 17.2.2 for configuration; and `uuid` 13.0.0 for identifiers. Development tooling is TypeScript ~5.8.3 with ts-node 10.9.2, plus a Vite 7.1.2 + React 18.3.1 frontend.

## 3. Target System Fit

MediaFlow's news collector is not a like-for-like port of the social scraper; it must satisfy the live-options-view `market_data/news/` archive contract, which imposes ordering, durability, and read semantics that a social collection pipeline does not. The archive is described as "durable, append-only," following a spool → immutable objects → manifest-last flow under `news/v1/`: each run lives at `runs/YYYY-MM-DD/{run_id}/` and contains `observations.jsonl.gz`, `classifications.jsonl.gz`, `manifest.json` (written after the objects and therefore the commit point), and `commit.json` as an availability record, with `index/`, `latest.json`, and a `_writer/lease.json` single-writer lease. The central invariant is that "a run is committed only when its manifest exists and every object it names reads back with the recorded size and SHA-256" — so collection must be verifiable and durable before it is visible, not merely fired-and-forgotten.

Where the social scraper centres on browser-driven capture and downstream enrichment, the news collector must map onto the archive's modular responsibilities: `config.py` (sources/streams/rules), `adapters/rss.py` (parsing with bounded fetching), `normalize.py` (identity and revisions), `classify.py` (versioned rules classification), `archive.py` (stores/lease/spool/commit), `reader.py` (as-of reads), `join.py` (news × prices), `companies.py` (deterministic ticker mapping), and `performance.py` (forward performance at 5m/30m/1h/1d). The reusable KE components therefore must be judged against these responsibilities — particularly append-only commit discipline, single-writer leasing, size-and-hash verification, revision handling, as-of reads, and the price join — rather than against social collection patterns. Analysis remains outside this boundary; the collector only produces the committed archive those downstream modules consume.

## 4. Archive Model Requirements

The append-only store rests on three non-negotiables — first-seen timestamps, revision tracking, and as-of reads — each anchored in the record model. First-seen is captured by two fields: `observed_at` is when the collector received a given revision, and `first_seen_at` is when it first saw the story; together they let the archive distinguish the moment of ingestion from the moment of story origin, and every commit carries `run_id`, `adapter_version`, `config_digest`, and `source_streams` as provenance so that first-seen data is attributable to a specific collector state.

Revision tracking is a first-class chain, not an edit-in-place: `item_id` is a stable identity for a source and story (with `identity_quality` of `url` for a canonical URL, `guid`, or `weak` for a normalized title), and `revision_id` / `previous_revision_id` / `payload_digest` form the chain. The payload is title, excerpt, raw source times, canonical URL, and categories; a category-only change is still a new, dated revision. Time fields are handled conservatively — `published_raw` / `published_at` / `updated_raw` / `updated_at` / `time_quality`, where a missing or zone-less time becomes null with a reason (`missing`, `no_timezone`, `unknown_offset`, `unknown_zone`, `date_only`, `unparseable`). An unchanged entry produces no record, and an entry that fails to normalize produces no record — it is counted as `failed_entries` and the run status becomes `partial`.

As-of reads depend on this append-only revision history being trustworthy end to end. The archive protocol enforces that trust: take the writer lease; commit any spooled run left by an interrupted process; verify committed runs and rebuild identity state, where a corrupt committed run stops collection; fetch, normalize, and classify (classifier failure leaves revisions pending and never blocks archiving); write objects and a draft manifest to the spool; upload each object and read it back against its SHA-256 before writing `manifest.json`, which is the commit; and stamp `committed_at` in `commit.json` only after the manifest read-back. Because nothing is visible until the manifest exists and every named object verifies, a recorded `first_seen_at` can never point at a partial or corrupt observation, which is precisely what as-of reads require.

## 5. Source Inventory

Sources are defined by the `Source` dataclass in `market_data/news/config.py` — `{id, name, url, streams, enabled=False, kind="rss"}` — with 83 sources configured from the oil + ai_buildout prototypes; only 4 are enabled (OilPrice.com, EIA Today in Energy, TechCrunch, Ars Technica) and 79 remain configured but disabled until a release step enables one. Parsing is dispatched by `parser_for(source)` in `adapters/rss.py`, which returns `parse_feed` for kind `"rss"` and otherwise `PARSERS[kind]` — where `PARSERS = {federal_register, gdelt, bluesky, ics}` in `adapters/api.py`. The inventory below covers news sources only; social sources (Bluesky) are excluded, and archive.is is a fallback path rather than a registered source.

**Free, no-key sources (in scope)**

| Source | Category | Access method | Key status |
|---|---|---|---|
| Federal Register | Free no-key | API parser (`federal_register`) | No key |
| GDELT | Free no-key | API parser (`gdelt`) | No key |
| Release calendars | Free no-key | iCalendar parser (`ics`) | No key |
| OilPrice.com | Free no-key (enabled RSS) | RSS parser (`parse_feed`) | No key |
| EIA Today in Energy | Free no-key (enabled RSS) | RSS parser (`parse_feed`) | No key |
| TechCrunch | Free no-key (enabled RSS) | RSS parser (`parse_feed`) | No key |
| Ars Technica | Free no-key (enabled RSS) | RSS parser (`parse_feed`) | No key |

**Paid sources (in scope, not yet integrated)**

| Source | Category | Access method | Key status |
|---|---|---|---|
| Reuters | Paid | No parser | No key yet |
| AP | Paid | No parser | No key yet |
| Bloomberg | Paid | No parser | No key yet |
| Dow Jones | Paid | No parser | No key yet |

**API sources (in scope)**

| API | Category | Access method | Key status |
|---|---|---|---|
| federal_register | API | `PARSERS["federal_register"]` | No key |
| gdelt | API | `PARSERS["gdelt"]` | No key |
| ics (release calendars) | API | `PARSERS["ics"]` | No key |
| bluesky | Social — out of scope | `PARSERS["bluesky"]` | Excluded |

**Fallback**

| Path | Category | Access method | Key status |
|---|---|---|---|
| archive.is | Fallback (not a registered source) | Fallback retrieval for inaccessible articles | No key |

Note on configuration: the 79 disabled sources are present but inactive until a release step enables them. For every enabled source, every entry is archived; stream membership (the two streams, `oil` — Geopolitical Oil — and `ai_buildout` — AI Buildout) is enrichment, not a collection filter.

## 6. Tool Inventory (Reusable Components)

| Component | Original role | Reuse verdict |
|---|---|---|
| `src/app.ts` | Express entry point / wiring | Adapt (re-host news routes) |
| `services/browserPool` | Browser instance pool | Reuse |
| `services/baseInterceptor` | Base request/response interceptor | Adapt |
| `services/graphqlArchiveInterceptor` | Raw GraphQL response archiving (typed, X-specific) | Adapt or drop |
| `services/jobQueue` | Async job queue | Reuse |
| `services/jobProcessor` | Job execution / processing loop | Adapt |
| `services/schedulerService` | Cron scheduling | Reuse |
| `services/databaseService` | Postgres + pgvector persistence | Reuse |
| `services/jobHistoryService` | Job run history | Reuse |
| `services/tweetIngestionService` | X-specific ingestion | Adapt or drop |
| `services/mlClassificationService` | ML analysis subsystem (FROZEN) | Drop |
| `services/scraper` (`TwitterScraper`) | X-specific scraping class | Adapt or drop |
| `routes/jobs` | Job control API | Reuse |
| `routes/schedules` | Schedule control API | Reuse |
| `routes/history` | Run history API | Reuse |
| `routes/tweets`, `profiles`, `search`, `authors`, `graph`, `links` | X-specific data APIs | Drop |
| `routes/analysis` | Analysis API | Drop |
| `routes/claims`, `topics`, `labeling`, `classification`, `templates` | Labeling / classification / bot-detection APIs | Drop |
| `routes/utils` | Shared route utilities | Adapt |
| `scripts/collect_seeds` | Seed-list collection | Reuse |
| `scripts/load_tweets_to_db` | Loader | Adapt (news loader) |
| `scripts/backfill_interaction_edges` | Interaction edge backfill (X-specific) | Adapt or drop |
| `scripts/backfill_reddit_edges` | Reddit edge backfill (social) | Drop |
| `scripts/annotate_posts` | Annotation / labeling | Drop |
| `scripts/claims` | Claims extraction | Adapt or drop |
| `scripts/find_profile_links` | Profile-link discovery (X-specific) | Adapt or drop |
| `scripts/relink_content` | Content relinking | Adapt |
| `scripts/sync_subjects` | Subject sync | Adapt |
| `scripts/collect_youtube` | YouTube collection (social) | Drop |
| `scripts/collect_reddit` | Reddit collection (social) | Drop |
| `scripts/login` | Browser login / auth | Adapt |
| `scripts/import-cookies` | Cookie import / auth | Adapt |
| `package.json` scripts `dev` / `build` / `start` | Build & run lifecycle | Reuse |
| `package.json` scripts `load-tweets`, `collect-seeds`, `backfill-edges`, `annotate`, `claims`, `sync-subjects`, `collect-youtube`, `collect-reddit` | Per-task CLIs (mirror `scripts/`) | Follow verdicts of underlying scripts |
| React + Vite frontend (`react`, `vite`) | Web UI | Drop |

Verdict summary: browser, queue, scheduler, database, seed, and loader machinery are reused or adapted; X-specific scraper and typed interceptors are adapted or dropped; the ML classification/labeling/bot-detection subsystem is dropped as FROZEN; the React frontend is dropped.

## 7. Per-Tool Assessment

### `browserPool` (`src/services/browserPool.ts`)

**What it does:** Manages Puppeteer browsers built on `puppeteer-extra` with `StealthPlugin`, holding a set of `BrowserProfile` records — `{id, name, cookiesPath, isActive, browser, page, isAuthenticated}` — loaded from `profiles.json`, with cookies sourced from `X_COOKIES_PATH` or `./cookies.json`. Concurrency is capped at `maxConcurrentBrowsers = 5`, and `getNewBrowserForJob` throws `"Maximum concurrent browsers (5) reached. Please wait for a job to complete."` at capacity rather than queueing.

**Reuse effort:** Reuse, with light adaptation. The pool, profile model, stealth setup, and cookie loading are source-agnostic; only the X-oriented profile/cookie defaults need repointing to news source profiles.

**Integration notes:** The hard throw at capacity means the pool does not self-queue, so capacity handling must live in the job layer (the async job queue) or callers must retry/wait externally. Browser profiles and cookie paths should be fed from MediaFlow's source configuration rather than X defaults.

### `baseInterceptor` (`src/services/baseInterceptor.ts`)

**What it does:** Abstract base for response interception. `InterceptorConfig = {endpointName, saveDirectory, filenamePrefix, retainRawInMemory}`; `setupInterception(page, context)` attaches a response handler, detaching any previous handler first so reused pages don't stack listeners, and `saveRawResponse` writes to `data/api-responses/<saveDirectory>/<prefix>-<timestamp>-<seq>.json`. Subclasses implement `parseResponse` and `getTimelineInstructions`.

**Reuse effort:** Adapt. The listener-management and file-writing machinery is generic and reusable, but the parse/timeline contract is shaped around the X scraping flow and must be re-implemented for news endpoints/adapters.

**Integration notes:** The detach-before-attach behaviour is important for reused pages in the pool; preserve it. The `data/api-responses/...` output layout is a raw staging area, separate from the append-only archive, so captured responses must feed normalization/archive rather than being treated as the committed store.

### `graphqlArchiveInterceptor` (`src/services/graphqlArchiveInterceptor.ts`)

**What it does:** "Archives every X GraphQL response seen during a scrape... records all of it at zero extra request cost, since it only stores what the browser already fetched. It does no parsing." It matches `/i/api/graphql/`, sets `retainRawInMemory = false`, and writes files under `data/api-responses/_raw/<OperationName>/` as an envelope `{operation, url, variables, context, capturedAt, data}`.

**Reuse effort:** Adapt or drop. It is explicitly X GraphQL-specific (URL match and envelope shape), but the zero-extra-request raw-capture pattern is valuable; adapting means swapping the endpoint matcher and envelope for news API/HTML captures, or replacing it with a source-specific interceptor extending `baseInterceptor`.

**Integration notes:** Because it does no parsing, its output is raw archival only and must be normalized downstream before it can enter the append-only archive. `retainRawInMemory = false` keeps memory bounded but means consumers must read captured files rather than in-memory data.

### `jobQueue` (`src/services/jobQueue.ts`)

**What it does:** An in-memory job store backed by `Map<string, Job>`. `createJob(type, params, profileId)` assigns a uuid with status `pending` and `createdAt`/`updatedAt`; accessors are `getJob`, `updateJob`, `getAllJobs`, and `getPendingJobs`; lifecycle transitions are `markJobAsProcessing`, `markJobAsCompleted`, and `markJobAsFailed` (completed/failed jobs are saved to `jobHistoryService`); plus `deleteJob` and `cleanupOldJobs` (60-minute default).

**Reuse effort:** Reuse. The queue abstraction is source-agnostic; the job `type` set and params are the only X-flavoured parts and are supplied by callers.

**Integration notes:** State is in-memory only, so jobs do not survive a process restart and the queue is not multi-writer — this aligns poorly with a durable, single-writer archive and should be paired with the archive's own commit/recovery discipline (or accepted as an ephemeral dispatch layer over a durable spool). Retention relies on `cleanupOldJobs` (60-minute default) and history landing in `jobHistoryService`.

### `jobProcessor` (`src/services/jobProcessor.ts`)

**What it does:** A polling loop (every 2000 ms) that executes queued jobs with `maxConcurrentJobs = 5`. Job types are `scrape_profile`, `scrape_tweets`, `scrape_thread`, `search`, and `scrape_home_feed`. There is **no retry**: an unknown type throws, and any failure marks the job failed. After tweet-bearing jobs, `tweetIngestionService.runInBackground()` runs fire-and-forget; `processJobImmediately()` supports one-off runs.

**Reuse effort:** Adapt. The poll/concurrency/one-off execution pattern carries over, but the hardcoded job-type dispatch, the tweet-specific background hook, and the no-retry policy must be replaced for news collection.

**Integration notes:** The absence of retry and the fire-and-forget ingestion are the main risks for a durable archive — transient source failures would surface only as failed jobs, and background ingestion is not tied to a job's success. The fixed `maxConcurrentJobs = 5` matches `browserPool`'s capacity of 5, which should be kept consistent when reconfiguring for news adapters (most of which are HTTP/API rather than browser-driven). `processJobImmediately()` is useful for backfills and ad-hoc pulls.

### `schedulerService` (`src/services/schedulerService.ts`)

**What it does:** Cron-based scheduling via the `cron` library. Schedules persist in `data/schedules.json` and history in `data/schedule-history.json` (last 1000 entries). It is template-driven (`templateService.getTemplate`), and `executeScheduledJob` creates a job through `jobQueue`. Template sync is polled every 2 s with a 10-minute timeout; the cron timezone is `America/New_York`. Supports `runNow`, `toggle`, and enable/disable.

**Reuse effort:** Reuse, with adaptation. The cron scheduling, persistence, history, and enable/disable control are generic; the template-driven job creation and template-sync polling are tied to the X template subsystem.

**Integration notes:** `executeScheduledJob` funnels into `jobQueue`, so scheduling durability is only as good as the in-memory queue it dispenses into — schedule definitions persist but in-flight jobs do not. The fixed `America/New_York` timezone is a good default for US market/news cadence but should be explicit for QQQ 0DTE timing. The 2 s template poll with 10-minute timeout is coupling to `templateService` that MediaFlow would replace with source/stream config polling.

### `databaseService` (`src/services/databaseService.ts`)

**What it does:** Owns schema and connection setup. `runMigrations` applies migrations `001_create_ml_schema` through `015_graph_visibility` (notably `001 ml_schema`, `003 tweets`, `004 authors`, `007 interaction_graph`, `009 subjects_and_platform_content`, `011 cross_platform_edges`, `012 llm_annotations`, `014 claims`); `initializeDatabase` installs the pgvector extension if missing, then runs migrations within a single `BEGIN`/`COMMIT` with `ROLLBACK` on failure.

**Reuse effort:** Adapt. The pgvector-install, migration runner, and transactional apply pattern are reusable, but the migration set itself is X/ML-specific (tweets, authors, interaction graph, annotations, claims) and must be replaced by news-archive schema.

**Integration notes:** Existing migrations do not model the append-only archive contract (observations/classifications/manifest/commit, identity and revision chains, as-of reads, price join), so a new migration series is required rather than extending the current one. Keeping the single-transaction all-or-nothing apply and the pgvector guard is worthwhile; the ML-related migrations (annotation/claims/classification) should be dropped along with the FROZEN analysis subsystem.

### `collect_seeds` (`scripts/collect_seeds.ts`)

**What it does:** Seed-list-driven collection that drives the existing `scrape_tweets` + `scrape_thread` jobs via `POST /api/jobs` with `sync:true`. It is strictly serial — because `browserPool` throws at capacity and `jobProcessor` has no retry — with 6 s pacing between jobs. Usage: `npm run collect-seeds -- handle1 handle2`, `--file seeds.txt`, or `--threads 3`.

**Reuse effort:** Reuse the pattern (seed-list → job dispatch → paced serial execution), adapted to news sources/seeds. The X job types and handle/thread semantics do not carry over.

**Integration notes:** This is the closest existing analogue to MediaFlow's seed-list collection, and its serial, paced discipline suits single-writer, rate-limited collection. Because capacity errors are fatal and there is no retry, pacing and ordering must be preserved when repointing to news adapters. `--threads 3` gives a small parallelism knob that upper-bounds against the pool/job-processor concurrency of 5.

### `load_tweets_to_db` (`scripts/load_tweets_to_db.ts`)

**What it does:** An idempotent database loader using `INSERT ... ON CONFLICT (id) DO UPDATE` for tweets/authors and `ON CONFLICT DO NOTHING` for interaction edges. `--from-latest` skips files older than the most recent tweet.

**Reuse effort:** Adapt. The idempotent upsert-plus-skip pattern translates to a news loader, but the tweet/author/edge tables and "most recent tweet" cursor are X-specific.

**Integration notes:** Idempotent upserts are useful for re-loading spools, but note the tension with an append-only, revision-chain archive: `ON CONFLICT DO UPDATE` mutates rows, whereas the news archive records each revision as a new immutable object and an unchanged entry produces no record. MediaFlow's loader should therefore insert immutable observations/classification objects and derive current state, rather than updating in place; `ON CONFLICT DO NOTHING` for edges is closer to the desired dedup semantics.

### `app.ts` (`src/app.ts`)

**What it does:** The Express application. `/health` reports pending/total jobs; routes are mounted under `/api`. `initializeServices` sequences `testConnection → databaseService.initializeDatabase → mlClassificationService.initialize → jobProcessor.start(2000)`. It handles `SIGTERM`/`SIGINT` with graceful shutdown (stop processor/scheduler/history, `closeAllBrowsers`), and runs job cleanup every 10 minutes.

**Reuse effort:** Adapt. The server bootstrap, `/health` shape, `/api` mounting, graceful-shutdown ordering, and periodic cleanup are reusable; the hardcoded `mlClassificationService.initialize` step is not.

**Integration notes:** The init order and shutdown sequence are worth preserving (DB before processor; stop processor/scheduler/history and close browsers on exit) as they matter for a durable single-writer collector. Remove the `mlClassificationService` initialization since analysis is out of scope. The `/health` pending/total-jobs report should be extended or accompanied by archive commit/lease health, given the target's commit-and-verify discipline. Job cleanup every 10 minutes pairs with `cleanupOldJobs`' 60-minute default retention.

## 8. Free No-Key Source Tooling

### Federal Register — `parse_federal_register` (`adapters/api.py`)

Covered by a dedicated API parser against the federalregister.gov API v1, using `/documents.json` and `/public-inspection-documents/*.json`. For public-inspection documents, `filed_at` is a zoned timestamp; for published documents only `publication_date` is available (date only), so `published_at` stays null and `first_seen_at` becomes the point-in-time anchor. Categories emitted include `agency:<name>` and `publication_date:<date>`.

### GDELT — `parse_gdelt` (`adapters/api.py`)

Covered by a dedicated API parser against the GDELT DOC 2.0 API with `mode=artlist` and `format=json`. Importantly, `seendate` is when GDELT first saw the article, **not** the outlet's publication time — it is converted from `'20261204T153000Z'` to ISO UTC, kept as `published_raw`, and flagged with category `time:gdelt_seendate`. The outlet is derived from the domain and the `guid` is the article URL.

### Release calendars — `parse_ics` (`adapters/api.py`)

Covered by an iCalendar VEVENT parser (for example, BLS release schedules). The scheduled time is **not** a publication time: it goes into categories as `scheduled_at:<UTC ISO>` and `published_raw` stays empty. `DTSTART` quality is classified as `explicit`, `date_only`, `no_timezone`, `unknown_zone`, or `unparseable`, and floating times are never guessed.

### Fed / BLS / BEA / USTR / White House feeds and trumpstruth — `parse_feed` (`adapters/rss.py`)

No dedicated parser exists for these yet; they would arrive through the RSS adapter (`parse_feed`) or the ICS parser (`parse_ics`) once registered as sources. `parse_feed` handles RSS 2.0, RSS 1.0 (RDF), and Atom with the standard library only (deliberately avoiding feedparser, which would silently assume UTC for zone-less dates) and refuses feeds that declare XML entities. Fetching is bounded: 20 s timeout, 2 retries with 2 s/4 s backoff, a `FetchPool` of 4 workers shared across cycles, and a 180 s cycle budget; retryable HTTP codes are 408/425/429/500/502/503/504, and over-budget sources are recorded as `budget_exceeded`, never as empty success.

**Summary:** Federal Register and GDELT are covered by dedicated API parsers today; release calendars are covered by the ICS parser; the Fed/BLS/BEA/USTR/White House feeds and trumpstruth remain to be onboarded as sources through the existing RSS or ICS adapters rather than new parsers. The time-handling distinction matters for MediaFlow's first-seen model — Federal Register published docs, GDELT `seendate`, and ICS scheduled times all avoid fabricating a publication time, leaning on `published_raw`, categories, and `first_seen_at` instead.

## 9. Paid Source Tooling (Deferred)

No paid-source parser and no credential slot exists anywhere in the registry today. The `PARSERS` map in `adapters/api.py` contains only `federal_register`, `gdelt`, `bluesky`, and `ics` — Reuters, AP, Bloomberg, and Dow Jones are absent from it, and there is no env/config plumbing for paid credentials. Paid keys are not yet available (tracked as Linear OA-251, with Jacob assigned and Cian tagged), so all four sources remain deferred.

| Source | Parser today | Credential slot today | Status |
|---|---|---|---|
| Reuters | None | None | Deferred pending key access |
| AP | None | None | Deferred pending key access |
| Bloomberg | None | None | Deferred pending key access |
| Dow Jones | None | None | Deferred pending key access |

The design constraint for later build-out is stated in the `adapters/api.py` module docstring: "Parsers are pure: no network, no clock. Fetching, retries and budgets stay in `adapters/rss.py`." Any paid parser added must follow the same split, taking already-fetched input and doing no network or clock work itself, with fetching, retries, and budgets handled in the fetch layer. The path to integration is therefore to add credential slots / env configuration and register the parsers when keys land, and — per scope — to verify behaviour against archive.is or public endpoints where possible, without signing up for or buying anything.

## 10. Archive.is Fallback Path

The access rule is direct-first: try each source directly, including its API, and only when an article cannot be accessed through the news source's own website should it be fetched via archive.is instead — recording the archive.is origin alongside the original URL and the archive timestamp. This keeps the preferred and provenance-clean path primary and confines archive.is to the inaccessible-article gap.

No archive.is adapter exists yet; this is build-new work that reuses the browser stack rather than new machinery. That stack provides the two pieces the fallback needs. `browserPool` (`puppeteer-extra` + `StealthPlugin`) supplies stealth browsing with cookie-based profiles loaded from `profiles.json` and cookies from `X_COOKIES_PATH` or `./cookies.json`, capped at 5 concurrent browsers and throwing at capacity rather than queueing. `baseInterceptor` supplies generic response capture, saving raw bodies to `data/api-responses/<saveDirectory>/<prefix>-<timestamp>-<seq>.json`, with listener-management built in via detach-before-attach for reused pages.

Integration notes: the archive.is adapter would be constructed on top of these — a profile/browser drawn from the pool, page loading of the archive.is URL, and capture of the retrieved article body through an interceptor configured for the archive directory. Because the pool throws at capacity and does not queue, archive.is fetches must be paced or dispatched through the job layer like other browser work. The captured output lands in the raw `data/api-responses/...` staging area, not the append-only archive, so it must still be normalized and committed through the normal archive path. Provenance requirements are the distinguishing part of this fallback: the record must carry the archive.is origin, the original URL, and the archive timestamp so as-of reads can tell fallback-retrieved content from direct retrieval.

## 11. Data Model & Postgres/pgvector Reuse

The reuse here is of **schema machinery, not schema shape**. The KE database layer (`src/services/databaseService.ts`) runs migrations `001_create_ml_schema` through `015_graph_visibility` — notably `001 ml_schema`, `003 tweets`, `004 authors`, `007 interaction_graph`, `009 subjects_and_platform_content`, `011 cross_platform_edges`, `012 llm_annotations`, and `014 claims` — installs the pgvector extension if missing, draws its pool from `src/config/database`, and applies everything in a single `BEGIN`/`COMMIT` with `ROLLBACK` on failure. That migration runner, the pgvector-install guard, and the all-or-nothing transactional apply are the genuinely reusable pattern.

The tables themselves are not. The KE schema is social-shaped — tweets, authors, interaction edges, claims, annotations, labels — and none of it models the news archive's records: `item_id` (stable identity), `identity_quality` (url/guid/weak), the revision chain (`revision_id`, `previous_revision_id`, `payload_digest`), `published_raw`/`published_at` with `time_quality`, `observed_at`/`first_seen_at`, and run provenance (`run_id`, `adapter_version`, `config_digest`, `source_streams`). MediaFlow needs news-shaped tables — items, revisions, and classifications — that reuse the migration and pgvector pattern rather than the existing tables. The ML-oriented migrations (`012 llm_annotations`, `014 claims`, and the classification/labeling tables) fall with the FROZEN analysis subsystem and are dropped.

As-of reads are the mapping's pressure test. The archive's reader exposes three modes — `collector`, `archive`, and `publication` — and the news schema must make each expressible from the stored fields: `collector` orders by `observed_at`/`first_seen_at` and `run_id`, `publication` orders by `published_at` with `time_quality` governing null/unreliable times, and `archive` reflects what was committed and when. The revision chain (`revision_id`/`previous_revision_id`/`payload_digest`) plus `identity_quality` supports point-in-time reconstruction so a query can select the revision visible at a given as-of instant. This argues for insertion of immutable item/revision/classification rows rather than in-place updates, consistent with the append-only archive contract.

**Summary:** keep the migration runner, pgvector installation, pooled connection, and single-transaction apply; write a new news-shaped migration series for items/revisions/classifications; carry provenance and revision fields onto it so the three as-of read modes are answerable; and drop the social and ML tables.

## 12. Job Queue & Scheduling Reuse

The `schedulerService` is the natural driver for **per-source poll cycles**: cron schedules, persisted in `data/schedules.json` with history in `data/schedule-history.json` (last 1000 entries), execute jobs that the `jobQueue` and `jobProcessor` then run. For MediaFlow the X-oriented job types (`scrape_profile`, `scrape_tweets`, `scrape_thread`, `search`, `scrape_home_feed`) are replaced by news ones such as `fetch_source` and `poll_feed`, with each scheduled run dispatching one poll per source. Revision detection rides on this polling: a poll that normalizes to a payload identical to the prior revision records nothing, while a changed payload becomes a new revision — so the schedule cadence and the job outcomes jointly determine what enters the archive.

Concurrency and bounds are already partly handled downstream. `jobProcessor` polls every 2000 ms with `maxConcurrentJobs = 5`, and the RSS `FetchPool` independently bounds fetching to 4 workers with a 180 s cycle budget — so news collection has existing guardrails on both the dispatch and the fetch side. Crucially, `executeScheduledJob` creates its job through `jobQueue`, whose state is an in-memory `Map<string, Job>` with `pending`/`processing`/`completed`/`failed` statuses and `cleanupOldJobs` defaulting to 60 minutes; completed and failed jobs are persisted to `jobHistoryService`.

Three decisions remain open and must be settled before relying on this layer for a durable archive:

- **Durable vs in-memory queue.** The queue is lost on process restart; schedules persist but in-flight/pending jobs do not. A durable spool (or re-derivation from schedules on startup) is needed to match the archive's commitment discipline.
- **Retry policy.** The processor has **no retry** — a transient source failure marks the job failed. Given the archive protocol's recovery/verify steps and the RSS layer's own 2-retry backoff, a retry policy at the job level (or explicit reliance on the next scheduled cycle) should be chosen deliberately.
- **Serial vs concurrent.** `maxConcurrentJobs = 5` matches the browser pool's capacity of 5, which throws rather than queues at capacity. Since most news sources are HTTP/API (RSS, Federal Register, GDELT, ICS) and bounded by the `FetchPool`, concurrency for news can be tuned independently of browser-driven work, with serial pacing reserved for browser/archive.is fallback.

**Summary:** reuse the scheduler → queue → processor chain for poll cycles and revision detection; convert job types to `fetch_source` / `poll_feed`; keep the FetchPool's 4-worker/180 s bounds; and resolve the durability, retry, and serial-vs-concurrent questions explicitly, defaulting toward durable, retried, and FetchPool-bounded behavior.

## 13. Explicit Exclusions

The following social-specific and analysis-specific components of the KE scraper are **out of scope** for MediaFlow and are not carried into the news collector. They are listed here so they are not silently reused or mistaken for reusable tooling.

**Social collection job types**

- `scrape_profile`
- `scrape_tweets`
- `scrape_thread`
- `search`
- `scrape_home_feed`

These X/Twitter job types drive social capture and are dropped; the news equivalents become `fetch_source` / `poll_feed`.

**Social source parsers and collectors**

- The Bluesky parser (`parse_bluesky`) — social, despite existing in `adapters/api.py`, so it is excluded from the news registry.
- The Reddit collector (`collect-reddit`) — social, planned in the KE repo and excluded here.
- The YouTube collector (`collect-youtube`) — social, planned in the KE repo and excluded here.

**The FROZEN analysis subsystem (ML classifier + labeling + bot detection)**

- `mlClassificationService`
- `annotation/`
- The `labeling` and `classification` routes

This subsystem is FROZEN analysis and is dropped in full; MediaFlow is collection and delivery only.

**Analysis and relationship routes**

- Analysis routes: `suspicious-patterns`, `temporal`, `dashboard`
- `graph`, `links`, and `claims` routes

These perform analysis or social graph/claims work that belongs to the academic collaborator, not the collector.

**Frontend**

- The React frontend

The web UI is dropped; MediaFlow needs no consumer UI beyond the collector and its archive-facing outputs.

**Scope note:** Analysis of the archived news — classification, labeling, bot detection, suspicious-pattern detection, temporal analysis, dashboards, graph/link/claims extraction — is the academic collaborator's responsibility. MediaFlow delivers a clean, committed news archive and leaves all interpretation to downstream consumers. Social sources of any kind (X, Bluesky, Reddit, YouTube) are outside the source inventory by definition.

## 14. Gaps & Build-New Items

The KE repo supplies reusable machinery but does not provide several components MediaFlow needs. The gaps fall into three groups: source/config activation, target-side archive modules, and KE-side infrastructure hardening.

**Source and configuration gaps**

- **Most sources are inactive.** Only 4 of 83 configured sources are enabled (OilPrice.com, EIA Today in Energy, TechCrunch, Ars Technica); the remaining 79 need a release step to enable, so broad news coverage is build/activation work, not existing.
- **No paid sources.** Reuters, AP, Bloomberg, and Dow Jones are absent; nothing for them exists in the registry.
- **No release-calendar source registered.** The ICS parser (`parse_ics`) exists but no source uses it — a calendar source must be registered before scheduled-release data flows.
- **No archive.is adapter.** The fallback path is unbuilt; it must be constructed on the browser stack.
- **No credential store or env slots.** There is no place to hold paid credentials, so credential/env plumbing must be added before paid sources can land.

**Target-side archive modules (not provided by KE)**

- **`classify.py` — versioned rules classification.** Rules must be written and versioned (starting at `rules-v1`).
- **`companies.py` — deterministic allowlist.** Needs the fixed ticker list (QQQ/SPY; NVDA/MSFT/AAPL/GOOGL/AMZN/META/AMD/TSM/ORCL; XOM/CVX/COP/BP/SHEL).
- **`performance.py` — forward performance.** Must compute forward performance at 5m/30m/1h/1d.
- **`join.py` — news × prices.** Depends on **validated price records**; the price-join cannot be completed until price validation exists — a hard upstream dependency.

**KE-side infrastructure gaps**

- **No retry in `jobProcessor`.** Transient source failures mark jobs failed with no retry, so a retry policy must be built or explicitly delegated to the next scheduled cycle.
- **In-memory job queue.** Jobs are lost on restart; a durable queue or startup re-derivation from schedules must be added.
- **No rate limiter.** Serial execution is the only pacing; a proper rate limiter is needed once sources multiply.
- **Browser pool throws at capacity.** It does not queue, so capacity handling must be added in the job layer.
- **JSON-file state for scheduler and job history.** Schedules (`data/schedules.json`) and history (`data/schedule-history.json`) live in files, not the database — a durability/consistency gap relative to the archive's commit discipline.

**Summary:** build the source activation set (enable the 79, register an ICS calendar source, add archive.is and paid credential plumbing), implement the target-side modules (`classify`, `companies`, `performance`, and a `join` gated on validated prices), and harden the KE infrastructure (retry, durable queue, rate limiting, capacity queueing, and persisted scheduler/history state).

## 15. Risks & Open Questions

**Provider terms and licensing**

- **Check each provider's terms first.** Every source must be cleared against its terms of service before collection — this is a gate, not a formality.
- **Consensus data is licensed, not free.** Any provider whose data is licensed (rather than openly published) cannot be treated as a free source; licensing must be resolved before ingestion, and it is an open question which sources fall on which side.

**Rate limits**

- **Free APIs are rate-limited.** Federal Register and GDELT impose limits; the polling cadence and concurrency must respect them. Open question: what the concrete per-source limits are and how they map onto the scheduler cadence and the `FetchPool`'s 4 workers / 180 s budget.

**Reliability**

- **No retry + in-memory queue means lost work on a crash.** `jobProcessor` has no retry and the queue is lost on restart, so a crash can silently drop in-flight or pending polls. Open question: whether to add retry and a durable queue, or accept re-derivation from schedules on next startup.
- **Browser pool throws at capacity.** It does not queue, so concurrent browser work must be paced externally; an unhandled throw can fail a job. Open question: queue at the pool, throttle in the job layer, or both.

**Time handling**

- **Never guess a time zone.** Zone-less times must stay null with a stated reason (`missing`, `no_timezone`, `unknown_offset`, `unknown_zone`, `date_only`, `unparseable`). This is a firm rule; the open question is coverage — which sources regularly emit zone-less times and how that affects as-of publication reads.

**Archive.is**

- **Availability and legality.** archive.is may be unavailable or may block automated retrieval, and its use for fallback retrieval raises legal/ToS questions that must be cleared. Open question: whether archive.is is acceptable for all sources or only some, and how to fall back when it too is inaccessible.

**Frozen ML schema coupling**

- **Migrations `001`–`015` include analysis tables MediaFlow doesn't need.** The KE migration series carries social and ML schema (`llm_annotations`, `claims`, classification/labeling tables). Carrying it forward would couple the news archive to the FROZEN analysis subsystem. Open question: fork a clean news migration series versus maintaining compatibility with the existing chain — the former is cleaner but diverges from KE.

**Single-writer lease**

- **One collector process at a time.** The archive's `_writer/lease.json` enforces a single-writer lease, so scaling out horizontally is blocked by design. Open questions: how lease acquisition/expiry is handled, what happens to a run when the lease is lost, and how the collector behaves when a second process starts (fail fast vs wait).

**Open decisions carried from earlier sections:** durable vs in-memory queue; job-level retry policy; serial vs concurrent collection; and credential/env plumbing for paid sources.

## 16. Recommended Next Steps

1. **Wire Federal Register + GDELT first.** Both are free and key-less, so stand up their parsers and source entries, then perform one manual verification run end-to-end into a committed archive run.

2. **Add credential slots / env config for paid sources.** Build the plumbing now — ahead of keys — tracking Linear OA-251 (Jacob assigned, Cian tagged); do not sign up for or buy anything, and verify via archive.is or public endpoints where possible.

3. **Build the archive.is fallback adapter.** Construct it on the browser stack (pool + interceptor), recording archive.is origin, original URL, and archive timestamp, gated behind the direct-first access rule.

4. **Decide the durable queue + retry policy.** Resolve the in-memory-queue loss and no-retry gaps explicitly, choosing durable state and a retry approach consistent with the archive's commit/recovery discipline.

5. **Draft the news-shaped schema.** Write a new migration series for items/revisions/classifications reusing the migration runner + pgvector pattern (not the social/ML tables), carrying provenance and revision fields so `collector`/`archive`/`publication` as-of reads are answerable.

6. **Freeze the validation spec.** Define validation per source class against a plain momentum baseline and a calendar-only baseline, evaluated on fresh sessions — locked before collection is considered done.

