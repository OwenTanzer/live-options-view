from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from . import config as cfg


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    streams: tuple[str, ...]
    enabled: bool = True
    kind: str = "rss"  # "rss" | "federal_register" | "gdelt" | "ics" | "paid" | "annas_archive"
    via: str = "direct"  # "direct" | "archiveis" | "annas_archive"
    # Expansion provenance (2026-12-13). `lane` groups the free-same-day
    # catalog; `access` records why a source is or is not switched on.
    # Neither field is a collection filter: `enabled` alone decides that,
    # and neither enters config_digest (see config.config_digest).
    lane: str = "existing"  # "existing" | "official" | "general_media" | "discovery"
    access: str = "existing"  # "existing" | "enabled" | "pending_reuse" | "unverified"
    note: str = ""


SOURCES: dict[str, Source] = {}


def _add(src: Source) -> None:
    if src.id in SOURCES:
        raise ValueError(f"duplicate source id {src.id}")
    SOURCES[src.id] = src


# (1) All configured RSS feeds, enabled as-is.
_feed_iter = cfg.SOURCES.values() if isinstance(cfg.SOURCES, dict) else cfg.SOURCES
for _s in _feed_iter:
    _add(
        Source(
            id=_s.id,
            name=_s.name,
            url=_s.url,
            streams=tuple(_s.streams),
            enabled=_s.enabled,
            kind="rss",
            via="direct",
        )
    )


# (2) API kinds. Parsers are pure (no network/clock); fetching stays in rss.py.
_add(
    Source(
        id="federal_register",
        name="Federal Register",
        url="https://www.federalregister.gov/api/v1/documents.json",
        streams=("oil", "ai_buildout"),
        kind="federal_register",
        via="direct",
    )
)

# GDELT DOC 2.0 artlist. One combined source covering the market-moving core of
# both streams (oil: crude/OPEC/refinery/pipeline/sanctions/energy; ai_buildout:
# data center/semiconductor/chip/Nvidia/GPU/hyperscaler/AI capex) joined by OR.
# Kept short enough to stay well under 2000 chars; timespan matches the 15-min run.
_GDELT_QUERY = (
    '(oil OR crude OR OPEC OR refinery OR pipeline OR sanctions OR "data center" '
    'OR semiconductor OR chip OR Nvidia OR GPU OR hyperscaler OR "AI capex")'
)
_GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc?" + urlencode(
    {"query": _GDELT_QUERY, "mode": "artlist", "format": "json",
     "maxrecords": "250", "timespan": "15min"}
)
_add(
    Source(
        id="gdelt",
        name="GDELT DOC 2.0",
        url=_GDELT_URL,
        streams=("oil", "ai_buildout"),
        kind="gdelt",
        via="direct",
    )
)

# (3) BLS release schedule (iCalendar). URL intentionally blank: confirm the
# exact BLS iCalendar feed URL on the BLS release-schedule page before enabling.
_add(
    Source(
        id="bls_release_schedule",
        name="BLS Release Schedule",
        url="",  # TODO: confirm exact BLS iCalendar URL on the BLS schedule page.
        streams=("oil", "ai_buildout"),
        kind="ics",
        via="direct",
    )
)

# (4) Paid wires: straight through archive.is. No credential slots/env/keys.
# Front pages are placeholder listing URLs; section URLs to be confirmed.
_PAID = (
    ("reuters", "Reuters", "https://www.reuters.com/"),
    ("ap", "AP", "https://apnews.com/"),
    ("bloomberg", "Bloomberg", "https://www.bloomberg.com/"),
    ("dow_jones", "Dow Jones", "https://www.dowjones.com/"),
)
for _id, _name, _url in _PAID:
    _add(
        Source(
            id=_id,
            name=_name,
            url=_url,
            streams=("oil", "ai_buildout"),
            kind="paid",
            via="archiveis",
        )
    )


# (5) Free same-day expansion (2026-12-13).
#
# Source list: "Free same-day financial news sites — feed for a qualitative
# information-processing pipeline for trading" (shared Google Doc, Dec 10
# checks by Lucian, Musef, Chej, Nova and Gemini), reconciled against this
# registry and re-verified feed-by-feed on 2026-12-13. Full mapping,
# verification table, exclusions and activation checklist:
# MEDIAFLOW_FREE_SOURCES.md.
#
# The doc's own guardrail governs activation: "Before automating: confirm
# reuse and allowed request rates, dedupe by the original reporter or
# official record, and keep publication, revision and first-observed times
# separate. No feed has been activated."
#
# So this section is tiered, and the tiers are the review decision:
#
#   official      Primary-source feeds (central banks, Treasury, exchange
#                 notices). Enabled: they are the timestamped event clock
#                 the Fed Watch screen reads against, they need no key,
#                 and each returned parsable RSS on 2026-12-13.
#   general_media Free same-day outlets with a feed that returned parsable
#                 RSS on 2026-12-13. Enabled where the same-day
#                 full-article check that day showed full text in the
#                 feed or freely readable in full at the linked article
#                 (15 of 19). The other four stay DISABLED
#                 (access="pending_reuse"): summary-only feed and the
#                 article itself returned 403 to a direct fetch.
#   discovery     Routes the doc lists that did not verify as a usable
#                 feed on 2026-12-13 (blocked, empty, or a duplicate
#                 superset). Catalogued DISABLED (access="unverified")
#                 with the observed failure, so nobody re-adds them as
#                 working feeds without re-checking.
#
# Not added at all, by the doc's own rules: paywalled/metered outlets
# (Bloomberg, WSJ, FT, Barron's, Reuters, MarketWatch, Seeking Alpha, IBD),
# key-required APIs (Finnhub, Marketaux, Alpha Vantage, Massive, FRED, BEA,
# Census, EIA, NewsData, GNews, FMP, Alpaca), and evaluation-only corpora
# (FinQA, Financial PhraseBank, Twitter sentiment, FNSPID). The pre-existing
# paid archive.is wires and the MarketWatch feed above therefore now
# conflict with the doc's exclusion list; that conflict is flagged for the
# reviewer in MEDIAFLOW_FREE_SOURCES.md, not silently resolved here.
#
# Streams stay ("oil", "ai_buildout") for every expansion source, matching
# the Federal Register / GDELT / paid-wire precedent: stream membership is
# keyword-gated enrichment in classify.py, so a general-markets item joins
# a stream only when its text matches, and is archived either way. Adding
# a third stream would break the publish/view contracts
# (publish.py, views.py) and is a separate decision.
_EXPANSION_STREAMS = ("oil", "ai_buildout")

# (id, name, url, lane, enabled, access, note)
_EXPANSION = (
    # ── official: enabled ──────────────────────────────────────────────
    ("fed_press_monetary", "Federal Reserve — Monetary Policy",
     "https://www.federalreserve.gov/feeds/press_monetary.xml",
     "official", True, "enabled",
     "FOMC statements/projections event clock for Fed Watch; titles+links, "
     "not full statement text. 15 items 2026-12-13."),
    ("fed_speeches", "Federal Reserve — Speeches",
     "https://www.federalreserve.gov/feeds/speeches.xml",
     "official", True, "enabled", "15 items 2026-12-13."),
    ("fed_testimony", "Federal Reserve — Testimony",
     "https://www.federalreserve.gov/feeds/testimony.xml",
     "official", True, "enabled", "15 items 2026-12-13."),
    ("boe_news", "Bank of England — News",
     "https://www.bankofengland.co.uk/rss/news",
     "official", True, "enabled",
     "50 items 2026-12-13. Site terms are noncommercial internal use; "
     "flagged in MEDIAFLOW_FREE_SOURCES.md."),
    ("boj_whatsnew", "Bank of Japan — What's New",
     "https://www.boj.or.jp/en/rss/whatsnew.xml",
     "official", True, "enabled",
     "43 items 2026-12-13. Alert/index, not full text; credit required, "
     "commercial reproduction excluded from general permission."),
    ("ecb_publications", "ECB — Publications",
     "https://www.ecb.europa.eu/rss/pub.html",
     "official", True, "enabled",
     "15 items 2026-12-13. Dedupe speeches against the ECB speeches "
     "dataset and BIS speeches corpus; count once."),
    ("treasurydirect_mspd", "TreasuryDirect — Monthly Statement of the Public Debt",
     "https://www.treasurydirect.gov/rss/mspd.xml",
     "official", True, "enabled", "138 items 2026-12-13."),
    ("nasdaq_trader_trade_halts", "Nasdaq Trader — Trade Halts",
     "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts",
     "official", True, "enabled", "11 items 2026-12-13."),
    ("nasdaq_trader_current_headlines", "Nasdaq Trader — Current Headlines",
     "https://www.nasdaqtrader.com/rss.aspx?categorylist=2%2C6%2C7&feed=currentheadlines",
     "official", True, "enabled", "35 items 2026-12-13."),
    # ── general_media: 15 enabled on full-article access, 4 held ──────
    ("bbc_business", "BBC News — Business",
     "https://feeds.bbci.co.uk/news/business/rss.xml",
     "general_media", True, "enabled",
     "55 items 2026-12-13. Distinct from the existing BBC World feed."),
    ("guardian_business", "The Guardian — Business",
     "https://www.theguardian.com/business/rss",
     "general_media", True, "enabled",
     "20 items 2026-12-13 (redirects to /us/business/rss). Distinct "
     "from the existing Guardian World feed."),
    ("axios_feed", "Axios",
     "https://api.axios.com/feed/",
     "general_media", True, "enabled",
     "100 items, full text in feed (content:encoded), 2026-12-13."),
    ("investing_stock_market", "Investing.com — Stock Market News",
     "https://www.investing.com/rss/news_25.rss",
     "general_media", False, "pending_reuse",
     "10 items 2026-12-13. Held: summary-only feed, article 403 on "
     "direct fetch 2026-12-13. High duplicate-wire-rewrite rate; dedupe."),
    ("benzinga_feed", "Benzinga",
     "https://www.benzinga.com/feed",
     "general_media", True, "enabled",
     "25 items 2026-12-13. feeds.benzinga.com/benzinga (the doc's "
     "matrix URL) closed the connection the same day; this URL worked."),
    ("nasdaq_stocks", "Nasdaq — Stocks",
     "https://www.nasdaq.com/feed/rssoutbound?category=Stocks",
     "general_media", False, "pending_reuse",
     "15 items 2026-12-13. Held: summary-only feed, article 403 on "
     "direct fetch 2026-12-13. Syndicated partner content mixed in."),
    ("nasdaq_markets", "Nasdaq — Markets",
     "https://www.nasdaq.com/feed/rssoutbound?category=Markets",
     "general_media", False, "pending_reuse",
     "15 items 2026-12-13. Held: summary-only feed, article 403 on "
     "direct fetch 2026-12-13."),
    ("investorplace_feed", "InvestorPlace",
     "https://investorplace.com/feed/",
     "general_media", True, "enabled",
     "50 items 2026-12-13 via FeedBurner. Retail-picks angle; label "
     "opinion/picks separately from news."),
    ("marketbeat_feed", "MarketBeat",
     "https://www.marketbeat.com/feed/",
     "general_media", False, "pending_reuse",
     "100 items 2026-12-13. The Dec 12-verified /rss.ashx returned "
     "HTML, not RSS, on 2026-12-13; /feed/ is the working route. "
     "Held: summary-only feed, article 403 on direct fetch 2026-12-13."),
    ("yahoo_finance_qqq", "Yahoo Finance — QQQ headlines",
     "https://feeds.finance.yahoo.com/rss/2.0/headline?s=QQQ&region=US&lang=en-US",
     "general_media", True, "enabled",
     "19 items 2026-12-13. Per-ticker route only: the doc's "
     "finance.yahoo.com/rss/topstories and /news/rssindex both 404."),
    ("cnbc_top_news", "CNBC — Top News",
     "https://www.cnbc.com/id/100003114/device/rss/rss.html",
     "general_media", True, "enabled",
     "30 items 2026-12-13. Drop /pro/ items at ingest; Pro is paywalled."),
    ("cnbc_finance", "CNBC — Finance",
     "https://www.cnbc.com/id/10000664/device/rss/rss.html",
     "general_media", True, "enabled", "30 items 2026-12-13."),
    ("cnbc_earnings", "CNBC — Earnings",
     "https://www.cnbc.com/id/15839135/device/rss/rss.html",
     "general_media", True, "enabled", "30 items 2026-12-13."),
    ("globalnews_money", "Global News — Money",
     "https://globalnews.ca/money/feed/",
     "general_media", True, "enabled",
     "10 items 2026-12-13. Original company coverage was a Dec 10 "
     "verified starting-set outlet."),
    ("fox_business_markets", "Fox Business — Markets",
     "https://moxie.foxbusiness.com/google-publisher/markets.xml",
     "general_media", True, "enabled", "25 items 2026-12-13."),
    ("nypost_business", "New York Post — Business",
     "https://nypost.com/business/feed/",
     "general_media", True, "enabled", "20 items 2026-12-13."),
    ("business_insider_all", "Business Insider",
     "https://feeds.businessinsider.com/custom/all",
     "general_media", True, "enabled",
     "20 Atom entries 2026-12-13; feed labels itself as excluding "
     "premium content."),
    ("tagesschau_finance", "Tagesschau — Finance (German)",
     "https://www.tagesschau.de/wirtschaft/finanzen/index~rss2.xml",
     "general_media", True, "enabled",
     "22 items 2026-12-13. Publisher limits feed content to private "
     "noncommercial use; enabled on full-article access 2026-12-13, "
     "reuse terms still flagged for review."),
    ("google_blog", "Google — Official Blog",
     "https://blog.google/rss/",
     "general_media", True, "enabled",
     "20 items 2026-12-13. Issuer statements; descriptions are "
     "previews, follow the canonical link for the statement."),
    # ── discovery: listed in the doc, not a verified feed ──────────────
    ("fed_press_all", "Federal Reserve — All Press Releases",
     "https://www.federalreserve.gov/feeds/press_all.xml",
     "discovery", False, "unverified",
     "20 items 2026-12-13, but a superset of fed_press_monetary; "
     "enabling both double-counts FOMC releases. Enable instead of, "
     "not as well as, the monetary feed."),
    ("ap_financial_markets_gnews", "AP News — Financial Markets (Google News bridge)",
     "https://news.google.com/rss/search?q=when:24h+site:apnews.com/hub/financial-markets&hl=en-US&gl=US&ceid=US:en",
     "discovery", False, "unverified",
     "AP has no working public RSS. The doc's Google News bridge "
     "returned 0 items on 2026-12-13. AP originals also arrive via the "
     "existing paid archive.is route and syndication hosts; count a "
     "wire dispatch once."),
    ("globenewswire_public_companies", "GlobeNewswire — Public Companies",
     "https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies",
     "discovery", False, "unverified",
     "403 on 2026-12-13. Issuer releases; quota and reuse unverified."),
    ("motley_fool_partner", "The Motley Fool — Partner Feed",
     "https://www.fool.com/a/feeds/partner/googlechromefollow?chan=quimby",
     "discovery", False, "unverified", "401 on 2026-12-13."),
    ("sec_edgar_8k_atom", "SEC EDGAR — Current 8-K Atom",
     "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=100&output=atom",
     "discovery", False, "unverified",
     "403 on 2026-12-13 without a fair-access User-Agent identifying "
     "the requester. Needs that header (and a submissions-JSON "
     "adapter) before it can be enabled; do not poll anonymously."),
    ("treasurydirect_announced", "TreasuryDirect — Offering Announcements",
     "https://www.treasurydirect.gov/TA_WS/securities/announced/rss",
     "discovery", False, "unverified",
     "406 on 2026-12-13 (the MSPD feed above worked). Needs an "
     "Accept-header check before enabling."),
)
for _id, _name, _url, _lane, _enabled, _access, _note in _EXPANSION:
    _add(
        Source(
            id=_id,
            name=_name,
            url=_url,
            streams=_EXPANSION_STREAMS,
            enabled=_enabled,
            kind="rss",
            via="direct",
            lane=_lane,
            access=_access,
            note=_note,
        )
    )


def by_lane(lane: str) -> dict[str, Source]:
    """Sources matching the given expansion lane."""
    return {sid: s for sid, s in SOURCES.items() if s.lane == lane}


def enabled_sources() -> dict[str, Source]:
    """Every enabled source in the registry."""
    return {sid: s for sid, s in SOURCES.items() if s.enabled}


def by_kind(kind: str) -> dict[str, Source]:
    """Sources matching the given kind."""
    return {sid: s for sid, s in SOURCES.items() if s.kind == kind}


# ── Anna's Archive parallel pipeline (2026-12-17) ──────────────────────────
#
# A second catalog for the second pipeline, deliberately NOT merged into
# SOURCES above: the archive.is pipeline's registry, counts, and digest are
# unchanged, and this catalog runs only when a cycle is explicitly started
# with backend="annas_archive".
#
# The swap is exactly where archive.is was load-bearing: the four paid
# wires (kind="paid", via="archiveis") become Anna's Archive magazine
# searches (kind="annas_archive", via="annas_archive"). Every direct source
# carries over unchanged. There is no Anna's fallback for a failed direct
# fetch: search results are not feed/listing HTML, and substituting stale
# magazine records for a failed feed would pollute the archive.
#
# Queries are the literal outlet names (AP expanded). They are the tuning
# surface for whoever works the sources next: e.g. Bloomberg's magazine is
# Businessweek, Dow Jones coverage may want a Wall Street Journal query —
# change the query here, in one place, and the source id stays stable.
_ANNAS_QUERIES = {
    "reuters": "Reuters",
    "ap": "Associated Press",
    "bloomberg": "Bloomberg",
    "dow_jones": "Dow Jones",
}


def annas_archive_sources() -> dict[str, Source]:
    """Enabled catalog for the Anna's Archive pipeline.

    Same enabled set as enabled_sources(), with the paid archive.is wires
    replaced by Anna's Archive searches. Ids gain an _annas suffix so
    observations from the two pipelines can never be confused.
    """
    from dataclasses import replace

    from .adapters.annas_archive import search_url

    out: dict[str, Source] = {}
    for src in enabled_sources().values():
        if src.kind == "paid":
            query = _ANNAS_QUERIES.get(src.id, src.name)
            swapped = replace(
                src,
                id=f"{src.id}_annas",
                name=f"{src.name} (Anna's Archive)",
                url=search_url(query),
                kind="annas_archive",
                via="annas_archive",
                note=(f"Anna's Archive magazine search for {query!r}, "
                      "metadata only; issue date unverified. Replaces the "
                      "archive.is paid-wire route in this pipeline only."),
            )
            out[swapped.id] = swapped
        else:
            out[src.id] = src
    return out
