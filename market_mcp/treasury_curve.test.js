'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError, permitted } = require('./source');
const { tools } = require('./server');
const { KEY, TENORS } = require('./treasury_curve');

const flat = (base, extra = {}) => ({ ...Object.fromEntries(TENORS.map((t, i) => [t, Number((base + i * 0.05).toFixed(2))])), ...extra });
const curve = (over = {}) => ({ schema_version: 1, dataset: 'treasury_par_curve', source: 'treasury', source_series: 'daily_treasury_yield_curve', unit: 'percent',
  observation_granularity: 'day', observation_timezone: 'America/New_York', acquired_at: '2026-12-29T16:00:00+00:00',
  days: [{ date: '2026-12-23', yields: flat(4) }, { date: '2026-12-24', yields: flat(4.1) }, { date: '2026-12-28', yields: flat(4.05, { '2Y': 4.3, '10Y': 4.75 }) }], ...over });
function call(args, payload = curve(), now = '2026-12-29T17:00:00Z') {
  const source = new Source({ read: async key => { if (key !== KEY || payload === null) throw new DataError('missing_artifact', 'Fixture is absent.', key); return JSON.stringify(payload); } });
  return new Consumer(source, { now: () => Date.parse(now) }).call('treasury_curve', args);
}

test('returns dated official yields, daily changes and spreads, newest first', async () => {
  const out = await call(); assert.deepEqual(out.errors, []); assert.equal(out.status, 'available');
  assert.deepEqual(out.rows.map(r => r.date), ['2026-12-28', '2026-12-24', '2026-12-23']);
  const [latest] = out.rows; assert.equal(latest.previous_date, '2026-12-24'); assert.equal(latest.yields['2Y'], 4.3); assert.equal(latest.change_bp['1M'], -5); assert.equal(latest.spreads_bp['2s10s'], 45);
  assert.equal(out.rows[2].previous_date, null); assert.equal(out.rows[2].change_bp['10Y'], null);
  const one = await call({ days: 1 }); assert.equal(one.rows.length, 1); assert.equal(one.rows[0].change_bp['1M'], -5, 'the change still uses the day before the window');
});

test('a tenor that was not published stays null', async () => {
  const p = curve(); delete p.days[2].yields['10Y']; const out = await call({}, p);
  assert.equal(out.status, 'partial'); assert.deepEqual(out.coverage.missing_tenors, ['10Y']); assert.equal(out.rows[0].yields['10Y'], null); assert.equal(out.rows[0].spreads_bp['2s10s'], null);
});

test('freshness follows the official date, with room for weekends and one bond holiday', async () => {
  for (const [now, status, behind] of [['2026-12-28T23:59:00Z', 'fresh', 0], ['2026-12-29T17:00:00Z', 'fresh', 1], ['2026-12-30T17:00:00Z', 'fresh', 2], ['2026-12-31T17:00:00Z', 'stale', 3]]) {
    const { freshness } = await call({}, curve(), now); assert.deepEqual([freshness.status, freshness.weekdays_since_observation, freshness.observation_date], [status, behind, '2026-12-28']);
  }
});

test('bad input, a missing file and a changed contract fail closed', async () => {
  for (const bad of [{ days: 0 }, { days: 41 }, { days: 1.5 }, { tenor: '10Y' }]) assert.equal((await call(bad)).errors[0].code, 'invalid_filter');
  assert.equal((await call({}, null)).status, 'missing');
  const d = curve().days;
  for (const over of [{ schema_version: 2 }, { unit: 'bp' }, { days: [] }, { days: [d[1], d[0]] }, { days: [{ date: '2026-02-30', yields: {} }] }, { days: [{ date: '2026-12-28', yields: { '10Y': '4.5' } }] }, { days: [{ date: '2026-12-28', yields: { '9Y': 4 } }] }, { acquired_at: null }]) {
    const out = await call({}, curve(over)); assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema');
  }
});

test('the file is allowlisted exactly and the tool is read-only', () => {
  permitted(KEY); assert.throws(() => permitted('intraday/treasury_curve.json.bak'));
  const tool = tools.find(t => t.name === 'treasury_curve'); assert.equal(tool.annotations.readOnlyHint, true); assert.equal(tool.inputSchema.additionalProperties, false);
});
