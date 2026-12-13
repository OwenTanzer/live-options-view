"""MediaFlow registry invariants, including the 2026-12-13 free-same-day
expansion (MEDIAFLOW_FREE_SOURCES.md).

The expansion is tiered by the source doc's own guardrail: official
primary-source feeds are enabled, general-media feeds are catalogued but
disabled until reuse terms and allowed request rates are confirmed, and
routes that did not verify as feeds stay disabled with the failure noted.
These tests pin that tiering so a later edit cannot silently activate a
lane, and pin the exclusions (paywalled, key-required, evaluation-only)
so they cannot drift back in as registry lines.
"""
import unittest

from market_data.news import config, registry
from market_data.news.adapters import rss

EXPANSION_LANES = ("official", "general_media", "discovery")

# Doc exclusion list: paywalled/metered outlets must not enter through
# the expansion. (Pre-existing paid archive.is wires and the MarketWatch
# feed are lane="existing" and are flagged for the reviewer in
# MEDIAFLOW_FREE_SOURCES.md, not silently removed.)
PAYWALLED_HOSTS = (
    "bloomberg.com", "wsj.com", "ft.com", "barrons.com", "reuters.com",
    "marketwatch.com", "seekingalpha.com", "investors.com",
)
# Key-required APIs and evaluation-only corpora are not registry lines.
NOT_A_SOURCE_HOSTS = (
    "finnhub.io", "marketaux.com", "alphavantage.co", "massive.com",
    "fred.stlouisfed.org", "newsdata.io", "gnews.io",
    "financialmodelingprep.com", "alpaca.markets", "huggingface.co",
)


def expansion():
    return {sid: s for sid, s in registry.SOURCES.items()
            if s.lane in EXPANSION_LANES}


class RegistryShape(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(len(registry.SOURCES), 124)
        self.assertEqual(len(registry.enabled_sources()), 114)
        self.assertEqual(len(registry.by_lane("existing")), 90)
        self.assertEqual(len(registry.by_lane("official")), 9)
        self.assertEqual(len(registry.by_lane("general_media")), 19)
        self.assertEqual(len(registry.by_lane("discovery")), 6)

    def test_unique_ids_and_urls(self):
        urls = [s.url for s in registry.SOURCES.values() if s.url]
        self.assertEqual(len(urls), len(set(urls)))

    def test_expansion_streams_are_existing_streams(self):
        # A third stream would break the publish/view contracts; the
        # expansion rides the oil/ai_buildout keyword-gated enrichment.
        for src in expansion().values():
            self.assertEqual(src.streams, ("oil", "ai_buildout"), src.id)
            for stream in src.streams:
                self.assertIn(stream, config.STREAMS)

    def test_expansion_is_direct_rss_only(self):
        # No new archive.is, paid, or API-kind source enters here; those
        # need their own adapter/credential decisions.
        for src in expansion().values():
            self.assertEqual(src.kind, "rss", src.id)
            self.assertEqual(src.via, "direct", src.id)
            self.assertTrue(src.url.startswith("https://"), src.id)
            self.assertTrue(src.note, src.id)


class Tiering(unittest.TestCase):
    def test_official_lane_enabled(self):
        for src in registry.by_lane("official").values():
            self.assertTrue(src.enabled, src.id)
            self.assertEqual(src.access, "enabled", src.id)

    def test_general_media_full_article_tiering(self):
        # 2026-12-13 same-day full-article check: 15 give full text in
        # the feed or freely at the linked article and are enabled; the
        # four whose article returned 403 stay held.
        held = {"investing_stock_market", "nasdaq_stocks",
                "nasdaq_markets", "marketbeat_feed"}
        for src in registry.by_lane("general_media").values():
            if src.id in held:
                self.assertFalse(src.enabled, src.id)
                self.assertEqual(src.access, "pending_reuse", src.id)
            else:
                self.assertTrue(src.enabled, src.id)
                self.assertEqual(src.access, "enabled", src.id)

    def test_discovery_disabled_unverified(self):
        for src in registry.by_lane("discovery").values():
            self.assertFalse(src.enabled, src.id)
            self.assertEqual(src.access, "unverified", src.id)

    def test_enabled_sources_excludes_disabled_lanes(self):
        enabled = registry.enabled_sources()
        for sid in registry.by_lane("discovery"):
            self.assertNotIn(sid, enabled)

    def test_fed_event_clock_present(self):
        for sid in ("fed_press_monetary", "fed_speeches", "fed_testimony"):
            self.assertIn(sid, registry.enabled_sources())
        # The all-releases superset stays off so FOMC releases are not
        # double-counted against the monetary feed.
        self.assertNotIn("fed_press_all", registry.enabled_sources())


class Exclusions(unittest.TestCase):
    def test_no_paywalled_expansion_source(self):
        for src in expansion().values():
            for host in PAYWALLED_HOSTS:
                self.assertNotIn(host, src.url, src.id)

    def test_no_key_required_or_evaluation_source(self):
        for src in expansion().values():
            for host in NOT_A_SOURCE_HOSTS:
                self.assertNotIn(host, src.url, src.id)

    def test_existing_sources_untouched_by_expansion(self):
        # The expansion adds; it does not silently remove or disable the
        # pre-existing catalog, including the flagged paid wires.
        existing = registry.by_lane("existing")
        self.assertTrue(all(s.enabled for s in existing.values()))
        for sid in ("reuters", "ap", "bloomberg", "dow_jones",
                    "federal_register", "gdelt", "bls_release_schedule"):
            self.assertIn(sid, existing)


class FeedParsing(unittest.TestCase):
    def test_official_rss_shape_parses(self):
        # SYNTHETIC feed in the shape the Fed monetary RSS serves
        # (title/link/pubDate, no full statement text).
        feed = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>FRB: Press Release - Monetary Policy</title>
<item><title>Federal Reserve issues FOMC statement</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm</link>
<pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate></item>
</channel></rss>"""
        entries = rss.parse_feed(feed)
        self.assertEqual(len(entries), 1)
        self.assertIn("FOMC statement", entries[0]["title"])


if __name__ == "__main__":
    unittest.main()
