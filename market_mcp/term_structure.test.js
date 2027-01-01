'use strict';
// qqq_term_structure: volatility recovered from synthetic quotes that were
// priced from a known smile and a known forward, so every answer is checkable.
const test = require('node:test');
const { fixtureClient } = require('./fixtures');
const assert = require('node:assert/strict');
const { Consumer, csv } = require('./consumer');
const { Source, DataError, LIMITS, permitted } = require('./source');
const { tools } = require('./server');
const ts = require('./term_structure');

const NOW = Date.parse('2026-12-29T16:50:00Z'), CAPTURE = Date.parse('2026-12-29T16:45:02Z');
const SPOT = 600, HEAD = 'TradeDate,Expiration,Strike,Type,OptionSymbol,Bid,Ask,IV,UnderlyingPrice,BidReceivedAt,AskReceivedAt';
const smile = strike => 0.2 - 0.0008 * (strike - SPOT);
const name = (expiration, day = '20261229', time = '114502000000') => `raw/weekly/${expiration.replaceAll('-', '')}/qqq_chain_${day}_${time}.csv`;
function chain(expiration, { forward = 601, capture = CAPTURE, vol = smile, low = 560, high = 640, edit = r => r } = {}) {
  const years = (ts.closeOf(expiration) - capture) / (365 * 86400000), at = new Date(capture).toISOString(), lines = [HEAD];
  for (let strike = low; strike <= high; strike++) for (const type of ['call', 'put']) {
    const mid = ts.price(forward, strike, vol(strike), years, type), half = Math.min(0.01, mid / 4);
    const symbol = `QQQ${expiration.slice(2).replaceAll('-', '')}${type === 'call' ? 'C' : 'P'}${String(strike * 1000).padStart(8, '0')}`;
    const r = edit({ day: '2026-12-29', expiration, strike, type, symbol, bid: mid - half, ask: mid + half, iv: 9.99, spot: SPOT, bidAt: at, askAt: at });
    if (r) lines.push([r.day, r.expiration, r.strike, r.type, r.symbol, r.bid, r.ask, r.iv, r.spot, r.bidAt, r.askAt].join(','));
  }
  return lines.join('\n') + '\n';
}
function store(expirations = ['2026-12-30', '2026-12-31', '2027-01-06']) {
  const files = { 'manifest.json': JSON.stringify({ weekly_expirations: Object.fromEntries([['2026-12-29', [name('2026-12-29')]], ...expirations.map(e => [e, [name(e, '20261229', '093002000000'), name(e)]])]) }) };
  for (const e of expirations) files[name(e)] = chain(e);
  return files;
}
function setup(files = store(), now = NOW) {
  const calls = [];
  const source = new Source({ read: async key => { calls.push(key); if (!Object.hasOwn(files, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return files[key]; } });
  return { consumer: new Consumer(source, { now: () => now }), calls, files };
}
const near = (actual, expected, tolerance, message) => assert.ok(Math.abs(actual - expected) <= tolerance, `${message ?? ''} ${actual} vs ${expected}`);

test('the normal distribution and volatility solver are accurate and refuse impossible prices', () => {
  near(ts.normal(0), 0.5, 1e-7); near(ts.normal(1.959964), 0.975, 1e-7); near(ts.normal(-1.959964), 0.025, 1e-7); near(ts.normal(-5), 2.8665157e-7, 1e-12);
  near(ts.price(100, 100, 0.2, 1, 'call'), 7.9655674, 1e-5); near(ts.impliedVol(ts.price(600, 590, 0.31, 0.02, 'put'), 600, 590, 0.02, 'put'), 0.31, 1e-6);
  assert.equal(ts.impliedVol(0, 600, 590, 0.02, 'put'), null); assert.equal(ts.impliedVol(600, 600, 590, 0.02, 'call'), null);
});

test('expiry is the close of that day: 16:00 New York, 13:00 on an early close, unknown off the calendar', () => {
  for (const [day, at] of [['2026-12-31', '2026-12-31T21:00:00.000Z'], ['2027-07-15', '2027-07-15T20:00:00.000Z'], ['2026-12-24', '2026-12-24T18:00:00.000Z'], ['2027-11-26', '2027-11-26T18:00:00.000Z']]) assert.equal(new Date(ts.closeOf(day)).toISOString(), at);
  for (const day of ['2026-12-25', '2027-01-02', '2028-01-21']) assert.ok(Number.isNaN(ts.closeOf(day)), day);
});

test('IV on an early-close expiration uses the 13:00 close', () => {
  const capture = Date.parse('2026-12-24T17:00:00Z'), years = 3600000 / ts.YEAR_MS, at = new Date(capture - 1000).toISOString(), rows = []; // noon, one hour left
  for (let k = 490; k <= 510; k++) for (const type of ['call', 'put']) { const mid = ts.price(500, k, 0.2, years, type); if (mid > 0.002) rows.push({ Expiration: '2026-12-24', Strike: k, Type: type, OptionSymbol: `QQQ261224${type === 'call' ? 'C' : 'P'}00${k}000`, Bid: mid - 0.001, Ask: mid + 0.001, UnderlyingPrice: 500, BidReceivedAt: at, AskReceivedAt: at }); }
  assert.ok(Math.abs(ts.measure(rows, '2026-12-24', 'k', capture).atm_iv.iv - 0.2) < 1e-3); assert.deepEqual(ts.measure(rows, '2026-12-24', 'k', capture + 3600000).reasons, ['expired_at_capture']);
  const unknown = rows.map(r => ({ ...r, Expiration: '2028-01-21' })); assert.deepEqual(ts.measure(unknown, '2028-01-21', 'k', capture).reasons, ['expiration_cutoff_unverified']);
});

test('forward, at-the-money IV and 25-delta skew are recovered from quotes, ignoring the feed IV column', async () => {
  const { consumer, calls } = setup(), out = await consumer.call('qqq_term_structure');
  assert.deepEqual(out.errors, []); assert.deepEqual(out.rows.map(r => r.expiration), ['2026-12-30', '2026-12-31', '2027-01-06']);
  for (const r of out.rows) {
    assert.equal(r.status, 'ok'); near(r.forward, 601, 1e-3); near(r.atm_iv.iv, smile(601), 2e-4, 'atm');
    near(r.put_25_delta.iv, smile(r.put_25_delta.strike), 3e-4, 'put'); near(r.call_25_delta.iv, smile(r.call_25_delta.strike), 3e-4, 'call');
    assert.ok(r.put_25_delta.strike < 601 && r.call_25_delta.strike > 601); near(r.skew_25_delta, r.put_25_delta.iv - r.call_25_delta.iv, 2e-6); assert.ok(r.skew_25_delta > 0);
    assert.equal(r.atm_iv.oldest_quote_at, new Date(CAPTURE).toISOString()); assert.equal(r.captured_at, new Date(CAPTURE).toISOString());
    assert.equal(r.oldest_input_at, new Date(CAPTURE).toISOString()); assert.deepEqual([r.view, r.freshness, r.stale_quotes], ['latest', 'fresh', 0]);
  }
  assert.equal(calls.length, 4, 'newest capture of each expiration only'); assert.equal(out.freshness.status, 'fresh');
});

test('a carry of any size does not leak into the skew', async () => {
  for (const forward of [600, 603, 607]) {
    const files = store(['2027-01-06']); files[name('2027-01-06')] = chain('2027-01-06', { forward, vol: () => 0.2 });
    const [r] = (await setup(files).consumer.call('qqq_term_structure')).rows; near(r.skew_25_delta, 0, 2e-4, `forward ${forward}`); near(r.atm_iv.iv, 0.2, 2e-4);
  }
});

test('tenors that are not collected are named and make the answer partial', async () => {
  let out = await setup().consumer.call('qqq_term_structure'); assert.equal(out.status, 'partial'); assert.equal(out.coverage.furthest_days, 8);
  assert.deepEqual(out.coverage.missing_tenors.map(t => t.tenor), ['about_one_month', 'about_three_months']);
  out = await setup(store(['2026-12-31', '2027-01-29', '2027-03-19'])).consumer.call('qqq_term_structure'); assert.deepEqual(out.coverage.missing_tenors, []); assert.equal(out.status, 'available');
});

test('one-sided, crossed and undated quotes are left out, and unbracketed levels are null', async () => {
  const run = async options => { const files = store(['2027-01-06']); files[name('2027-01-06')] = chain('2027-01-06', options); return (await setup(files).consumer.call('qqq_term_structure')).rows[0]; };
  let r = await run({ edit: q => q.strike === 575 ? { ...q, bid: '' } : q.strike === 630 ? { ...q, ask: 0.0001 } : q }); assert.equal(r.status, 'ok');
  r = await run({ low: 597, high: 640 }); assert.equal(r.put_25_delta, null); assert.equal(r.skew_25_delta, null); assert.deepEqual([r.status, r.reasons], ['partial', ['put_25_delta_not_bracketed']]);
  r = await run({ edit: q => ({ ...q, bidAt: '' }) }); assert.deepEqual([r.status, r.reasons, r.atm_iv], ['unavailable', ['no_two_sided_quotes'], null]);
  r = await run({ edit: q => q.type === 'call' && Math.abs(q.strike - SPOT) < 50 ? null : q }); assert.deepEqual([r.status, r.reasons], ['unavailable', ['too_few_paired_quotes_near_spot']]);
  assert.deepEqual(ts.measure(csv(`${HEAD.replace(',BidReceivedAt,AskReceivedAt', '')}\n2026-11-20,2026-11-27,600,call,QQQ261127C00600000,1,2,0.2,600\n`), '2026-11-27', 'k').reasons, ['quote_times_not_recorded']);
});

const DAY_OLD = new Date(CAPTURE - 86400000).toISOString();
const one = async options => { const files = store(['2027-01-06']); files[name('2027-01-06')] = chain('2027-01-06', options); return (await setup(files).consumer.call('qqq_term_structure')); };
test('one fresh strike cannot make day-old quotes fresh', async () => {
  // CM-32's review case: only strike 640 is current, every other quote is from a day earlier.
  const out = await one({ edit: q => q.strike === 640 ? q : { ...q, bidAt: DAY_OLD, askAt: DAY_OLD } }), [r] = out.rows;
  assert.deepEqual([r.status, r.reasons, r.atm_iv, r.put_25_delta, r.call_25_delta, r.skew_25_delta, r.forward], ['unavailable', ['quotes_near_spot_stale'], null, null, null, null, null]);
  assert.deepEqual([r.two_sided_quotes, r.stale_quotes, r.oldest_input_at, r.freshness], [162, 160, null, 'unknown']);
  assert.deepEqual([out.status, out.freshness.status, out.freshness.observed_at], ['partial', 'unknown', null]);
});

test('both sides of every parity and bracket quote are checked', async () => {
  const age = (when, side) => q => when(q) ? { ...q, ...(side === 'ask' ? { askAt: DAY_OLD } : { bidAt: DAY_OLD }) } : q;
  // Three of the five parity strikes with one old leg each: call bid, put ask, call ask.
  for (const side of ['bid', 'ask']) for (const type of ['call', 'put']) {
    const [r] = (await one({ edit: age(q => q.type === type && [599, 600, 601].includes(q.strike), side) })).rows;
    assert.deepEqual([r.status, r.reasons], ['unavailable', ['quotes_near_spot_stale']], `${type} ${side}`);
  }
  // Two old legs leave three current pairs; the forward still holds and only the level that needs them goes.
  let [r] = (await one({ edit: age(q => [600, 602].includes(q.strike), 'bid') })).rows;
  near(r.forward, 601, 1e-3); assert.deepEqual([r.status, r.reasons, r.atm_iv, r.stale_quotes], ['partial', ['atm_quotes_stale'], null, 4]); assert.ok(r.skew_25_delta > 0);
  assert.equal(r.oldest_input_at, new Date(CAPTURE).toISOString());
  const normalRow = (await one()).rows[0], [low, high] = normalRow.put_25_delta.between;
  [r] = (await one({ edit: age(q => q.strike === low, 'ask') })).rows;
  assert.deepEqual([r.status, r.reasons, r.put_25_delta, r.skew_25_delta], ['partial', ['put_25_delta_quotes_stale'], null, null], 'never widened to the next strikes'); assert.ok(r.atm_iv.iv > 0 && high > low);
  // A stale quote nothing depends on is counted, not a fault; two minutes is still current; a receipt after the capture is not.
  [r] = (await one({ edit: age(q => q.strike === 560, 'bid') })).rows; assert.deepEqual([r.status, r.stale_quotes], ['ok', 2]);
  const shifted = ms => ({ edit: q => ({ ...q, bidAt: new Date(CAPTURE + ms).toISOString() }) });
  assert.equal((await one(shifted(-120000))).rows[0].status, 'ok'); assert.equal((await one(shifted(-120001))).rows[0].status, 'unavailable'); assert.equal((await one(shifted(60000))).rows[0].status, 'unavailable');
});

test('one lagging expiration is reported and decides the overall freshness', async () => {
  const lagging = '2026-12-31', files = store(), old = Date.parse('2026-12-29T14:30:02Z');
  files['manifest.json'] = JSON.stringify({ weekly_expirations: { '2026-12-30': [name('2026-12-30')], [lagging]: [name(lagging, '20261229', '093002000000')] } });
  files[name(lagging, '20261229', '093002000000')] = chain(lagging, { capture: old });
  const out = await setup(files).consumer.call('qqq_term_structure');
  assert.deepEqual(out.rows.map(r => [r.expiration, r.status, r.freshness]), [['2026-12-30', 'ok', 'fresh'], [lagging, 'ok', 'stale']]);
  assert.deepEqual([out.status, out.freshness.status, out.freshness.observed_at], ['partial', 'stale', new Date(old).toISOString()]);
});

test('file names carry New York capture times', () => {
  assert.equal(new Date(ts.captureOf('2026-12-29', '114502123456')).toISOString(), '2026-12-29T16:45:02.123Z'); assert.equal(new Date(ts.captureOf('2026-07-15', '153001000000')).toISOString(), '2026-07-15T19:30:01.000Z');
});

test('daily history uses the last capture of each day for one expiration', async () => {
  const e = '2027-01-06', files = store([e]), days = ['20261222', '20261228', '20261229'];
  files['manifest.json'] = JSON.stringify({ weekly_expirations: { [e]: [...days.flatMap(d => [name(e, d, '154502000000'), name(e, d, '093002000000')])] } });
  for (const d of days) files[name(e, d, '154502000000')] = chain(e, { capture: Date.parse(`${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}T20:45:02Z`) });
  const { consumer, calls } = setup(files, Date.parse('2026-12-29T21:30:00Z'));
  let out = await consumer.call('qqq_term_structure', { expiration: e, history_days: 8 });
  assert.deepEqual(out.rows.map(r => [r.trade_date, r.status]), [['2026-12-22', 'ok'], ['2026-12-28', 'ok'], ['2026-12-29', 'ok']]); assert.ok(calls.every(k => !k.includes('_093002'))); assert.equal(out.freshness.status, 'idle');
  assert.ok(out.rows.every(r => r.view === 'historical' && r.freshness === 'historical')); assert.equal(out.actual.view, 'daily_history');
  // A file that repeats an earlier day's quotes is not that day's record.
  const repeated = { ...files, [name(e, '20261228', '154502000000')]: files[name(e, '20261222', '154502000000')] };
  assert.deepEqual((await setup(repeated, Date.parse('2026-12-29T21:30:00Z')).consumer.call('qqq_term_structure', { expiration: e, history_days: 8 })).rows.map(r => r.status), ['ok', 'unavailable', 'ok']);
  out = await consumer.call('qqq_term_structure', { expiration: e, history_days: 1 }); assert.deepEqual(out.rows.map(r => r.trade_date), ['2026-12-29']);
  out = await consumer.call('qqq_term_structure', { expiration: '2027-06-18' }); assert.equal(out.status, 'empty'); assert.equal(out.coverage.requested_expiration, 'not_published');
});

test('requests stay inside the limit and bad input or files fail closed', async () => {
  const many = Array.from({ length: 14 }, (_, i) => new Date(Date.parse('2026-12-30') + i * 86400000).toISOString().slice(0, 10)), wide = setup(store(many));
  const out = await wide.consumer.call('qqq_term_structure'); assert.equal(out.rows.length, 8); assert.ok(wide.calls.length <= LIMITS.requests);
  for (const bad of [{ history_days: 3 }, { expiration: '2027-01-06', history_days: 9 }, { expiration: '2027-02-30' }, { underlying: 'SPY' }]) assert.equal((await setup().consumer.call('qqq_term_structure', bad)).errors[0].code, 'invalid_filter');
  assert.equal((await setup({}).consumer.call('qqq_term_structure')).status, 'missing');
  for (const weekly of [null, { '2026-12-30': ['raw/weekly/20261230/other.csv'] }, { '2026-12-30': [name('2026-12-31')] }]) {
    const failed = await setup({ 'manifest.json': JSON.stringify({ weekly_expirations: weekly }) }).consumer.call('qqq_term_structure'); assert.equal(failed.status, 'failed'); assert.equal(failed.errors[0].code, 'incompatible_schema');
  }
  const swapped = store(['2026-12-30']); swapped[name('2026-12-30')] = chain('2026-12-31'); assert.equal((await setup(swapped).consumer.call('qqq_term_structure')).errors[0].code, 'incompatible_schema');
});

test('only QQQ chain files and the manifest are readable, and the tool is read-only', () => {
  permitted('manifest.json'); permitted(name('2026-12-30'));
  for (const key of ['manifests/weekly/SPY.json', 'raw/weekly-spy/20261230/spy_chain_20261229_114501633561.csv', 'raw/weekly/20261230/../x.csv', 'raw/qqq_chain_20261229.csv']) assert.throws(() => permitted(key));
  const tool = tools.find(t => t.name === 'qqq_term_structure'); assert.equal(tool.annotations.readOnlyHint, true); assert.equal(tool.inputSchema.additionalProperties, false);
});

const FAR = require('../tests/fixtures/far_tenors_v1.json');
test('the staged one- and three-month captures clear missing_tenors with no change here', async () => {
  const day = '2026-12-29', near = ['2026-12-30', '2026-12-31', '2027-01-04', '2027-01-05', '2027-01-06', '2027-01-08', '2027-01-11'], early = name => name.replace('114502', '093002');
  const files = {}, weekly = { ...FAR.weekly_expirations }; for (const e of near) { const key = early(name(e)); weekly[e] = [key]; files[key] = chain(e, { capture: Date.parse('2026-12-29T14:30:02Z') }); }
  for (const [key, lines] of Object.entries(FAR.files)) files[key] = lines.join('\n') + '\n';
  files['manifest.json'] = JSON.stringify({ weekly_expirations: weekly });
  const { consumer, calls } = setup(files, Date.parse('2026-12-29T14:40:00Z')), out = await consumer.call('qqq_term_structure');
  assert.deepEqual(out.errors, []); assert.deepEqual(out.coverage.missing_tenors, []); assert.equal(out.coverage.furthest_days, 92); assert.ok(calls.length <= LIMITS.requests);
  assert.deepEqual(out.rows.map(r => r.expiration), [...near.slice(0, 6), '2027-01-29', '2027-03-31'], 'both tenors stay when more expirations are published than fit');
  for (const r of out.rows.slice(-2)) { assert.equal(r.status, 'ok', r.reasons.join()); near2(r.atm_iv.iv, 0.2); near2(r.put_25_delta.iv, 0.2); assert.equal(r.trade_date, day); assert.equal(r.freshness, 'fresh'); }
  assert.equal(out.status, 'available');
});
const near2 = (a, b) => assert.ok(Math.abs(a - b) < 0.003, `${a} vs ${b}`);

test('an hourly expiration is judged against its own cadence', async () => {
  const run = async (minutes, e) => { const files = store(['2026-12-31', e]); files[name('2026-12-31')] = chain('2026-12-31'); return (await setup(files, CAPTURE + minutes * 60000).consumer.call('qqq_term_structure', { expiration: e })); };
  let out = await run(70, '2027-01-29'); assert.equal(out.freshness.status, 'fresh'); assert.equal(out.freshness.stale_after_seconds, 5400);
  assert.equal((await run(95, '2027-01-29')).freshness.status, 'stale'); out = await run(70, '2027-01-06'); assert.equal(out.freshness.status, 'stale'); assert.equal(out.freshness.stale_after_seconds, 2400);
});

test('a replaced monthly expiration is history, but a near one that stops is a delay', () => {
  const list = (e, ...days) => days.map(d => ({ day: d, key: e, captured: 0 })), of = (map, today) => { const { live, dormant } = ts.collected(Object.fromEntries(Object.entries(map).map(([e, d]) => [e, list(e, ...d)])), today); return [live, dormant]; };
  const day = '2026-12-29', prior = '2026-12-28';
  assert.deepEqual(of({ '2026-12-30': [day], '2027-01-22': [prior], '2027-01-29': [day] }, day), [['2026-12-30', '2027-01-29'], ['2027-01-22']], 'replaced by its neighbour');
  assert.deepEqual(of({ '2026-12-30': [day], '2027-01-29': [prior], '2027-03-31': [day] }, day), [['2026-12-30', '2027-01-29', '2027-03-31'], []], 'the other tenor is not a replacement');
  assert.deepEqual(of({ '2026-12-30': [day], '2027-01-29': ['2026-12-23'] }, day), [['2026-12-30'], ['2027-01-29']], 'gone for more than a session');
  assert.deepEqual(of({ '2026-12-30': [day], '2026-12-31': ['2026-12-22'] }, day), [['2026-12-30', '2026-12-31'], []], 'always collected this close to expiry');
});

test('the tenor ranges match the opt-in collector', t => {
  let text; try { text = require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'market_data', 'live_market', 'far_tenors.py'), 'utf8'); } catch { return t.skip('the collector source is not mounted here'); }
  const rows = [.../^TENORS = \((.*)\)$/m.exec(text)[1].matchAll(/\("(\w+)", \d+, (\d+), (\d+)\)/g)].map(m => [m[1], Number(m[2]), Number(m[3])]);
  assert.deepEqual(rows, ts.TENORS.slice(1).map(r => [...r]));
});

test('MCP dates each CSV capture and receipt independently on both QQQ tools', async () => {
  const far = '2027-01-13', near = '2027-01-12';
  const files = store([near, far]);
  const receipt = new Date(CAPTURE - 2000).toISOString();
  files[name(far)] = chain(far, { edit: r => ({ ...r, bidAt: receipt }) });
  const { call, tools } = await fixtureClient(files, CAPTURE + 53 * 60000);
  for (const name of ['qqq_term_structure', 'qqq_hedge_cost']) {
    assert.match(tools.find(t => t.name === name).description, /hourly beyond 14 days/);
    const distant = await call(name, { expiration: far });
    const row = distant.rows[0];
    assert.equal(row.capture_cadence_seconds, 3600);
    assert.equal(row.capture_age_seconds, 3180);
    assert.equal(row.age_seconds, 3182);
    assert.equal(row.time_basis, 'collector_receipt');
    assert.equal(row.stale_after_seconds, 5400);
    assert.equal(row.freshness, 'fresh');
    assert.equal(distant.freshness.age_seconds, row.age_seconds);
    const close = (await call(name, { expiration: near })).rows[0];
    assert.equal(close.capture_cadence_seconds, 900);
    assert.equal(close.stale_after_seconds, 2400);
    assert.equal(close.freshness, 'stale');
    for (const [age, status] of [[5400, 'fresh'], [5401, 'stale']]) {
      const client = await fixtureClient(files, CAPTURE + (age - 2) * 1000);
      assert.equal((await client.call(name, { expiration: far })).rows[0].freshness, status);
    }
  }
  const history = await call('qqq_term_structure', { expiration: far, history_days: 1 });
  assert.equal(history.rows[0].freshness, 'historical');
  assert.equal(history.freshness.status, 'historical');
  assert.equal((await call('qqq_term_structure', { expiration: '2026-12-29' })).status, 'empty');
});
