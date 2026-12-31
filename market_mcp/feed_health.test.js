'use strict';
// feed_health: every published feed judged against its own cadence and market
// hours. All payloads are small synthetic examples of the producer contracts.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Consumer } = require('./consumer');
const { Source, DataError, LIMITS, NEWS_ORIGIN, NEWS_INDEX_KEY, ORIGIN, permitted, publicRead } = require('./source');
const { Protocol, tools } = require('./server');
const { FEEDS } = require('./feed_health');
const { EventEmitter } = require('node:events');

const TUESDAY = Date.parse('2026-12-29T16:50:00Z'); // 11:50 ET, regular session
const iso = ms => new Date(ms).toISOString();
const SCAN = 'squeeze-scanner/v1/scheduled/';
const RUN = '00000000-0000-4000-8000-000000000001';

// Every feed healthy at `now`, inside a regular session.
function healthy(now, day = '2026-12-29') {
  const fresh = iso(now - 5000), files = {};
  const chain = symbol => ({ ...(symbol === 'SPY' ? { symbol } : {}), timestamp: iso(now - 40000), date: day, rows: [{ Bid: 1, Ask: 1.1 }, { Bid: 0, Ask: 0.01 }], snapshot_key: 'k' });
  files['intraday/health.json'] = { trade_date: day, updated_at: fresh, collector: { past_stop: false, loop_alive: true },
    feed: { connected: true, authorized: true, channel_open: true, feed_stale: false, reconnect_count: 0, last_error: null },
    uploads: { failure_count: 0, last_snapshot_upload_time: fresh }, cadence: { missed_snapshot_count: 0 }, symbols: { no_data_symbols: ['OVX'] } };
  files['intraday/latest.json'] = chain('QQQ'); files['intraday/spy/latest.json'] = chain('SPY');
  files['intraday/price_lane_health.json'] = { state: 'streaming', updated_at: fresh, latest_price_observed_at: fresh, feed_stale: false,
    consecutive_failures: 0, published_rows: 100, last_error: null, lane: { eligible: true, groups_open: { equities: true } } };
  files['order-flow/qqq/v1/recent.json'] = { lastReceived: now - 1000, cap: 2048, rows: [],
    session: { day, prints: 10, contracts: { A: {} }, gaps: [], rebuilt: { status: 'rebuilt' } } };
  files[`oa203/scanner/${day}/inprogress/latest.json`] = { trade_date: day, sweep: 24, published_at: iso(now - 600000) };
  files['nasdaq/latest.json'] = { dataset: 'nasdaq_snapshot', as_of: iso(now - 2000000), coverage: { listings: 101, available: 101 } };
  files['crypto/latest.json'] = { schema_version: 'crypto_snapshot.v1', constructed_at: iso(now - 2000000), counts: { coins: 50, available: 50 } };
  files[NEWS_INDEX_KEY] = { schema_version: 'news-view-index/v2', build_as_of: iso(now - 3600000), complete: true, state: 'published', views: [{ date: day }] };
  const due = `${day}T14:00:00Z`, done = `${day}T14:00:20Z`; // 09:00 ET in winter
  files[SCAN + 'latest.json'] = files[SCAN + 'latest-attempt.json'] = { schema_version: 1, display_schema_version: 1, run_id: RUN, status: 'complete', archive: SCAN + 'runs/' + RUN,
    sampling_mode: 'scheduled', scheduled_for: due, started_at: `${day}T14:00:03Z`, finished_at: done, published_at: done, scoring_version: 'v', candidates: [] };
  files[SCAN + 'latest-schedule.json'] = { status: 'finished', scheduled_for: due, run_id: RUN, acquisition_status: 'complete' };
  return files;
}
function setup(now, files) {
  const calls = [];
  const source = new Source({ read: async key => { calls.push(key); if (!Object.hasOwn(files, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return JSON.stringify(files[key]); } });
  return { consumer: new Consumer(source, { now: () => now }), calls };
}
const byId = out => Object.fromEntries(out.rows.map(r => [r.id, r]));

test('a healthy session reports every feed ok within the request limit', async () => {
  const { consumer, calls } = setup(TUESDAY, healthy(TUESDAY));
  const out = await consumer.call('feed_health');
  assert.equal(out.status, 'available', JSON.stringify(out.rows.filter(r => r.status !== 'ok')));
  assert.equal(out.rows.length, FEEDS.length + 1);
  assert.deepEqual(out.counts, { ok: out.rows.length });
  assert.deepEqual(out.attention, []);
  assert.ok(calls.length <= LIMITS.requests);
  assert.deepEqual(out.session, { equity: 'regular', last_opened: '2026-12-29' });
});

test('thresholds follow each cadence: a two-hour-old scan is current, a five-minute-old chain is late', async () => {
  const files = healthy(TUESDAY); files['intraday/latest.json'].timestamp = iso(TUESDAY - 300000);
  const rows = byId(await setup(TUESDAY, files).consumer.call('feed_health'));
  assert.equal(rows.squeeze_scan.status, 'ok'); assert.ok(rows.squeeze_scan.age_seconds > 2 * 3600);
  assert.equal(rows.qqq_chain.status, 'late'); assert.deepEqual(rows.qqq_chain.reasons, ['older_than_cadence_allows']);
  assert.equal(rows.spy_chain.status, 'ok');
});

test('a closed market is idle only when the latest session left evidence', async () => {
  const saturday = Date.parse('2026-12-19T17:00:00Z'), friday = Date.parse('2026-12-18T20:59:50Z');
  let rows = byId(await setup(saturday, healthy(friday, '2026-12-18')).consumer.call('feed_health'));
  for (const id of ['chain_collector', 'qqq_chain', 'spy_chain', 'qqq_order_flow', 'nasdaq_snapshot']) assert.equal(rows[id].status, 'idle', id);
  assert.deepEqual(rows.qqq_chain.reasons, ['market_closed']);
  assert.equal(rows.crypto_snapshot.status, 'late', 'crypto has no close');
  // The Dec 23-28 pattern: nothing after Dec 22, asked on Sunday Dec 27.
  const sunday = Date.parse('2026-12-27T17:00:00Z'), dec22 = Date.parse('2026-12-22T20:59:50Z');
  rows = byId(await setup(sunday, healthy(dec22, '2026-12-22')).consumer.call('feed_health'));
  for (const id of ['chain_collector', 'qqq_chain', 'spy_chain', 'price_lane']) {
    assert.equal(rows[id].status, 'late', id); assert.ok(rows[id].reasons.includes('nothing_since_before_session_2026-12-24'), id);
  }
});

test('yesterday\'s regular-hours feeds are idle before and just after the open, then late', async () => {
  const monday = Date.parse('2026-12-28T20:59:50Z');
  const at = async t => byId(await setup(Date.parse(t), healthy(monday, '2026-12-28')).consumer.call('feed_health'));
  let rows = await at('2026-12-29T13:00:00Z'); // 08:00 ET
  assert.equal(rows.qqq_order_flow.status, 'idle'); assert.equal(rows.chain_collector.status, 'late', 'the collector runs before the open');
  rows = await at('2026-12-29T14:30:30Z');
  assert.deepEqual([rows.qqq_order_flow.status, ...rows.qqq_order_flow.reasons], ['idle', 'session_just_opened']);
  rows = await at('2026-12-29T14:40:00Z'); assert.equal(rows.qqq_order_flow.status, 'late');
});

test('producer faults degrade a current feed and stay named', async () => {
  const files = healthy(TUESDAY);
  files['intraday/health.json'].feed.authorized = false;
  files['order-flow/qqq/v1/recent.json'].session.gaps = [{ start: TUESDAY - 9000, end: null, reason: 'stream_gap' }];
  files['order-flow/qqq/v1/recent.json'].session.rebuilt.status = 'rebuild_failed';
  files['intraday/price_lane_health.json'].state = 'backing_off';
  const out = await setup(TUESDAY, files).consumer.call('feed_health'), rows = byId(out);
  assert.deepEqual([rows.chain_collector.status, ...rows.chain_collector.reasons], ['degraded', 'feed_not_authorized']);
  assert.deepEqual([rows.qqq_order_flow.status, ...rows.qqq_order_flow.reasons], ['degraded', 'open_gap', 'session_history_incomplete']);
  assert.deepEqual([rows.price_lane.status, ...rows.price_lane.reasons], ['degraded', 'state_backing_off']);
  assert.equal(out.status, 'partial'); assert.deepEqual(out.attention, ['chain_collector', 'price_lane', 'qqq_order_flow']);
});

test('zero usable coverage is never ok, however recent the file', async () => {
  // CM-32's review case: healthy session, Nasdaq coverage 0 of 101, empty QQQ chain.
  const files = healthy(TUESDAY); files['nasdaq/latest.json'].coverage.available = 0; files['intraday/latest.json'].rows = [];
  const { consumer, calls } = setup(TUESDAY, files), out = await consumer.call('feed_health'), rows = byId(out);
  assert.deepEqual([rows.nasdaq_snapshot.status, ...rows.nasdaq_snapshot.reasons], ['degraded', 'no_usable_rows']);
  assert.deepEqual([rows.qqq_chain.status, ...rows.qqq_chain.reasons], ['degraded', 'no_rows']);
  assert.deepEqual(out.attention, ['qqq_chain', 'nasdaq_snapshot']); assert.equal(out.status, 'partial'); assert.ok(calls.length <= LIMITS.requests);
  for (const [id, reason, change] of [
    ['chain_collector', 'no_symbols_with_data', f => { f['intraday/health.json'].symbols.price_symbols_with_data = 0; }],
    ['spy_chain', 'no_two_sided_quotes', f => { f['intraday/spy/latest.json'].rows = [{ Bid: null, Ask: 1 }, { Bid: 2, Ask: 1 }]; }],
    ['price_lane', 'no_usable_rows', f => { f['intraday/price_lane_health.json'].published_rows = 0; }],
    ['qqq_order_flow', 'no_contracts', f => { f['order-flow/qqq/v1/recent.json'].session.contracts = {}; }],
    ['nasdaq_snapshot', 'coverage_not_reported', f => { delete f['nasdaq/latest.json'].coverage; }],
    ['nasdaq_snapshot', 'some_rows_unavailable', f => { f['nasdaq/latest.json'].coverage.available = 100; }],
    ['crypto_snapshot', 'no_usable_rows', f => { f['crypto/latest.json'].counts.available = 0; }],
    ['news_views', 'no_pages', f => { f[NEWS_INDEX_KEY].views = []; }]]) {
    const f = healthy(TUESDAY); change(f); const result = await setup(TUESDAY, f).consumer.call('feed_health'), r = byId(result)[id];
    assert.deepEqual([r.status, ...r.reasons], ['degraded', reason], id); assert.deepEqual(result.attention, [id]);
  }
});

test('an empty file is not idle after the close, and a late one stays late', async () => {
  const evening = Date.parse('2026-12-29T23:00:00Z'), files = healthy(Date.parse('2026-12-29T20:59:50Z'));
  files['intraday/latest.json'].rows = [];
  assert.deepEqual((r => [r.status, ...r.reasons])(byId(await setup(evening, files).consumer.call('feed_health')).qqq_chain), ['degraded', 'market_closed', 'no_rows']);
  const late = healthy(TUESDAY); Object.assign(late['intraday/latest.json'], { rows: [], timestamp: iso(TUESDAY - 300000) });
  assert.deepEqual((r => [r.status, ...r.reasons])(byId(await setup(TUESDAY, late).consumer.call('feed_health')).qqq_chain), ['late', 'older_than_cadence_allows', 'no_rows']);
  const early = Date.parse('2026-12-29T13:00:00Z'), before = healthy(early); before['intraday/latest.json'].rows = [{ Bid: null, Ask: null }];
  assert.equal(byId(await setup(early, before).consumer.call('feed_health')).qqq_chain.status, 'ok', 'options are not quoted before the open');
});

test('a complete Yahoo fallback is covered; missing prices are not', async () => {
  const files = healthy(TUESDAY), nasdaq = files['nasdaq/latest.json']; nasdaq.price_coverage = { nasdaq: 0, yahoo_regular: 101, missing: 0 };
  let r = byId(await setup(TUESDAY, files).consumer.call('feed_health')).nasdaq_snapshot;
  assert.deepEqual([r.status, r.reasons, r.detail.price_providers.yahoo_regular], ['ok', [], 101]);
  nasdaq.coverage.available = 60; nasdaq.price_coverage = { nasdaq: 0, yahoo_regular: 60, missing: 41 };
  r = byId(await setup(TUESDAY, files).consumer.call('feed_health')).nasdaq_snapshot;
  assert.deepEqual([r.status, r.reasons, r.detail.price_providers.missing], ['degraded', ['some_rows_unavailable'], 41]);
});

test('missing, malformed, undated and future evidence are never reported as current', async () => {
  const files = healthy(TUESDAY);
  delete files['intraday/spy/latest.json']; files['crypto/latest.json'] = { schema_version: 'other' };
  files['order-flow/qqq/v1/recent.json'].lastReceived = null; files['nasdaq/latest.json'].as_of = iso(TUESDAY + 600000);
  files['intraday/health.json'] = null;
  const out = await setup(TUESDAY, files).consumer.call('feed_health'), rows = byId(out);
  assert.equal(rows.spy_chain.status, 'missing'); assert.equal(rows.crypto_snapshot.status, 'failed'); assert.equal(rows.chain_collector.status, 'failed');
  assert.deepEqual([rows.qqq_order_flow.status, ...rows.qqq_order_flow.reasons], ['unknown', 'no_usable_timestamp']);
  assert.deepEqual([rows.nasdaq_snapshot.status, ...rows.nasdaq_snapshot.reasons], ['unknown', 'timestamp_in_future']);
  assert.equal(out.status, 'partial'); assert.deepEqual(out.errors, []);
});

test('early-close uncertainty and dates outside the calendar are unknown, not late', async () => {
  const eve = Date.parse('2026-12-24T19:30:00Z'); // 14:30 ET on a shortened day
  const rows = byId(await setup(eve, healthy(Date.parse('2026-12-24T18:00:00Z'), '2026-12-24')).consumer.call('feed_health'));
  assert.deepEqual([rows.qqq_chain.status, ...rows.qqq_chain.reasons], ['unknown', 'session_hours_unverified']);
  const beyond = Date.parse('2028-02-01T17:00:00Z');
  const out = await setup(beyond, healthy(beyond - 86400000, '2028-01-31')).consumer.call('feed_health');
  assert.equal(byId(out).qqq_chain.status, 'unknown'); assert.equal(byId(out).squeeze_scan.status, 'unknown'); assert.equal(out.session.last_opened, null);
});

test('a missed or running scan slot and an early scanner day are told apart', async () => {
  const files = healthy(TUESDAY); files[SCAN + 'latest-schedule.json'].status = 'missed';
  assert.equal(byId(await setup(TUESDAY, files).consumer.call('feed_health')).squeeze_scan.status, 'late');
  const early = Date.parse('2026-12-29T14:45:00Z'), morning = healthy(early); delete morning['oa203/scanner/2026-12-29/inprogress/latest.json'];
  assert.equal(byId(await setup(early, morning).consumer.call('feed_health')).options_scanner.status, 'pending');
  const later = healthy(TUESDAY); delete later['oa203/scanner/2026-12-29/inprogress/latest.json'];
  assert.equal(byId(await setup(TUESDAY, later).consumer.call('feed_health')).options_scanner.status, 'missing');
});

test('discovery judges the scheduled scan by its slots, not a 120-second age', async () => {
  const files = healthy(TUESDAY);
  const cap = async () => (await setup(TUESDAY, files).consumer.call('discover_sources')).capabilities.find(c => c.dataset === 'scheduled_squeeze');
  let c = await cap(); assert.equal(c.freshness.status, 'fresh'); assert.ok(c.freshness.age_seconds > 7200); assert.equal(c.freshness.stale_after_seconds, null);
  files[SCAN + 'latest-schedule.json'].status = 'missed'; c = await cap(); assert.equal(c.freshness.status, 'stale'); assert.match(c.freshness.message, /missed/);
});

test('total upstream failure is a failed call; unknown filters are rejected', async () => {
  const source = new Source({ read: async key => { throw new DataError('upstream_failure', 'down', key); } });
  const out = await new Consumer(source, { now: () => TUESDAY }).call('feed_health');
  assert.equal(out.status, 'failed'); assert.ok(out.errors.length);
  assert.equal((await setup(TUESDAY, healthy(TUESDAY)).consumer.call('feed_health', { feed: 'x' })).errors[0].code, 'invalid_filter');
});

test('only the fixed news index is read from the news bucket, and it matches the site', async () => {
  const site = fs.readFileSync(path.join(__dirname, '../backend/browser-data.js'), 'utf8');
  assert.ok(site.includes(`NEWS_R2_ORIGIN = '${NEWS_ORIGIN}'`)); assert.ok(site.includes(`NEWS_VIEW_INDEX_KEY = '${NEWS_INDEX_KEY}'`));
  const seen = [];
  const request = (url, options, onResponse) => { seen.push(url); const req = new EventEmitter(); req.destroy = () => {};
    const res = new EventEmitter(); res.statusCode = 200; res.headers = {}; res.destroy = () => {};
    queueMicrotask(() => { onResponse(res); res.emit('data', Buffer.from('{}')); res.emit('end'); req.emit('close'); }); return req; };
  await publicRead(NEWS_INDEX_KEY, 1000, 1000, request); await publicRead('intraday/health.json', 1000, 1000, request);
  assert.deepEqual(seen, [`${NEWS_ORIGIN}/${NEWS_INDEX_KEY}`, `${ORIGIN}/intraday/health.json`]);
  for (const key of ['news/v2/views/p/x/page-0001.json', 'news/v1/views/index.json', 'intraday/health.json/x', 'order-flow/qqq/v1/other.json']) assert.throws(() => permitted(key));
});

test('the tool is read-only, takes no arguments and carries the hosted allowance only when there is one', async () => {
  const tool = tools.find(t => t.name === 'feed_health');
  assert.equal(tool.annotations.readOnlyHint, true); assert.deepEqual(tool.inputSchema.properties, {}); assert.equal(tool.inputSchema.additionalProperties, false);
  for (const allowance of [null, () => ({ per_utc_day: 500, remaining_today: 499 })]) {
    const p = new Protocol(setup(TUESDAY, healthy(TUESDAY)).consumer, { allowance }); p.initialized = p.ready = true;
    const out = (await p.handle({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'feed_health', arguments: {} } })).result;
    assert.equal(out.isError, false); assert.equal(out.structuredContent.request_allowance?.remaining_today ?? null, allowance ? 499 : null);
  }
});

test('the hosted server reports the shared daily allowance it enforces', async () => {
  const { testKeys, testAuth, request } = require('./test-auth'); const { createHttpServer, HTTP_LIMITS } = require('./http');
  const keys = testKeys(), { settings, auth } = testAuth(keys); await auth.refresh();
  const server = createHttpServer(setup(TUESDAY, healthy(TUESDAY)).consumer, { policy: settings, auth, now: () => TUESDAY });
  await new Promise(resolve => server.listen(0, '0.0.0.0', resolve));
  try {
    const token = keys.token(), message = { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'feed_health', arguments: {} } };
    for (const used of [1, 2]) {
      const { request_allowance: allowance } = (await request(server, message, { token })).body.result.structuredContent;
      assert.equal(allowance.used_today, used); assert.equal(allowance.remaining_today, HTTP_LIMITS.perDay - used);
      assert.equal(allowance.per_utc_day, HTTP_LIMITS.perDay); assert.equal(allowance.resets_at, '2026-12-30T00:00:00.000Z');
    }
  } finally { await server.shutdown(); }
});

test('Dec 30 collector missing stream fields do not assert absence of daily closes', async () => {
  const files = healthy(TUESDAY);
  const labels = ['OVX','FVX5Y','TYX30Y','GVZ'];
  files['intraday/health.json'].symbols = {no_data_symbols:labels};
  const {detail} = byId(await setup(TUESDAY,files).consumer.call('feed_health')).chain_collector;
  assert.deepEqual(detail.stream_symbols_without_last_or_bid,labels);
  assert.match(detail.scope,/daily closes/);
  assert.equal(detail.symbols_without_data,undefined);
});
