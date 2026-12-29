# Options View system map

This is the companion to the [front door](README.md). It reuses the service/contract/trace structure introduced in [PR #149](https://github.com/OwenTanzer/live-options-view/pull/149), initially checked against source at `2b08a174b1d296943f92c07a0978c5a1ffaf7682`, then refreshed through merged site, Worker and collector organization at `af1758f2fbcf0c17521cf213eaa9000ef979e299`. Paths describe the migrated repository; public URL paths do not acquire a `/site/` prefix. Dated operational observations below are attributed, not new live probes.

## Runtime map

| Component | Source / stable launch entry | Trigger and responsibility | Evidence boundary |
|---|---|---|---|
| Main collector | [entry](market_data/live_market/__main__.py), [operations](market_data/live_market/README.md) | `python -m market_data.live_market`; session lifecycle, QQQ/SPY chain snapshots, prices, health, weekly archives; EIA thread only with `EIA_API_KEY` | The package has a module entry point. Repository HEAD is not automatically the running collector; no new Railway readback in this documentation pass |
| Website + account API | [site/index.html](site/index.html), [site/js](site/js), [backend/index.js](backend/index.js), [wrangler.toml](wrangler.toml) | Browser requests plus cron `*/15 12-23 * * MON-FRI` (API Worker, [wrangler.api.toml](wrangler.api.toml)); serves assets, data proxy, quotes, paper accounts and settlement | Chej reported master Web CI and Cloudflare deployment passed at `2b08a17`; this is not a fresh build-ID browser readback |
| Crassus | [runner](crassus/crassus/runner.py), [service config](crassus/railway.toml), [guide](crassus/README.md) | `python -m crassus.runner --interval 300` from `crassus/`; observe → decide → validate → submit → reconcile | Command/configuration, not evidence that a particular bot traded today |
| Tradier time-and-sales | [launcher](market_data/tradier/launcher.py), [collector](market_data/tradier), [operations](market_data/tradier/OPERATIONS.md) | Service cron `15 12 * * 1-5` UTC; waits for exchange open, archives a daily session | The [deployment guide](market_data/tradier/OPERATIONS.md) records this launcher/cron. No consumer identified in this repository reads these archives; ad-hoc readers outside it and the artifact layout they depend on are recorded in [the lane's note](market_data/tradier/ARCHIVE_ONLY.md). No new service readback here |
| OA-203 / Big Banana | [scanner](market_data/options_scanner), [module entry](market_data/options_scanner/__main__.py), [operations](market_data/options_scanner/README.md), [contract](site/plans/2026-09-options-return-scanner.md) | Service-managed cron starts a session-aware scanner, approximately five-minute sweeps and final rankings | The service-managed command is the normal `run` launch; readiness is a separate runtime setting. Active publication policy is a separate [specification](docs/specs/OA203_ACTIVE_LOOKUP.md) |
| Crypto collector | [entry](market_data/crypto_collector/__main__.py), [operations](market_data/crypto_collector/README.md), [contract](docs/specs/CRYPTO_SNAPSHOT.md) | `python -m market_data.crypto_collector loop --publish`; hourly `crypto/latest.json` plus provenance sidecar, continuous 24/7 session model, no equity session close | New in this change; no live service readback yet — a local run is not a deployed service |
| NASDAQ-100 collector | [collector](market_data/nasdaq_collector), [module entry](market_data/nasdaq_collector/__main__.py), [operations](market_data/nasdaq_collector/README.md), [contract](docs/specs/NASDAQ_SNAPSHOT.md) | `python -m market_data.nasdaq_collector collect` (hourly; `--publish` is opt-in R2); public Nasdaq/Yahoo/Google News sources only, no account or auth | Not yet deployed or scheduled; no R2 artifact is published yet and no producer restart is implied by this code landing |
| Read-only Market MCP | [server.js](market_mcp/server.js), [production.js](market_mcp/production.js), [guide](market_mcp/README.md) | Client-driven discovery/query/detail; no trading, scanner invocation or producer credentials | Image tests establish packaging; dated [rollout](market_mcp/ROLLOUT.md) is historical, not a current service inventory. Live connector acceptance is recorded separately from source |
| Other tools | [synthetic days](research/synthetic_days/README.md) | Simulation entry point | Their presence is not evidence of an unattended deployed service |
| Crypto candle cache | [package](market_data/crypto_candle_cache/), [contract](docs/specs/CRYPTO_CANDLE_CACHE.md) | `python -m market_data.crypto_candle_cache backfill/update`; per-coin R2 publication, opt-in `--publish`; 24/7 continuous session | The package has a module entry point. No R2 artifact published yet; the full backfill lives in the parallel Crypto Backend job, not in this repository |
| Crypto predictions | [package](market_data/crypto_predictions/), [contract](docs/specs/CRYPTO_PREDICTIONS.md) | `python -m market_data.crypto_predictions predict`; per-coin R2 publication, opt-in `--publish`; 24/7 continuous session, origin synthetic | The package has a module entry point. No R2 artifact published yet; estimates only, retained as historical evidence when the target hour passes |

The UTC Railway cron values do not shift with US daylight saving time; session-aware code waits for the exchange calendar. No schedule is changed by moving source or documentation. The three producer services live under [market_data/](market_data/README.md), with module entry points and service-specific operating guides. Active offline backtesting lives in [research/](research/README.md); retired studies and prototypes are indexed in [history](docs/HISTORY.md).

## Browser and data boundaries

```text
tastytrade/DXLink ── market_data/live_market/ ── R2 published artifacts ── browser / MCP / Crassus
                        │                         ▲
                        └─ in-memory quotes       │
                               │          external historical and squeeze producers
                        Worker /api/live-quotes
                               │
                         browser quote store

Crassus ── Worker /api/* ── D1 accounts/sessions + R2 execution records
Cloudflare cron ── same Worker settlement logic ── archive spot marks
Tradier time-and-sales ── moo144/tradier/...   (archive-only in this repository)
OA-203 scanner ── oa203/scanner/... ── read-only MCP rankings/detail
```

[site/index.html](site/index.html) chooses the archive base. Only the exact `https://live-options-view.otmooper12.workers.dev` origin uses same-origin `/browser-data/`; other origins use the fixed public R2 base. [backend/index.js](backend/index.js) separately enforces the proxy's host/origin/key allowlist. A 403 on a different host is not proof that a data object is missing. The live-quote/account APIs are separate from this archive-base choice.

The shell wires browser responsibilities through [site/js](site/js): data fetching in [data-fetch-cycle.js](site/js/data-fetch-cycle.js), Historical in [historical-panel.js](site/js/historical-panel.js), and common browser formatting/calculations in [site/shared](site/shared). The individual scripts define browser globals; [site/shared.js](site/shared.js) retains Node compatibility re-exports and is a no-op in the browser. Search a feature's visible label or function there before searching the whole page. The Worker entry now dispatches to [backend/](backend): browser/data/quote access in [browser-data.js](backend/browser-data.js), accounts in [auth.js](backend/auth.js), bot membership in [bots.js](backend/bots.js), order execution in [execution.js](backend/execution.js) and [paper-trade.js](backend/paper-trade.js), and settlement in [settlement.js](backend/settlement.js). These are the merged #152 homes, not a second runtime.

## Artifact contracts

R2 bucket `qqq-options-chain-data` holds several products, not one interchangeable feed. Object names below are storage keys, not repository files.

| Artifact / state | Writer | Readers and meaning |
|---|---|---|
| `intraday/latest.json`, `intraday/spy/latest.json` | Main collector, nominal 60-second snapshots | Live chain, per-underlying VWAP/RVOL/momentum; MCP. QQQ also supplies Crassus. Missing SPY never substitutes QQQ |
| `intraday/YYYYMMDD/snapshot_*.csv`, parallel `intraday/spy/YYYYMMDD/` | Main collector | Session archives, restart state and offline analysis; a CSV alone does not reconstruct the full published JSON |
| `intraday/prices.json`, `intraday/health.json` | Main collector, nominal 10/15 seconds | Browser price/health displays and MCP overview; publication time is not necessarily provider observation time |
| `intraday/treasury_curve.json` | Main collector, written only when the official daily curve changes | Last 40 dated Treasury par yields for 13 tenors, from the download the `UST2Y` row already makes. Older days are kept from the stored file, read once per start, because the download covers only the current year after January. Official end-of-day values, not live yields |
| `manifest.json` | External daily pipeline owns `dates`; this collector updates weekly metadata | Historical date selection versus weekly archive discovery. Top-level `updated_at` is not date-index freshness |
| `raw/qqq_chain_YYYYMMDD.csv`, `raw/opex/qqq_chain_*.csv`, `prices/qqq_intraday_*.csv`, `derived/OIranges.csv` | External producer identified in source as `qqq-data-pipeline`; schedule unconfirmed | Historical heatmap/candles/calibration; settlement also reads daily chain spot marks |
| `raw/weekly/<expiry>/...` | Main collector | Separate weekly snapshots; they do not replace the daily Historical archive |
| `macro/eia_steo.json`, `baselines/eia_steo_vintages.json` | Optional EIA loop in collector | Browser STEO forecast/revisions. Vintage baseline is not browser-exposed. A first release has no prior vintage to compare |
| `squeeze-scanner/v1/scheduled/*` | External [short-squeeze-scanner](https://github.com/OwenTanzer/short-squeeze-scanner) | Squeeze panel and MCP; latest successful rows and latest attempt/status remain distinct |
| `crypto/latest.json`, `crypto/latest.provenance.json` | Crypto collector, hourly | 39-coin spot snapshot by market-cap rank with per-coin source/as-of/freshness and a read-only trend-pattern section; sidecar is `snapshot_provenance.v1`. A missing source publishes a null price, never a substituted one |
| `oa203/scanner/<date>/` | OA-203 scanner | Final retrospective rankings and sweep evidence for MCP; active `inprogress/` generations are provisional, digest-pinned and policy-gated |
| `nasdaq/latest.json`, `nasdaq/latest.provenance.json` | NASDAQ-100 collector (hourly, opt-in `--publish`) | 101 listings + NDX, per-ticker news, 1h/7d changes, breadth and top movers; MCP `nasdaq_snapshot` tool. Per-stock `%` is Nasdaq's latest reported (after-hours) move; index `%` is the regular-session move vs previous close — the two bases are labelled differently. No artifact published yet |
| `moo144/tradier[/-ibit]/<date>/` | Separate Tradier collector | Archived time-and-sales; no website/MCP reader in this tree. Product purpose remains a separate decision |
| `system/bot-membership-v1.json`, `paper-trades/requests/*`, D1 `users`/`sessions`/`bot_markers` | Worker | Bot roster, canonical execution records, authenticated account/session state; never conflated with public market readings |
| `crypto/candles/<COIN>/<interval>.json` | Crypto candle cache, opt-in publish | Eleven intervals per coin; 1m/1h/1d fetched bases, the rest derived locally; every bar carries source time, observed time and state chip |
| `crypto/candles/<COIN>/provenance.json` | Crypto candle cache | `snapshot_provenance.v1` sidecar per coin; coverage full/partial/absent per interval, gaps labelled, never smoothed over |
| `crypto/predictions/<COIN>.json` | Crypto predictions, opt-in publish | One horizon (1h ahead) per coin; live estimate plus retained past predictions (up to 7 days) kept as historical evidence; every prediction is a synthetic One Clock observation |
| `crypto/predictions/<COIN>/provenance.json` | Crypto predictions | `snapshot_provenance.v1` sidecar per coin; coverage current/historical/absent, estimator signals named |

## Following one value

Live VWAP follows `take_snapshot` → `_compute_underlying_market` in [market_data/live_market/market.py](market_data/live_market/market.py) → [market_data/live_market/market_signals.py](market_data/live_market/market_signals.py) accumulation → latest snapshot's `underlying_market` → [fetch cycle](site/js/data-fetch-cycle.js) → [formatVwapRvol](site/shared/format.js). A historical OI cell instead follows manifest-selected daily CSV → [Historical panel](site/js/historical-panel.js) → [heatmap helpers](site/shared/heatmap.js). Both show prior-day-settled OI, not live creation of new positions.

The optional STEO path is `eia_steo_loop` in [market_data/live_market/steo.py](market_data/live_market/steo.py) → [market_data/live_market/crude_calibration.py](market_data/live_market/crude_calibration.py) → `macro/eia_steo.json` → page panel. A forecast level, a release-over-release revision and OVX's current regime are different measurements. Do not promise a revision when only one vintage exists.

Settlement is `scheduled` → `settleAllBots` → bot membership + D1 account → `fetchSpotMarkForDate` → `settleAccount` in [backend/settlement.js](backend/settlement.js), using membership from [backend/bots.js](backend/bots.js). The Nov 7/8 trace recorded missing recent daily archives and a retained position on a closed account. Those are dated findings, not a fresh inventory or a new settlement policy. Source-repair Q12 and closed-account semantics Q13 remain outside this organization work.

The normal Worker has no KV bindings or migration endpoint. Legacy namespaces remain a cold recovery archive; the separately deployed, authenticated recovery entry is documented in [backend/NO_KV.md](backend/NO_KV.md). D1 remains the serving rollback floor after cutover.

## Release ownership and verification

[deploy-staged.yml](.github/workflows/deploy-staged.yml) publishes staged site assets;
[deploy.yml](.github/workflows/deploy.yml) publishes the separate API. Both require
explicit dispatch, exact-revision Web CI and protected production approval.
Merging does not publish Cloudflare. Follow [SITE_RELEASES.md](docs/SITE_RELEASES.md).
The [MCP workflow](.github/workflows/market-mcp-ci.yml) also builds/runs the narrow non-root image; shared browser imports must be copied into it.

Railway deploys through service source/watch settings, not a repository deploy workflow. The [Deployment Contract](site/DEPLOYMENTS.md) points to the current site-release procedure. Service readback remains a separate operational record; this documentation pass does not establish every service's current gate or watch scope. A prose-only change under `crassus/**` or an unrestricted Railway watcher may still rebuild a service. Review merge effects explicitly.

Markdown references remain in [site](site) in the repository, but are excluded from the separated asset artifact. [The public-prose inventory](docs/PUBLIC_PROSE.md) records the earlier combined-Worker paths. The [walkthrough](docs/WALKTHROUGH.md) is the bounded acceptance route: choose a feature, find the implementation, explain its inputs/outputs and identify the producer and consumer without treating an old receipt as current health.
