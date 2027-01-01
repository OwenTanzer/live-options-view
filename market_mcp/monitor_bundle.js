'use strict';
// #494, #457: one call for a routine check instead of three or four.
//
// Selected prices, the status of every feed, what each feed should be doing at this
// hour and the requests left today. Uses the same readers as market_overview and
// feed_health, so the answers agree with theirs.
const overview = require('./overview');
const feedHealth = require('./feed_health');

const MAX_SYMBOLS = 20, FILE_SECONDS = 300;
// The whole JSON-RPC reply carries the answer twice, as text and as structured content.
const MAX_RESPONSE_BYTES = 32000;
const DEFAULT_SYMBOLS = Object.freeze(overview.universe.instruments.filter(i => i.compact).map(i => i.label));
// Symbols that stopped trading under their old name. Asking for one is answered with what
// happened to it, so an expected gap does not look like lost data.
const RENAMED = Object.freeze({
  KPTI: Object.freeze({ status: 'renamed', current_symbol: 'KPTIQ', effective_date: '2026-11-11', reason: 'Nasdaq suspended the listing; it trades over the counter under the new symbol.' }),
});
const clock = minutes => `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
const brief = (v, max) => typeof v === 'string' ? v.slice(0, max) : null;
const instant = v => { const ms = Date.parse(v); return Number.isFinite(ms) ? ms : null; };

// The strip's own evidence for its health row: the newest provider time in it, and the
// collector's statement in the same file about whether prices are due right now.
function priceLane(p, now) {
  const written = instant(p.timestamp), current = written !== null && now - written <= FILE_SECONDS * 1000, lane = p.price_lane ?? null;
  const eligible = typeof lane?.eligible === 'boolean' ? lane.eligible : null, rows = Object.values(p.prices);
  const times = rows.filter(r => r.price !== null && r.stale !== true).map(r => instant(r.observed_at)).filter(ms => ms !== null && ms <= now), problems = [];
  if (eligible !== false && p.feed_stale === true) problems.push('producer_marked_feed_stale');
  if (eligible !== false && !current) problems.push('price_strip_not_updating');
  const priced = rows.filter(r => Number.isFinite(r.price)).length;
  return { at: times.length ? new Date(Math.max(...times)).toISOString() : p.timestamp, expected: current ? eligible : null, problems, empty: priced ? [] : ['no_usable_rows'],
    detail: { updated_at: p.timestamp, published_rows: rows.length, priced_rows: priced, groups_open: lane?.groups_open ?? null, next_transition_at: lane?.next_transition_at ?? null } };
}

// What a feed with this window should be doing now. Before its first update of the day a
// file still holds the last session, which is expected and not a fault.
const WINDOWS = Object.freeze({ collector: [390, 975], regular: [570, 960] });
function phase(now) {
  const session = overview.equitySession(now), t = overview.eastern(now), minutes = t.hour * 60 + t.minute;
  const day = `${t.year}-${String(t.month).padStart(2, '0')}-${String(t.day).padStart(2, '0')}`, trading = overview.tradingDayList.includes(day);
  const name = trading && minutes < 570 ? 'pre_open' : session === 'regular' ? 'regular' : session === 'unknown' ? 'unknown' : 'closed';
  return { name, session, minutes, trading, unverified: session === 'unknown' };
}
function expectation(window, at) {
  if (window === 'always') return { expected: 'updating', note: 'updates day and night' };
  if (window === 'slots') return { expected: 'at_fixed_times', note: 'runs at 09:00 and 12:00 ET on trading days' };
  const [from, until] = WINDOWS[window], hours = `${clock(from)} to ${clock(until)} ET on trading days`;
  if (at.unverified && at.name === 'unknown') return { expected: 'unknown', note: `updates ${hours}; today's hours are not confirmed` };
  if (at.trading && at.minutes < from) return { expected: 'last_session', note: `first update after ${clock(from)} ET; the previous session is normal until then` };
  if (at.trading && at.minutes < until && (window === 'collector' || at.session === 'regular')) return { expected: 'updating', note: `updates ${hours}` };
  return { expected: 'last_session', note: `updates ${hours}; no new data is due now` };
}

// The strip follows several markets, so its collector says itself whether prices are due.
function stripExpectation(p, now) {
  const { expected, detail } = priceLane(p, now);
  if (expected === null) return { expected: 'unknown', note: 'the collector has not said recently whether prices are due' };
  return expected ? { expected: 'updating', note: 'updates while any of its markets is open' } : { expected: 'last_session', note: `no market it follows is open; next change ${brief(detail.next_transition_at, 40) ?? 'not stated'}` };
}

function priceRow(r) {
  const stale = r.freshness.status === 'stale';
  const reasons = stale ? ['stale_observation', ...r.change.reasons] : r.change.reasons;
  return { symbol: r.label, price: r.price, unit: r.unit ?? null, previous_close: r.previous_close, change_pct: stale ? null : r.change.percent, change_bps: stale ? null : r.change.bps, change_status: stale ? 'unavailable' : r.change.status,
  price_basis: brief(r.price_basis, 60), observed_at: r.observed_at ?? null, observation_date: r.observation_date ?? null, freshness: r.freshness.status, live: r.freshness.live === true,
  ...(reasons.length && (stale || r.change.status !== 'partial') ? { reasons: reasons.slice(0, 3) } : {}), ...(r.observed_at ?? null) === null && r.observation_time_reason ? { time_reason: brief(r.observation_time_reason, 80) } : {},
  ...(r.dividend?.ex_dividend_today ? { ex_dividend_today: true, dividend: r.dividend.last_dividend_amount, percent_including_dividend: stale ? null : r.dividend.percent_including_dividend, ...(r.dividend.percent_reason ? { percent_reason: r.dividend.percent_reason } : {}) } : {}) };
}

// Prices, times and statuses are never cut. If producer text makes a reply too long, these
// details go first, in this order, and `trimmed` names them.
const DETAILS = Object.freeze([
  ['row_reasons', v => { for (const r of v.rows) { delete r.reasons; delete r.time_reason; } }],
  ['feed_notes', v => { for (const f of v.feeds) { f.note = null; if (f.id !== 'chain_collector') f.reasons = f.reasons.slice(0, 1).map(x => x.slice(0, 40)); } }],
  ['source_details', v => { v.sources = v.sources.map(s => ({ locator: s.locator })); }],
]);
const TOO_LONG = Object.freeze({ code: 'excessive_response', message: 'The reply would pass 32 KB even without its optional details. Use a shorter request id or ask for fewer symbols.' });
function fit(value, size) {
  const fits = () => size(value) <= MAX_RESPONSE_BYTES;
  for (const [name, cut] of Array.isArray(value.feeds) ? DETAILS : []) { // a refused request has no details
    if (fits()) return value;
    cut(value); value.trimmed = [...(value.trimmed ?? []), name];
  }
  if (fits()) return value;
  // The request's own id or filters are too long to repeat with an answer. The id must be
  // returned, so everything else gives way to an error of fixed size.
  const { schema, dataset, source_mode, retrieval_time, request_allowance = null } = value;
  return { schema, dataset, requested_filters: null, actual: null, source_mode, retrieval_time, status: 'failed', freshness: { status: 'unknown' }, coverage: null, units: {}, warnings: [], sources: [], pagination: null,
    errors: [...(value.status === 'failed' ? value.errors.slice(0, 1) : []), TOO_LONG], request_allowance };
}

async function read(q, now, calendar, symbols = DEFAULT_SYMBOLS) {
  const strip = await q.optionalJson(overview.KEY); let known = [], error = strip.error;
  if (!error) try { overview.validate(strip.value); known = overview.rows(strip.value, now).known; } catch (e) { error = { code: e.code ?? 'incompatible_schema', message: e.message, locator: overview.KEY }; }
  // Keep the original strip verdict even when the independent heartbeat disagrees.
  const health = await feedHealth.read(q, now, calendar);
  const lane = feedHealth.FEEDS.find(f => f.id === 'price_lane');
  const laneHealth = health.rows.find(r => r.id === lane.id);
  const stripRow = await feedHealth.readFeed(q, now, lane, { key: overview.KEY, value: strip.value, error, read: priceLane });
  const rows = health.rows.map(r => r === laneHealth ? stripRow : r);
  const { counts, attention } = feedHealth.summarize(rows);
  if (health.attention.includes(lane.id) && !attention.includes(lane.id)) attention.push(lane.id);
  const wanted = [...new Set(symbols)], at = phase(now), windows = Object.fromEntries(feedHealth.FEEDS.map(f => [f.id, f.window]));
  const prices = [], other = [], partial = new Map();
  for (const symbol of wanted) {
    const row = known.find(r => r.label === symbol || r.id === symbol);
    if (row) {
      const compact = priceRow(row);
      prices.push(compact);
      // Group identical explanations instead of repeating long codes per row.
      if (compact.change_status === 'partial') {
        const reasons = row.change.reasons;
        const key = JSON.stringify(reasons);
        if (!partial.has(key)) partial.set(key, { symbols: [], reasons });
        partial.get(key).symbols.push(compact.symbol);
      }
    }
    else if (Object.hasOwn(RENAMED, symbol)) other.push({ symbol, ...RENAMED[symbol] });
    else other.push({ symbol, status: error ? 'price_strip_unavailable' : 'not_in_price_strip' });
  }
  const feeds = rows.map(r => {
    const expected = expectation(windows[r.id] ?? 'slots', at);
    if (r.id === 'chain_collector') return { ...r, ...expected };
    const compact = { id: r.id, name: r.name, status: r.status, reasons: r.reasons.slice(0, 5).map(x => String(x).slice(0, 160)),
      last_evidence_at: r.last_evidence_at, age_seconds: r.age_seconds === null ? null : Math.round(r.age_seconds),
      ...(r.error ? { error: r.error } : {}) };
    if (r.id !== lane.id) return { ...compact, ...expected };
    return { ...compact, source_locator: r.source_locator, collector_health: laneHealth,
      ...(error ? { expected: 'unknown', note: 'the price strip could not be read' } : stripExpectation(strip.value, now)) };
  });
  const failures = [...rows, laneHealth].filter(r => r.error && r.error.code !== 'missing_artifact');
  const allFailed = failures.length === rows.length + 1;
  return { rows: prices, partial_change_reasons: [...partial.values()], unmatched_symbols: other, feeds, feed_counts: counts, needs_attention: attention,
    session: { phase: at.name, equity: at.session, exchange_time: `${clock(at.minutes)} ET`, trading_day: at.unverified && !at.trading ? null : at.trading },
    status: allFailed ? 'failed' : error || attention.length || prices.some(r => r.price === null) || other.length ? 'partial' : 'available',
    errors: allFailed ? failures.map(r => r.error) : error ? [{ ...error, locator: overview.KEY }] : [],
    freshness: { status: 'per_row' }, coverage: { symbols_requested: wanted.length, symbols_returned: prices.length, priced: prices.filter(r => r.price !== null).length, live: prices.filter(r => r.live).length, feeds: feeds.length },
    actual: { collector_cycle_at: strip.value?.timestamp ?? null } };
}
const units = { price: 'see unit on each row', change_pct: 'percentage points against previous_close', change_bps: 'basis points, yields only', percent_including_dividend: 'percentage points with the distribution added back; null with percent_reason unless both prices are known to be unadjusted', age_seconds: 'seconds between the last evidence and this query' };
const warnings = ['needs_attention flags feed or collector issues.',
  'live requires a recent provider time. See time_reason when absent.',
  'price_lane counts the strip. Its collector_health reports the separate heartbeat. Either can flag needs_attention.',
  'Stale changes withheld. See market_overview for provenance. trimmed lists omissions for the 32 KB limit.'];
module.exports = { MAX_SYMBOLS, MAX_RESPONSE_BYTES, fit, DEFAULT_SYMBOLS, RENAMED, read, priceLane, phase, expectation, units, warnings };
