'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { gzipSync } = require('node:zlib');
const { Consumer } = require('./consumer');
const { Source, DataError, LIMITS, permitted } = require('./source');
const { tools } = require('./server');
const { universe } = require('./overview');
const { KEY, POINT_COLUMNS } = require('./overview_history');

// Every price in this file is made up.
const MINUTE = 60000, OPEN = Date.parse('2026-12-29T14:30:00Z');
const LIVE = 1, PROVIDER = 2, MID = 4, EXTENDED = 8;
const iso = ms => new Date(ms).toISOString();
const history = (cycles, series, over = {}) => ({ schema_version: 1, dataset: 'overview_history', universe_version: universe.universe_version, source: 'intraday/prices.json', cadence_seconds: 60, retention_minutes: 600, cycles, series, dated: {}, ...over });
const series = (cells, flags = LIVE | PROVIDER) => ({ c: cells.map(x => x[0]), p: cells.map(x => x[1]), a: cells.map(x => x[2] ?? 1000), f: cells.map(x => x[3] ?? flags) });
const every = n => Array.from({ length: n }, (_, i) => OPEN + i * MINUTE);
function call(args, payload, now = OPEN + 60 * MINUTE) {
  const reads = [];
  const source = new Source({ read: async key => { reads.push(key); if (key !== KEY || payload === null) throw new DataError('missing_artifact', 'Fixture is absent.', key); return typeof payload === 'string' ? payload : JSON.stringify(payload); } });
  return new Consumer(source, { now: () => now }).call('overview_history', args).then(out => Object.assign(out, { reads }));
}

test('an unpublished history is missing, not an error or an empty market', async () => {
  const out = await call({ symbols: ['QQQ'] }, null);
  assert.equal(out.status, 'missing'); assert.equal(out.availability, 'missing_publication'); assert.equal(out.rows, undefined); assert.deepEqual(out.reads, [KEY], 'nothing else is read in its place');
});

test('an empty history has no rows', async () => {
  const out = await call({ symbols: ['QQQ'] }, history([], {})); assert.deepEqual(out.errors, []); assert.equal(out.status, 'empty'); assert.deepEqual(out.rows, []);
});

test('points keep their own time, and the window change is measured between them', async () => {
  const cycles = every(61), out = await call({ symbols: ['QQQ'], window_minutes: 30 }, history(cycles, { QQQ: series(cycles.map((_, i) => [i, 600 + (i <= 45 ? 0 : i - 45)])) }));
  assert.deepEqual(out.errors, []); assert.equal(out.status, 'available'); assert.deepEqual(out.point_columns, POINT_COLUMNS);
  const [row] = out.rows; assert.equal(row.points[0][0], iso(OPEN + 31 * MINUTE - 1000), 'an observation from before the window start is left out');
  assert.deepEqual(row.points.at(-1), [iso(OPEN + 60 * MINUTE - 1000), 615, true, 'provider_event', 'last_trade']);
  assert.equal(row.window_change.absolute, 15); assert.equal(row.window_change.percent, 2.5);
  assert.equal(row.earlier_half.absolute, 0); assert.equal(row.later_half.absolute, 15, 'the move came in the second half');
  assert.equal(row.earlier_half.to.at, row.later_half.from.at);
  const since = await call({ symbols: ['QQQ'], since_ts: OPEN + 58 * MINUTE }, history(cycles, { QQQ: series(cycles.map((_, i) => [i, 600])) })); assert.equal(since.rows[0].points.length, 2);
});

test('the session high and low carry the exact time each was first reached', async () => {
  const cycles = every(121), at = { 17: 630, 18: 630, 40: 580 };
  const out = await call({ symbols: ['QQQ'], window_minutes: 10 }, history(cycles, { QQQ: series(cycles.map((_, i) => [i, at[i] ?? 600, 1234 + i])) }), OPEN + 120 * MINUTE);
  assert.deepEqual(out.rows[0].session_high, { price: 630, at: iso(OPEN + 17 * MINUTE - 1251), time_basis: 'provider_event' });
  assert.deepEqual(out.rows[0].session_low, { price: 580, at: iso(OPEN + 40 * MINUTE - 1274), time_basis: 'provider_event' }, 'the low is found outside the requested window');
});

test('extended-hours and pre-open prices do not set the session high or low', async () => {
  const cycles = [OPEN - 10 * MINUTE, OPEN + MINUTE, OPEN + 2 * MINUTE], out = await call({ symbols: ['QQQ'] }, history(cycles, { QQQ: series([[0, 700], [1, 601], [2, 650, 1000, PROVIDER | EXTENDED]]) }), OPEN + 3 * MINUTE);
  assert.equal(out.rows[0].session_high.price, 601); assert.equal(out.rows[0].session_low.price, 601);
});

test('a partial session and missing stretches are reported', async () => {
  const cycles = every(61).filter((_, i) => i >= 20 && (i < 40 || i > 50)), out = await call({ symbols: ['QQQ'], window_minutes: 60 }, history(cycles, { QQQ: series(cycles.map((_, i) => [i, 600 + i])) }));
  assert.equal(out.status, 'partial'); assert.equal(out.coverage.window_start_covered, false); assert.equal(out.coverage.session.from_open, false); assert.equal(out.coverage.session.complete_so_far, false);
  assert.deepEqual(out.coverage.gaps, [{ from: iso(OPEN + 39 * MINUTE), to: iso(OPEN + 51 * MINUTE), minutes: 12 }]);
});

test('a session that stopped being sampled is not complete', async () => {
  const session = async (cycles, now = cycles.at(-1) + MINUTE) => (await call({ symbols: ['QQQ'] }, history(cycles, { QQQ: series([[0, 600]]) }), now)).coverage.session;
  // 09:30 to 10:00 every minute, then one sample at 17:00.
  const stopped = await session([...every(31), OPEN + 450 * MINUTE]); assert.equal(stopped.samples, 31); assert.equal(stopped.complete_so_far, false);
  assert.deepEqual(stopped.gaps, [{ from: iso(OPEN + 30 * MINUTE), to: iso(OPEN + 390 * MINUTE), minutes: 360 }], 'the gap ends at the close, not at the later sample');
  const full = await session([...every(390), OPEN + 450 * MINUTE]); assert.deepEqual(full.gaps, []); assert.equal(full.complete_so_far, true);
  // Up to two and a half samples may be missing at the end, as inside the session.
  assert.equal((await session([...every(389), OPEN + 450 * MINUTE])).complete_so_far, true); assert.equal((await session([...every(388), OPEN + 450 * MINUTE])).complete_so_far, false);
  // During the session the newest sample is the end, so there is nothing after it to miss.
  assert.equal((await session(every(31))).complete_so_far, true);
});

test('an early close ends the session at 13:00', async () => {
  const open = Date.parse('2026-12-24T14:30:00Z'), at = n => open + n * MINUTE, cycles = Array.from({ length: 210 }, (_, i) => at(i)).concat(at(240));
  const out = await call({ symbols: ['QQQ'] }, history(cycles, { QQQ: series([[0, 600], [209, 610], [210, 900]]) }), at(241));
  assert.deepEqual(out.coverage.session.gaps, []); assert.equal(out.coverage.session.samples, 210); assert.equal(out.coverage.session.complete_so_far, true); assert.equal(out.rows[0].session_high.price, 610, 'a 13:30 price is not in the session');
  const stopped = await call({ symbols: ['QQQ'] }, history([...cycles.slice(0, 31), at(450)], { QQQ: series([[0, 600]]) }), at(451)); assert.deepEqual(stopped.coverage.session.gaps, [{ from: iso(at(30)), to: iso(at(210)), minutes: 180 }]);
});

test('only the requested symbols are returned, by label or id, and unknown ones are named', async () => {
  const cycles = every(61), one = series(cycles.map((_, i) => [i, 100])), out = await call({ symbols: ['HYG', 'etf.qqq', 'QQQ', 'NOPE', 'constructor'] }, history(cycles, { QQQ: one, HYG: one, TLT: one }));
  assert.deepEqual(out.rows.map(r => r.label), ['HYG', 'QQQ']); assert.deepEqual(out.unmatched_symbols.map(s => s.symbol), ['NOPE', 'constructor']); assert.equal(out.status, 'partial');
});

test('a quiet instrument is not reported as flat', async () => {
  const cycles = every(61), out = await call({ symbols: ['QQQ', 'HYG', 'TLT'], window_minutes: 30 }, history(cycles, { QQQ: series(cycles.map((_, i) => [i, 600])), HYG: series([[2, 76]]) }));
  const [, hyg, tlt] = out.rows; assert.equal(hyg.status, 'no_new_observation'); assert.equal(hyg.window_change, null); assert.equal(hyg.latest[1], 76); assert.equal(tlt.status, 'missing'); assert.equal(tlt.latest, null);
});

test('daily values stay dated: no point and no invented time', async () => {
  const cycles = every(61), out = await call({ symbols: ['10Y'] }, history(cycles, {}, { dated: { '10Y': { price: 5.06, observation_date: '2026-12-29', observation_timezone: 'America/Chicago', source: 'yfinance', price_basis: 'daily_bar_close' } } }));
  const [row] = out.rows; assert.equal(row.status, 'dated_only'); assert.deepEqual(row.points, []); assert.equal(row.latest, null); assert.equal(row.dated_value.observation_date, '2026-12-29'); assert.ok(!JSON.stringify(row).includes('T'.concat('00:00')));
});

test('a midpoint without a provider time is dated by receipt and never live', async () => {
  const cycles = every(61), out = await call({ symbols: ['SPY'] }, history(cycles, { SPY: series(cycles.map((_, i) => [i, 700]), MID) }));
  const [row] = out.rows; assert.deepEqual(row.points[0].slice(2), [false, 'collector_receipt', 'bid_ask_midpoint']); assert.ok(row.reasons.includes('provider_time_unavailable_for_some_points'));
  const bad = await call({ symbols: ['SPY'] }, history(cycles, { SPY: series([[0, 700]], LIVE) })); assert.equal(bad.status, 'failed'); assert.match(bad.errors[0].message, /without a provider time/);
});

test('a full session for the largest request stays inside the answer limit', async () => {
  const cycles = every(390), labels = universe.instruments.slice(0, 100).map(i => i.label), noise = i => Number((100 + Math.sin(i * 1.7) * 3 + (i * 7919 % 97) / 100).toFixed(2));
  const payload = history(cycles, Object.fromEntries(labels.map((l, n) => [l, series(cycles.map((_, i) => [i, noise(i + n), 100 + (i * 7919 + n * 31) % 8000]))])));
  const body = JSON.stringify(payload); assert.ok(body.length < LIMITS.artifact_bytes); assert.ok(gzipSync(body).length < 256 * 1024);
  const out = await call({ symbols: labels.slice(0, 20), window_minutes: 600, points: 400 }, body, cycles.at(-1));
  assert.deepEqual(out.errors, []); assert.equal(out.rows.length, 20); assert.ok(Buffer.byteLength(JSON.stringify(out)) < LIMITS.output_bytes);
  for (const row of out.rows) {
    assert.equal(row.points.length <= 150 && row.thinned, true); assert.equal(row.points_available, 390);
    const prices = row.points.map(p => p[1]); assert.equal(Math.max(...prices), row.session_high.price); assert.equal(Math.min(...prices), row.session_low.price); assert.equal(row.points[0][0], row.window_change.from.at);
  }
  const small = await call({ symbols: ['QQQ'], window_minutes: 600, points: 2 }, body, cycles.at(-1)); assert.ok(small.rows[0].points.length <= 4);
});

test('an old history is stale while the market is open and idle after it closes', async () => {
  const cycles = every(61), p = history(cycles, { QQQ: series(cycles.map((_, i) => [i, 600])) });
  const stale = await call({ symbols: ['QQQ'] }, p, OPEN + 120 * MINUTE); assert.equal(stale.freshness.status, 'stale'); assert.equal(stale.status, 'partial');
  const closed = await call({ symbols: ['QQQ'] }, p, Date.parse('2026-12-30T02:00:00Z')); assert.equal(closed.freshness.status, 'idle'); assert.equal(closed.rows[0].points.length, 60);
});

test('bad requests and damaged files are refused', async () => {
  const cycles = every(5), good = history(cycles, { QQQ: series([[0, 1]]) });
  for (const args of [{}, { symbols: [] }, { symbols: Array(21).fill('QQQ') }, { symbols: 'QQQ' }, { symbols: ['QQQ'], window_minutes: 0 }, { symbols: ['QQQ'], window_minutes: 601 }, { symbols: ['QQQ'], window_minutes: 5, since_ts: OPEN }, { symbols: ['QQQ'], since_ts: 5 }, { symbols: ['QQQ'], since_ts: OPEN + 60 * MINUTE }, { symbols: ['QQQ'], points: 1 }, { symbols: ['QQQ'], url: 'x' }]) {
    const out = await call(args, good); assert.equal(out.status, 'failed', JSON.stringify(args)); assert.equal(out.errors[0].code, 'invalid_filter', JSON.stringify(args));
  }
  for (const bad of [{ ...good, schema_version: 2 }, { ...good, universe_version: 'x' }, { ...good, cycles: [...cycles].reverse() }, { ...good, cadence_seconds: 5 }, history(cycles, { NOPE: series([[0, 1]]) }), history(cycles, { QQQ: series([[9, 1]]) }), history(cycles, { QQQ: series([[1, 1], [0, 1]]) }), history(cycles, { QQQ: { ...series([[0, 1]]), p: [] } }), history(cycles, {}, { dated: { '10Y': { price: 5, observation_date: '2026-02-30' } } })]) {
    const out = await call({ symbols: ['QQQ'] }, bad); assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema');
  }
});

test('the reader accepts what the staged producer writes', async t => {
  const file = path.join(__dirname, '../tests/fixtures/overview_history_v1.json');
  if (!fs.existsSync(file)) return t.skip('the shared fixture is not mounted here');
  const out = await call({ symbols: ['QQQ', 'SPY', 'HYG', '10Y', 'BTC/USD'], window_minutes: 30 }, fs.readFileSync(file, 'utf8'), OPEN + 11 * MINUTE);
  assert.deepEqual(out.errors, []); assert.deepEqual(out.rows.map(r => r.status), ['ok', 'ok', 'partial', 'dated_only', 'ok']);
  assert.equal(out.rows[0].window_change.absolute, 10); assert.equal(out.rows[0].points[0][0], iso(OPEN + 700 - 1234)); assert.equal(out.coverage.gaps[0].minutes, 6);
});

test('the file is allowlisted exactly and the tool is read-only', () => {
  permitted(KEY); for (const key of ['intraday/overview_history_v2.json', KEY + '.bak', 'x/' + KEY]) assert.throws(() => permitted(key));
  const tool = tools.find(t => t.name === 'overview_history'); assert.equal(tool.annotations.readOnlyHint, true); assert.equal(tool.inputSchema.additionalProperties, false); assert.deepEqual(tool.inputSchema.required, ['symbols']);
});
