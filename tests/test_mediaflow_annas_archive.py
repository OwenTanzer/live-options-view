"""Anna's Archive parallel MediaFlow pipeline (MEDIAFLOW_ANNAS_ARCHIVE.md).

Pins the contract that makes this a second pipeline rather than a silent
swap: the main registry is untouched, the paid archive.is wires become
Anna's Archive magazine searches with unverified issue dates, direct
sources stay direct with no Anna's fallback, and a browser-check page is
a failed fetch, never an empty success. All fixtures are synthetic; no
test touches the network.
"""
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from market_data.news import cycle, registry
from market_data.news.adapters import annas_archive, rss

MD5_A = "a" * 32
MD5_B = "b" * 32

# SYNTHETIC search page in the documented result-list shape: records in
# js-aarecord-list-outer, title anchors with class js-vim-focus pointing
# at /md5/<hash>, metadata tags after each title.
SEARCH_PAGE = f"""<html><body><main>
<div class="js-aarecord-list-outer">
  <div class="flex">
    <a href="/md5/{MD5_A}"><img src="/covers/a.jpg"></a>
    <div>
      <a class="js-vim-focus" href="/md5/{MD5_A}">Bloomberg Businessweek — December 2026</a>
      <div class="font-semibold">English [en] · PDF · 2026 · Magazine · Save</div>
    </div>
  </div>
  <div class="flex">
    <a href="/md5/{MD5_B}"><img src="/covers/b.jpg"></a>
    <div>
      <a href="/md5/{MD5_B}" class="custom-a js-vim-focus">Bloomberg Markets — November 2026</a>
      <div class="font-semibold">English [en] · PDF · 2026 · Magazine · Save</div>
    </div>
  </div>
  <div class="flex">
    <a class="js-vim-focus" href="/md5/{MD5_A}">Duplicate record, same md5</a>
  </div>
</div>
</main></body></html>""".encode()


class SearchUrl(unittest.TestCase):
    def test_magazine_newest_search_on_jays_mirror(self):
        url = annas_archive.search_url("Bloomberg")
        parts = urlparse(url)
        self.assertEqual(parts.netloc, "annas-archive.mx")
        self.assertEqual(parts.path, "/search")
        params = parse_qs(parts.query)
        self.assertEqual(params["q"], ["Bloomberg"])
        self.assertEqual(params["content"], ["magazine"])
        self.assertEqual(params["sort"], ["newest"])

    def test_query_from_url_slug_and_host(self):
        self.assertEqual(
            annas_archive.query_from_url(
                "https://www.wsj.com/articles/fed-holds-rates-steady-12345"),
            "articles fed holds rates steady")
        self.assertEqual(
            annas_archive.query_from_url("https://www.reuters.com/"),
            "reuters")


class Parser(unittest.TestCase):
    def test_records_parsed_deduped_unverified_date(self):
        entries = annas_archive.parse_search_results(SEARCH_PAGE)
        self.assertEqual(len(entries), 2)
        first = entries[0]
        self.assertEqual(first["guid"], f"annas:{MD5_A}")
        self.assertEqual(first["link"], f"https://annas-archive.mx/md5/{MD5_A}")
        self.assertIn("Businessweek", first["title"])
        # Issue date is never presented as a publication time.
        self.assertIsNone(first["published_raw"])
        self.assertIn("time:unverified_issue_date", first["categories"])
        self.assertIn("annas_year:2026", first["categories"])
        self.assertIn(f"md5:{MD5_A}", first["categories"])

    def test_browser_check_is_not_an_empty_success(self):
        page = b"<html><body>Please complete the browser check. captcha</body></html>"
        with self.assertRaises(ValueError):
            annas_archive.parse_search_results(page)

    def test_no_records_is_empty_not_error(self):
        page = b'<div class="js-aarecord-list-outer"></div>'
        self.assertEqual(annas_archive.parse_search_results(page), [])


class Catalog(unittest.TestCase):
    def test_main_registry_untouched(self):
        self.assertEqual(len(registry.SOURCES), 124)
        self.assertEqual(len(registry.enabled_sources()), 114)
        self.assertEqual(registry.SOURCES["bloomberg"].via, "archiveis")

    def test_annas_catalog_swaps_only_paid_wires(self):
        catalog = registry.annas_archive_sources()
        self.assertEqual(len(catalog), 114)
        annas = {sid: s for sid, s in catalog.items()
                 if s.kind == "annas_archive"}
        self.assertEqual(set(annas), {"reuters_annas", "ap_annas",
                                      "bloomberg_annas", "dow_jones_annas"})
        for src in annas.values():
            self.assertEqual(src.via, "annas_archive", src.id)
            self.assertIn("annas-archive.mx/search?", src.url, src.id)
            self.assertTrue(src.enabled, src.id)
        # No archive.is route survives into the parallel catalog, and the
        # direct sources carry over unchanged.
        self.assertFalse(any(s.via == "archiveis" for s in catalog.values()))
        self.assertFalse(any(s.kind == "paid" for s in catalog.values()))
        self.assertEqual(catalog["fed_press_monetary"],
                         registry.SOURCES["fed_press_monetary"])
        urls = [s.url for s in catalog.values() if s.url]
        self.assertEqual(len(urls), len(set(urls)))


class Routing(unittest.TestCase):
    def _catalog(self):
        return registry.annas_archive_sources()

    def test_annas_source_goes_straight_to_search(self):
        seen = []

        def fake_annas(target):
            seen.append(target)
            return annas_archive.AnnasPage(
                html=SEARCH_PAGE.decode(), search_url=target)

        fetch = cycle.build_fetch(self._catalog(), backend="annas_archive",
                                  annas_fetch=fake_annas)
        url = self._catalog()["bloomberg_annas"].url
        resp = fetch(url, 5)
        self.assertEqual(seen, [url])
        self.assertEqual(resp.via, "annas_archive")
        self.assertEqual(resp.archive_url, url)
        self.assertIsNone(resp.archived_at)

    def test_direct_failure_has_no_annas_fallback(self):
        def failing_direct(url, timeout):
            raise rss.FetchError("direct down")

        def forbidden_annas(target):
            raise AssertionError("Anna's fallback must not run for direct sources")

        catalog = self._catalog()
        fetch = cycle.build_fetch(catalog, backend="annas_archive",
                                  annas_fetch=forbidden_annas,
                                  direct_fetch=failing_direct)
        with self.assertRaises(rss.FetchError):
            fetch(catalog["fed_press_monetary"].url, 5)

    def test_archiveis_backend_unchanged_for_paid(self):
        seen = []

        class Page:
            html = "<html>listing</html>"
            archive_url = "https://archive.is/20261217000000/https://www.bloomberg.com/"
            archived_at = "2026-12-17T00:00:00+00:00"

        def fake_archive(url):
            seen.append(url)
            return Page()

        fetch = cycle.build_fetch(registry.enabled_sources(),
                                  archive_fetch=fake_archive)
        resp = fetch(registry.SOURCES["bloomberg"].url, 5)
        self.assertEqual(seen, ["https://www.bloomberg.com/"])
        self.assertEqual(resp.via, "archiveis")

    def test_unknown_backend_refused(self):
        with self.assertRaises(ValueError):
            cycle.build_fetch(self._catalog(), backend="annas")

    def test_provenance_stamped_on_entries(self):
        catalog = self._catalog()
        src = catalog["bloomberg_annas"]

        def fake_fetch(url, timeout):
            return rss.FetchResponse(200, SEARCH_PAGE, via="annas_archive",
                                     archive_url=url, archived_at=None)

        result = rss.fetch_source(
            src, fake_fetch,
            clock=lambda: datetime(2026, 12, 17, tzinfo=timezone.utc),
            sleep=lambda s: None)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.entries), 2)
        cats = result.entries[0]["categories"]
        self.assertIn("via:annas_archive", cats)
        self.assertTrue(any(c.startswith("archive_url:") for c in cats))


if __name__ == "__main__":
    unittest.main()
