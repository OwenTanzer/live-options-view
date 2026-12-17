# MediaFlow — Anna's Archive parallel pipeline (2026-12-17)

A second MediaFlow pipeline that uses [Anna's Archive](https://annas-archive.mx/)
where the original pipeline uses archive.is. The original pipeline is
unchanged; this one runs only when explicitly selected.

## The honest difference

archive.is and Anna's Archive are not the same kind of service:

| | archive.is pipeline | Anna's Archive pipeline |
|---|---|---|
| What the service does | Snapshots a web page by URL | Searches book / paper / magazine collections |
| Paid wires (Reuters, AP, Bloomberg, Dow Jones) | Section listing snapshot, article links picked from it | Magazine search for the outlet name, newest first |
| Article full text | Snapshot HTML | **None.** Metadata records only |
| Publication time | Snapshot timestamp (`archived_at`) | **Unverified.** Issue date is never guessed |
| Direct sources | Direct-first, archive.is fallback | Direct only, no fallback |
| Credentials | None | None (no account, no member download API) |

Anna's Archive has no URL-snapshot lookup and no fresh-capture route, so
this pipeline cannot return today's wire listing or article. What it can
do is surface magazine-issue records for an outlet — useful for source
discovery and for spotting which issues exist, not as a same-day news
feed. Entries are flagged `time:unverified_issue_date` and
`via:annas_archive` so they can never be mistaken for timestamped news
observations. Treat `first_seen_at` as the only point-in-time anchor.

No file is ever downloaded. The adapter fetches search pages and parses
record metadata (title, `/md5/<hash>` record link, surrounding tags). A
browser-check page is a failed fetch, never an empty success, and no
challenge is solved.

## How to run it

List the parallel catalog (114 sources: 110 direct carried over, 4 paid
wires swapped for Anna's Archive searches):

```bash
python -m market_data.news sources --backend annas_archive
```

Run one cycle (no schedule is installed, same as the original):

```bash
python -m market_data.news mediaflow-cycle --backend annas_archive \
    --store ./news-archive-annas --spool ./news-spool-annas
```

Use a **separate store/spool** from the archive.is pipeline, as above, so
the two pipelines' observations never mix. Anna's source ids carry an
`_annas` suffix (`reuters_annas`, `ap_annas`, `bloomberg_annas`,
`dow_jones_annas`) for the same reason.

The mirror defaults to `https://annas-archive.mx`. Anna's Archive domains
rotate; when this one stops answering, point the adapter at the current
mirror without a code change:

```bash
MEDIAFLOW_ANNAS_ARCHIVE_BASE=https://<current-mirror> \
  python -m market_data.news mediaflow-cycle --backend annas_archive ...
```

## Where the code lives

- `market_data/news/adapters/annas_archive.py` — search URL builder,
  pure search-results parser, bounded fetch/retry. Metadata only.
- `market_data/news/registry.py` — `annas_archive_sources()`: the parallel
  catalog. The main registry, its counts, and its digest are untouched.
  Search queries are the literal outlet names (AP expanded to
  "Associated Press") and live in `_ANNAS_QUERIES` — that dict is the
  tuning surface. Bloomberg's magazine is Businessweek and Dow Jones
  coverage may want a Wall Street Journal query; change the query there
  and the source id stays stable.
- `market_data/news/cycle.py` — `backend="annas_archive"` routing: Anna's
  sources go straight to search, direct sources stay direct with no
  Anna's fallback (search results are not feed HTML; substituting stale
  magazine records for a failed feed would pollute the archive).
- `market_data/news/adapters/rss.py` — parser dispatch for
  `kind="annas_archive"` and `via:annas_archive` provenance stamping.
- `tests/test_mediaflow_annas_archive.py` — parser, catalog, and routing
  tests over synthetic fixtures.

## Status / first live run

Build-only, like the original: no schedule, nothing deployed, release
still on hold. The search-page shape is parsed from the documented result
list structure (title anchors with class `js-vim-focus` pointing at
`/md5/<hash>`), verified against synthetic fixtures, **not yet against a
live search page** — Anna's Archive puts a browser check in front of
search for many clients, so the first live run may record
`Anna's Archive browser check` for the four Anna's sources while the 110
direct sources collect normally. That outcome is recorded as a fetch
error per source, never as empty success, and is the first thing to
confirm when working the sources with this pipeline.
