'use strict';
// order_flow: bounded session, window and contract totals from the producer's
// QQQ trade file. Payloads are synthetic examples of that contract.
const test = require('node:test');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError, LIMITS, permitted } = require('./source');
const { Protocol, tools } = require('./server');

const KEY = 'order-flow/qqq/v1/recent.json';
const OPEN = Date.parse('2026-12-29T14:30:00Z'), NOW = Date.parse('2026-12-29T16:50:10Z'), LAST = NOW - 5000; // 11:50:05 ET
const sample = minute => `order-flow/qqq/regime/v1/${minute}.json`;
const at = minutes => Math.round((LAST - minutes * 60000) / 60000) * 60000;
const contract = (q1, q5, low, U, prints = 3) => { const total = [...q1, ...q5, ...low, U].reduce((a, b) => a + b, 0); return { B: total, S: 0, U: 0, prints, label: { q1, q5, low, U } }; };

function payload() {
  return { lastReceived: LAST, cap: 2048,
    rows: [{ t: LAST, size: 2, price: 1.5, symbol: 'QQQ261229C00600000', type: 'C' }, { t: LAST - 30000, size: 1, price: 2, symbol: 'QQQ261229P00600000', type: 'P' }],
    session: { day: '2026-12-29', first: OPEN + 5, last: LAST, prints: 9, gaps: [], rebuilt: { status: 'rebuilt', session_open: OPEN, at: OPEN - 40000, through: null, segments: 0 },
      contracts: { QQQ261229C00600000: contract([100, 40], [20, 10], [3, 2], 1), QQQ261229C00605000: contract([10, 5], [0, 0], [0, 0], 0), QQQ261229P00600000: contract([30, 50], [5, 5], [1, 1], 2) } } };
}
// bullish = calls bought + puts sold = 130 + 55; bearish = calls sold + puts bought = 55 + 35
const TOTALS = { bullish: 185, bearish: 90, unclassified: 10 };
function files() {
  const out = { [KEY]: payload() };
  for (const [minutes, bullish] of [[5, 180], [15, 150], [30, 100], [60, 40]])
    out[sample(at(minutes))] = { session: '2026-12-29', capturedAt: at(minutes) + 2000, lastPrintAt: at(minutes), bullish, bearish: 60, unclassified: 4, partial: false };
  return out;
}
function setup(store = files(), now = NOW) {
  const calls = [];
  const source = new Source({ read: async key => { calls.push(key); if (!Object.hasOwn(store, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return JSON.stringify(store[key]); } });
  return { consumer: new Consumer(source, { now: () => now }), calls };
}
const windowOf = (out, minutes) => out.windows.find(w => w.minutes === minutes);

test('session totals split calls and puts and keep weak sides out of direction', async () => {
  const { consumer, calls } = setup(); const out = await consumer.call('order_flow');
  assert.equal(out.status, 'available', JSON.stringify(out.errors)); assert.equal(out.dataset, 'qqq_order_flow'); assert.equal(out.freshness.status, 'fresh');
  assert.deepEqual(out.session_totals.calls, { volume: 191, trades: 6, bought: 130, sold: 55, weak_side: 5, unsigned: 1, classified_share: 185 / 191 });
  assert.equal(out.session_totals.puts.volume, 94); assert.equal(out.session_totals.put_call_volume_ratio, 94 / 191);
  assert.deepEqual(out.session_totals.direction, { ...TOTALS, total: 285, bullish_share: 185 / 275 });
  assert.equal(calls.length, 5); assert.equal(JSON.stringify(out).includes('"seq"'), false);
});

test('windows are differences from the producer samples and state their real length', async () => {
  const out = await setup().consumer.call('order_flow');
  assert.deepEqual(out.windows.map(w => [w.minutes, w.status, w.flow.bullish, w.flow.bearish, w.flow.unclassified]), [[5, 'ok', 5, 30, 6], [15, 'ok', 35, 30, 6], [30, 'ok', 85, 30, 6], [60, 'ok', 145, 30, 6]]);
  assert.equal(windowOf(out, 5).from, new Date(at(5) + 2000).toISOString()); assert.equal(windowOf(out, 5).seconds, (LAST - at(5) - 2000) / 1000);
});

test('a missing sample falls back one minute, then the window is unavailable rather than guessed', async () => {
  const store = files(); store[sample(at(5) - 60000)] = { ...store[sample(at(5))], capturedAt: at(5) - 58000, bullish: 170 };
  delete store[sample(at(5))]; delete store[sample(at(30))];
  const { consumer, calls } = setup(store), out = await consumer.call('order_flow');
  assert.equal(windowOf(out, 5).flow.bullish, 15); assert.equal(out.status, 'partial');
  assert.deepEqual([windowOf(out, 30).status, windowOf(out, 30).flow, windowOf(out, 30).reasons], ['unavailable', null, ['sample_not_published']]);
  assert.ok(calls.length <= LIMITS.requests);
});

test('samples from another session, another minute or above the totals are refused', async () => {
  for (const change of [{ session: '2026-12-28' }, { capturedAt: at(5) + 600000 }, { bullish: 999 }, { bearish: -1 }, { unclassified: null }]) {
    const store = files(); Object.assign(store[sample(at(5))], change);
    const w = windowOf(await setup(store).consumer.call('order_flow'), 5);
    assert.deepEqual([w.status, w.flow, w.reasons], ['unavailable', null, ['sample_does_not_match_session']], JSON.stringify(change));
  }
});

test('early in the session a window starts at the open; an incomplete history is not treated as zero', async () => {
  const store = files(), p = store[KEY]; p.session.rebuilt.session_open = LAST - 20 * 60000;
  let out = await setup(store).consumer.call('order_flow');
  assert.deepEqual([windowOf(out, 30).status, windowOf(out, 30).reasons, windowOf(out, 30).seconds, windowOf(out, 30).flow.bullish], ['ok', ['session_shorter_than_window'], 1200, 185]);
  p.session.rebuilt.status = 'rebuild_failed'; out = await setup(store).consumer.call('order_flow');
  assert.deepEqual([windowOf(out, 30).status, windowOf(out, 30).reasons], ['unavailable', ['session_history_incomplete']]);
  assert.equal(out.status, 'partial'); assert.ok(out.coverage.problems.includes('session_history_incomplete'));
});

test('a collection gap marks only the windows it touches', async () => {
  const store = files(); store[KEY].session.gaps = [{ start: LAST - 25 * 60000, end: LAST - 24 * 60000, reason: 'stream_gap' }];
  for (const minutes of [5, 15]) store[sample(at(minutes))].partial = true; // the producer flags every sample after a gap
  const out = await setup(store).consumer.call('order_flow');
  assert.deepEqual(out.windows.map(w => w.reasons), [['earlier_gap_outside_window'], ['earlier_gap_outside_window'], ['collection_gap_inside_window'], ['collection_gap_inside_window']]);
  assert.deepEqual(out.windows.map(w => w.status), ['ok', 'ok', 'partial', 'partial']); assert.equal(out.coverage.gaps[0].reason, 'stream_gap'); assert.equal(out.status, 'partial');
});

test('a partial baseline is a window caveat unless continuity is established', async () => {
  // CM-32's review case: only the five-minute sample is partial and the session now records no gap.
  let store = files(); store[sample(at(5))].partial = true;
  let out = await setup(store).consumer.call('order_flow');
  assert.deepEqual([windowOf(out, 5).status, windowOf(out, 5).reasons, windowOf(out, 5).flow.bullish], ['partial', ['baseline_incomplete'], 5]);
  assert.deepEqual([15, 30, 60].map(m => windowOf(out, m).status), ['ok', 'ok', 'ok']); assert.equal(out.status, 'partial');
  const early = { start: OPEN, end: OPEN + 600000, reason: 'collector_restart:rebuilt' };
  for (const [reason, change] of [
    ['the history was rebuilt after the sample', s => { s.gaps = [early]; s.rebuilt.at = at(5) + 60000; }],
    ['the rebuild failed', s => { s.gaps = [early]; s.rebuilt.status = 'rebuild_failed'; }],
    ['the rebuild time is not published', s => { s.gaps = [early]; delete s.rebuilt.at; }]]) {
    store = files(); store[sample(at(5))].partial = true; change(store[KEY].session); out = await setup(store).consumer.call('order_flow');
    assert.deepEqual([windowOf(out, 5).status, windowOf(out, 5).reasons], ['partial', ['baseline_incomplete']], reason);
  }
  store = files(); store[KEY].session.gaps = [early]; store[sample(at(5))].partial = true; out = await setup(store).consumer.call('order_flow');
  assert.deepEqual([windowOf(out, 5).status, windowOf(out, 5).reasons], ['ok', ['earlier_gap_outside_window']]);
  assert.equal(out.status, 'partial', 'the session itself still has a gap');
  store = files(); delete store[sample(at(5))].partial; out = await setup(store).consumer.call('order_flow');
  assert.deepEqual([windowOf(out, 5).status, windowOf(out, 5).reasons], ['unavailable', ['sample_does_not_match_session']]);
});

test('a session file without contracts is named, not shown as a quiet market', async () => {
  const store = files(); store[KEY].session.contracts = {}; for (const k of Object.keys(store)) if (k !== KEY) Object.assign(store[k], { bullish: 0, bearish: 0, unclassified: 0 });
  const out = await setup(store).consumer.call('order_flow'); assert.equal(out.status, 'partial'); assert.ok(out.coverage.problems.includes('no_contracts'));
});

test('premium is given for the newest trades only and never invented for the session', async () => {
  const out = await setup().consumer.call('order_flow');
  assert.deepEqual(out.latest_trades.calls, { trades: 1, volume: 2, premium_usd: 300 }); assert.deepEqual(out.latest_trades.puts, { trades: 1, volume: 1, premium_usd: 200 });
  assert.equal(out.latest_trades.seconds, 30); assert.equal(out.premium.session, null); assert.equal(out.premium.windows, null);
});

test('contract rows filter, sort and page within bounds', async () => {
  const { consumer } = setup();
  let out = await consumer.call('order_flow', { limit: 1 }); assert.equal(out.rows[0].symbol, 'QQQ261229C00600000'); assert.equal(out.rows[0].strike, 600); assert.equal(out.pagination.next_offset, 1);
  out = await consumer.call('order_flow', { type: 'put' }); assert.equal(out.rows.length, 1); assert.equal(out.session_totals.calls.volume, 191, 'filters do not change totals');
  out = await consumer.call('order_flow', { sort: 'strike' }); assert.deepEqual(out.rows.map(r => [r.strike, r.type]), [[600, 'call'], [600, 'put'], [605, 'call']]);
  for (const bad of [{ type: 'both' }, { sort: 'premium' }, { limit: 51 }, { underlying: 'SPY' }]) assert.equal((await consumer.call('order_flow', bad)).errors[0].code, 'invalid_filter');
});

test('missing, empty, closed-market and malformed files stay distinct', async () => {
  assert.equal((await setup({}).consumer.call('order_flow')).status, 'missing');
  assert.equal((await setup({ [KEY]: { lastReceived: null, cap: 2048, rows: [], session: null } }).consumer.call('order_flow')).status, 'empty');
  const evening = await setup(files(), NOW + 8 * 3600000).consumer.call('order_flow'); assert.equal(evening.freshness.status, 'idle'); assert.equal(evening.status, 'available');
  const stalled = await setup(files(), NOW + 600000).consumer.call('order_flow'); assert.equal(stalled.freshness.status, 'stale'); assert.equal(stalled.status, 'partial');
  for (const change of [p => { p.session.contracts.QQQ261229C00600000.B += 1; }, p => { delete p.session.contracts.QQQ261229C00600000.label; }, p => { p.session.contracts.SPY261229C00600000 = contract([1, 0], [0, 0], [0, 0], 0); }, p => { p.rows[0].price = 0; }, p => { p.session.gaps = [{ start: 'x', end: null }]; }]) {
    const store = files(); change(store[KEY]); const out = await setup(store).consumer.call('order_flow');
    assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema'); assert.equal(out.session_totals, undefined);
  }
});

test('the tool is listed read-only and only the two fixed order-flow families are readable', async () => {
  const tool = tools.find(t => t.name === 'order_flow'); assert.equal(tool.annotations.readOnlyHint, true); assert.equal(tool.inputSchema.additionalProperties, false);
  permitted(sample(at(5))); for (const key of ['order-flow/qqq/regime/v1/1.json', 'order-flow/qqq/intraminute/v1/1798562880000.json', 'order-flow/spy/v1/recent.json']) assert.throws(() => permitted(key));
  const p = new Protocol(setup().consumer); p.initialized = p.ready = true;
  assert.equal((await p.handle({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'order_flow', arguments: { limit: 1 } } })).result.isError, false);
});
