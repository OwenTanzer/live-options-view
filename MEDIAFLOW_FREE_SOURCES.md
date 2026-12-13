# MediaFlow free same-day expansion (2026-12-13)

Draft for review. Stacked on PR #468 (`jay/mediaflow-sources`): the diff is
only this expansion. Nothing here installs a schedule, runs the collector,
or deploys anything. The 15-minute cycle remains build-only.

## Where this comes from

Jay asked (Discord #the-oil-rig, 2026-12-10) for "more general media sites
for stock market financial information that have same day articles which
arent paywalled". The shared doc that answered it — *Free same-day
financial news sites: feed for a qualitative information-processing
pipeline for trading* — accumulated Dec 10 checks from Lucian, Musef, Chej,
Nova and Gemini: a starter list, an ingestion matrix, publisher-page
checks across US/regional/international outlets, official-source samples,
and a "beyond sites" lane of APIs, datasets and tools. Owen's Dec 10 scope
update widened it beyond media sites to services, bots, APIs, datasets and
tools.

This PR expands the MediaFlow registry (`market_data/news/registry.py`)
with what that doc supports, reconciled against what MediaFlow already
has, and re-verified feed-by-feed on 2026-12-13.

Existing state it builds on:

- PR #468 (open): 83 configured RSS feeds (56 oil + 30 AI buildout − 3
  shared), plus Federal Register, GDELT, a blank-URL BLS release schedule,
  and four paid wires (Reuters, AP, Bloomberg, Dow Jones) through
  archive.is. 90 sources, all enabled, build-only.
- Fed Watch (PR #471, merged; board work #473/#474): News → Fed Watch
  screen with hand-curated content. No live feed behind it yet.
- PR #470 (draft): BLS/BEA jobs-and-inflation adapter dry run in
  `prototypes/fed-watch/`, separate from the collector.
- Chej's Dec 6 review of #468: keep the collector for related-news
  discovery, build the official Fed layer separately; #468 had no direct
  Board/FOMC feed and a blank BLS slot. This expansion closes the Fed-feed
  gap on the collector side. It does not replace Fed Watch's curated
  screen or #470's adapters.

## The activation rule

The doc's own guardrail, verbatim:

> Before automating: confirm reuse and allowed request rates, dedupe by
> the original reporter or official record, and keep publication,
> revision and first-observed times separate. No feed has been activated.

A readable article on Dec 10 proves access that day. It does not prove
permission to poll, a reuse right, or an original publication time. So the
34 new registry entries are tiered, and the tiering is the main review
decision:

| Lane | Count | Enabled | Meaning |
|---|---:|---|---|
| `official` | 9 | yes | Primary-source feeds: central banks, Treasury, exchange notices. No key, parsable RSS verified 2026-12-13. The timestamped event clock Fed Watch reads against. |
| `general_media` | 19 | 15 yes, 4 no (`pending_reuse`) | Free same-day outlets whose feed returned parsable RSS on 2026-12-13. The 15 that give same-day full text — in the feed or freely at the linked article — are enabled; the 4 whose article returned 403 stay held. See the full-article check below. |
| `discovery` | 6 | no (`unverified`) | Routes the doc lists that did not verify as a usable feed on 2026-12-13, or duplicate an enabled feed. Catalogued with the observed failure so they are not re-added as working feeds without re-checking. |

Registry total: 90 → 124 sources, 90 → 114 enabled.

Each entry carries `lane`, `access` and a `note` with its Dec 13 evidence.
`enabled` alone decides collection; `lane`/`access` are provenance and do
not enter `config_digest`. Streams stay `("oil", "ai_buildout")` for every
expansion source, matching the Federal Register / GDELT / paid-wire
precedent: membership is keyword-gated enrichment in `classify.py`, so a
general-markets item joins a stream only when its text matches and is
archived either way. A third `markets` stream would break the publish/view
contracts (`publish.py`, `views.py`) and is a separate decision, flagged
below.

## Official lane (enabled)

| Source | Feed | 2026-12-13 |
|---|---|---|
| Federal Reserve — Monetary Policy | `federalreserve.gov/feeds/press_monetary.xml` | 200, 15 items |
| Federal Reserve — Speeches | `federalreserve.gov/feeds/speeches.xml` | 200, 15 items |
| Federal Reserve — Testimony | `federalreserve.gov/feeds/testimony.xml` | 200, 15 items |
| Bank of England — News | `bankofengland.co.uk/rss/news` | 200, 50 items |
| Bank of Japan — What's New | `boj.or.jp/en/rss/whatsnew.xml` | 200, 43 items |
| ECB — Publications | `ecb.europa.eu/rss/pub.html` | 200, 15 items |
| TreasuryDirect — MSPD | `treasurydirect.gov/rss/mspd.xml` | 200, 138 items |
| Nasdaq Trader — Trade Halts | `nasdaqtrader.com/rss.aspx?feed=tradehalts` | 200, 11 items |
| Nasdaq Trader — Current Headlines | `nasdaqtrader.com/rss.aspx?categorylist=2,6,7&feed=currentheadlines` | 200, 35 items |

Notes the reviewer should not have to rediscover:

- The Fed feeds carry titles, timestamps and links, not full statement
  text. Chej's Dec 6 point stands: version the full official text (the
  Board corrected a title deep in September's minutes at the same URL on
  Nov 3; a 2,000-character excerpt fingerprint could miss that). The feed
  is the event clock and discovery route; full-text capture is follow-up.
- `fed_press_all` is catalogued disabled in `discovery`: it is a superset
  of the monetary feed, and enabling both double-counts FOMC releases.
- BoE site terms are noncommercial internal use; BoJ requires credit and
  excludes commercial reproduction from its general permission; ECB
  speeches must be deduped against the ECB speeches dataset and the BIS
  speeches corpus. These are enabled as *collection for review*, on the
  same build-only footing as the rest of #468 — if the reviewer wants the
  official lane held to the same reuse gate as general media, flipping
  nine `enabled` flags is the whole change.
- The BLS slot is still blank. The doc's BLS route is the public data API
  (structured macro labels, not text; no-key GET worked Dec 10), which
  belongs with #470's jobs/inflation adapters, not as an RSS source here.
  BEA/Census/EIA/FRED APIs all need a free key and are listed under
  "not added" below.

## General-media lane (catalogued, disabled)

All returned parsable RSS/Atom on 2026-12-13. Counts are that day's feed
size, not a freshness guarantee.

| Source | Feed | Items |
|---|---|---:|
| BBC News — Business | `feeds.bbci.co.uk/news/business/rss.xml` | 55 |
| The Guardian — Business | `theguardian.com/business/rss` | 20 |
| Axios | `api.axios.com/feed/` (full text in feed) | 100 |
| Investing.com — Stock Market | `investing.com/rss/news_25.rss` | 10 |
| Benzinga | `benzinga.com/feed` | 25 |
| Nasdaq — Stocks | `nasdaq.com/feed/rssoutbound?category=Stocks` | 15 |
| Nasdaq — Markets | `nasdaq.com/feed/rssoutbound?category=Markets` | 15 |
| InvestorPlace | `investorplace.com/feed/` | 50 |
| MarketBeat | `marketbeat.com/feed/` | 100 |
| Yahoo Finance — QQQ | `feeds.finance.yahoo.com/rss/2.0/headline?s=QQQ…` | 19 |
| CNBC — Top News / Finance / Earnings | `cnbc.com/id/…/device/rss/rss.html` | 30 each |
| Global News — Money | `globalnews.ca/money/feed/` | 10 |
| Fox Business — Markets | `moxie.foxbusiness.com/google-publisher/markets.xml` | 25 |
| New York Post — Business | `nypost.com/business/feed/` | 20 |
| Business Insider | `feeds.businessinsider.com/custom/all` | 20 |
| Tagesschau — Finance (German) | `tagesschau.de/wirtschaft/finanzen/index~rss2.xml` | 22 |
| Google — Official Blog | `blog.google/rss/` | 20 |

BBC Business and Guardian Business are distinct from the BBC World /
Guardian World feeds already in the oil stream. CNBC Top/Finance/Earnings
are distinct from the existing CNBC Technology feed; CNBC `/pro/` items
must be dropped at ingest because Pro is paywalled. Tagesschau limits
feed content to private noncommercial use — it should not be enabled
without an explicit reuse decision. Axios and MarketBeat carry full text
in the feed; most others are headline/summary and need article fetch,
which is the existing summary-only problem from the Dec 7 RSS check
(68 of 83 summary-only), not a new one.

The Dec 12 verification of Owen's free sites is folded in: its eight
verified feeds are all in this lane, and its four failures stay out —
Zacks (Incapsula challenge, 0 items; the Dec 10 "200" was that challenge),
TipRanks (Cloudflare 403; an official MCP route exists but needs sign-in
and is a separate connector decision), TheStreet (no working feed),
Finviz (aggregator, no RSS; trace to source).

## Discovery lane (catalogued, disabled, with the failure)

| Source | 2026-12-13 result |
|---|---|
| Federal Reserve — All Press Releases | Works (20 items) but supersets `fed_press_monetary`; enable instead of, not as well as |
| AP Financial Markets via Google News bridge | 0 items. AP has no working public RSS |
| GlobeNewswire — Public Companies | 403 |
| Motley Fool — Partner Feed | 401 |
| SEC EDGAR — Current 8-K Atom | 403 without a fair-access User-Agent identifying the requester |
| TreasuryDirect — Offering Announcements | 406 (the MSPD feed worked) |

SEC EDGAR is the most valuable of these: official filing alerts, free, no
key, acceptance timestamps. It needs two things before enabling — a
fair-access identity header on the fetcher and a submissions-JSON/Atom
adapter that joins filing text separately. That is a follow-up PR, not a
registry line. The same applies to exchange/issuer index routes the doc
verified as pages but not feeds (HKEXnews, ASX, Euronext, Investegate,
PR Newswire): first-party text, but each needs its own adapter and
dedupe against the issuer original.

## Corrections to the doc found while verifying

The doc is a working list, and three of its feed claims do not hold as
written. Recorded here so the doc can be fixed in place:

1. **Yahoo Finance** `finance.yahoo.com/rss/topstories` and
   `/news/rssindex` both return 404. The working route is per-ticker
   (`feeds.finance.yahoo.com/rss/2.0/headline?s=TICKER…`), as staged
   Dec 7 for QQQ.
2. **MarketBeat** `marketbeat.com/rss.ashx` — verified Dec 12 at 100
   items — returned HTML, not RSS, on Dec 13. `marketbeat.com/feed/`
   returned 100 items the same day and is the route catalogued here.
   `/rss/` remains Cloudflare-walled.
3. **Benzinga** `feeds.benzinga.com/benzinga` (ingestion-matrix URL)
   closed the connection; `benzinga.com/feed` returned 25 items.

And two doc claims confirmed as *not* feeds: the AP Google News bridge
(0 items) and GlobeNewswire's public-companies RSS (403).

## Not added, and why

- **Paywalled / metered (doc's exclusion list):** Bloomberg, WSJ, FT,
  Barron's, Reuters, MarketWatch, Seeking Alpha, Investor's Business
  Daily. Headlines/RSS summaries being visible does not count.
- **Key-required APIs:** Finnhub, Marketaux, Alpha Vantage, Massive
  (Polygon), FRED, BEA, Census, EIA, NewsData.io, GNews, Financial
  Modeling Prep, Alpaca/Benzinga, CourtListener. Several are free-tier
  and useful (FRED/BEA/Census for macro vintages, EIA for the oil
  stream), but each needs a credential decision and a JSON adapter;
  none is a registry line. No keys were created for this PR.
- **Evaluation-only corpora:** FinQA, Financial PhraseBank v1.0
  (CC BY-NC-SA 3.0, no timestamps — keep out of replay), Twitter
  Financial News Sentiment (no publish-time column), FNSPID
  (CC BY-NC-4.0), Bloomberg_Financial_News (do not rely on the
  repackaged license tag for Bloomberg text), Rev Earnings-22 and
  Hugging Face transcript sets (historical; confirm call dates before
  chronological replay). Useful offline, not live sources.
- **Discovery / sentiment, not article bodies:** GDELT (already in),
  Hacker News Algolia, Quotelinks, Stocktwits (API registration paused,
  terms restrict automated extraction), Tradestie, Reddit `.json`
  (already have subreddit RSS), Bluesky firehose (needs a WebSocket
  consumer), Polymarket/Kalshi public APIs (odds, not news; Kalshi
  terms restrict redistribution). Prediction-market odds around FOMC
  are a Fed Watch enrichment question, not a news source.
- **Tools, not sources:** FreshRSS/Miniflux, Trafilatura/Crawl4AI,
  EdgarTools, OpenBB, DefeatBeta. Trafilatura/Crawl4AI is the relevant
  one if article full-text extraction is ever built; it does not change
  the registry.
- **Verified Dec 10 article pages without a verified feed** (ABC
  Australia live blog, Yonhap, Korea Times, Tuổi Trẻ, ANSA, Europa
  Press, GMA, ARY, Business Standard, Moneycontrol, and the regional
  waves): original same-day reporting, but a readable sample is not a
  feed. Adding them means section-page polling per outlet, which is
  the listing-first route #468 already describes for archive.is.
  They are candidates for that route, not RSS lines. Korea Times and
  ANSA also carry redistribution limits in their RSS terms.

## Conflicts flagged for the reviewer

1. **Paid wires vs the exclusion list.** #468 enables Reuters, AP,
   Bloomberg and Dow Jones through archive.is, and the Dec 7 staging
   added FT/WSJ/Barron's the same way plus CNBC/Yahoo/Seeking Alpha
   direct. The doc excludes Bloomberg/WSJ/FT/Barron's/Reuters/Seeking
   Alpha from the free pipeline. Both can be true — archive.is capture
   for the qualitative feed, free sources for the same-day pipeline —
   but the registry now contains both positions. This PR does not
   remove or disable any existing source; the reviewer should say
   whether the paid lane stays, and under what label.
2. **MarketWatch** is in the existing AI-buildout feeds and was moved
   to the doc's borderline list on Dec 10 (metered). Same flag.
3. **AP** is simultaneously a paid archive.is wire, the doc's verified
   original-reporting baseline, and a discovery-lane bridge that
   returned nothing. Wire dedupe (below) has to count an AP dispatch
   once across all three routes plus syndication hosts.
4. **Six Dec 7 outlets** (FT, WSJ, Barron's, CNBC, Yahoo Finance,
   Seeking Alpha) were staged for a laptop apply that is still
   pending. CNBC and Yahoo now enter through this PR's general-media
   lane in disabled form; FT/WSJ/Barron's/Seeking Alpha do not enter
   at all. If this PR is accepted, the Dec 7 staging is superseded
   for CNBC/Yahoo and needs a fresh decision for the other four.

## Dedupe and timestamp rules carried over from the doc

These are requirements on ingest/classification, recorded here because
the expansion makes them load-bearing. None is implemented in this PR
beyond the existing identity state (unchanged entries produce no record):

- Count the original story, not every place it appears. The Dec 10 AP
  Stan Choe dispatch ran on AP, AOL, Washington Post, Pittsburgh
  Post-Gazette, Action News Jax and WOKV as one cluster; Reuters wraps
  similarly. Cluster by original reporter/wire and headline/entities
  before scoring; alternate hosts are access points, not signals.
- Keep publication, revision/update, and first-observed times separate.
  A Dec 10 update does not make a Dec 9 article same-day coverage.
  Feed timestamps are sometimes edition labels or observation periods
  (BoJ, STL.News) — never silently promote them to publication times.
- Separate types: breaking news, earnings, analyst actions,
  opinion/picks and press releases get different weights. Several
  general-media feeds mix them (InvestorPlace, MarketBeat, Nasdaq
  syndication).
- Check the paywall at fetch time: if full text is blocked, drop the
  item or keep it headline-only with that flag. Never silently mix.
- Provenance travels with every record: source, URL, verification date.
  The registry `note` field is the start of that for the source itself.

## Fed Watch integration

What this gives the Fed News Center, concretely:

- An official event clock in the collector: FOMC monetary releases,
  speeches and testimony as timestamped observations with first-seen
  times, alongside BoE/BoJ/ECB for cross-central-bank context and
  Nasdaq Trader halts for exchange events.
- Related-coverage candidates for the Fed Watch screen's coverage
  section, once general-media reuse is decided: the same outlets whose
  Dec 10 Fed-hike wraps the doc verified.
- Nothing that changes the screen today. Fed Watch content stays
  hand-curated (`site/js/fed-watch-content.js` on master) and #470's
  BLS/BEA adapters stay the jobs/inflation route. Wiring collector
  output into the screen is a follow-up after #468 and this expansion
  are reviewed, and it must keep the screen's guardrail: a missing
  figure never renders as a number.

## Activation checklist (per general-media outlet)

1. Confirm reuse terms for automated collection and the intended use
   (internal qualitative pipeline vs republication are different).
2. Confirm allowed request rate; the cycle is 15 minutes, concurrency
   4, budget 180 s. Nineteen more feeds at that cadence is a load
   decision, not just a flag flip — the cycle budget may need revisiting
   before enabling the whole lane at once.
3. Decide headline-only vs article fetch, and the paywall-at-fetch flag.
4. Flip `enabled=True`, set `access="enabled"`, update the note with
   the terms/rate evidence and date.
5. Watch the first runs for duplicate-wire volume before scoring
   anything from the new lane.

## Same-day full-article check (2026-12-13)

Every registry source was fetched again the same day — feed plus its
newest linked article — and judged on same-day full-article access:
full text in the feed itself, or the linked article freely readable in
full.

- **Enabled on that basis (15):** full text in feed — Axios, Benzinga,
  Business Insider; full at the linked article — BBC Business, Guardian
  Business, InvestorPlace, Yahoo Finance QQQ, CNBC Top/Finance/Earnings,
  Global News Money, Fox Business Markets, NY Post Business, Tagesschau
  Finance, Google Blog. Tagesschau's private-noncommercial feed terms
  remain flagged for the reuse review.
- **Held, returning errors (4):** Investing.com, Nasdaq Stocks, Nasdaq
  Markets and MarketBeat — summary-only feeds, and the article itself
  returned **403** to a direct fetch. They need the browser/archive
  route or a reuse decision before enabling.
- **Existing enabled sources returning errors the same day:** 12 feeds
  returned 0 items (Middle East Eye, France24 Middle East, DW World,
  three Google News queries, all six Reddit feeds) and MarketWatch's
  article returned **401**. The 51 Google/Bing search-pointer feeds are
  discovery only — headlines/snippets, no article body until a resolver
  exists. Nothing existing was disabled in this PR; that is a review
  decision.

## Verification

- Feed checks 2026-12-13: direct GET per URL, XML parsed, item counts
  above. Failures recorded with status codes. This verifies the feed
  route that day, not reuse permission or continuing access.
- `python -m market_data.news sources` lists 124 sources with lane and
  access; 114 enabled.
- `tests/test_mediaflow_registry.py` pins the tiering: official enabled,
  general-media 15 enabled / 4 held on full-article access, discovery
  disabled unverified,
  no paywalled or key-required source in the expansion, unique ids and
  URLs, valid streams.
- Existing news tests unchanged and passing (see PR body for the list).
  No collector run, no network fetch in tests, no schedule installed.
