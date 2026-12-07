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
