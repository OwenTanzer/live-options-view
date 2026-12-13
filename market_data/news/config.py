"""Sources, topic streams and deterministic rules for the news archive.

Feed URLs, relevance keywords, exclusions and category rules are copied
verbatim from the pinned prototypes (see SOURCE_BASELINES). Only the four
fixture-backed sources are enabled; every other source is configured but
disabled until a release step enables it. Relevance and categories are
versioned enrichment (classify.py), not collection filters: every entry of an
enabled source is archived as an observation.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

SCHEMA_VERSION = "news-record/v1"
MANIFEST_SCHEMA = "news-run-manifest/v3"   # v3 adds source_scope (the run's full source roster)
READABLE_MANIFEST_SCHEMAS = ("news-run-manifest/v2", MANIFEST_SCHEMA)
COMMIT_SCHEMA = "news-run-commit/v1"
INDEX_SCHEMA = "news-index/v1"
CODE_VERSION = "news-m2.1"
ADAPTER_VERSION = "rss-v1"
RULES_VERSION = "rules-v1"
NAMESPACE = "news/v1"

SOURCE_BASELINES = {
    "oil": "OwenTanzer/oil-futures@e4b3308dcadbf553ec04ddb0143829d17beb493e rss_collect.py, mediaflow_classify.py",
    "ai_buildout": "OwenTanzer/ai-bubble-dashboard@dfc8f592211f13dd31c1db80ffd5e4b422ca3ae3 rss_collect.py, mediaflow_classify.py",
}

# Bounds from the build contract.
REQUEST_TIMEOUT_S = 20
MAX_RETRIES = 2
RETRY_BACKOFF_S = (2.0, 4.0)
MAX_CONCURRENT_SOURCES = 4
CYCLE_BUDGET_S = 180
INTERVAL_S = 900
# The pilot's scheduled cadence is 30 minutes (deploy/news-pilot.json), not INTERVAL_S.
# INTERVAL_S is the coverage-segment interval used by the join/reader defaults; the pilot
# cycle runs every PILOT_INTERVAL_S. The two were equal while the pilot ran every 15
# minutes; the D1/R2 cost cut (2026-11-24) moved the pilot to 30 minutes and left the
# segment interval at 15 minutes, so one missed cycle is still not a missed interval.
PILOT_INTERVAL_S = 1800
PILOT_CRON = "*/30 * * * *"
MAX_RESPONSE_BYTES = 5_000_000
MAX_EXCERPT_CHARS = 2_000
LATEST_LIMIT = 200
LEASE_TTL_S = 900

# Public view generations (G3). Owner-approved defaults (2026-11-12) from the accepted G2 v2 design.
# CLOCK_EPSILON_S is an ASSUMED bound on the object store's server clock; it has not been validated
# for any provider, so expiry deletion stays refused until a deployment sets clock_bound_verified.
GEN_READER_GRACE_S = 45 * 60      # nominal minimum public lifetime after a generation stops being current
GEN_CLOCK_EPSILON_S = 120         # assumed store-clock error bound
GEN_CLOCK_SKEW_S = 120            # allowed producer/store elapsed disagreement
GEN_PAGE_CAP = 6300               # public page objects (5 x 1,260 at the pilot maximum). G6: counted as pages
                                  # reserved in the publish head (pinned, open and retiring incarnations, written
                                  # or not) plus public pages with no head record; it pauses and never evicts
GEN_WITHDRAW_TOMBSTONE_ATTEMPTS = 3   # G6: tombstone writes per publish-withdraw call; each has a recorded result
                                      # (a 412 re-reads the index first). Not a retry of an ambiguous write
GEN_INDEX_LEASE_S = 30 * 60       # how long the panel follows links from one index (from request start)
GEN_READER_DEADLINE_S = 20        # panel per-request deadline (index and pages)
GEN_PROXY_DEADLINE_S = 15         # Worker upstream deadline for News keys (below the panel's)


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    streams: tuple[str, ...]
    enabled: bool = False
    kind: str = "rss"
    lane: str = "legacy"
    access: str = "legacy"
    note: str = ""
    terms_url: str | None = None


@dataclass(frozen=True)
class Stream:
    id: str
    label: str
    keywords: tuple[str, ...]
    exclude: str
    arc_rules: tuple[tuple[str, str], ...]  # (arc, pattern) evaluated in order
    arcs: tuple[str, ...]
    keyword_re: re.Pattern = field(init=False, repr=False, compare=False)
    exclude_re: re.Pattern = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "keyword_re", re.compile("|".join(self.keywords), re.IGNORECASE))
        object.__setattr__(self, "exclude_re", re.compile(self.exclude, re.IGNORECASE))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# ── Pinned FEEDS maps (verbatim URLs) ───────────────────────────────────────
OIL_FEEDS = {
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "Middle East Eye": "https://www.middleeasteye.net/rss",
    "BBC World": "http://feeds.bbci.co.uk/news/world/rss.xml",
    "Guardian World": "https://www.theguardian.com/world/rss",
    "France24 Middle East": "https://www.france24.com/en/middle-east/rss",
    "Mehr News": "https://en.mehrnews.com/rss",
    "OilPrice.com": "https://oilprice.com/rss/main",
    "EIA Today in Energy": "https://www.eia.gov/rss/todayinenergy.xml",
    "EIA Press Releases": "https://www.eia.gov/rss/press_rss.xml",
    "Japan PMO": "https://japan.kantei.go.jp/index-e2.rdf",
    "DW World": "https://rss.dw.com/rdf/rss-en-all",
    "RFE/RL": "https://www.rferl.org/api/epiqq",
    "Times of Israel": "https://www.timesofisrael.com/feed/",
    "Arab News PK": "https://www.arabnews.pk/rss.xml",
    "Gulf Today News": "https://www.gulftoday.ae/rssFeed/55/",
    "Gulf Today Business": "https://www.gulftoday.ae/rssFeed/52/",
    "gCaptain": "https://gcaptain.com/feed/",
    "Marine Insight": "https://www.marineinsight.com/feed/",
    "GNews: iran hormuz": "https://news.google.com/rss/search?q=iran+hormuz&hl=en-US&gl=US&ceid=US:en",
    "GNews: iran strait oil": "https://news.google.com/rss/search?q=iran+strait+oil&hl=en-US&gl=US&ceid=US:en",
    "GNews: IRGC missile": "https://news.google.com/rss/search?q=IRGC+missile&hl=en-US&gl=US&ceid=US:en",
    "GNews: hormuz tanker": "https://news.google.com/rss/search?q=hormuz+tanker&hl=en-US&gl=US&ceid=US:en",
    "GNews: iran nuclear deal": "https://news.google.com/rss/search?q=iran+nuclear+deal&hl=en-US&gl=US&ceid=US:en",
    "GNews: hormuz war risk insurance": "https://news.google.com/rss/search?q=hormuz+war+risk+insurance&hl=en-US&gl=US&ceid=US:en",
    "GNews: hormuz AIS tanker": "https://news.google.com/rss/search?q=hormuz+AIS+tanker&hl=en-US&gl=US&ceid=US:en",
    "GNews: brent wti iran hormuz": "https://news.google.com/rss/search?q=brent+wti+iran+hormuz&hl=en-US&gl=US&ceid=US:en",
    "GNews: OPEC spare capacity hormuz": "https://news.google.com/rss/search?q=OPEC+spare+capacity+hormuz&hl=en-US&gl=US&ceid=US:en",
    "GNews: CENTCOM iran hormuz": "https://news.google.com/rss/search?q=CENTCOM+iran+hormuz&hl=en-US&gl=US&ceid=US:en",
    "GNews: OFAC iran oil sanctions": "https://news.google.com/rss/search?q=OFAC+iran+oil+sanctions&hl=en-US&gl=US&ceid=US:en",
    "GNews: Kharg Jask oil terminal": "https://news.google.com/rss/search?q=Kharg+Jask+oil+terminal&hl=en-US&gl=US&ceid=US:en",
    "GNews: japan china iran oil": "https://news.google.com/rss/search?q=japan+china+iran+oil&hl=en-US&gl=US&ceid=US:en",
    "GNews: russia oil exports sanctions": "https://news.google.com/rss/search?q=russia+oil+exports+sanctions&hl=en-US&gl=US&ceid=US:en",
    "GNews: ukraine russian energy": "https://news.google.com/rss/search?q=ukraine+russian+oil+refinery+pipeline&hl=en-US&gl=US&ceid=US:en",
    "GNews: china iran oil imports": "https://news.google.com/rss/search?q=china+iran+oil+imports+sanctions&hl=en-US&gl=US&ceid=US:en",
    "GNews: china teapot refiners": "https://news.google.com/rss/search?q=china+teapot+refiners+iranian+crude&hl=en-US&gl=US&ceid=US:en",
    "GNews: china strategic petroleum reserve": "https://news.google.com/rss/search?q=china+strategic+petroleum+reserve+crude&hl=en-US&gl=US&ceid=US:en",
    "GNews: PLA navy hormuz escort": "https://news.google.com/rss/search?q=PLA+navy+hormuz+tanker+escort&hl=en-US&gl=US&ceid=US:en",
    "GNews: PLA navy malacca security": "https://news.google.com/rss/search?q=PLA+navy+malacca+strait+security&hl=en-US&gl=US&ceid=US:en",
    "Bing: iran hormuz": "https://www.bing.com/news/search?q=iran+hormuz&format=rss",
    "Bing: hormuz tanker": "https://www.bing.com/news/search?q=hormuz+tanker&format=rss",
    "Bing: IRGC missile": "https://www.bing.com/news/search?q=IRGC+missile&format=rss",
    "Bing: hormuz war risk": "https://www.bing.com/news/search?q=hormuz+war+risk+insurance&format=rss",
    "Bing: hormuz AIS tanker": "https://www.bing.com/news/search?q=hormuz+AIS+tanker&format=rss",
    "Bing: brent WTI iran": "https://www.bing.com/news/search?q=brent+WTI+iran&format=rss",
    "Bing: CENTCOM iran hormuz": "https://www.bing.com/news/search?q=CENTCOM+iran+hormuz&format=rss",
    "Bing: japan china iran oil": "https://www.bing.com/news/search?q=japan+china+iran+oil&format=rss",
    "Bing: russia oil exports": "https://www.bing.com/news/search?q=russia+oil+exports+sanctions&format=rss",
    "Bing: ukraine russian energy": "https://www.bing.com/news/search?q=ukraine+russian+oil+refinery+pipeline&format=rss",
    "Bing: china iran oil imports": "https://www.bing.com/news/search?q=china+iran+oil+imports+sanctions&format=rss",
    "Bing: china teapot refiners": "https://www.bing.com/news/search?q=china+teapot+refiners+iranian+crude&format=rss",
    "Bing: china strategic petroleum reserve": "https://www.bing.com/news/search?q=china+strategic+petroleum+reserve+crude&format=rss",
    "Bing: PLA navy hormuz escort": "https://www.bing.com/news/search?q=PLA+navy+hormuz+tanker+escort&format=rss",
    "Bing: PLA navy malacca security": "https://www.bing.com/news/search?q=PLA+navy+malacca+strait+security&format=rss",
    "Reddit r/iran": "https://www.reddit.com/r/iran/.rss",
    "Reddit r/worldnews": "https://www.reddit.com/r/worldnews/.rss",
    "Reddit r/energy": "https://www.reddit.com/r/energy/.rss",
}

AI_FEEDS = {
    "TechCrunch": "https://techcrunch.com/feed/",
    "Ars Technica": "http://feeds.arstechnica.com/arstechnica/index",
    "The Verge": "https://www.theverge.com/rss/index.xml",
    "CNBC Technology": "https://www.cnbc.com/id/19854910/device/rss/rss.html",
    "MarketWatch": "https://feeds.marketwatch.com/marketwatch/topstories/",
    "EIA Today in Energy": "https://www.eia.gov/rss/todayinenergy.xml",
    "EIA Press Releases": "https://www.eia.gov/rss/press_rss.xml",
    "GNews: ai bubble": "https://news.google.com/rss/search?q=ai+bubble&hl=en-US&gl=US&ceid=US:en",
    "GNews: ai datacenter buildout": "https://news.google.com/rss/search?q=ai+datacenter+buildout&hl=en-US&gl=US&ceid=US:en",
    "GNews: hyperscaler capex": "https://news.google.com/rss/search?q=hyperscaler+capex&hl=en-US&gl=US&ceid=US:en",
    "GNews: nvidia gpu supply": "https://news.google.com/rss/search?q=nvidia+gpu+supply&hl=en-US&gl=US&ceid=US:en",
    "GNews: semiconductor supply chain": "https://news.google.com/rss/search?q=semiconductor+supply+chain&hl=en-US&gl=US&ceid=US:en",
    "GNews: data center power demand": "https://news.google.com/rss/search?q=data+center+power+demand&hl=en-US&gl=US&ceid=US:en",
    "GNews: ai credit default swap": "https://news.google.com/rss/search?q=ai+credit+default+swap&hl=en-US&gl=US&ceid=US:en",
    "GNews: cloud capex earnings": "https://news.google.com/rss/search?q=cloud+capex+earnings&hl=en-US&gl=US&ceid=US:en",
    "GNews: openai anthropic funding": "https://news.google.com/rss/search?q=openai+anthropic+funding&hl=en-US&gl=US&ceid=US:en",
    "GNews: ai chip export controls": "https://news.google.com/rss/search?q=ai+chip+export+controls&hl=en-US&gl=US&ceid=US:en",
    "GNews: power grid ai datacenter": "https://news.google.com/rss/search?q=power+grid+ai+datacenter&hl=en-US&gl=US&ceid=US:en",
    "GNews: tech corporate bond spreads": "https://news.google.com/rss/search?q=tech+corporate+bond+spreads&hl=en-US&gl=US&ceid=US:en",
    "GNews: ai stock valuation bubble": "https://news.google.com/rss/search?q=ai+stock+valuation+bubble&hl=en-US&gl=US&ceid=US:en",
    "Bing: ai bubble": "https://www.bing.com/news/search?q=ai+bubble&format=rss",
    "Bing: hyperscaler capex": "https://www.bing.com/news/search?q=hyperscaler+capex&format=rss",
    "Bing: nvidia gpu supply": "https://www.bing.com/news/search?q=nvidia+gpu+supply&format=rss",
    "Bing: data center power demand": "https://www.bing.com/news/search?q=data+center+power+demand&format=rss",
    "Bing: ai credit default swap": "https://www.bing.com/news/search?q=ai+credit+default+swap&format=rss",
    "Bing: openai anthropic funding": "https://www.bing.com/news/search?q=openai+anthropic+funding&format=rss",
    "Reddit r/hardware": "https://www.reddit.com/r/hardware/.rss",
    "Reddit r/investing": "https://www.reddit.com/r/investing/.rss",
    "Reddit r/energy": "https://www.reddit.com/r/energy/.rss",
    "Reddit r/artificial": "https://www.reddit.com/r/artificial/.rss",
}

# The fixture-backed first slice. Everything else stays disabled.
ENABLED_SOURCE_NAMES = frozenset({"OilPrice.com", "EIA Today in Energy", "TechCrunch", "Ars Technica"})


def _build_sources() -> dict[str, Source]:
    members: dict[str, list[str]] = {}
    urls: dict[str, str] = {}
    for stream_id, feeds in (("oil", OIL_FEEDS), ("ai_buildout", AI_FEEDS)):
        for name, url in feeds.items():
            if name in urls and urls[name] != url:
                raise ValueError(f"feed {name!r} has different URLs across streams")
            urls[name] = url
            members.setdefault(name, []).append(stream_id)
    out = {}
    for name, url in urls.items():
        src = Source(id=slug(name), name=name, url=url, streams=tuple(members[name]),
                     enabled=name in ENABLED_SOURCE_NAMES)
        if src.id in out:
            raise ValueError(f"duplicate source id {src.id}")
        out[src.id] = src
    return out


SOURCES: dict[str, Source] = _build_sources()

# One canonical registry. Research-only entries have no collection route; the
# three Board entries below are selectable only by the explicit Fed profile.
LEGACY_PROFILE = "legacy"
FED_BOARD_PROFILE = "fed-board-rss-v1"
FED_BOARD_COMBINED_PROFILE = "legacy-plus-fed-board-rss-v1"
FED_BOARD_PROFILES = frozenset({FED_BOARD_PROFILE, FED_BOARD_COMBINED_PROFILE})
FED_BOARD_INTERVAL_S = 30 * 60
FED_BOARD_CRON = "*/30 * * * *"
FED_BOARD_PRIVATE_ENV = "NEWS_FED_PRIVATE_"
FED_BOARD_PUBLIC_ENV = "NEWS_FED_PUBLIC_"

_CANDIDATES = (
    ('fed_press_monetary', 'Federal Reserve — Monetary Policy',
     'https://www.federalreserve.gov/feeds/press_monetary.xml',
     'official', 'fed_board_staged', 'Board RSS title, first-party canonical release link, and publisher timestamp only; no description or linked content.', 'https://www.federalreserve.gov/disclaimer.htm'),
    ('fed_speeches', 'Federal Reserve — Speeches',
     'https://www.federalreserve.gov/feeds/speeches.xml',
     'official', 'fed_board_staged', 'Board RSS title, first-party canonical release link, and publisher timestamp only; no description or linked content.', 'https://www.federalreserve.gov/disclaimer.htm'),
    ('fed_testimony', 'Federal Reserve — Testimony',
     'https://www.federalreserve.gov/feeds/testimony.xml',
     'official', 'fed_board_staged', 'Board RSS title, first-party canonical release link, and publisher timestamp only; no description or linked content.', 'https://www.federalreserve.gov/disclaimer.htm'),
    ('boe_news', 'Bank of England — News',
     'https://www.bankofengland.co.uk/rss/news',
     'official', 'pending_reuse_and_rate', 'Reported 50 items. Site terms generally limit default copying to noncommercial personal/internal use.', 'https://www.bankofengland.co.uk/legal/'),
    ('boj_whatsnew', "Bank of Japan — What's New",
     'https://www.boj.or.jp/en/rss/whatsnew.xml',
     'official', 'pending_reuse_and_rate', 'Reported 43 alert/index entries, not full text. Attribution applies and commercial reproduction needs advance permission.', 'https://www.boj.or.jp/en/copyright.htm'),
    ('ecb_publications', 'ECB — Publications',
     'https://www.ecb.europa.eu/rss/pub.html',
     'official', 'pending_reuse_and_rate', '15 items 2026-12-13. Dedupe speeches against the ECB speeches dataset and BIS speeches corpus; count once.', None),
    ('treasurydirect_mspd', 'TreasuryDirect — Monthly Statement of the Public Debt',
     'https://www.treasurydirect.gov/rss/mspd.xml',
     'official', 'pending_reuse_and_rate', '138 items 2026-12-13.', None),
    ('nasdaq_trader_trade_halts', 'Nasdaq Trader — Trade Halts',
     'https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts',
     'official', 'pending_reuse_and_rate', '11 items 2026-12-13.', None),
    ('nasdaq_trader_current_headlines', 'Nasdaq Trader — Current Headlines',
     'https://www.nasdaqtrader.com/rss.aspx?categorylist=2%2C6%2C7&feed=currentheadlines',
     'official', 'pending_reuse_and_rate', '35 items 2026-12-13.', None),
    ('bbc_business', 'BBC News — Business',
     'https://feeds.bbci.co.uk/news/business/rss.xml',
     'general_media', 'pending_reuse_and_rate', '55 items 2026-12-13. Distinct from the existing BBC World feed.', None),
    ('guardian_business', 'The Guardian — Business',
     'https://www.theguardian.com/business/rss',
     'general_media', 'pending_reuse_and_rate', '20 items 2026-12-13 (redirects to /us/business/rss). Distinct from the existing Guardian World feed.', None),
    ('axios_feed', 'Axios',
     'https://api.axios.com/feed/',
     'general_media', 'pending_reuse_and_rate', '100 items, full text in feed (content:encoded), 2026-12-13.', None),
    ('investing_stock_market', 'Investing.com — Stock Market News',
     'https://www.investing.com/rss/news_25.rss',
     'general_media', 'pending_reuse_and_rate', '10 items 2026-12-13. Held: summary-only feed, article 403 on direct fetch 2026-12-13. High duplicate-wire-rewrite rate; dedupe.', None),
    ('benzinga_feed', 'Benzinga',
     'https://www.benzinga.com/feed',
     'general_media', 'pending_reuse_and_rate', "25 items 2026-12-13. feeds.benzinga.com/benzinga (the doc's matrix URL) closed the connection the same day; this URL worked.", None),
    ('nasdaq_stocks', 'Nasdaq — Stocks',
     'https://www.nasdaq.com/feed/rssoutbound?category=Stocks',
     'general_media', 'pending_reuse_and_rate', '15 items 2026-12-13. Held: summary-only feed, article 403 on direct fetch 2026-12-13. Syndicated partner content mixed in.', None),
    ('nasdaq_markets', 'Nasdaq — Markets',
     'https://www.nasdaq.com/feed/rssoutbound?category=Markets',
     'general_media', 'pending_reuse_and_rate', '15 items 2026-12-13. Held: summary-only feed, article 403 on direct fetch 2026-12-13.', None),
    ('investorplace_feed', 'InvestorPlace',
     'https://investorplace.com/feed/',
     'general_media', 'pending_reuse_and_rate', '50 items 2026-12-13 via FeedBurner. Retail-picks angle; label opinion/picks separately from news.', None),
    ('marketbeat_feed', 'MarketBeat',
     'https://www.marketbeat.com/feed/',
     'general_media', 'pending_reuse_and_rate', '100 items 2026-12-13. The Dec 12-verified /rss.ashx returned HTML, not RSS, on 2026-12-13; /feed/ is the working route. Held: summary-only feed, article 403 on direct fetch 2026-12-13.', None),
    ('yahoo_finance_qqq', 'Yahoo Finance — QQQ headlines',
     'https://feeds.finance.yahoo.com/rss/2.0/headline?s=QQQ&region=US&lang=en-US',
     'general_media', 'pending_reuse_and_rate', "19 items 2026-12-13. Per-ticker route only: the doc's finance.yahoo.com/rss/topstories and /news/rssindex both 404.", None),
    ('cnbc_top_news', 'CNBC — Top News',
     'https://www.cnbc.com/id/100003114/device/rss/rss.html',
     'general_media', 'pending_reuse_and_rate', 'Reported 30 items. CNBC Pro articles are excluded, not alternative retrieval targets.', None),
    ('cnbc_finance', 'CNBC — Finance',
     'https://www.cnbc.com/id/10000664/device/rss/rss.html',
     'general_media', 'pending_reuse_and_rate', '30 items 2026-12-13.', None),
    ('cnbc_earnings', 'CNBC — Earnings',
     'https://www.cnbc.com/id/15839135/device/rss/rss.html',
     'general_media', 'pending_reuse_and_rate', '30 items 2026-12-13.', None),
    ('globalnews_money', 'Global News — Money',
     'https://globalnews.ca/money/feed/',
     'general_media', 'pending_reuse_and_rate', '10 items 2026-12-13. Original company coverage was a Dec 10 verified starting-set outlet.', None),
    ('fox_business_markets', 'Fox Business — Markets',
     'https://moxie.foxbusiness.com/google-publisher/markets.xml',
     'general_media', 'pending_reuse_and_rate', '25 items 2026-12-13.', None),
    ('nypost_business', 'New York Post — Business',
     'https://nypost.com/business/feed/',
     'general_media', 'pending_reuse_and_rate', '20 items 2026-12-13.', None),
    ('business_insider_all', 'Business Insider',
     'https://feeds.businessinsider.com/custom/all',
     'general_media', 'pending_reuse_and_rate', '20 Atom entries 2026-12-13; feed labels itself as excluding premium content.', None),
    ('tagesschau_finance', 'Tagesschau — Finance (German)',
     'https://www.tagesschau.de/wirtschaft/finanzen/index~rss2.xml',
     'general_media', 'pending_reuse_and_rate', 'Reported 22 items. Publisher limits use to private, noncommercial use and generally prohibits publication except explicit CC material.', 'https://www.tagesschau.de/mehr/rss-feeds/index.html'),
    ('google_blog', 'Google — Official Blog',
     'https://blog.google/rss/',
     'general_media', 'pending_reuse_and_rate', '20 items 2026-12-13. Issuer statements; descriptions are previews, follow the canonical link for the statement.', None),
    ('fed_press_all', 'Federal Reserve — All Press Releases',
     'https://www.federalreserve.gov/feeds/press_all.xml',
     'discovery', 'unverified_route', 'Reported 20 items. Overlaps the monetary-policy feed; a future review must select one or deduplicate by original release.', None),
    ('ap_financial_markets_gnews', 'AP News — Financial Markets (Google News bridge)',
     'https://news.google.com/rss/search?q=when:24h+site:apnews.com/hub/financial-markets&hl=en-US&gl=US&ceid=US:en',
     'discovery', 'unverified_route', 'The Google News bridge reportedly returned zero items. Discovery only; count syndicated copies once against the original wire.', None),
    ('globenewswire_public_companies', 'GlobeNewswire — Public Companies',
     'https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies',
     'discovery', 'unverified_route', '403 on 2026-12-13. Issuer releases; quota and reuse unverified.', None),
    ('motley_fool_partner', 'The Motley Fool — Partner Feed',
     'https://www.fool.com/a/feeds/partner/googlechromefollow?chan=quimby',
     'discovery', 'unverified_route', '401 on 2026-12-13.', None),
    ('sec_edgar_8k_atom', 'SEC EDGAR — Current 8-K Atom',
     'https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=100&output=atom',
     'discovery', 'unverified_route', 'Reported HTTP 403; no retry or alternative access route is part of this release.', None),
    ('treasurydirect_announced', 'TreasuryDirect — Offering Announcements',
     'https://www.treasurydirect.gov/TA_WS/securities/announced/rss',
     'discovery', 'unverified_route', 'Reported HTTP 406; the distinct MSPD feed returned data.', None),
    ('federal_register', 'Federal Register',
     'https://www.federalregister.gov/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('gdelt', 'GDELT DOC 2.0',
     'https://www.gdeltproject.org/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('bls_release_schedule', 'BLS Release Schedule',
     'https://www.bls.gov/schedule/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('reuters', 'Reuters',
     'https://www.reuters.com/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('ap', 'AP',
     'https://apnews.com/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('bloomberg', 'Bloomberg',
     'https://www.bloomberg.com/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
    ('dow_jones', 'Dow Jones',
     'https://www.dowjones.com/',
     'prior_proposal', 'excluded_from_collection', 'Carried from #468 for inventory only. This is a public reference page, not an enabled collection or fallback route.', None),
)
for _id, _name, _url, _lane, _access, _note, _terms in _CANDIDATES:
    if _id in SOURCES:
        raise ValueError(f"duplicate source id {_id}")
    SOURCES[_id] = Source(_id, _name, _url, ("oil", "ai_buildout"),
                          kind="fed_board_rss" if _access == "fed_board_staged" else "rss",
                          lane=_lane, access=_access, note=_note, terms_url=_terms)

FED_BOARD_SOURCE_IDS = frozenset(s.id for s in SOURCES.values() if s.access == "fed_board_staged")


def source_roster(profile: str = LEGACY_PROFILE, sources=None) -> dict[str, Source]:
    access = {
        LEGACY_PROFILE: {"legacy"},
        FED_BOARD_PROFILE: {"fed_board_staged"},
        FED_BOARD_COMBINED_PROFILE: {"legacy", "fed_board_staged"},
    }.get(profile)
    if access is None:
        raise ValueError(f"unknown source profile: {profile}")
    if sources is None:
        sources = SOURCES
    return {sid: s for sid, s in sources.items() if s.access in access}


# ── Streams: keywords/exclusions from rss_collect.py, rules from mediaflow_classify.py ──
OIL = Stream(
    id="oil",
    label="Geopolitical Oil",
    keywords=(
        "iran", "hormuz", "irgc", "tehran", "persian gulf",
        "strait", "khamenei", "pezeshkian", "nuclear deal",
        "jcpoa", "enrichment", "sanctions", "arabian sea",
        "gulf of oman", "ballistic missile", "tanker seizure",
        "operation epic fury", "middle east", "mideast", "oil",
        "crude", "opec", "spr", "energy security", "shipping",
        "maritime", "vessel", "fujairah", "kuwait", "bahrain",
        "brent", "wti", "refinery", "refineries", "oil pipeline",
        "diesel", "fuel oil",
    ),
    exclude=r"world cup|football|sport|cricket|tennis|olympics",
    arc_rules=(
        ("KINETIC", r"\b(missile|drone|strike|attack|centcom|irgc|airbase|f-35|mq-9|barrage)\b"),
        ("STRAIT_SHIPPING", r"\b(hormuz|tanker|shipping|vessel|lng|ais|maritime|transit|ship)\b"),
        ("MARKET", r"\b(brent|wti|oil|crude|futures|price|opec|market|barrel)\b"),
        ("IEA_SUPPLY", r"\b(iea|eia|inventory|stockpile|spr|supply|production)\b"),
        ("DIPLOMATIC", r"\b(talks|deal|ministry|minister|diplomat|un |iaea|nuclear|sanction|ceasefire)\b"),
    ),
    arcs=("KINETIC", "DIPLOMATIC", "STRAIT_SHIPPING", "MARKET", "IEA_SUPPLY", "UNMAPPED"),
)

AI_BUILDOUT = Stream(
    id="ai_buildout",
    label="AI Buildout",
    keywords=(
        "artificial intelligence", "\\bai\\b", "openai", "anthropic claude", "nvidia",
        "amd\\b", "tsmc", "semiconductor", "\\bchip\\b", "\\bgpu\\b", "hbm memory",
        "data ?center", "hyperscaler", "capital expenditure", "\\bcapex\\b",
        "cloud demand", "cloud computing", "\\bcompute\\b", "training cluster",
        "power grid", "power constraint", "electricity demand", "megawatt", "gigawatt",
        "credit default swap", "credit spread", "bond issuance", "refinancing",
        "cost of capital", "interest rate", "\\bvaluation\\b", "overbuild",
        "\\bbubble\\b", "microsoft azure", "google cloud", "amazon aws", "\\bmeta\\b",
        "oracle cloud", "coreweave", "sam altman", "jensen huang",
    ),
    exclude=(r"potato chip|fish and chips|poker chip|chip shot|weather|forecast|"
             r"recipe|meta[- ]analysis|metaverse fashion"),
    arc_rules=(
        ("SEMIS", r"\b(nvidia|amd|tsmc|semiconductor|chip|gpu|hbm|foundry|asml|export control)\b"),
        ("DATACENTER", r"\b(data ?center|colocation|cooling|substation|construction|permitting)\b"),
        ("ENERGY", r"\b(power grid|electricity|megawatt|gigawatt|utility|turbine|nuclear power)\b"),
        ("HYPERSCALE", r"\b(microsoft|azure|google cloud|amazon|aws|meta|oracle cloud|hyperscaler|capex|capital expenditure)\b"),
        ("SOFTWARE", r"\b(software|saas|copilot|enterprise adoption|productivity|margin)\b"),
        ("CREDIT", r"\b(credit default swap|\bcds\b|bond|credit spread|refinanc|rating agency|cost of capital)\b"),
        ("SENTIMENT", r"\b(valuation|bubble|overbuild|investor sentiment|earnings expectation|short seller|selloff)\b"),
    ),
    arcs=("SEMIS", "HYPERSCALE", "SOFTWARE", "ENERGY", "DATACENTER", "CREDIT", "SENTIMENT", "UNMAPPED"),
)

STREAMS: dict[str, Stream] = {s.id: s for s in (OIL, AI_BUILDOUT)}


def _digest(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def rules_digest(streams: dict[str, Stream] = STREAMS) -> str:
    return _digest({
        "version": RULES_VERSION,
        "streams": {s.id: {"keywords": list(s.keywords), "exclude": s.exclude,
                           "arc_rules": [list(r) for r in s.arc_rules], "arcs": list(s.arcs)}
                    for s in streams.values()},
    })


def config_digest(sources: dict[str, Source] | None = None, streams: dict[str, Stream] = STREAMS) -> str:
    if sources is None:
        sources = source_roster()
    return _digest({
        "schema": SCHEMA_VERSION, "adapter": ADAPTER_VERSION, "rules": rules_digest(streams),
        "sources": {s.id: [s.name, s.url, list(s.streams), s.enabled] for s in sources.values()},
        "bounds": [REQUEST_TIMEOUT_S, MAX_RETRIES, list(RETRY_BACKOFF_S), MAX_CONCURRENT_SOURCES,
                   CYCLE_BUDGET_S, MAX_RESPONSE_BYTES, MAX_EXCERPT_CHARS],
    })


def enabled_sources(sources: dict[str, Source] = SOURCES, streams=None,
                    extra: tuple[str, ...] = (), profile: str = LEGACY_PROFILE) -> list[Source]:
    """Manual overrides keep the legacy roster; only the named profile admits Board RSS."""
    wanted = set(streams or STREAMS)
    roster = source_roster(profile, sources)
    unknown = set(extra) - set(roster)
    if unknown:
        raise ValueError(f"unknown source ids or source not cleared for this profile: {sorted(unknown)}")
    if profile in FED_BOARD_PROFILES:
        if extra:
            raise ValueError("Fed Board profiles do not accept manual source overrides")
        return [s for s in roster.values() if (s.enabled or s.access == "fed_board_staged")
                and wanted.intersection(s.streams)]
    return [s for s in roster.values()
            if (s.enabled or s.id in extra) and wanted.intersection(s.streams)]
