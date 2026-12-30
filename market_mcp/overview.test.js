'use strict';
const test = require('node:test'); const assert = require('node:assert/strict');
const { Consumer } = require('./consumer'); const { Source, DataError, permitted } = require('./source');
const { Protocol, tools } = require('./server'); const { fixtures, NOW } = require('./fixtures');
const KEY = 'intraday/prices.json';

function setup({ files = fixtures(), now = () => NOW } = {}) {
  const source = new Source({ read: async key => { if (!Object.hasOwn(files, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return files[key]; } });
  return { consumer: new Consumer(source, { now }), files };
}
function edit(files, fn) { const v = JSON.parse(files[KEY]); fn(v); files[KEY] = JSON.stringify(v); }
const by = out => Object.fromEntries(out.rows.map(r => [r.label, r]));

test('price strip is allowlisted and market_overview is a read-only tool', () => {
  assert.doesNotThrow(() => permitted(KEY));
  assert.throws(() => permitted('intraday/prices.json.bak'));
  assert.throws(() => permitted('intraday/overview.json'));
  const tool = tools.find(t => t.name === 'market_overview');
  assert.ok(tool.annotations.readOnlyHint && tool.inputSchema.additionalProperties === false);
});

test('DXLink rows keep producer percent, gain identity, unit and consumer-derived dollar change', async () => {
  const { consumer } = setup(); const r = by(await consumer.call('market_overview', { limit: 50 }));
  assert.equal(r.AAPL.id, 'AAPL'); assert.equal(r.AAPL.change.status, 'partial');
  assert.ok(r.AAPL.change.reasons.includes('observation_and_reference_session_unverified'));
  assert.equal(r.AAPL.change.percent, 1); assert.equal(r.AAPL.change.absolute, 2); assert.equal(r.AAPL.change.absolute_unit, 'USD');
  assert.equal(r.AAPL.freshness.status, 'fresh'); assert.equal(r.AAPL.freshness.live, false);
  assert.equal(r.QQQ.id, 'etf.qqq'); assert.equal(r.QQQ.instrument_type, 'equity_etf');
  assert.equal(r.USO.asset_class, 'etf'); assert.equal(r.USO.instrument_type, 'commodity_pool_etp');
});

test('10Y is normalized from the CBOE x10 scale and moves in bps, not percent', async () => {
  const { consumer } = setup(); const y = by(await consumer.call('market_overview', { asset_class: 'rates' }))['10Y'];
  assert.equal(y.price, 4.05); assert.equal(y.previous_close, 4); assert.equal(y.raw_price, 40.5);
  assert.equal(y.change.bps, 5); assert.equal(y.change.percent, null); assert.equal(y.unit, 'percent');
});

test('a yfinance 10Y fill is taken at scale 1 but has no change and no live label', async () => {
  const { consumer, files } = setup();
  edit(files, p => { p.prices['10Y'] = { price: 4.1, bid: null, ask: null, prev_close: null, chg_pct: null, volume: null, source: 'yfinance', quote_ts: null }; });
  const y = by(await consumer.call('market_overview', { asset_class: 'rates' }))['10Y'];
  assert.equal(y.price, 4.1); assert.equal(y.change.status, 'unavailable'); assert.equal(y.freshness.status, 'unknown_time'); assert.equal(y.freshness.live, false);
});

test('yen futures keep USD-per-JPY units and are not presented as spot USD/JPY', async () => {
  const { consumer } = setup(); const out = await consumer.call('market_overview', { asset_class: 'fx' });
  const j = by(out)['JPY/USD'];
  assert.equal(j.id, 'fut.6j'); assert.equal(j.unit, 'USD_per_JPY');
  assert.equal(j.change.status, 'unavailable'); assert.ok(j.change.reasons.includes('contract_unresolved'));
  const spot = await consumer.call('market_overview', { symbols: ['fx.usdjpy'] });
  assert.equal(spot.rows.length, 1); assert.equal(spot.rows[0].price, null); assert.equal(spot.rows[0].id, 'fx.usdjpy'); assert.ok(spot.gaps.length);
});

test('Yahoo yen spot and originless carried yen are never labeled CME futures', async () => {
  const s = setup();
  edit(s.files, p => { p.prices['JPY/USD'] = {price:0.0067,bid:0.0065,prev_close:0.0066,chg_pct:null,source:'yfinance',source_symbol:'JPYUSD=X',price_basis:'undated_last_price',quote_ts:null}; });
  const spot = by(await s.consumer.call('market_overview', {symbols:['fx.jpyusd']}))['JPY/USD'];
  assert.equal(spot.id, 'fx.jpyusd'); assert.equal(spot.instrument_type, 'spot_fx'); assert.equal(spot.unit, 'USD_per_JPY');
  assert.equal(spot.previous_close, null); assert.equal(spot.bid, null);
  assert.equal(spot.change.status, 'unavailable'); assert.equal(spot.freshness.live, false);
  edit(s.files, p => { p.prices['JPY/USD'] = {price:0.0067,source:'last-known',stale:true,quote_ts:'2026-10-02T15:00:00Z'}; });
  const carried = by(await s.consumer.call('market_overview', {symbols:['unknown.jpyusd']}))['JPY/USD'];
  assert.equal(carried.id, 'unknown.jpyusd'); assert.equal(carried.price, null);
  assert.ok(carried.change.reasons.includes('unknown_instrument_identity'));
});

test('source identity conflicts fail instead of substituting a different instrument', async () => {
  const s = setup(); edit(s.files, p => { p.prices['JPY/USD'].source_symbol = 'JPYUSD=X'; });
  const out = await s.consumer.call('market_overview');
  assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema');
});

test('DXLink cannot claim an undated Yahoo price basis', async () => {
  const s = setup(); edit(s.files, p => { p.prices.AAPL.price_basis = 'undated_last_price'; });
  const out = await s.consumer.call('market_overview', {symbols:['AAPL']});
  assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema');
  assert.match(out.errors[0].message, /Price basis conflicts with source/);
});

test('undated yfinance fills are never live and never get a synthesized change', async () => {
  const { consumer } = setup(); const r = by(await consumer.call('market_overview', { limit: 50 }));
  for (const label of ['VIX', 'OVX', 'KOSPI', 'BTC/USD']) {
    assert.equal(r[label].source, 'yfinance'); assert.equal(r[label].observed_at, null);
    assert.equal(r[label].freshness.status, 'unknown_time'); assert.equal(r[label].freshness.live, false);
    assert.equal(r[label].change.status, 'unavailable'); assert.equal(r[label].change.percent, null);
    assert.ok(r[label].change.reasons.includes('undated_fallback'));
    assert.ok(r[label].warnings.some(w => /Not a live observation/.test(w)));
  }
});

test('last-known carry-forward is stale with no change', async () => {
  const { consumer } = setup(); const a = by(await consumer.call('market_overview', { symbols: ['AMZN'] })).AMZN;
  assert.equal(a.freshness.status, 'stale'); assert.equal(a.freshness.live, false);
  assert.equal(a.change.status, 'unavailable'); assert.ok(a.change.reasons.includes('last_known_price'));
  assert.equal(a.observed_at, null); assert.equal(a.collector_received_at, '2026-10-02T14:00:00Z');
});

test('requested assets missing from the strip are named gaps, never zero rows', async () => {
  const { consumer } = setup(); const out = await consumer.call('market_overview', { limit: 50 });
  const ids = out.gaps.map(g => g.id);
  for (const id of ['idx.spx', 'idx.ndx', 'fut.cl', 'fx.eurusd']) assert.ok(ids.includes(id), id);
  assert.equal(out.status, 'partial');
  assert.ok(out.rows.filter(r => ids.includes(r.id)).every(r => r.price === null));
});

test('filters, sorting over all matching rows and unknown symbols', async () => {
  const { consumer } = setup();
  const eq = await consumer.call('market_overview', { asset_class: 'equity', sort: 'percent_desc', limit: 2 });
  assert.deepEqual(eq.rows.map(r => r.label), ['META', 'TSLA']); assert.equal(eq.pagination.total, 36);
  const asc = await consumer.call('market_overview', { asset_class: 'equity', sort: 'percent_asc', limit: 50 });
  assert.ok(asc.rows.findIndex(r => r.label === 'AMZN') >= 6); // unavailable percentages sort last, including unpublished candidates
  const out = await consumer.call('market_overview', { symbols: ['SPY', 'etf.qqq', 'idx.spx', 'ZZZZ'] });
  assert.deepEqual(out.rows.map(r => r.label), ['QQQ', 'SPY']);
  assert.deepEqual(out.gaps.map(g => g.id), ['idx.spx']);
  assert.deepEqual(out.unmatched_symbols, [{ symbol: 'ZZZZ', status: 'not_in_price_strip' }]);
  for (const bad of [{ asset_class: 'bonds' }, { symbols: [] }, { symbols: ['../x'] }, { sort: 'random' }, { url: 'https://x' }, { group: 'technology' }])
    assert.equal((await consumer.call('market_overview', bad)).errors[0].code, 'invalid_filter', JSON.stringify(bad));
});

test('discovered instrument ids and asset-class gaps are selectable', async () => {
  const {consumer} = setup();
  const yieldRow = await consumer.call('market_overview', {symbols:['yld.us10y.cboe_tnx']});
  assert.deepEqual(yieldRow.rows.map(r => r.label), ['10Y']);
  const selectedMissing = await consumer.call('market_overview', {symbols:['MSFT']});
  assert.equal(selectedMissing.rows[0].price, null); assert.equal(selectedMissing.gaps[0].id, 'MSFT');
  const rates = await consumer.call('market_overview', {asset_class:'rates'});
  assert.ok(rates.gaps.some(g => g.id === 'yld.us02y.cmt'));
  const fx = await consumer.call('market_overview', {asset_class:'fx'});
  assert.ok(fx.gaps.some(g => g.id === 'fx.usdjpy'));
  const commodities = await consumer.call('market_overview', {asset_class:'commodity'});
  assert.ok(commodities.gaps.some(g => g.id === 'fut.cl'));
});

test('collector receipt is separate from provider observation; old, future and closed readings are not live', async () => {
  const s = setup();
  let a = by(await s.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.observed_at, null); assert.equal(a.collector_received_at, '2026-10-02T16:09:55Z');
  assert.equal(a.freshness.market_state, 'regular'); assert.equal(a.freshness.live, false);
  edit(s.files, p => { delete p.prices.AAPL.price_basis; });
  a = by(await s.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.freshness.live, false); assert.ok(a.warnings.some(w => /Legacy strip/.test(w)));
  edit(s.files, p => { p.prices.AAPL.price_basis = 'last_trade'; p.prices.AAPL.quote_ts = '2026-10-02T16:12:00Z'; });
  a = by(await s.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.freshness.status, 'invalid_time'); assert.equal(a.freshness.age_seconds, null);
  assert.equal(a.freshness.live, false); assert.equal(a.change.status, 'unavailable');
  const sunday = setup({now:() => Date.parse('2026-10-04T16:10:00Z')});
  edit(sunday.files, p => { p.prices.AAPL.quote_ts = '2026-10-04T16:09:55Z'; });
  a = by(await sunday.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.freshness.market_state, 'closed'); assert.equal(a.freshness.status, 'closed'); assert.equal(a.freshness.live, false);
  edit(sunday.files, p => { p.feed_stale = true; });
  a = by(await sunday.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.freshness.live, false);
});

test('even small future receipt or collector-cycle skew cannot assert live freshness', async () => {
  const s = setup();
  edit(s.files, p => { p.prices.AAPL.quote_ts = '2026-10-02T16:10:20Z'; });
  let out = await s.consumer.call('market_overview', {symbols:['AAPL']});
  let a = out.rows[0];
  assert.equal(a.freshness.status, 'invalid_time'); assert.equal(a.freshness.age_seconds, null);
  assert.equal(a.freshness.live, false); assert.equal(a.change.status, 'unavailable');
  edit(s.files, p => { p.prices.AAPL.quote_ts = '2026-10-02T16:09:55Z'; p.timestamp = '2026-10-02T16:10:20Z'; });
  out = await s.consumer.call('market_overview', {symbols:['AAPL']}); a = out.rows[0];
  assert.equal(out.freshness.status, 'invalid_time');
  assert.equal(a.freshness.status, 'invalid_time'); assert.equal(a.freshness.live, false);
  const discovery = await s.consumer.call('discover_sources');
  assert.equal(discovery.capabilities[4].freshness.status, 'invalid_time');
});

test('equity session labels cover premarket, postmarket, holiday, shortened-session uncertainty and DST', async () => {
  for (const [stamp, expected] of [
    ['2026-10-02T13:00:00Z','premarket'],
    ['2026-10-02T20:01:00Z','postmarket'],
    ['2026-11-26T16:00:00Z','closed'],
    ['2026-11-27T19:00:00Z','unknown'],
    ['2026-12-23T16:00:00Z','unknown'],
    ['2026-12-22T16:00:00Z','regular'],
    ['2026-11-02T14:31:00Z','regular'],
  ]) {
    const s = setup({now:() => Date.parse(stamp)});
    edit(s.files, p => { p.timestamp = stamp; p.prices.AAPL.quote_ts = stamp; });
    const a = by(await s.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
    assert.equal(a.freshness.market_state, expected, stamp);
    assert.equal(a.freshness.live, false, stamp); // legacy receipt-only evidence
    if (expected === 'premarket' || expected === 'postmarket') {
      assert.equal(a.change.status, 'partial', stamp);
      assert.equal(a.change.current_session, null);
      assert.equal(a.change.collector_receipt_window, expected);
      assert.ok(a.change.reasons.includes('extended_receipt_window_reference_session_unverified'));
    }
  }
});

test('the session close is 13:00 on verified early closes, 16:00 otherwise and unknown off the calendar', t => {
  const { closeMinute, EARLY_CLOSES, tradingDayList } = require('./overview'), fs = require('node:fs'), path = require('node:path');
  assert.deepEqual(['2026-12-24', '2026-12-29', '2026-12-25', '2026-12-26', '2028-07-03', 'constructor'].map(closeMinute), [780, 960, null, null, null, null]);
  assert.ok(EARLY_CLOSES.every(d => tradingDayList.includes(d)));
  const file = path.join(__dirname, '../market_data/live_market/price_sessions.py'); if (!fs.existsSync(file)) return t.skip('collector source is not in the image');
  const table = fs.readFileSync(file, 'utf8').match(/EQUITY_EARLY_CLOSES[^{]*\{([^}]*)\}/)[1], found = [...table.matchAll(/date\((\d+), (\d+), (\d+)\): \((\d+), (\d+)\)/g)].map(m => m.slice(1).map(Number));
  assert.deepEqual(found.map(([y, m, d, h, min]) => [`${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`, h * 60 + min]), EARLY_CLOSES.map(d => [d, 780]));
});

test('a zero previous close keeps absolute change but has no percent change', async () => {
  const s = setup(); edit(s.files, p => { p.prices.AAPL.prev_close = 0; p.prices.AAPL.chg_pct = null; });
  const a = by(await s.consumer.call('market_overview', {symbols:['AAPL']})).AAPL;
  assert.equal(a.change.status, 'partial'); assert.equal(a.change.absolute, 202);
  assert.equal(a.change.percent, null); assert.ok(a.change.reasons.includes('zero_reference'));
});

test('inconsistent producer percent and invalid prices cannot become a market move', async () => {
  const s = setup(); edit(s.files, p => { p.prices.AAPL.chg_pct = 40; p.prices.QQQ.price = -1; });
  const out = by(await s.consumer.call('market_overview', {symbols:['AAPL','QQQ']}));
  assert.equal(out.AAPL.change.absolute, 2); assert.equal(out.AAPL.change.percent, null);
  assert.ok(out.AAPL.change.reasons.includes('producer_percent_mismatch'));
  assert.equal(out.QQQ.price, null); assert.equal(out.QQQ.change.status, 'unavailable');
  assert.equal(out.QQQ.freshness.live, false);
});

test('query-time age turns old DXLink rows stale; feed_stale and unmapped labels are surfaced', async () => {
  const { consumer } = setup({ now: () => NOW + 600000 });
  const out = await consumer.call('market_overview', { symbols: ['AAPL'] });
  assert.equal(out.rows[0].freshness.status, 'stale'); assert.equal(out.freshness.status, 'stale'); assert.equal(out.status, 'partial');
  const s = setup(); edit(s.files, p => { p.feed_stale = true; p.prices.NEWT = { price: 1, source: 'dxlink', quote_ts: null }; });
  const o2 = await s.consumer.call('market_overview');
  assert.ok(o2.warnings.some(w => /feed stale/.test(w))); assert.deepEqual(o2.unmapped_labels, ['NEWT']);
  assert.ok(!o2.rows.some(r => r.label === 'NEWT'));
});

test('missing publication and malformed strips fail explicitly', async () => {
  const { consumer, files } = setup(); delete files[KEY];
  let out = await consumer.call('market_overview'); assert.equal(out.status, 'missing'); assert.equal(out.errors[0].code, 'missing_artifact');
  for (const mutate of [p => { delete p.prices; }, p => { p.prices.AAPL.price = 'NaN'; }, p => { p.prices.AAPL.quote_ts = 'yesterday'; }, p => { p.prices.AAPL.source = 'scraped'; }, p => { p.feed_stale = 'no'; }]) {
    const s = setup(); edit(s.files, mutate); out = await s.consumer.call('market_overview');
    assert.equal(out.status, 'failed'); assert.equal(out.errors[0].code, 'incompatible_schema');
  }
});

test('detail stays bound to the queried row after the strip advances', async () => {
  const { consumer, files } = setup();
  const first = await consumer.call('market_overview', { symbols: ['AAPL'] });
  edit(files, p => { p.timestamp = '2026-10-02T16:11:00Z'; p.prices.AAPL.price = 999; });
  const out = await consumer.call('result_detail', { reference: first.rows[0].detail_reference });
  assert.equal(out.status, 'available'); assert.equal(out.row.price, 202);
  assert.equal(out.actual.payload_sha256, first.actual.payload_sha256);
  assert.equal(out.producer_times.observation, null);
  assert.equal(out.producer_times.collector_receipt, '2026-10-02T16:09:55Z');
  assert.equal(out.producer_times.publication, null);
});

test('discovery appends the overview capability without moving existing positions', async () => {
  const { consumer, files } = setup(); let out = await consumer.call('discover_sources');
  assert.deepEqual(out.capabilities.map(c => c.dataset), ['qqq_snapshot', 'scheduled_squeeze', 'options_returns', 'spy_snapshot', 'cross_market_overview', 'crypto_snapshot', 'nasdaq_snapshot', 'options_windows', 'options_active']);
  assert.equal(out.capabilities[4].availability, 'available'); assert.equal(out.capabilities[4].source_locator, KEY);
  assert.ok(out.capabilities[4].gaps.length > 0);
  assert.equal(out.capabilities[4].instruments.find(i => i.label === 'JPY/USD').id, 'fut.6j');
  edit(files, p => { p.prices['JPY/USD'] = {price:0.0067,source:'yfinance',source_symbol:'JPYUSD=X',quote_ts:null}; });
  out = await consumer.call('discover_sources');
  assert.equal(out.capabilities[4].instruments.find(i => i.label === 'JPY/USD').id, 'fx.jpyusd');
  delete files[KEY]; out = await consumer.call('discover_sources');
  assert.equal(out.capabilities[4].availability, 'missing_publication');
});

test('MCP tools/call returns matching text and structured overview', async () => {
  const { consumer } = setup(); const p = new Protocol(consumer);
  await p.handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 't', version: '1' } } });
  await p.handle({ jsonrpc: '2.0', method: 'notifications/initialized' });
  const out = await p.handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'market_overview', arguments: { asset_class: 'crypto' } } });
  assert.deepEqual(JSON.parse(out.result.content[0].text), out.result.structuredContent);
  assert.equal(out.result.structuredContent.rows[0].unit, 'USD_per_BTC');
});

const DIVIDEND = { ex_dividend_today: false, last_ex_dividend_date: '2026-10-01', last_dividend_amount: 0.35, dividend_reason: null, dividend_source: 'yfinance', dividend_checked_at: '2026-10-12T13:00:00Z' };
test('ex-dividend fields pass through checked, and older rows are unchanged', async () => {
  const files = fixtures(), today = new Date(NOW).toLocaleDateString('en-CA', { timeZone: 'America/New_York' }), run = async fields => {
    const copy = { ...files }; edit(copy, v => { v.timestamp = new Date(NOW - 5000).toISOString(); const at = new Date(NOW - 10000).toISOString(), r = { instrument_id: 'etf.tlt', price: 99, source: 'dxlink', source_symbol: 'TLT', price_basis: 'last_trade', quote_ts: at, observed_at: at, observation_granularity: 'event', observation_timezone: 'UTC', session: 'regular',
      reference: { value: 100, source: 'dxlink', source_symbol: 'TLT', price_basis: 'previous_close', observation_date: new Date(NOW - 86400000).toISOString().slice(0, 10) }, ...fields }; v.schema_version = 2; v.universe_version = 'market-overview-100-v1'; v.prices = { TLT: r }; });
    const out = await setup({ files: copy }).consumer.call('market_overview', { symbols: ['TLT'] }); assert.deepEqual(out.errors, []); return out.rows[0]; };
  assert.equal((await run({})).dividend, null);
  const plain = await run({ ...DIVIDEND, last_ex_dividend_date: '2026-01-02' }); assert.equal(plain.dividend.ex_dividend_today, false); assert.equal(plain.dividend.percent_including_dividend, null); assert.ok(!plain.warnings.some(w => /Ex-dividend/.test(w)));
  // The payout is added back only when both prices are known to be unadjusted, on the right days.
  const REFERENCE = { value: 100, source: 'dxlink', source_symbol: 'TLT', price_basis: 'previous_close', observation_date: new Date(NOW - 86400000).toISOString().slice(0, 10) }, EX = { ...DIVIDEND, ex_dividend_today: true, last_ex_dividend_date: today, last_dividend_amount: 0.4 };
  const based = (current, reference, over = {}, ref = {}) => run({ ...EX, adjustment_basis: current, reference: { ...REFERENCE, adjustment_basis: reference, ...ref }, ...over });
  const ex = await based('unadjusted', 'unadjusted'); assert.equal(ex.dividend.ex_dividend_today, true); assert.equal(ex.dividend.last_dividend_amount, 0.4); assert.ok(ex.warnings.some(w => /Ex-dividend today: 0.4 USD of the move .* is the distribution/.test(w))); assert.equal(ex.change.absolute, -1); assert.equal(ex.dividend.percent_including_dividend, -0.6); assert.equal(ex.dividend.percent_reason, null);
  const yesterday = new Date(NOW - 86400000).toISOString(), older = new Date(NOW - 5 * 86400000).toISOString().slice(0, 10);
  for (const [name, row, reason] of [['no basis', await run(EX), 'adjustment_basis_unverified'], ['both unknown', await based('unknown', 'unknown'), 'adjustment_basis_unverified'], ['current only', await based('unadjusted', 'unknown'), 'change_unavailable'], ['current only, reference silent', await based('unadjusted', undefined), 'adjustment_basis_unverified'], ['reference only', await based(undefined, 'unadjusted'), 'adjustment_basis_unverified'],
    ['both adjusted', await based('adjusted', 'adjusted'), 'prices_not_unadjusted'], ['mixed', await based('unadjusted', 'dividend_adjusted'), 'change_unavailable'], ['last trade was yesterday', await based('unadjusted', 'unadjusted', { observed_at: yesterday, quote_ts: yesterday }, { observation_date: older }), null], ['undated reference', await based('unadjusted', 'unadjusted', {}, { observation_date: null }), 'reference_not_from_the_previous_session']]) {
    assert.equal(row.dividend.ex_dividend_today, true, name); assert.equal(row.dividend.last_dividend_amount, 0.4, name); assert.equal(row.dividend.percent_including_dividend, null, name); if (reason) assert.equal(row.dividend.percent_reason, reason, name); else assert.ok(row.dividend.percent_reason, name);
    assert.ok(row.warnings.some(w => /Ex-dividend today: 0.4 USD\. .* not established/.test(w)), name); assert.ok(!row.warnings.some(w => /is the distribution/.test(w)), name); assert.equal(row.price, 99, name);
  }
  const early = await run({ ...DIVIDEND, ex_dividend_today: null, last_ex_dividend_date: '2026-01-02', dividend_reason: 'no_daily_bar_for_today_yet' }); assert.equal(early.dividend.ex_dividend_today, null); assert.equal(early.dividend.reason, 'no_daily_bar_for_today_yet');
  for (const bad of [{ last_dividend_amount: -1 }, { last_dividend_amount: null }, { last_ex_dividend_date: '2999-01-01' }, { last_ex_dividend_date: '2026-02-30' }, { ex_dividend_today: 'yes' }, { ex_dividend_today: true, last_ex_dividend_date: null, last_dividend_amount: null }]) {
    const r = await run({ ...DIVIDEND, last_ex_dividend_date: '2026-01-02', ...bad }); assert.equal(r.dividend.reason, 'failed_validation', JSON.stringify(bad)); assert.equal(r.dividend.last_dividend_amount, null); assert.equal(r.price, 99);
  }
  assert.equal((await run({ ...DIVIDEND, ex_dividend_today: true, last_ex_dividend_date: '2026-01-02' })).dividend.reason, 'published_on_an_earlier_day', 'a true from an earlier day is not true today');
});

test('a SPY price is live only with its own provider time', async () => {
  const run = async fields => { const files = fixtures(), at = new Date(NOW - 5000).toISOString(); edit(files, v => { v.schema_version = 2; v.universe_version = 'market-overview-100-v1'; v.timestamp = at; v.feed_stale = false; v.prices = { SPY: { instrument_id: 'etf.spy', price: 700, source: 'dxlink', source_symbol: 'SPY', quote_ts: at, session: 'regular', ...fields } }; }); return (await setup({ files }).consumer.call('market_overview', { symbols: ['SPY'] })).rows[0]; };
  const untimed = await run({ price_basis: 'bid_ask_midpoint', observed_at: null, observation_granularity: null, observation_time_reason: 'provider_quote_time_unavailable' }); assert.equal(untimed.freshness.live, false); assert.equal(untimed.observed_at, null); assert.equal(untimed.freshness.status, 'unknown_time');
  assert.equal((await run({ price_basis: 'bid_ask_midpoint', observed_at: null, observation_granularity: 'event' })).freshness.live, false, 'never live without a time, whatever else the row claims');
  const timed = await run({ price_basis: 'last_trade', observed_at: new Date(NOW - 6000).toISOString(), observation_granularity: 'event', observation_timezone: 'UTC' }); assert.equal(timed.freshness.live, true); assert.equal(timed.price_basis, 'last_trade');
});
