# Fed Watch official-release prototype

This standalone draft preserves the tested Employment Situation, CPI-U and PCE price-index adapters while the combined feed structure is under discussion. Open [the dry-run readout](readout.html) locally for the November jobs and October inflation examples. Design context: [OA-253](https://linear.app/objecta/issue/OA-253) and [PR #469](https://github.com/OwenTanzer/live-options-view/pull/469).

## Reproduce the dry run

From the repository root with Python 3.10+ and system time-zone data:

    python -B prototypes/fed-watch/verify.py

The runner expands the public snapshots in a temporary directory, verifies their original SHA-256 hashes, runs four jobs tests and four inflation tests, and compares both latest-value outputs to the saved JSON. It needs no network or credentials. SQLite files exist only in the temporary directory. Open the HTML readout separately; its displayed times are Pacific. The underlying JSON stores UTC.

## What the artifacts show

- The jobs adapter follows the [BLS Employment Situation archive](https://www.bls.gov/bls/news-release/empsit.htm) to the latest dated release. Raw September–November releases and their retrieval receipts are retained. The November output includes both prior payroll revisions and the household unemployment rate.
- Inflation discovery used the [BLS CPI archive](https://www.bls.gov/bls/news-release/cpi.htm) and [BEA releases RSS](https://apps.bea.gov/rss/rss.xml). The inflation adapter consumes a dated URL. Two months of CPI and PCE release bytes exercise monthly and annual, headline and core metrics. The October CPI annual fields carry an explicit unpublished status. [BLS explanatory notice](https://www.bls.gov/cpi/notices/2026/12m-changes-202610.htm)
- The acquisition manifests preserve actual December 7, 2026 observations. Official publication times are minute-precision. Each adapter preserves the first receipt for each source version across retries. Delayed and failed retrievals and changed release bytes in the unit tests are simulations.
- SHA-256 values in fixture-sha256.json cover uncompressed bytes. The two October BEA URLs returned identical bytes and share one compressed fixture. The saved HTML readout displays the observed JSON alongside official links for the October 27–28 FOMC meeting, including the press conference transcript and the minutes released November 18. Separate groups link the September projections and the standing strategy reaffirmed January 27. The prototype does not fetch the document text.
- Latest-value ingestion accepts a single dated release. Historical replay, hosted ingestion, serving and scheduling are outside this prototype. The package introduces no shared registry or combined feed implementation.

## Optional FRASER document lookup

Run `python -B fraser_adapter.py request.json` from this directory with a single request such as:

    {"item_id":"703961","meeting_end":"2025-09-17","kind":"minutes","board_versions":[]}

Supply the known Board meeting end date, the confirmed FRASER item ID and the versions the Board already supplies for this meeting and document kind. Count HTML and PDF representations together. Use `["unspecified"]` for an existing Board document with no verified version. For a specific alternate transcript, supply `"kind":"press_conference_transcript"` and `"alternate":"preliminary"` or `"final"`. Unknown Board coverage must be resolved before requesting a missing document. An empty list asserts a confirmed gap.

The default is offline. Explicit `--read-metadata` permits one bounded [OAI-PMH GetRecord](https://fraser.stlouisfed.org/api-documentation/oai-pmh) for an uncovered identity. There are no redirects, automatic retries or document downloads. Honor any Retry-After and [FRASER use and attribution terms](https://fraser.stlouisfed.org/terms-of-use) before further access or reuse. The adapter offers review links for recognized minutes, projections and press-conference transcript filenames on a matching meeting record with the recognized U.S. rights label. Ambiguous statement/implementation filenames and unsupported rights require manual review. Returned links are unverified candidates. The catalog datestamp describes FRASER's record, and official Board publication times remain with the Board source. No candidate is inserted into the readout.

Run `python -B -m unittest -v test_fraser_adapter` here for the synthetic, offline cases.
