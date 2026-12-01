// weekly-chain.js — data shaping for the Weekly tab (site/js/weekly-panel.js).
// Plain classic script, no build step, like shared/chain.js: the page loads it
// with its own <script> tag and gets the names below as globals; under Node it
// exports them for tests/weekly_chain.test.js.
//
// Source: the collector's weekly archive (PR #464). Each snapshot is one
// immutable CSV for one underlying, one expiry and one capture:
//   QQQ:    raw/weekly/<EXP>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv, indexed in
//           manifest.json `weekly_expirations` (hourly before #464, 15-minute after)
//   others: raw/weekly-<sym>/<EXP>/<sym>_chain_<TRADE>_<HHMMSSffffff>.csv,
//           indexed in manifests/weekly/<SYM>.json
// Nothing here is live: every reading is a dated snapshot. Nothing is
// interpolated: a contract absent from a snapshot is reported as absent,
// with the reason only when the snapshot itself proves it.

const WEEKLY_UNDERLYINGS = ['QQQ', 'IBIT', 'SPY', 'SLV', 'DRAM', 'USO', 'NVDA', 'GOOGL',
  'IWM', 'AAPL', 'MSFT', 'AMZN', 'META', 'TSLA', 'GLD'];
const WEEKLY_LABELS = { SLV: 'SLV (silver)', DRAM: 'DRAM (memory)', USO: 'USO (oil)', GOOGL: 'GOOGL (Alphabet)',
  IWM: 'IWM (Russell 2000)', GLD: 'GLD (gold)', IBIT: 'IBIT (bitcoin)' };
// The collector's strike window (market_data/live_market/config.py):
// QQQ ±$33 of rounded spot; every other underlying ±5.5% of its own spot.
const WEEKLY_QQQ_WINDOW = 33;
const WEEKLY_WINDOW_FRACTION = 0.055;
const WEEKLY_NUMERIC = ['Strike', 'DTE', 'OpenInterest', 'Volume', 'Bid', 'Mid', 'Ask', 'Last', 'IV',
  'Delta', 'Gamma', 'Theta', 'Vega', 'UnderlyingPrice'];
const WEEKLY_TIME_COLUMNS = ['BidReceivedAt', 'AskReceivedAt', 'BidObservedAt', 'AskObservedAt'];

function weeklyIndexPath(symbol) {
  if (!WEEKLY_UNDERLYINGS.includes(symbol)) return null;
  return symbol === 'QQQ' ? 'manifest.json' : `manifests/weekly/${symbol}.json`;
}

function weeklyRealDate(y, m, d) {
  const iso = `${y}-${m}-${d}`;
  const at = new Date(`${iso}T00:00:00Z`);
  return Number.isFinite(+at) && at.toISOString().slice(0, 10) === iso ? iso : null;
}

// {key, expiry, trade, time} for a key of `symbol`'s own archive, else null.
function parseWeeklyKey(key, symbol) {
  if (!WEEKLY_UNDERLYINGS.includes(symbol) || typeof key !== 'string') return null;
  const sym = symbol.toLowerCase();
  const folder = symbol === 'QQQ' ? 'raw/weekly' : `raw/weekly-${sym}`;
  const prefix = `${folder}/`;
  if (!key.startsWith(prefix)) return null;
  const m = /^(\d{4})(\d{2})(\d{2})\/([a-z]+)_chain_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(\d{6})\.csv$/.exec(key.slice(prefix.length));
  if (!m || m[4] !== sym) return null;
  const expiry = weeklyRealDate(m[1], m[2], m[3]);
  const trade = weeklyRealDate(m[5], m[6], m[7]);
  if (!expiry || !trade || +m[8] > 23 || +m[9] > 59 || +m[10] > 59 || trade > expiry) return null;
  return { key, expiry, trade, time: `${m[8]}:${m[9]}:${m[10]}` };
}

// The index document -> [{expiry, snapshots:[{key, expiry, trade, time}] oldest first}],
// newest expiry last. Keys that don't parse for this underlying, or sit under
// another expiry's entry, are counted in `rejected`, never shown.
function weeklyIndex(document, symbol) {
  if (!document || typeof document !== 'object' || Array.isArray(document)) {
    return { error: 'index is not a JSON object', expiries: [], rejected: 0 };
  }
  if (symbol !== 'QQQ' && document.underlying !== undefined && document.underlying !== symbol) {
    return { error: `index belongs to ${document.underlying}, not ${symbol}`, expiries: [], rejected: 0 };
  }
  const weekly = document.weekly_expirations;
  if (weekly == null) return { error: null, expiries: [], rejected: 0 };
  if (typeof weekly !== 'object' || Array.isArray(weekly)) {
    return { error: 'weekly_expirations is not an object', expiries: [], rejected: 0 };
  }
  let rejected = 0;
  const expiries = [];
  for (const [expiry, keys] of Object.entries(weekly)) {
    if (!Array.isArray(keys)) { rejected++; continue; }
    const snapshots = [];
    const seen = new Set();
    for (const key of keys) {
      const parsed = parseWeeklyKey(key, symbol);
      if (!parsed || parsed.expiry !== expiry) { rejected++; continue; }
      if (seen.has(key)) continue;
      seen.add(key);
      snapshots.push(parsed);
    }
    snapshots.sort((a, b) => (a.trade + a.time + a.key).localeCompare(b.trade + b.time + b.key));
    if (snapshots.length) expiries.push({ expiry, snapshots });
  }
  expiries.sort((a, b) => a.expiry.localeCompare(b.expiry));
  return { error: null, expiries, rejected };
}

// Expiries still open on `today` (ISO date), nearest first; falls back to the
// most recent expiry when none is open, so a weekend shows the last week.
function weeklyOpenExpiries(index, today) {
  const open = index.expiries.filter(e => e.expiry >= today);
  return open.length ? open : index.expiries.slice(-1);
}

function weeklyNum(value) {
  if (value === undefined || value === null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

// Parsed CSV rows -> {rows, format, spot, error}. Every row must belong to the
// requested underlying, expiry and trade date; one that doesn't rejects the
// whole snapshot (a mixed file is never drawn under another heading).
function normalizeWeeklySnapshot(rawRows, meta, symbol) {
  if (!Array.isArray(rawRows) || !rawRows.length) return { error: 'empty snapshot', rows: [] };
  const rows = [];
  for (const raw of rawRows) {
    const root = /^([A-Z]+)/.exec(String(raw.OptionSymbol || '').replace(/\s+/g, ''));
    if (!root || root[1] !== symbol) return { error: `row ${raw.OptionSymbol || '(no symbol)'} is not a ${symbol} option`, rows: [] };
    if (raw.Expiration !== meta.expiry) return { error: `row expiry ${raw.Expiration} is not ${meta.expiry}`, rows: [] };
    if (raw.TradeDate !== meta.trade) return { error: `row trade date ${raw.TradeDate} is not ${meta.trade}`, rows: [] };
    if (raw.Type !== 'call' && raw.Type !== 'put') return { error: `row type ${raw.Type} is not call/put`, rows: [] };
    const row = { ...raw };
    for (const col of WEEKLY_NUMERIC) row[col] = weeklyNum(raw[col]);
    for (const col of WEEKLY_TIME_COLUMNS) row[col] = raw[col] ? String(raw[col]) : null;
    if (!(row.Strike > 0)) return { error: 'row without a positive strike', rows: [] };
    rows.push(row);
  }
  const format = Object.hasOwn(rawRows[0], 'BidReceivedAt') ? 'timed' : 'legacy';
  const spots = rows.map(r => r.UnderlyingPrice).filter(v => v > 0);
  return { error: null, rows, format, spot: spots.length ? spots[0] : null };
}

// 'ok' | 'no_quote' | 'missing_side' | 'crossed' | 'zero_bid'
function weeklyQuoteState(row) {
  const bid = row?.Bid, ask = row?.Ask;
  if (bid == null && ask == null) return 'no_quote';
  if (bid == null || ask == null) return 'missing_side';
  if (ask < bid) return 'crossed';
  if (bid <= 0) return 'zero_bid';
  return 'ok';
}
const WEEKLY_QUOTE_TEXT = { ok: 'two-sided quote', no_quote: 'no quote', missing_side: 'one side only',
  crossed: 'crossed quote', zero_bid: 'zero bid' };

function weeklyOutsideWindow(strike, spot, symbol) {
  if (!(spot > 0)) return false;
  return symbol === 'QQQ' ? Math.abs(strike - Math.round(spot)) > WEEKLY_QQQ_WINDOW
    : Math.abs(strike - spot) > WEEKLY_WINDOW_FRACTION * spot;
}

// Why a contract has no row in a snapshot -- only what the snapshot proves.
function weeklyAbsence(snapshot, strike, symbol) {
  if (weeklyOutsideWindow(strike, snapshot.spot, symbol)) return 'outside the collected strike window at this capture';
  return snapshot.format === 'timed'
    ? 'not listed in this snapshot'
    : 'not in this snapshot: the hourly archive dropped stale quotes, or the contract was unlisted';
}

// One contract across loaded snapshots (oldest first): its row, or why it has none.
function weeklyLedger(snapshots, optionSymbol) {
  const strikeMatch = /([CP])(\d{8})$/.exec(String(optionSymbol || ''));
  const strike = strikeMatch ? Number(strikeMatch[2]) / 1000 : null;
  return snapshots.map(s => {
    if (!s.rows) return { snapshot: s, row: null, reason: s.error ? `snapshot unreadable: ${s.error}` : 'not loaded' };
    const row = s.rows.find(r => String(r.OptionSymbol).replace(/\s+/g, '') === optionSymbol) || null;
    return { snapshot: s, row, reason: row ? null : weeklyAbsence(s, strike, s.symbol) };
  });
}

// The last snapshot of each trade day (one OI reading per session: OI is
// prior-day settled positioning and does not change within a session).
function weeklyLastPerSession(snapshots) {
  const byDay = new Map();
  for (const s of snapshots) byDay.set(s.trade, s);
  return [...byDay.values()];
}

// Calendar days from trade date to expiry (what the CSV's DTE column means).
function weeklyCalendarDays(trade, expiry) {
  return Math.round((Date.parse(`${expiry}T00:00:00Z`) - Date.parse(`${trade}T00:00:00Z`)) / 864e5);
}

// "captured 10:30:07 ET · Tue Nov 24" plus age, from the key's capture time
// (ET wall clock) and the archive's Last-Modified (availability) when known.
function weeklyStamp(meta, lastModified, nowMs = Date.now()) {
  const day = new Date(`${meta.trade}T12:00:00Z`).toLocaleDateString('en-US',
    { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
  const available = lastModified ? Date.parse(lastModified) : NaN;
  const ageMin = Number.isFinite(available) ? Math.max(0, Math.round((nowMs - available) / 60000)) : null;
  const age = ageMin == null ? 'availability time unknown'
    : ageMin < 60 ? `available ${ageMin} min ago`
    : ageMin < 2880 ? `available ${Math.round(ageMin / 60)} h ago`
    : `available ${Math.round(ageMin / 1440)} days ago`;
  return { text: `captured ${meta.time} ET · ${day}`, age, ageMin };
}

if (typeof module !== 'undefined') {
  module.exports = {
    WEEKLY_UNDERLYINGS, WEEKLY_LABELS, WEEKLY_QQQ_WINDOW, WEEKLY_WINDOW_FRACTION, WEEKLY_TIME_COLUMNS,
    WEEKLY_QUOTE_TEXT, weeklyIndexPath, parseWeeklyKey, weeklyIndex, weeklyOpenExpiries,
    normalizeWeeklySnapshot, weeklyQuoteState, weeklyOutsideWindow, weeklyAbsence, weeklyLedger,
    weeklyLastPerSession, weeklyCalendarDays, weeklyStamp,
  };
}
