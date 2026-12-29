'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError, permitted } = require('./source');
const { tools } = require('./server');
const overview = require('./overview');
const { KEY, MAX_SYMBOLS } = require('./theme_watchlist');

// Built by tests/test_theme_watchlist.py from made-up charts for all nine names.
const FIXTURE = JSON.stringify(require('../tests/fixtures/theme_watchlist_v1.json')), NOW = Date.parse('2026-12-29T16:05:00Z');
const NINE = ['AMAT', 'ASML', 'LRCX', 'KLAC', 'TSM', 'CCJ', 'CEG', 'MP', 'CRML'];
async function call(args = {}, edit = null, now = NOW) {
  const p = JSON.parse(FIXTURE); if (edit) edit(p); const reads = [];
  const source = new Source({ read: async key => { reads.push(key); if (key !== KEY || edit === false) throw new DataError('missing_artifact', 'Fixture is absent.', key); return JSON.stringify(p); } });
  return Object.assign(await new Consumer(source, { now: () => now }).call('theme_watchlist', args), { reads });
}

test('missing until it is published', async () => {
  const out = await call({}, false); assert.equal(out.status, 'missing'); assert.equal(out.errors[0].code, 'missing_artifact'); assert.deepEqual(out.reads, [KEY]);
});

test('every name has a labelled, timed price and dated context', async () => {
  const out = await call(); assert.deepEqual(out.errors, []); assert.equal(out.status, 'available'); assert.equal(out.freshness.status, 'fresh'); assert.deepEqual(out.rows.map(r => r.symbol), NINE);
  for (const r of out.rows) { assert.deepEqual([r.price, r.price_source, r.price_basis, r.observed_at], [110, 'yahoo_finance', 'yahoo_regular_market_price', '2026-12-29T16:00:05+00:00']); assert.ok(Math.abs(r.change_pct - 10) < 1e-9); assert.equal(r.volume_pace.ratio, 1.5); assert.equal(r.daily_reference.average_volume_20d, 1000); assert.deepEqual(r.reasons, []); }
  assert.deepEqual(out.actual.themes.map(t => t.id), ['semiconductor_equipment', 'foundry', 'nuclear', 'rare_earths']); assert.deepEqual(out.coverage, { symbols_in_watchlist: 9, max_symbols: 20, returned: 9, priced: 9, with_daily_reference: 9, with_volume_pace: 9 });
});

test('symbols and themes filter, and an outside symbol is never looked up', async () => {
  const out = await call({ symbols: ['TSM', 'NVDA', 'CCJ'] }); assert.deepEqual(out.rows.map(r => r.symbol), ['TSM', 'CCJ']); assert.deepEqual(out.unmatched_symbols, [{ symbol: 'NVDA', status: 'not_in_watchlist' }]); assert.deepEqual(out.reads, [KEY]);
  assert.deepEqual((await call({ theme: 'nuclear' })).rows.map(r => r.symbol), ['CCJ', 'CEG']); assert.equal((await call({ symbols: ['NVDA'] })).status, 'empty');
  for (const args of [{ theme: 'oil' }, { theme: 'constructor' }, { symbols: [] }, { symbols: 'TSM' }, { symbols: ['tsm'] }, { symbols: Array(21).fill('TSM') }, { add: ['NVDA'] }]) assert.equal((await call(args)).errors[0].code, 'invalid_filter', JSON.stringify(args));
});

test('a price without a source, basis or time is withheld with a reason', async () => {
  for (const change of [{ observed_at: null }, { received_at: null }, { price_basis: 'nasdaq_last_sale' }, { price_source: 'other' }, { price: 0 }, { price: '110' }, { change_pct: 11 }, { observed_at: '2026-12-29T17:00:00+00:00' }, { observed_at: '2026-12-29T16:00:05' }]) {
    const out = await call({}, p => Object.assign(p.rows[0], change)), r = out.rows[0]; assert.equal(out.status, 'partial'); assert.equal(r.status, 'unavailable', JSON.stringify(change)); for (const k of ['price', 'change_pct', 'observed_at', 'previous_close']) assert.equal(r[k], null); assert.ok(r.reasons.includes('price_failed_validation')); assert.equal(r.freshness, 'unknown'); assert.equal(out.rows[1].status, 'available');
  }
});

test('context that does not add up is withheld by itself, and a producer reason is kept', async () => {
  for (const [field, change] of [['volume_pace', { ratio: 1.6 }], ['volume_pace', { typical_sessions: ['2026-12-28'] }], ['volume_pace', { typical_volume: 0, ratio: 0 }], ['daily_reference', { average_volume_to: '2026-12-29' }], ['daily_reference', { change_5d_from: null }]]) {
    const r = (await call({}, p => Object.assign(p.rows[0][field], change))).rows[0]; assert.equal(r[field], null); assert.deepEqual(r.reasons, [`${field}_failed_validation`]); assert.equal(r.price, 110);
  }
  const r = (await call({}, p => Object.assign(p.rows[3], { volume_pace: null, reasons: ['volume_minutes_incomplete'] }))).rows[3]; assert.equal(r.volume_pace, null); assert.deepEqual(r.reasons, ['volume_minutes_incomplete']); assert.equal(r.status, 'available');
});

test('staleness follows the oldest price, and nights are idle', async () => {
  assert.equal((await call({}, null, NOW + 3600000)).freshness.status, 'stale'); assert.equal((await call({}, null, Date.parse('2026-12-29T23:00:00Z'))).freshness.status, 'idle'); assert.equal((await call({}, null, Date.parse('2026-12-30T16:00:00Z'))).freshness.status, 'stale');
  const one = await call({}, p => Object.assign(p.rows[4], { observed_at: '2026-12-29T15:00:00+00:00' })); assert.equal(one.freshness.status, 'stale'); assert.equal(one.rows[4].freshness, 'stale'); assert.equal(one.rows[0].freshness, 'fresh');
});

test('the cap and version are enforced on what is read', async () => {
  const grow = n => p => { p.rows = Array.from({ length: n }, (_, i) => ({ ...p.rows[0], symbol: `A${String.fromCharCode(65 + i)}` })); };
  assert.equal((await call({}, grow(MAX_SYMBOLS))).status, 'available'); assert.match((await call({}, grow(MAX_SYMBOLS + 1))).errors[0].message, /1 to 20/);
  for (const edit of [p => { p.schema = 'theme-watchlist-v2'; }, p => { p.revision = 0; }, p => { p.rows[1].symbol = 'AMAT'; }, p => { p.rows[0].theme = 'other'; }, p => { p.themes.push(p.themes[0]); }, p => { delete p.rows[0].reasons; }]) assert.equal((await call({}, edit)).errors[0].code, 'incompatible_schema');
});

test('the 100-symbol overview is untouched and the tool is read-only', () => {
  assert.equal(Object.keys(overview.INSTRUMENTS).length, 100); assert.ok(NINE.every(s => !Object.hasOwn(overview.INSTRUMENTS, s)));
  permitted(KEY); assert.throws(() => permitted('theme-watchlist/v1/other.json')); assert.equal(tools.find(t => t.name === 'theme_watchlist').annotations.readOnlyHint, true);
});
