"""Offline proof for the staged Fed Board profile. No live service, secret, or network."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
import unittest
import urllib.error

from market_data.news import config, publish
from market_data.news.adapters import fed_board
from market_data.news.adapters.rss import parse_feed
from market_data.news.archive import LocalObjectStore, scan_history

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "market_data/news/deploy"
LEGACY = DEPLOY / "news-pilot.json"
FED = DEPLOY / "news-fed-board.json"
COMBINED = DEPLOY / "news-combined.json"
IDS = {"fed_press_monetary", "fed_speeches", "fed_testimony"}
NOW = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
PATHS = {
    "fed_press_monetary": "pressreleases/monetary20261209a.htm",
    "fed_speeches": "speech/cook20261211a.htm",
    "fed_testimony": "testimony/bowman20261201a.htm",
}
PREFIX = "https://www.federalreserve.gov/newsevents/"


def fixture(sid):
    return (f'''<rss version="2.0"><channel><title>FRB: SYNTHETIC Fed fixture</title>
      <link>https://www.federalreserve.gov/feeds/feeds.htm</link>
      <item><title>SYNTHETIC oil prices and AI chip policy — {sid}</title>
      <link>{PREFIX}{PATHS[sid]}</link><pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate>
      <description>DO NOT COPY DESCRIPTION</description>
      <enclosure url="https://media.example/secret"/></item>
      <item><title>DO NOT COPY EXTERNAL TITLE</title><link>https://outside.example/story</link>
      <pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate></item>
      <item><title>DO NOT COPY BOARD OUT-OF-SCOPE TITLE</title>
      <link>https://www.federalreserve.gov/thirdparty/test.htm</link>
      <pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate></item>
      <item><title>DO NOT COPY MARKED TITLE</title><link>{PREFIX}{PATHS[sid]}</link>
      <pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate><rights>Restricted</rights></item>
      <item><title>DO NOT COPY THIRD PARTY TITLE</title><link>{PREFIX}{PATHS[sid]}</link>
      <pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate><source>Third Party</source></item>
      </channel></rss>''').encode()


class FedProfile(unittest.TestCase):
    def test_selection_and_legacy_parity(self):
        legacy = publish.load_pilot_config(LEGACY)
        fed = publish.load_pilot_config(FED)
        self.assertFalse(legacy.active)
        self.assertFalse(fed.active)
        self.assertEqual(len(config.SOURCES), 124)
        self.assertEqual(len(config.source_roster()), 83)
        self.assertEqual(set(config.source_roster(fed.source_profile)), IDS)
        self.assertEqual({s.id for s in config.enabled_sources()}, set(legacy["sources"]))
        self.assertEqual({s.id for s in config.enabled_sources(profile=fed.source_profile)}, IDS)
        self.assertEqual(config.config_digest(), "5b4508f9214a9f908f575d7b01e92b6f7341e5a0ef0a1aae71552d76f58ef538")
        for sid in ("fed_press_monetary", "tagesschau_finance", "boe_news", "boj_whatsnew", "reuters"):
            self.assertFalse(config.SOURCES[sid].enabled)
            with self.assertRaises(ValueError):
                config.enabled_sources(extra=(sid,))

    def test_wrong_config_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "bad.json")
            for mutate in (
                lambda c: c["sources"].append("tagesschau_finance"),
                lambda c: c["storage"]["private"].update(env_prefix="NEWS_PRIVATE_"),
                lambda c: c["schedule"].update(interval_s=900),
            ):
                raw = json.loads(FED.read_bytes())
                mutate(raw)
                p.write_text(json.dumps(raw))
                with self.assertRaises(publish.PublishError):
                    publish.load_pilot_config(p)
        result = subprocess.run([sys.executable, "-m", "market_data.news.launch",
                                 "--config", str(FED), "--live"], cwd=ROOT,
                                 capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["child_exit"])

    def test_normal_launcher_commits_and_queries_metadata_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            feeds = p / "feeds"
            feeds.mkdir()
            for sid in IDS:
                (feeds / f"{sid}.xml").write_bytes(fixture(sid))
            private, public, spool = (p / d for d in ("private", "public", "spool"))
            out = subprocess.run([sys.executable, "-m", "market_data.news.launch", "--config", str(FED),
                                  "--private", str(private), "--public", str(public), "--spool", str(spool),
                                  "--fixtures", str(feeds), "--clock", NOW.isoformat()],
                                 cwd=ROOT, capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(json.loads(out.stdout.splitlines()[-1])["outcome"], "ok")
            archive = scan_history(LocalObjectStore(private))
            self.assertFalse(archive.problems)
            self.assertEqual(set(archive.runs[0].manifest["source_scope"]["selected"]), IDS)
            scoped_digest = config.config_digest(config.source_roster(config.FED_BOARD_PROFILE))
            self.assertNotEqual(scoped_digest, config.config_digest())
            self.assertEqual(archive.runs[0].manifest["config_digest"], scoped_digest)
            self.assertEqual({row["config_digest"] for row in archive.runs[0].observations}, {scoped_digest})
            self.assertEqual({s["filtered_entries"] for s in archive.runs[0].manifest["sources"]}, {4})
            all_private_bytes = b"".join(f.read_bytes() for f in private.rglob("*") if f.is_file())
            self.assertNotIn(b"DO NOT COPY", all_private_bytes)
            self.assertTrue((public / publish.PUBLIC_INDEX).is_file())
            for mode in ("collector", "archive", "publication"):
                q = subprocess.run([sys.executable, "-m", "market_data.news", "query", "--store", str(private),
                                    "--as-of", NOW.isoformat(), "--mode", mode],
                                   cwd=ROOT, capture_output=True, text=True, timeout=20, check=True)
                rows = json.loads(q.stdout)["items"]
                self.assertEqual({r["source_id"] for r in rows}, IDS, mode)
                for row in rows:
                    self.assertEqual(row["outlet"], "Board of Governors of the Federal Reserve System")
                    self.assertEqual(row["original_url"], PREFIX + PATHS[row["source_id"]])
                    self.assertEqual(row["canonical_url"], row["original_url"])
                    self.assertEqual(row["excerpt"], "")
                    self.assertIsNone(row["updated_at"])
                    self.assertNotEqual(row["published_at"], row["first_seen_at"])


    def combined_rehearsal(self, *, failures, mixed_feed=False):
        legacy = publish.load_pilot_config(LEGACY)
        combined = publish.load_pilot_config(COMBINED)
        self.assertFalse(combined.active)
        self.assertEqual(set(combined["sources"]), set(legacy["sources"]) | IDS)
        self.assertEqual(combined["storage"], legacy["storage"])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            feed_dir = p / "feeds"
            feed_dir.mkdir()
            original = ROOT / "tests/fixtures/news/feeds"
            for sid in legacy["sources"]:
                (feed_dir / f"{sid}.xml").write_bytes((original / f"{sid}.xml").read_bytes())
            for sid in IDS:
                if sid in failures and failures[sid] is None:
                    continue
                data = fixture(sid)
                restriction = failures.get(sid)
                if restriction:
                    data = data.replace(b"<channel>", b"<channel>" + restriction)
                if mixed_feed and sid == "fed_press_monetary":
                    extra = []
                    for label, declaration in (
                        ("OUTSIDE PUBLISHER", b"<publisher>Other publisher</publisher>"),
                        ("OUTSIDE SOURCE", b'<source url="https://outside.invalid">Other source</source>'),
                        ("OUTSIDE AUTHOR", b'<dc:creator xmlns:dc="urn:fixture">Other author</dc:creator>'),
                    ):
                        extra.append(
                            f"<item><title>SYNTHETIC oil prices {label}</title>"
                            f"<link>{PREFIX}pressreleases/monetary20261209b.htm</link>"
                            "<pubDate>Wed, 9 Dec 2026 19:00:00 GMT</pubDate>".encode()
                            + declaration + b"</item>"
                        )
                    original = b"<description>DO NOT COPY DESCRIPTION</description>"
                    data = data.replace(original, original + b"<publisher>Federal Reserve Board</publisher>")
                    data = data.replace(b"</channel>", b"".join(extra) + b"</channel>")
                (feed_dir / f"{sid}.xml").write_bytes(data)
            config_15 = p / "rehearse-installed-cadence.json"
            raw = json.loads(COMBINED.read_bytes())
            raw["schedule"].update(interval_s=900, cron="*/15 * * * *")
            config_15.write_text(json.dumps(raw))
            self.assertEqual(publish.load_pilot_config(config_15)["schedule"]["interval_s"], 900)
            private, public, spool = (p / d for d in ("private", "public", "spool"))
            out = subprocess.run([sys.executable, "-m", "market_data.news.launch", "--config", str(config_15),
                                  "--private", str(private), "--public", str(public), "--spool", str(spool),
                                  "--fixtures", str(feed_dir), "--clock", NOW.isoformat()],
                                 cwd=ROOT, capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(json.loads(out.stdout.splitlines()[-1])["outcome"], "ok")
            record = scan_history(LocalObjectStore(private)).runs[0]
            outcomes = {s["source_id"]: s["status"] for s in record.manifest["sources"]}
            for sid, restriction in failures.items():
                self.assertEqual(outcomes[sid], "parse_error" if restriction else "http_error")
            successful = set(combined["sources"]) - failures.keys()
            self.assertEqual({sid for sid, value in outcomes.items() if value == "ok"}, successful)
            self.assertEqual(record.manifest["status"], "partial" if failures else "complete")
            self.assertTrue((public / publish.PUBLIC_INDEX).is_file())
            pages = [json.loads(f.read_bytes()) for f in public.rglob("*.json") if f.is_file()]
            self.assertGreater(len(pages), 1, "exercise the published pages, not just the index")
            visible = json.dumps(pages, ensure_ascii=False)
            archived = json.dumps(record.observations, ensure_ascii=False)
            originals = {item["source_id"] for item in record.observations}
            self.assertTrue(set(legacy["sources"]).issubset(originals))
            for sid in failures:
                title = f"SYNTHETIC oil prices and AI chip policy — {sid}"
                self.assertNotIn(sid, originals)
                self.assertNotIn(title, archived)
                self.assertNotIn(title, visible)
            self.assertNotIn("Third Party, all rights reserved", visible)
            if mixed_feed:
                monetary = [x["title"] for x in record.observations if x["source_id"] == "fed_press_monetary"]
                valid = "SYNTHETIC oil prices and AI chip policy — fed_press_monetary"
                self.assertEqual(monetary, [valid])
                self.assertIn(valid, visible)
                for label in ("OUTSIDE PUBLISHER", "OUTSIDE SOURCE", "OUTSIDE AUTHOR"):
                    self.assertNotIn(label, archived)
                    self.assertNotIn(label, visible)

    def test_combined_partial_fed_outage_preserves_legacy_four(self):
        self.combined_rehearsal(failures={"fed_testimony": None})

    def test_combined_rejects_channel_rights_and_third_party_before_archive(self):
        self.combined_rehearsal(failures={
            "fed_press_monetary": b"<copyright>Third Party, all rights reserved</copyright>",
            "fed_speeches": b'<dc:rights xmlns:dc="urn:fixture">Third Party, all rights reserved</dc:rights>',
            "fed_testimony": b"<publisher>Third Party Publishing</publisher>",
        })

    def test_combined_keeps_board_items_but_drops_non_board_items_in_same_channel(self):
        self.combined_rehearsal(failures={}, mixed_feed=True)

    def test_metadata_validation_is_scoped_to_board_channels(self):
        raw = fixture("fed_testimony")
        bad = (
            raw.replace(b"<channel>", b'<channel><link rel="license" href="https://outside.invalid"/>'),
            raw.replace(b"FRB: SYNTHETIC Fed fixture", b"Third Party Publishing"),
            raw.replace(b"https://www.federalreserve.gov/feeds/feeds.htm", b"https://outside.invalid/"),
        )
        for payload in bad:
            with self.subTest(payload=payload[:120]):
                self.assertTrue(parse_feed(payload), "legacy parsing keeps its original behavior")
                with self.assertRaises(ValueError):
                    parse_feed(payload, board_only=True)


class Response(io.BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}


class Opener:
    def __init__(self, *script):
        self.script = iter(script)
        self.requests = []

    def open(self, req, timeout):
        self.requests.append(req)
        item = next(self.script)
        if isinstance(item, Exception):
            raise item
        return item


class FedTransport(unittest.TestCase):
    def test_durable_conditional_request_and_upstream_backoff(self):
        now = [NOW]
        source_id = "fed_press_monetary"
        url = config.SOURCES[source_id].url
        limited = urllib.error.HTTPError(url, 429, "rate", {"Retry-After": "7200"}, None)
        opener = Opener(Response(fixture(source_id), headers={"ETag": '"etag"', "Last-Modified": "Wed, 9 Dec 2026 19:00:00 GMT",
                                                            "Cache-Control": "max-age=3600"}),
                        limited, Response(b"", 304))
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalObjectStore(tmp)
            def transport():
                fetch = fed_board.board_fetcher(store, lambda: now[0], opener)
                fetch.before_sources([config.SOURCES[source_id]])
                return fetch

            def fetched():
                fetch = transport()
                status = fetch(url, 1).status
                fetch.after_archive(({"source_id": source_id, "status": "ok" if status < 400 else "http_error",
                                      "http_status": status, "failed_entries": 0},))
                return status

            fetch = transport()
            self.assertEqual(fetch(url, 1).status, 200)
            proof = ({"source_id": source_id, "status": "ok", "http_status": 200, "failed_entries": 0},)
            receipt = fed_board._HOLD_PREFIX + "/" + source_id + ".json"
            self.assertIsNone(json.loads(store.get(receipt))["etag"])
            fetch.after_archive(proof)
            self.assertEqual(json.loads(store.get(receipt))["etag"], '"etag"')
            now[0] += timedelta(minutes=30)
            with self.assertRaisesRegex(fed_board.FetchError, "held until"):
                fetched()
            self.assertEqual(len(opener.requests), 1)
            now[0] += timedelta(minutes=30)
            self.assertEqual(fetched(), 429)
            self.assertEqual(opener.requests[1].get_header("If-none-match"), '"etag"')
            self.assertEqual(opener.requests[1].get_header("If-modified-since"), "Wed, 9 Dec 2026 19:00:00 GMT")
            now[0] += timedelta(minutes=30)
            with self.assertRaises(fed_board.FetchError):
                fetched()
            self.assertEqual(len(opener.requests), 2)
            now[0] += timedelta(minutes=90)
            self.assertEqual(fetched(), 304)
            with self.assertRaises(fed_board.FetchError):
                fed_board.board_fetcher(store, lambda: now[0], opener)("https://outside.example/", 1)
            self.assertEqual(len(opener.requests), 3)

    def test_board_policy_never_keeps_linked_or_rights_marked_payload(self):
        sid = "fed_testimony"
        base = {"published_raw": "Wed, 9 Dec 2026 19:00:00 GMT", "title": "SYNTHETIC",
                "summary": "Unlicensed material", "guid": "different"}
        invalid = [dict(base, link=url) for url in (
            "https://www.federalreserve.gov@outside.example/newsevents/testimony/bowman20261201a.htm",
            "http://www.federalreserve.gov/newsevents/testimony/bowman20261201a.htm",
            PREFIX + "thirdparty/bowman20261201a.htm",
            PREFIX + PATHS[sid] + "?redirect=outside.example",
        )]
        good = dict(base, link=PREFIX + PATHS[sid])
        actual = fed_board.board_entries(sid, invalid + [good])
        self.assertEqual(len(actual), 1)
        self.assertNotIn("summary", actual[0])
        self.assertEqual(set(actual[0]), {"link", "title", "published_raw", "outlet"})


if __name__ == "__main__":
    unittest.main()
