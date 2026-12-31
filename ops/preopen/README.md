# Isolated research publishers

Review templates only. No collector import, reload or timer installation on merge.
Use an isolated checkout at the reviewed revision in
`~/.local/share/optionsview-preopen` with the existing panel Python and
R2 environment only after confirming the shared bucket, allowed prefixes,
provider permission, billing headroom and absence of competing writers.
Never broaden a grant. No scanner. No missed-slot replay.

| Instance | Required switch in INSTANCE.env | First Pacific run | Normal session budget |
|---|---|---|---|
| history | OVERVIEW_HISTORY_PUBLISH=1 | even minutes +10 seconds, 24h | 720 runs per UTC day, up to 3 GETs and 3 PUT attempts each |
| theme | THEME_WATCHLIST_PUBLISH=1 | 06:32:05, every 15 minutes | 26 runs, 468 Yahoo bar calls |
| etf | ETF_VOLUME_PUBLISH=1 | 06:35:05, hourly | 7 runs, 126 Yahoo bar calls |

Bar calls count application requests before any HTTP redirect. Each bar run
uses a conditional replacement of one latest object, one GET and at most one
PUT. An hourly theme cadence would exceed the reader's 40-minute threshold.
At 22 sessions in 30 days the no-retry upper scheduled totals are 13,068 bar calls,
43,926 GETs and 22,326 PUTs before operator reruns. This excludes downstream
reads and other users of the account. Verify actual provider billing.
History retains a rolling 600 minutes. These are latest objects, not an archive.

Generate sessions.json outside the live host with ops/panel-minute/build_sessions.py
using a reviewed NASDAQ calendar for the intended date range. Verify holidays
and early closes. Bar jobs refuse dates beyond the calendar. Recheck the
ETF shortened-session list and theme calendar before extending beyond 2026.
Run `python -m pytest ops/preopen tests/test_overview_history.py tests/test_theme_watchlist.py tests/test_etf_volume.py`.
Check timer expressions with systemd-analyze calendar. After separate approval,
install the template and only approved timers as user units. Set each approved
switch in its own private file next to sessions.json. Verify the user manager
runs unattended. Start history first, confirm advancing source cycles, then
check the first nine theme rows and nine ETF timestamps through the reader.
The unit timeout skips a slow cycle. Missing data stays missing. Stop and
disable the affected timer, allow any active oneshot to finish, then remove
its switch to roll back. Keep the existing objects for inspection.

## History write recovery

The history oneshot reads the strip and prior history once. It may repeat
only the same conditional PUT after a transient server error or timeout.
Two retries wait 1–2 and 2–4 seconds with jitter. SDK retries stay off.
A subsequent precondition failure permits one GET to verify exact bytes.
Different bytes, failed reads, quota, throttling, billing, auth, invalid
input and exhausted retries fail the unit. Retain the installed history
OnFailure drop-in and stop service that disables only the history timer.
Keep one timer, no parallel writer, manual reruns or missed-slot replay.

Budget all attempts. Each retry warning adds one scheduled PUT attempt.
At 22,320 slots per 31 days, allow at most 66,960 PUTs and 66,960 GETs
including conflict checks. The single rolling object stays within 3 MB.
At Standard rates with the existing unversioned object, one extra rounded
million of each operation and one GB-month cost at most $4.875 before tax.
Check actual account rounding, other incremental use and tax against the
shared $5 cap before enabling. The stop unit cannot detect invoice totals.

After approval verify timer disabled and service idle. Stage reviewed code
with the existing environment and guard intact. Reset failed history state
and enable only optionsview-preopen@history.timer with --now. Observe natural
runs until two advancing source cycles are published. Verify unique ordered
cycles and the read-only history response. Do not fill the outage interval.
Disable only this timer on regression and preserve the object.
