'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError, permitted } = require('./source');
const { tools } = require('./server');
const { KEY, TENORS, IDENTITY } = require('./treasury_curve');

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
    const { freshness } = await call({}, curve({ acquired_at: '2026-12-28T23:00:00+00:00' }), now); assert.deepEqual([freshness.status, freshness.weekdays_since_observation, freshness.observation_date], [status, behind, '2026-12-28']);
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

const refused = async (payload, now) => {
  const out = await call({}, payload, now);
  assert.deepEqual([out.status, out.errors[0]?.code, out.rows, out.actual?.source, out.freshness.status], ['failed', 'incompatible_schema', undefined, undefined, 'unknown'], JSON.stringify(out.errors));
  return out.errors[0].message;
};
test('every identity field must match the producer before anything is attributed to the Treasury', async () => {
  // CM-32's review case changed source and series together; each mismatch is tested alone.
  for (const field of Object.keys(IDENTITY)) {
    assert.match(await refused(curve({ [field]: 'other' })), new RegExp(`${field} is not`), field);
    const absent = curve(); delete absent[field]; assert.match(await refused(absent), new RegExp(`${field} is not`), field);
  }
});

test('observation and acquisition dates must agree with each other and with now', async () => {
  const jan5 = [...curve().days, { date: '2027-01-05', yields: flat(4) }];
  // CM-32's review case: a Jan 5 observation acquired and read on Dec 29.
  assert.match(await refused(curve({ days: jan5 })), /dated after it was acquired/);
  assert.match(await refused(curve({ days: jan5, acquired_at: '2027-01-06T16:00:00+00:00' })), /acquisition time is in the future/);
  assert.match(await refused(curve({ acquired_at: '2026-12-29T17:01:00+00:00' })), /acquisition time is in the future/);
  assert.match(await refused(curve({ acquired_at: '2026-12-27T16:00:00+00:00' })), /dated after it was acquired/);
  // 02:00 UTC on Dec 29 is still Dec 28 in New York, the observation date, and Dec 28 02:00 UTC is Dec 27.
  assert.equal((await call({}, curve({ acquired_at: '2026-12-29T02:00:00+00:00' }))).status, 'available');
  assert.match(await refused(curve({ acquired_at: '2026-12-28T02:00:00+00:00' })), /dated after it was acquired/);
  for (const acquired_at of ['2026-12-29', '2026-12-29T16:00:00', 'Dec 29 2026 16:00 GMT', 1798560000000]) assert.match(await refused(curve({ acquired_at })), /contract/, String(acquired_at));
});

test('an impossible civil date and tomorrow in New York are refused inside the clock tolerance', async () => {
  const single = (date, acquired_at) => curve({ acquired_at, days: [{ date, yields: flat(4) }] });
  // CM-32's review cases. Date.parse reads February 30 as March 2.
  assert.match(await refused(single('2026-03-02', '2026-02-30T16:00:00Z'), '2026-03-02T17:00:00Z'), /contract/);
  for (const acquired_at of ['2026-02-29T16:00:00Z', '2026-13-01T16:00:00Z', '2026-03-00T16:00:00Z', '2026-03-01T24:00:00Z', '2026-03-01T16:60:00Z', '2026-03-01T16:00:00+15:00', '2026-03-01T16:00:00+00:60'])
    assert.match(await refused(single('2026-02-27', acquired_at), '2026-03-02T17:00:00Z'), /contract/, acquired_at);
  assert.equal((await call({}, single('2028-02-29', '2028-02-29T23:00:00Z'), '2028-03-01T17:00:00Z')).status, 'available', 'a real leap day');
  // 04:59:55 UTC is still Dec 29 in New York; the acquisition ten seconds later is Dec 30 and within tolerance.
  assert.match(await refused(single('2026-12-30', '2026-12-30T05:00:05Z'), '2026-12-30T04:59:55Z'), /after today in New York/);
  assert.equal((await call({}, single('2026-12-29', '2026-12-30T05:00:05Z'), '2026-12-30T04:59:55Z')).status, 'available', 'the tolerance itself still holds');
  assert.equal((await call({}, single('2026-12-30', '2026-12-30T05:00:05Z'), '2026-12-30T05:00:05Z')).status, 'available');
});

test('the collector and the reader agree on the published identity', t => {
  const producer = require('node:fs').readFileSync(require('node:path').join(__dirname, '../market_data/live_market/overview_sources.py'), 'utf8');
  // #503 adds the producer; until it is merged the file is missing and there is nothing to compare.
  if (!producer.includes('def treasury_curve(')) return t.skip('the producer in #503 is not on this branch');
  for (const [field, value] of Object.entries(IDENTITY)) assert.ok(producer.includes(`'${field}': ${typeof value === 'number' ? value : `'${value}'`}`), field);
});

test('the file is allowlisted exactly and the tool is read-only', () => {
  permitted(KEY); assert.throws(() => permitted('intraday/treasury_curve.json.bak'));
  const tool = tools.find(t => t.name === 'treasury_curve'); assert.equal(tool.annotations.readOnlyHint, true); assert.equal(tool.inputSchema.additionalProperties, false);
});
