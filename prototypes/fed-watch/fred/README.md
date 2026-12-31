# FRED policy-rate context

The three [lower target bound](https://fred.stlouisfed.org/series/DFEDTARL), [upper target bound](https://fred.stlouisfed.org/series/DFEDTARU) and [interest on reserve balances](https://fred.stlouisfed.org/series/IORB) series are Board of Governors daily percent observations retrieved through FRED, Federal Reserve Bank of St. Louis. The series pages were verified December 7, 2026. These observations provide dated policy context. The primary observed EFFR comes from New York Fed Markets.

Call fred_adapter.context(sqlite_connection, "YYYY-MM-DD", authorized_key) for one date. It makes one bounded sequential request per series to the official [observations API](https://fred.stlouisfed.org/docs/api/fred/series_observations.html). Supply a registered FRED API key privately at runtime. The keyed HTTP path has not been exercised. The unit tests use explicitly synthetic provider-shaped responses.

The observation date is effective-date precision. Publication time is unknown. The SQLite receipt is the first completed retrieval of that series/date/value version in this store, in UTC. An empty response or FRED missing-value marker yields a null. The two target bounds must have the requested date. No interpolation, daily scheduling or historical publication reconstruction occurs.

Offline check from prototypes/fed-watch: `python -B -m unittest -v test_fred_adapter`.
