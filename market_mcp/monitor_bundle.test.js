'use strict';
// monitor_bundle: the same answers as market_overview and feed_health, in one call.
const test = require('node:test');
const { fixtureClient } = require('./fixtures');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError, LIMITS, NEWS_INDEX_KEY } = require('./source');
const { Protocol, tools } = require('./server');
const overview = require('./overview');
const { MAX_SYMBOLS, DEFAULT_SYMBOLS, RENAMED } = require('./monitor_bundle');

const NOON = Date.parse('2026-12-29T16:50:00Z'), DAY = '2026-12-29', iso = ms => new Date(ms).toISOString(), SCAN = 'squeeze-scanner/v1/scheduled/', RUN = '00000000-0000-4000-8000-000000000001';
const LABELS = overview.universe.instruments.map(i => i.label);
const STREAMED = LABELS.filter(l => overview.INSTRUMENTS[l].dxlink_symbol || overview.INSTRUMENTS[l].id.startsWith('fut.'));
const LANE = { writer_id: 'w', mode: 'equities', groups_open: { equities: true }, sessions: {} };
function strip(now, over = {}, rows = {}) {
  const at = iso(now - 3000), prices = Object.fromEntries(LABELS.map(label => { const i = overview.INSTRUMENTS[label]; // Symbols without a streaming source are dated daily closes, as in the real file.
    const day = { observed_at: null, observation_timezone: i.timezone ?? 'UTC', observation_granularity: 'day', session: 'daily', adjustment_basis: 'unadjusted' }, daily = i.treasury_symbol ? ['treasury', i.treasury_symbol, 'daily_close'] : ['yfinance', i.yahoo_symbol ?? null, 'daily_bar_close'];
    const streamed = Boolean(i.dxlink_symbol) || !daily[1], common = { instrument_id: i.id, source: streamed ? 'dxlink' : daily[0], source_symbol: streamed ? i.dxlink_symbol ?? null : daily[1] };
    return [label, { price: 100, ...common, ...(streamed ? { price_basis: 'last_trade', quote_ts: at, observed_at: at, observation_timezone: 'UTC', observation_granularity: 'event', session: 'regular' } : { ...day, price_basis: daily[2], observation_date: '2026-12-28' }),
      reference: { value: 99, ...common, ...(streamed ? { price_basis: 'previous_close', observation_date: '2026-12-28' } : { ...day, price_basis: daily[2], observation_date: '2026-12-24' }) }, ...rows[label] }]; }));
  return { schema_version: 2, universe_version: 'market-overview-100-v1', timestamp: at, feed_stale: false, prices, price_lane: { ...LANE, eligible: true, next_transition_at: '2026-12-29T16:00:00-05:00' }, ...over };
}
function files(now = NOON, day = DAY, price = strip(now)) {
  const fresh = iso(now - 5000), chain = symbol => ({ symbol, timestamp: iso(now - 40000), date: day, rows: [{ Bid: 1, Ask: 1.1 }] }), due = `${day}T14:00:00Z`;
  const scan = { schema_version: 1, display_schema_version: 1, run_id: RUN, status: 'complete', archive: SCAN + 'runs/' + RUN, sampling_mode: 'scheduled', scheduled_for: due, started_at: `${day}T14:00:03Z`, finished_at: `${day}T14:00:20Z`, published_at: `${day}T14:00:20Z`, scoring_version: 'v', candidates: [] };
  return { 'intraday/prices.json': price, 'intraday/latest.json': chain('QQQ'), 'intraday/spy/latest.json': chain('SPY'),
    'intraday/health.json': { trade_date: day, updated_at: fresh, collector: { past_stop: false, loop_alive: true }, feed: { connected: true, authorized: true, channel_open: true, feed_stale: false }, symbols: {} },
    'intraday/price_lane_health.json': { state: 'streaming', updated_at: fresh, latest_price_observed_at: fresh, feed_stale: false, consecutive_failures: 0, published_rows: 100, lane: { eligible: true } },
    'order-flow/qqq/v1/recent.json': { lastReceived: now - 1000, rows: [], session: { day, prints: 1, contracts: { A: {} }, gaps: [], rebuilt: { status: 'rebuilt' } } },
    [`oa203/scanner/${day}/inprogress/latest.json`]: { trade_date: day, sweep: 1, published_at: iso(now - 600000) }, 'nasdaq/latest.json': { dataset: 'nasdaq_snapshot', as_of: iso(now - 2000000), coverage: { listings: 101, available: 101 } },
    'crypto/latest.json': { schema_version: 'crypto_snapshot.v1', constructed_at: iso(now - 2000000), counts: { coins: 50, available: 50 } }, [NEWS_INDEX_KEY]: { schema_version: 'news-view-index/v2', build_as_of: iso(now - 3600000), complete: true, views: [{ date: day }] },
    [SCAN + 'latest.json']: scan, [SCAN + 'latest-attempt.json']: scan, [SCAN + 'latest-schedule.json']: { status: 'finished', scheduled_for: due, run_id: RUN, acquisition_status: 'complete' } };
}
function setup(store = files(), now = NOON) {
  const calls = [], source = new Source({ read: async key => { calls.push(key); if (!Object.hasOwn(store, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return JSON.stringify(store[key]); } });
  return { consumer: new Consumer(source, { now: () => now }), calls };
}
const feeds = out => Object.fromEntries(out.feeds.map(f => [f.id, f]));

test('one call covers prices and every feed, inside the request and size limits', async () => {
  const { consumer, calls } = setup(), out = await consumer.call('monitor_bundle', {}); assert.deepEqual(out.errors, []); assert.equal(out.status, 'available', JSON.stringify(out.needs_attention));
  assert.deepEqual(out.rows.map(r => r.symbol), [...DEFAULT_SYMBOLS]); assert.equal(out.feeds.length, 10); assert.deepEqual(out.needs_attention, []); assert.equal(calls.length, LIMITS.requests + 1);
  assert.deepEqual(new Set(calls), new Set(Object.keys(files())));
  const spy = out.rows.find(r => r.symbol === 'SPY'); assert.deepEqual([spy.price, spy.previous_close, spy.live, spy.price_basis], [100, 99, true, 'last_trade']); assert.ok(Math.abs(spy.change_pct - 100 / 99) < 1e-5);
});

// The whole JSON-RPC reply, as the server sends it.
const ask = async (store, args = {}, id = 1) => { const p = new Protocol(setup(store).consumer, { allowance: () => ({ per_utc_day: 500, used_today: 13, remaining_today: 487, resets_at: '2026-12-30T00:00:00.000Z' }) }); p.initialized = p.ready = true;
  const reply = await p.handle({ jsonrpc: '2.0', id, method: 'tools/call', params: { name: 'monitor_bundle', arguments: args } }), bytes = Buffer.byteLength(JSON.stringify(reply)); assert.ok(bytes < 32 * 1024, String(bytes)); assert.deepEqual(JSON.parse(reply.result.content[0].text), reply.result.structuredContent); assert.equal(reply.id, id); return { bytes, out: reply.result.structuredContent, isError: reply.result.isError }; };

test('the whole reply, text and structured content together, stays under 32 KB', async () => {
  const usual = await ask(files()); assert.equal(usual.out.rows.length, 18); assert.equal(usual.out.trimmed, undefined, 'an ordinary reply loses nothing'); assert.ok(usual.bytes < 28000, String(usual.bytes));
  // Every price blank with a 200-character reason, every other feed missing, the most symbols.
  const blank = text => Object.fromEntries(LABELS.map(l => [l, { price: null, observed_at: null, observation_granularity: null, observation_time_reason: text }])), symbols = LABELS.slice(0, MAX_SYMBOLS);
  const worst = await ask({ 'intraday/prices.json': strip(NOON, {}, blank('x'.repeat(200))) }, { symbols }); assert.equal(worst.out.rows.length, 20); assert.ok(worst.out.rows.every(r => r.time_reason.length === 80)); assert.equal(worst.out.trimmed, undefined);
  // Producer text that needs escaping twice, with a request id as long as the input limit allows.
  const loud = '"\\'.repeat(100), rows = Object.fromEntries(LABELS.map(l => [l, { price_basis: loud, observed_at: null, observation_granularity: null, observation_time_reason: loud }])), store = files(NOON, DAY, strip(NOON, { price_lane: { ...LANE, eligible: false, next_transition_at: loud } }, rows));
  const cut = await ask(store, { symbols }, 'i'.repeat(16000)); assert.deepEqual(cut.out.trimmed, ['row_reasons', 'feed_notes', 'source_details']); assert.ok(cut.out.rows.every(r => r.price === 100 && r.change_pct !== null && r.time_reason === undefined)); assert.equal(cut.out.feeds.length, 10); assert.ok(cut.out.feeds.every(f => f.status && f.expected)); assert.equal(cut.out.sources.length, LIMITS.requests + 1); assert.ok(cut.out.sources.every(s => s.locator)); assert.equal(cut.out.request_allowance.remaining_today, 487);
});

test('a reply that cannot fit is an explicit error with the same request id', async () => {
  const frame = (args, id) => Buffer.byteLength(JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: { name: 'monitor_bundle', arguments: args } }));
  // Every price present and timed: nothing left to trim, and the id alone takes half the reply.
  const symbols = LABELS.slice(0, MAX_SYMBOLS), long = 'i'.repeat(16000); assert.ok(frame({ symbols }, long) <= LIMITS.input_bytes);
  const full = await ask(files(), { symbols }, long); assert.equal(full.isError, true); assert.equal(full.out.status, 'failed'); assert.deepEqual(full.out.errors.map(e => e.code), ['excessive_response']); assert.equal(full.out.rows, undefined); assert.equal(full.out.request_allowance.remaining_today, 487);
  // At every id length the answer is complete or it is that error. Ordinary ids are never affected.
  const core = out => out.rows.map(r => [r.symbol, r.price, r.change_pct, r.change_bps, r.observed_at, r.observation_date, r.live]), usual = core((await ask(files(), { symbols })).out); let failed = 0;
  for (let n = 0; n <= 16000; n += 1000) { const { out } = await ask(files(), { symbols }, 'i'.repeat(n)); if (out.status === 'failed') { failed++; assert.equal(out.errors[0].code, 'excessive_response'); } else { assert.equal(failed, 0, 'longer never fits again'); assert.deepEqual(core(out), usual); assert.equal(out.feeds.length, 10); if (n <= 2000) assert.equal(out.trimmed, undefined, String(n)); } }
  assert.ok(failed > 0 && failed < 8, String(failed));
  // A refused request repeats its filters, and quotes are escaped twice in the text.
  for (const args of [{ symbols: ['"'.repeat(8000)] }, { symbols: ['x'.repeat(16000)] }, { other: '"'.repeat(8000) }]) { assert.ok(frame(args, 1) <= LIMITS.input_bytes); const { out, isError } = await ask(files(), args); assert.equal(isError, true); assert.deepEqual(out.errors.map(e => e.code), ['invalid_filter', 'excessive_response']); assert.equal(out.requested_filters, null); }
  const small = await ask(files(), { symbols: ['../x'] }); assert.deepEqual(small.out.errors.map(e => e.code), ['invalid_filter']); assert.deepEqual(small.out.requested_filters, { symbols: ['../x'] });
  // Bytes that are not UTF-8 decode to three bytes each, so such an id can outgrow its request.
  const p = new Protocol(setup().consumer); p.initialized = p.ready = true; const bad = Buffer.alloc(16000, 0xff).toString('utf8'), reply = await p.handle({ jsonrpc: '2.0', id: bad, method: 'tools/call', params: { name: 'monitor_bundle' } }); assert.deepEqual(reply, { jsonrpc: '2.0', id: null, error: { code: -32600, message: 'Request id is too long.' } });
});

test('prices and feed statuses agree with the full tools', async () => {
  const store = files(); store['intraday/latest.json'].timestamp = iso(NOON - 600000); store['nasdaq/latest.json'].coverage.available = 90; delete store['crypto/latest.json'];
  const out = await setup(store).consumer.call('monitor_bundle', { symbols: ['TLT', 'QQQ'] }), health = await setup(store).consumer.call('feed_health'), full = await setup(store).consumer.call('market_overview', { symbols: ['TLT', 'QQQ'] });
  assert.deepEqual(out.feeds.map(f => [f.id, f.status]), health.rows.map(r => [r.id, r.status])); assert.deepEqual(out.needs_attention, ['qqq_chain', 'nasdaq_snapshot', 'crypto_snapshot']); assert.equal(out.status, 'partial');
  for (const r of out.rows) { const f = full.rows.find(x => x.label === r.symbol); assert.deepEqual([r.price, r.change_pct, r.live, r.observed_at], [f.price, f.change.percent, f.freshness.live, f.observed_at]); }
});

test('the price strip row is judged from the strip itself', async () => {
  const at = async (over, rows, edit) => { const p = strip(NOON, over, rows); if (edit) edit(p); return feeds(await setup(files(NOON, DAY, p)).consumer.call('monitor_bundle', {})).price_lane; };
  assert.equal((await at()).status, 'ok'); const stale = await at({ feed_stale: true }); assert.equal(stale.status, 'degraded'); assert.deepEqual(stale.reasons, ['producer_marked_feed_stale']);
  const old = iso(NOON - 900000), dead = await at({ timestamp: old }, Object.fromEntries(STREAMED.map(l => [l, { observed_at: old, quote_ts: old }]))); assert.equal(dead.status, 'late'); assert.ok(dead.reasons.includes('price_strip_not_updating')); assert.equal(dead.expected, 'unknown');
  const off = await at({ price_lane: { ...LANE, eligible: false, next_transition_at: '2026-12-29T18:00:00-05:00' } }, Object.fromEntries(STREAMED.map(l => [l, { observed_at: old }]))); assert.equal(off.status, 'idle'); assert.equal(off.expected, 'last_session');
});

test('before the open, a file from the last session is expected and not an alarm', async () => {
  const early = Date.parse('2026-12-29T14:00:00Z'), last = Date.parse('2026-12-28T20:59:00Z'), store = files(last, '2026-12-28', strip(early)); // 09:00 ET
  Object.assign(store, { 'crypto/latest.json': files(early)['crypto/latest.json'], [NEWS_INDEX_KEY]: files(early)[NEWS_INDEX_KEY], 'intraday/health.json': files(early)['intraday/health.json'], 'intraday/latest.json': files(early)['intraday/latest.json'], 'intraday/spy/latest.json': files(early)['intraday/spy/latest.json'] });
  const out = await setup(store, early).consumer.call('monitor_bundle', { symbols: ['QQQ'] }), f = feeds(out); assert.equal(out.session.phase, 'pre_open'); assert.equal(out.session.exchange_time, '09:00 ET');
  for (const id of ['nasdaq_snapshot', 'qqq_order_flow', 'options_scanner']) { assert.equal(f[id].expected, 'last_session', id); assert.match(f[id].note, /first update after 09:30 ET/); assert.ok(!out.needs_attention.includes(id) || id === 'options_scanner', id); }
  assert.equal(f.chain_collector.expected, 'updating'); assert.equal(f.crypto_snapshot.expected, 'updating');
});

test('the hour decides what each feed should be doing', async () => {
  for (const [when, phase, chain, flow] of [['2026-12-29T10:00:00Z', 'pre_open', 'last_session', 'last_session'], ['2026-12-29T12:00:00Z', 'pre_open', 'updating', 'last_session'], ['2026-12-29T15:00:00Z', 'regular', 'updating', 'updating'], ['2026-12-29T21:05:00Z', 'closed', 'updating', 'last_session'], ['2026-12-29T23:00:00Z', 'closed', 'last_session', 'last_session'], ['2026-12-27T17:00:00Z', 'closed', 'last_session', 'last_session'], ['2026-12-25T17:00:00Z', 'closed', 'last_session', 'last_session']]) {
    const now = Date.parse(when), out = await setup(files(), now).consumer.call('monitor_bundle', { symbols: ['QQQ'] }), f = feeds(out); assert.deepEqual([out.session.phase, f.chain_collector.expected, f.qqq_order_flow.expected], [phase, chain, flow], when);
  }
});

test('a renamed symbol says what happened to it, and others are not lost data', async () => {
  const out = await setup().consumer.call('monitor_bundle', { symbols: ['KPTI', 'SPY', 'AMAT', 'SPY', 'etf.qqq'] }); assert.deepEqual(out.rows.map(r => r.symbol), ['SPY', 'QQQ']);
  assert.deepEqual(out.unmatched_symbols, [{ symbol: 'KPTI', ...RENAMED.KPTI }, { symbol: 'AMAT', status: 'not_in_price_strip' }]); assert.equal(out.unmatched_symbols[0].current_symbol, 'KPTIQ'); assert.equal(out.unmatched_symbols[0].effective_date, '2026-11-11');
});

test('an ex-dividend move is explained by the payout only when both prices are known to be unadjusted', async () => {
  // HYG at 99 against 99 with a 1 USD payout: added back without proof, that would read as +1.01%.
  const ex = { price: 99, ex_dividend_today: true, last_ex_dividend_date: DAY, last_dividend_amount: 1, dividend_source: 'yfinance', dividend_checked_at: iso(NOON) }, reference = strip(NOON).prices.HYG.reference; assert.equal(reference.value, 99);
  const both = async (basis, of) => { const store = files(NOON, DAY, strip(NOON, {}, { HYG: { ...ex, adjustment_basis: basis, reference: { ...reference, adjustment_basis: of } } })); return [(await setup(store).consumer.call('monitor_bundle', { symbols: ['HYG'] })).rows[0], (await setup(store).consumer.call('market_overview', { symbols: ['HYG'] })).rows[0]]; };
  for (const [basis, of, reason] of [['unknown', 'unknown', 'adjustment_basis_unverified'], [undefined, undefined, 'adjustment_basis_unverified'], ['adjusted', 'adjusted', 'prices_not_unadjusted']]) {
    const [m, f] = await both(basis, of); assert.deepEqual([m.ex_dividend_today, m.dividend, m.percent_including_dividend, m.percent_reason, m.change_pct], [true, 1, null, reason, 0]);
    assert.deepEqual([f.dividend.ex_dividend_today, f.dividend.last_dividend_amount, f.dividend.percent_including_dividend, f.dividend.percent_reason], [true, 1, null, reason]); assert.ok(!f.warnings.some(w => /is the distribution/.test(w)));
  }
  const [m, f] = await both('unadjusted', 'unadjusted'); assert.equal(m.percent_including_dividend, 1.010101); assert.equal(m.percent_reason, undefined); assert.equal(f.dividend.percent_including_dividend, 1.010101); assert.ok(f.warnings.some(w => /1 USD of the move from the previous close is the distribution/.test(w)));
});

test('SPY without a provider time is shown, explained and not live; an ex-date is flagged', async () => {
  const rows = { SPY: { price_basis: 'bid_ask_midpoint', observed_at: null, observation_granularity: null, observation_timezone: null, observation_time_reason: 'provider_quote_time_unavailable' }, TLT: { price: 98.6, adjustment_basis: 'unadjusted', reference: { ...strip(NOON).prices.TLT.reference, adjustment_basis: 'unadjusted' }, ex_dividend_today: true, last_ex_dividend_date: DAY, last_dividend_amount: 0.4, dividend_source: 'yfinance', dividend_checked_at: iso(NOON) } };
  const out = await setup(files(NOON, DAY, strip(NOON, {}, rows))).consumer.call('monitor_bundle', { symbols: ['SPY', 'TLT'] }), [spy, tlt] = out.rows;
  assert.deepEqual([spy.price, spy.live, spy.observed_at, spy.time_reason], [100, false, null, 'provider_quote_time_unavailable']); assert.equal(tlt.ex_dividend_today, true); assert.equal(tlt.dividend, 0.4); assert.ok(tlt.change_pct < 0); assert.ok(Math.abs(tlt.percent_including_dividend) < 1e-6);
});

test('one unreadable source does not hide the rest', async () => {
  const store = files(); delete store['intraday/prices.json']; const out = await setup(store).consumer.call('monitor_bundle', { symbols: ['SPY'] }); assert.equal(out.status, 'partial'); assert.deepEqual(out.unmatched_symbols, [{ symbol: 'SPY', status: 'price_strip_unavailable' }]); assert.equal(feeds(out).price_lane.status, 'missing'); assert.equal(feeds(out).qqq_chain.status, 'ok');
  const broken = files(); broken['intraday/prices.json'] = { timestamp: 'x' }; assert.equal(feeds(await setup(broken).consumer.call('monitor_bundle', {})).price_lane.status, 'failed');
  for (const symbols of [[], 'SPY', [1], Array(21).fill('SPY'), ['../x']]) assert.equal((await setup().consumer.call('monitor_bundle', { symbols })).errors[0].code, 'invalid_filter');
});

test('the remaining daily requests come with it, and the tool is read-only', async () => {
  for (const allowance of [null, () => ({ per_utc_day: 500, remaining_today: 487 })]) {
    const p = new Protocol(setup().consumer, { allowance }); p.initialized = p.ready = true; const out = (await p.handle({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'monitor_bundle', arguments: {} } })).result;
    assert.equal(out.isError, false); assert.equal(out.structuredContent.request_allowance?.remaining_today ?? null, allowance ? 487 : null);
  }
  assert.equal(tools.find(t => t.name === 'monitor_bundle').annotations.readOnlyHint, true); assert.equal(DEFAULT_SYMBOLS.length, 18);
});

test('Dec 30 strip dates distinguish stale KOSPI, dated US closes and partial arithmetic', async () => {
  const now = Date.parse('2026-12-30T23:24:02Z'), day = '2026-12-30';
  const price = strip(now,{timestamp:'2026-12-30T23:24:01.672359+00:00'});
  for (const label of ['KOSPI','GVZ','OVX']) {
    const row = price.prices[label];
    const common = {source:'yfinance',source_symbol:label==='KOSPI'?'^KS11':'^'+label,
      observed_at:null,observation_timezone:label==='KOSPI'?'Asia/Seoul':'America/New_York',
      observation_granularity:'day',session:'daily',adjustment_basis:'unadjusted',price_basis:'daily_bar_close'};
    Object.assign(row,common,{quote_ts:null,observation_time_reason:'daily_bar_has_no_intraday_time'});
    Object.assign(row.reference,common);
    row.observation_date = label==='KOSPI'?'2026-12-29':day;
    row.reference.observation_date = label==='KOSPI'?'2026-12-28':'2026-12-29';
  }
  price.prices.QQQ.reference.observation_date = '2026-12-29';
  const out = await setup(files(now,day,price),now).consumer.call('monitor_bundle',{symbols:['QQQ','KOSPI','OVX','GVZ']});
  const [qqq,kospi,...daily] = out.rows;
  assert.equal(qqq.change_status,'partial');
  assert.ok(qqq.change_pct>0);
  const group = out.partial_change_reasons.find(g=>g.symbols.includes('QQQ'));
  assert.deepEqual(group.reasons, overview.rows(price,now).known.find(r=>r.label==='QQQ').change.reasons);
  assert.ok(group.reasons.includes('adjustment_basis_unverified'));
  assert.equal(kospi.freshness,'stale');
  assert.equal(kospi.observed_at,null);
  assert.equal(kospi.observation_date,'2026-12-29');
  assert.equal(kospi.price,100);
  assert.equal(kospi.change_pct,null);
  assert.equal(kospi.change_status,'unavailable');
  assert.equal(kospi.reasons[0],'stale_observation');
  assert.equal(daily.length,2);
  for (const row of daily) {
    assert.equal(row.observation_date,day);
    assert.equal(row.freshness,'dated_close');
    assert.equal(row.live,false);
  }
});

test('MCP preserves feed_health shape and both collector records, including independent failures', async () => {
  const store = files();
  Object.assign(store['intraday/health.json'].feed, { last_error: 'reconnected', reconnect_count: 2 });
  store['intraday/health.json'].symbols.no_data_symbols = ['OVX'];
  Object.assign(store['intraday/price_lane_health.json'], { last_error: 'cycle failed', consecutive_failures: 1 });
  delete store['oa203/scanner/' + DAY + '/inprogress/latest.json'];
  const { call, reads } = await fixtureClient(store, NOON);
  const health = await call('feed_health');
  assert.equal(reads.length, 12);
  assert.ok(!reads.includes(overview.KEY));
  assert.deepEqual(Object.keys(health).sort(), [
    'schema', 'dataset', 'requested_filters', 'actual', 'source_mode', 'retrieval_time', 'producer_times',
    'status', 'freshness', 'coverage', 'units', 'warnings', 'sources', 'pagination', 'errors',
    'rows', 'counts', 'attention', 'session', 'request_allowance'
  ].sort());
  assert.deepEqual(health.attention, ['price_lane', 'options_scanner']);
  assert.equal(health.request_allowance, null);
  const byId = Object.fromEntries(health.rows.map(r => [r.id, r]));
  const bundle = await call('monitor_bundle');
  assert.deepEqual(reads.slice(12), [overview.KEY, ...reads.slice(0, 12)]);
  const { chain_collector, price_lane, options_scanner } = feeds(bundle);
  const { expected, note, ...chain } = chain_collector;
  assert.deepEqual(chain, byId.chain_collector);
  assert.equal(chain.detail.last_error, 'reconnected');
  assert.equal(price_lane.status, 'ok');
  assert.deepEqual(price_lane.collector_health, byId.price_lane);
  assert.equal(price_lane.collector_health.detail.last_error, 'cycle failed');
  assert.deepEqual(options_scanner.error, byId.options_scanner.error);
  assert.equal(bundle.status, 'partial');
  assert.ok(bundle.needs_attention.includes('price_lane'));
  assert.ok(bundle.sources.some(s => s.locator === price_lane.collector_health.source_locator && s.retrieved_sha256));
  delete store['intraday/price_lane_health.json'];
  const partial = await call('monitor_bundle', { symbols: ['QQQ'] });
  assert.equal(partial.rows[0].price, 100);
  assert.equal(feeds(partial).price_lane.collector_health.status, 'missing');
  assert.equal(feeds(partial).chain_collector.detail.last_error, 'reconnected');
  assert.equal((await call('feed_health', { symbols: ['QQQ'] })).errors[0].code, 'invalid_filter');
});

test('only the bundle reserves one additional read and only for the fixed strip', async () => {
  for (const name of ['monitor_bundle', 'feed_health']) {
    const q = new Source({ read: async () => '{}' }).query(name);
    for (let i = 0; i < 12; i++) await q.get('intraday/health.json');
    await assert.rejects(q.get('intraday/latest.json'), { code: 'excessive_request' });
    if (name === 'monitor_bundle') await q.get(overview.KEY);
    await assert.rejects(q.get(overview.KEY), { code: 'excessive_request' });
  }
});
