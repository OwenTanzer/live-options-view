'use strict';
// Read-only NASDAQ-100 snapshot tool: discover, query, filters, freshness,
// detail retention and failure modes. Fixture snapshot is synthetic; never
// represented as acquired market data.
const test = require('node:test');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError } = require('./source');
const { Protocol, tools } = require('./server');

const NOW = Date.parse('2026-11-23T15:00:00Z'); // Monday, 10:00 ET
const AS_OF = '2026-11-23T14:59:00Z';
const STOCK_BASIS = "Nasdaq latest reported move (after-hours move after the close)";
const INDEX_BASIS = 'regular-session move vs previous close';

function stock(symbol, price, pct, cap, extra = {}) {
  return { symbol, name: `${symbol} Inc.`, price, change: 1, percent_change: pct,
    percent_change_basis: STOCK_BASIS, market_cap: cap, rank: null,
    day_high: price + 1, day_low: price - 1, volume: 1000,
    change_1h_pct: 0.1, change_7d_pct: 2.0, news: [], status: 'available',
    price_basis: 'nasdaq_last_sale', provider_observed_at: null,
    freshness: { status: 'fresh', observed_at: AS_OF, age_seconds: 60,
      stale_after_seconds: 3600, basis: 'collector receipt' }, ...extra };
}

function snapshot(overrides = {}) {
  const stocks = [
    stock('AAPL', 350, 2.0, 5e12),
    stock('MSFT', 490, -0.5, 3.6e12),
    { ...stock('GOOG', null, null, null), price: null, change: null, percent_change: null,
      market_cap: null, day_high: null, day_low: null, volume: null,
      change_1h_pct: null, change_7d_pct: null, status: 'source_unavailable',
      freshness: { status: 'unknown', observed_at: null, age_seconds: null,
        stale_after_seconds: 3600, basis: 'collector receipt' } },
  ];
  stocks[0].rank = 1; stocks[1].rank = 2;
  return { schema_version: 1, dataset: 'nasdaq_snapshot', as_of: AS_OF, generated_at: AS_OF,
    universe: { source: 'Nasdaq official list-type/nasdaq100 API', as_of: '2026-11-23', listings: 101, companies: 100 },
    index: { symbol: 'NDX', status: 'available', level: 27000, change: 200, percent_change: 0.8,
      percent_change_basis: INDEX_BASIS, previous_close: 26800, day_high: 27100, day_low: 26900,
      market_status: { status: 'open', reason: 'in_session' }, price_basis: 'nasdaq_last_sale',
      provider_observed_at: null,
      freshness: { status: 'fresh', observed_at: AS_OF, age_seconds: 60, stale_after_seconds: 3600, basis: 'collector receipt' },
      breadth: { advancers: 2, decliners: 1, unchanged: 0 },
      top_gainers: [{ symbol: 'AAPL', percent_change: 2.0 }],
      top_losers: [{ symbol: 'MSFT', percent_change: -0.5 }] },
    stocks,
    coverage: { listings: 101, available: 2, source_unavailable: 1, with_news: 0, with_candles: 0 },
    sources: { prices: 'Nasdaq official quote API (api.nasdaq.com)' },
    session: { model: 'US equity session, weekdays 09:30-16:00 America/New_York', status: { status: 'open', reason: 'in_session' } },
    ...overrides };
}

function setup({ files = null, now = () => NOW } = {}) {
  const store = files ?? { 'nasdaq/latest.json': JSON.stringify(snapshot()) };
  const source = new Source({ read: async key => {
    if (!Object.hasOwn(store, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key);
    return store[key];
  } });
  return { consumer: new Consumer(source, { now }), store };
}

test('discovery lists nasdaq_snapshot with its contract and freshness', async () => {
  const { consumer } = setup();
  const out = await consumer.call('discover_sources');
  const cap = out.capabilities.find(c => c.dataset === 'nasdaq_snapshot');
  assert.ok(cap);
  assert.equal(cap.availability, 'available');
  assert.equal(cap.source_locator, 'nasdaq/latest.json');
  assert.ok(cap.fields.includes('percent_change_basis'));
  assert.ok(cap.filters.includes('symbols'));
  assert.equal(cap.freshness.status, 'fresh');
  assert.equal(cap.actual.listings, 101);
  assert.equal(cap.actual.index_level, 27000);
});

test('nasdaq_snapshot returns rows, index block and distinct percent bases', async () => {
  const { consumer } = setup();
  const out = await consumer.call('nasdaq_snapshot');
  assert.equal(out.dataset, 'nasdaq_snapshot');
  assert.equal(out.status, 'partial'); // one source-unavailable row in the fixture
  assert.equal(out.rows.length, 3);
  assert.equal(out.index.symbol, 'NDX');
  assert.equal(out.index.percent_change_basis, INDEX_BASIS);
  assert.equal(out.rows[0].percent_change_basis, STOCK_BASIS);
  assert.notEqual(out.rows[0].percent_change_basis, out.index.percent_change_basis);
  assert.equal(out.coverage.available, 2);
  assert.equal(out.coverage.source_unavailable, 1);
  assert.equal(out.coverage.advancers, 2);
  assert.equal(out.receipt_freshness.status, 'fresh');
  assert.equal(out.freshness.status, 'unknown');
  assert.equal(out.actual.payload_sha256.length, 64);
  assert.ok(out.rows[0].detail_reference);
});

test('symbols filter, percent sort and unmatched symbols stay explicit', async () => {
  const { consumer } = setup();
  const one = await consumer.call('nasdaq_snapshot', { symbols: ['MSFT'] });
  assert.equal(one.rows.length, 1);
  assert.equal(one.rows[0].symbol, 'MSFT');
  assert.deepEqual(one.unmatched_symbols, []);
  const sorted = await consumer.call('nasdaq_snapshot', { sort: 'percent_desc' });
  assert.deepEqual(sorted.rows.map(r => r.symbol), ['AAPL', 'MSFT', 'GOOG']);
  const missing = await consumer.call('nasdaq_snapshot', { symbols: ['AAPL', 'ZZZZ'] });
  assert.equal(missing.rows.length, 1);
  assert.deepEqual(missing.unmatched_symbols, [{ symbol: 'ZZZZ', status: 'not_in_nasdaq_100' }]);
  assert.ok(missing.warnings.some(w => w.includes('ZZZZ')));
});

test('detail follows a retained nasdaq row without refetching latest', async () => {
  const { consumer, store } = setup();
  const first = await consumer.call('nasdaq_snapshot', { symbols: ['AAPL'] });
  store['nasdaq/latest.json'] = JSON.stringify(snapshot({ as_of: '2026-11-23T15:30:00Z' }));
  const out = await consumer.call('result_detail', { reference: first.rows[0].detail_reference });
  assert.equal(out.status, 'available');
  assert.equal(out.row.symbol, 'AAPL');
  assert.equal(out.row.price, 350);
  assert.equal(out.actual.as_of, AS_OF);
});

test('missing publication is missing, not failed; bad schema fails closed', async () => {
  const { consumer } = setup({ files: {} });
  const missing = await consumer.call('nasdaq_snapshot');
  assert.equal(missing.status, 'missing');
  assert.equal(missing.errors[0].code, 'missing_artifact');
  const bad = setup({ files: { 'nasdaq/latest.json': JSON.stringify(snapshot({
    index: { ...snapshot().index, percent_change_basis: STOCK_BASIS } })) } });
  const out = await bad.consumer.call('nasdaq_snapshot');
  assert.equal(out.status, 'failed');
  assert.equal(out.errors[0].code, 'incompatible_schema');
});

test('snapshot older than the hourly cadence is stale, not fresh', async () => {
  const { consumer } = setup({ now: () => NOW + 2 * 3600 * 1000 });
  const out = await consumer.call('nasdaq_snapshot');
  assert.equal(out.freshness.status, 'stale');
  assert.equal(out.freshness.stale_after_seconds, 3600);
});

test('dynamic membership: a snapshot with a changed listing count still validates', async () => {
  // The collector re-fetches the live constituent list every run, so the
  // listing count is whatever the index holds now — not hard-coded 101.
  // A snapshot with 100 listings (and the same 3 fixture rows) must read
  // fine; a snapshot whose rows exceed its declared listings must not.
  const { consumer } = setup({ files: { 'nasdaq/latest.json': JSON.stringify(snapshot({
    universe: { source: 'Nasdaq official list-type/nasdaq100 API', as_of: '2026-11-23',
      listings: 100, companies: 99 },
    coverage: { listings: 100, available: 2, source_unavailable: 1, with_news: 0, with_candles: 0 },
  })) } });
  const out = await consumer.call('nasdaq_snapshot');
  assert.equal(out.status, 'partial');
  assert.equal(out.rows.length, 3);
  assert.equal(out.coverage.listings, 100);
  const bad = setup({ files: { 'nasdaq/latest.json': JSON.stringify(snapshot({
    universe: { source: 'Nasdaq official list-type/nasdaq100 API', as_of: '2026-11-23',
      listings: 2, companies: 2 },
  })) } });
  const failed = await bad.consumer.call('nasdaq_snapshot');
  assert.equal(failed.status, 'failed');
  assert.equal(failed.errors[0].code, 'incompatible_schema');
});

test('tools/list exposes nine read-only tools including nasdaq_snapshot', async () => {
  assert.equal(new Set(tools.map(t => t.name)).size, tools.length);
  const entry = tools.find(t => t.name === 'nasdaq_snapshot');
  assert.ok(entry);
  assert.equal(entry.annotations.readOnlyHint, true);
  assert.equal(entry.inputSchema.additionalProperties, false);
  const { consumer } = setup();
  const p = new Protocol(consumer);
  await p.handle({ jsonrpc: '2.0', id: 1, method: 'initialize',
    params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
  await p.handle({ jsonrpc: '2.0', method: 'notifications/initialized' });
  const out = await p.handle({ jsonrpc: '2.0', id: 2, method: 'tools/call',
    params: { name: 'nasdaq_snapshot', arguments: { symbols: ['AAPL'], limit: 1 } } });
  assert.equal(out.result.isError, false);
  assert.equal(JSON.parse(out.result.content[0].text).rows[0].symbol, 'AAPL');
});

const REFERENCE = { basis: 'Yahoo daily bars: split-adjusted, not dividend-adjusted', session: '2026-11-23', price: 350, change_5d_pct: 1.5, change_5d_from: '2026-11-16', change_20d_pct: null, change_20d_from: null,
  high_52w: 400, from_high_52w_pct: -12.5, average_volume_20d: 1000, average_volume_from: '2026-10-23', average_volume_to: '2026-11-20' };
const PACE = { basis: 'Yahoo regular-session minute bars, same minutes of each day', session: '2026-11-23', through: '2026-11-23T09:59:00-05:00', minutes: 29, volume: 300, typical_volume: 200, ratio: 1.5, typical_sessions: ['2026-11-18', '2026-11-19', '2026-11-20'] };
const withFields = fields => { const p = snapshot(); Object.assign(p.stocks[0], fields[0]); Object.assign(p.stocks[1], fields[1] ?? {}); return setup({ files: { 'nasdaq/latest.json': JSON.stringify(p) } }).consumer; };

test('multi-day context and volume pace pass through with counts and units', async () => {
  const out = await withFields([{ daily_reference: REFERENCE, volume_pace: PACE }, { daily_reference: { ...REFERENCE, average_volume_20d: null, average_volume_from: null, average_volume_to: null }, volume_pace: null }]).call('nasdaq_snapshot', {});
  assert.deepEqual(out.errors, []); const [aapl, msft] = out.rows; assert.deepEqual(aapl.daily_reference, REFERENCE); assert.deepEqual(aapl.volume_pace, PACE); assert.equal(msft.volume_pace, null);
  assert.deepEqual(out.coverage.volume_fields, { status: 'published', with_daily_reference: 2, with_volume_pace: 1, withheld: [] }); assert.ok(out.units['volume_pace.ratio']);
});

test('a snapshot from before those fields is unchanged', async () => {
  const out = await setup().consumer.call('nasdaq_snapshot', {}); assert.deepEqual(out.errors, []);
  assert.equal(out.coverage.volume_fields.status, 'not_in_this_snapshot'); for (const r of out.rows) { assert.ok(!Object.hasOwn(r, 'daily_reference')); assert.ok(!Object.hasOwn(r, 'volume_pace')); }
});

test('a volume field that does not add up is withheld without losing the price', async () => {
  for (const [field, value] of [['volume_pace', { ...PACE, ratio: 1.6 }], ['volume_pace', { ...PACE, typical_volume: 0, ratio: 0 }], ['volume_pace', { ...PACE, typical_sessions: ['2026-11-20'] }], ['volume_pace', { ...PACE, typical_sessions: ['2026-11-19', '2026-11-20', '2026-11-23'] }], ['volume_pace', 1],
    ['daily_reference', { ...REFERENCE, average_volume_to: '2026-11-23' }], ['daily_reference', { ...REFERENCE, change_5d_from: null }], ['daily_reference', { ...REFERENCE, average_volume_20d: 0 }], ['daily_reference', []]]) {
    const out = await withFields([{ daily_reference: REFERENCE, volume_pace: PACE, [field]: value }]).call('nasdaq_snapshot', {});
    assert.deepEqual(out.errors, []); assert.equal(out.rows[0].price, 350); assert.equal(out.rows[0][field], null, JSON.stringify(value)); assert.deepEqual(out.coverage.volume_fields.withheld, [{ symbol: 'AAPL', field }]); assert.match(out.warnings.at(-2) + out.warnings.at(-1), /withheld/);
  }
  const zero = await withFields([{ volume_pace: { ...PACE, typical_volume: 0, ratio: null } }, { volume_pace: { ...PACE, volume: 0, ratio: 0 } }]).call('nasdaq_snapshot', {}); assert.deepEqual(zero.coverage.volume_fields.withheld, []);
});

test('overnight Yahoo fallback preserves capture evidence and ages stock and index at query', async () => {
  const priced = {price_provider:'yahoo_finance', price_basis:'yahoo_regular_market_price',
    provider_observed_at: AS_OF, collector_received_at:'2026-11-23T14:59:02Z', percent_change:null};
  const p = snapshot();
  p.stocks = p.stocks.map(r => r.status === 'available' ? {...r, ...priced} : r);
  Object.assign(p.index, priced, {breadth:{advancers:0,decliners:0,unchanged:0}});
  const {consumer} = setup({files:{'nasdaq/latest.json':JSON.stringify(p)}, now:() => Date.parse('2026-11-24T09:00:00Z')});
  const out = await consumer.call('nasdaq_snapshot');
  for (const row of [out.index, out.rows[0]]) {
    assert.equal(row.price_provider, 'yahoo_finance');
    assert.equal(row.provider_observed_at, AS_OF);
    assert.equal(row.collector_received_at, priced.collector_received_at);
    assert.equal(row.freshness_at_capture.status, 'fresh');
    assert.equal(row.freshness.status, 'stale');
    assert.equal(row.freshness.age_seconds, 64860);
  }
  assert.equal(out.index.market_status_at_capture.status, 'open');
  assert.equal(out.index.market_status.status, 'closed');
  assert.equal(out.index.breadth, null);
  assert.equal(out.coverage.with_percent_change, 0);
  assert.equal(out.coverage.advancers, null);
  const detail = await consumer.call('result_detail', {reference:out.rows[0].detail_reference});
  assert.deepEqual(detail.row.freshness, out.rows[0].freshness);
});

test('a fresh receipt never certifies untimed, future or stale prices', async () => {
  const p = snapshot();
  p.index.provider_observed_at = AS_OF;
  p.stocks[0].collector_received_at = AS_OF;
  p.stocks[1].provider_observed_at = '2026-11-23T13:00:00Z';
  const query = () => setup({files:{'nasdaq/latest.json':JSON.stringify(p)}}).consumer.call('nasdaq_snapshot');
  const out = await query();
  assert.equal(out.receipt_freshness.status, 'fresh');
  assert.equal(out.freshness.status, 'stale');
  assert.equal(out.index.market_status.status, 'open');
  assert.equal(out.index.freshness.status, 'fresh');
  assert.deepEqual(out.rows.map(r => r.freshness.status), ['unknown','stale','unknown']);
  for (const invalid of ['2026-11-23', '2026-11-23T14:59:10', '2026-11-23T15:00:01Z']) {
    p.stocks[0].provider_observed_at = invalid;
    assert.equal((await query()).rows[0].freshness.status, 'unknown');
  }
});

test('stock and NDX reject impossible civil dates before timezone conversion', async () => {
  const now = () => Date.parse('2026-12-01T15:00:00Z');
  for (const at of ['2026-11-31T14:59:00Z', '2026-11-31T09:59:00.123456-05:00',
    '2026-02-29T12:00:00Z', '2026-11-30T24:00:00Z', '2026-12-01T15:00:00+24:00']) {
    const p = snapshot();
    p.stocks[0].provider_observed_at = p.index.provider_observed_at = at;
    const {consumer} = setup({now, files:{'nasdaq/latest.json':JSON.stringify(p)}});
    const out = await consumer.call('nasdaq_snapshot');
    for (const row of [out.rows[0], out.index]) {
      assert.equal(row.provider_observed_at, at);
      assert.equal(row.freshness.status, 'unknown', at);
      assert.equal(row.freshness.observed_at, null);
      assert.equal(row.freshness.age_seconds, null);
      assert.equal(row.freshness_at_capture.status, 'fresh');
    }
  }
});

test('valid local leap day and fractional timestamps survive UTC day changes', async () => {
  const p = snapshot();
  p.stocks[0].provider_observed_at = '2024-02-29T23:59:00.123456-05:00';
  p.index.provider_observed_at = '2024-03-01T10:29:00.123456789+05:30';
  const now = () => Date.parse('2024-03-01T05:00:00Z');
  const {consumer} = setup({now, files:{'nasdaq/latest.json':JSON.stringify(p)}});
  const out = await consumer.call('nasdaq_snapshot');
  for (const row of [out.rows[0], out.index]) {
    assert.equal(row.freshness.status, 'fresh');
    assert.equal(row.freshness.observed_at, row.provider_observed_at);
    assert.equal(row.freshness.age_seconds, 59.877);
  }
});

test('Dec 30 published clocks and chart templates, synthetic prices and titles', async () => {
  const p = snapshot({as_of:'2026-12-30T20:12:34.010335+00:00'});
  p.index.provider_observed_at = '2026-12-30T20:12:30+00:00';
  p.stocks[0].provider_observed_at = '2026-12-30T20:12:22+00:00';
  const story = {title:'How to read an interactive stock chart'};
  p.stocks[1] = stock('CCEP', 10, 1, 1000, {
    provider_observed_at:'2026-12-30T20:11:02+00:00',
    news:[{title:'Example (CCEP) Interactive Stock Chart - Yahoo Finance UK'},
      {title:'Example (CCEP) interactive stock chart - Yahoo Finance - Yahoo! Finance Canada'},story]
  });
  const {consumer} = setup({files:{'nasdaq/latest.json':JSON.stringify(p)},now:()=>Date.parse('2026-12-30T21:12:10.010Z')});
  const out = await consumer.call('nasdaq_snapshot',{symbols:['CCEP','AAPL']});
  assert.equal(out.receipt_freshness.age_seconds,3576);
  assert.equal(out.freshness.status,'stale');
  assert.equal(out.freshness.observed_at,p.stocks[1].provider_observed_at);
  assert.equal(out.coverage.chart_pages_excluded,2);
  const row = out.rows.find(r=>r.symbol==='CCEP');
  assert.deepEqual(row.news,[story]);
  const detail = await consumer.call('result_detail',{reference:row.detail_reference});
  assert.deepEqual(detail.row.news,[story]);
  assert.equal(detail.freshness.status,'stale');
  assert.equal((await consumer.call('nasdaq_snapshot',{symbols:['AAPL']})).freshness.status,'fresh');
});

test('Yahoo stock pace preserves full days independently of QQQ stream gaps', async () => {
  const good = {...PACE,session:'2026-12-30',through:'2026-12-30T09:59:00-05:00',
    typical_sessions:['2026-12-23','2026-12-28','2026-12-29']};
  for (const [day,reason] of [['24','shortened_session'],['28','duplicate_session'],['25','unverified_exchange_session']]) {
    const bad = {...good,typical_sessions:['2026-12-23','2026-12-'+day,'2026-12-28']};
    const out = await withFields([{volume_pace:good},{volume_pace:bad}]).call('nasdaq_snapshot',{});
    assert.deepEqual(out.rows[0].volume_pace,good);
    assert.equal(out.rows[1].volume_pace,null);
    assert.deepEqual(out.coverage.volume_fields.withheld,[{symbol:'MSFT',field:'volume_pace',reason,typical_sessions:bad.typical_sessions}]);
  }
});
