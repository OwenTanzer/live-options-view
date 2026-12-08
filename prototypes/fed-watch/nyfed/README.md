# New York Fed Markets reference rate

The Effective Federal Funds Rate data is subject to the Terms of Use posted at newyorkfed.org. The New York Fed is not responsible for publication of the EFFR data by live-options-view, does not sanction or endorse any particular republication, and has no liability for your use.

live-options-view is not affiliated with the New York Fed. The New York Fed does not sanction, endorse, or recommend any products or services offered by live-options-view.

Keep the notice and disclaimer with any presentation or distribution of these reference-rate data. The adapter returns both strings and the link to the [New York Fed terms](https://www.newyorkfed.org/privacy/termsofuse.html). [Markets API documentation](https://markets.newyorkfed.org/static/docs/markets-api.html)

The [latest EFFR response](https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json) and [December 3 date query](https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate=12/03/2026&endDate=12/03/2026) both returned HTTP 200 on December 7, 2026. Both exact bodies and their UTC receipt times and hashes are retained here. The second query cross-checks the dated record. The bounds and volume all come from that same EFFR row. Volume is billions of USD. The source returned an empty revision indicator; absence is represented separately as null, and a nonblank indicator passes through verbatim. Neither response supplied a publication timestamp. An effective date remains date-only.

From prototypes/fed-watch run `python -B -m unittest -v test_nyfed_adapter` offline. The latest(db) entry point accepts a SQLite connection, makes one bounded request, and records first receipt for each distinct normalized observation. The caller owns the store and any presentation. No polling is configured.
