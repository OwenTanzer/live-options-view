"""Local replay of the operator recovery shape; no live objects, deletes or withdrawal."""
from market_data.news import config, publish as pub
from market_data.news.adapters.rss import FetchResponse
from market_data.news.views import generation_name

from test_news_publish import INDEX
from test_news_settlement import Settle
from test_news_support import feeds


class SixPinnedTwoQuarantined(Settle):
    def test_read_only_check_and_original_four_republication(self):
        self.publish(self.build("2026-11-09T10:20:00Z"))
        self.publish(self.build("2026-11-09T10:35:00Z"))
        quarantined = []
        for when in ("2026-11-09T10:50:00Z", "2026-11-09T11:05:00Z"):
            files = self.build(when)
            self.raw_public.hold_put = lambda key: key.startswith(pub.PAGES_PREFIX)
            with self.assertRaises(TimeoutError):
                self.publish(files)
            quarantined.append(generation_name(files) + ".1")
        _, pending = self.held_publish("2026-11-09T11:20:00Z")
        pending += ".1"

        # No write from status, no settlement inferred from lease absence.
        private_before = self.private.get(pub.HEAD_KEY)
        index_before = self.raw_public.get(INDEX)
        self.log.clear()
        self.plog.clear()
        state = pub.status(self.private, self.public, self.clock)
        self.assertEqual(self.private.get(pub.HEAD_KEY), private_before)
        self.assertEqual(self.raw_public.get(INDEX), index_before)
        self.assertEqual(len(state["generations"]), 6)
        self.assertEqual(state["leases"], {})
        self.assertIn("page_uploads_unsettled", state["problems"])
        self.assertIn("open_index_commits", state["problems"])
        self.assertEqual(state["generations"][pending]["class"], "open")
        for k in quarantined:
            self.assertEqual(state["generations"][k]["class"], "quarantined")
            self.assertEqual(len(state["generations"][k]["uploads_unsettled"]), 1)
        self.assertFalse(any(op in ("put", "delete") for op, _ in self.log + self.plog))

        self.store_clock.set("2026-11-09T11:35:00Z")
        baseline = feeds()

        def new_fixture(url, timeout):
            res = baseline(url, timeout)
            if url == config.SOURCES["oilprice_com"].url and res.status == 200:
                return FetchResponse(200, res.body.replace(b"</title>", b" SYNTHETIC recovered</title>"))
            return res

        self.clock.set("2026-11-09T11:35:00Z")
        result = pub.pilot_cycle(self.private, self.public, self.spool, new_fixture, self.clock, self.cfg)
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["run"]["counts"]["sources_ok"], 4)
        self.assertTrue(self.raw_public.deliver().rejected)  # old prepared index cannot become live
        self.assertNotEqual(self.raw_public.get(INDEX), index_before)
        self.assert_index_consistent()
        self.assertEqual(self.open(), {})
        for k in quarantined:
            self.assertTrue(pub._unsettled_uploads(self.head()["incarnations"][k]))
        self.assertFalse(any(op == "delete" for op, _ in self.log))
