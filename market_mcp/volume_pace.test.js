'use strict';
const test = require('node:test');
const { fixtureClient } = require('./fixtures');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Consumer } = require('./consumer');
const { Source, DataError, LIMITS, hash, permitted } = require('./source');
const { tools } = require('./server');
const { tradingDayList } = require('./overview');
const { ETF_KEY, ETFS, EARLY_CLOSES, SYMBOLS } = require('./volume_pace');

// Made-up volumes: every minute of a day trades the same number of shares, so
// each expected ratio can be read off the numbers below.
const SESSION = '2026-12-29', pad = n => String(n).padStart(2, '0'), clock = m => `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
const FIRST = 360, at = (day, minute) => new Date(Date.parse(`${day}T00:00:00-05:00`) + minute * 60000).toISOString();
const PRIOR = tradingDayList.filter(d => d < SESSION).slice(-8); // Dec 16 to 28, Dec 24 included
// The collector's baseline: the last reading of each 5-minute bucket.
function baseline(symbol, days, over = {}) {
  const buckets = {};
  for (let m = FIRST; m < 975; m += 5) buckets[clock(m)] = { samples: Object.entries(days).map(([date, perMinute]) => ({ date, cum_volume: perMinute * (m + 5 - FIRST) })) };
  return { symbol, bucket_minutes: 5, lookback_days: 20, min_days_required: 5, updated_through: '2026-12-28', buckets, ...over };
}
function store({ symbol = 'QQQ', now = 11 * 60 + 2, perMinute = () => 200, days = Object.fromEntries(PRIOR.map(d => [d, 100])), skip = [], session = SESSION, base = {}, volumeAt, seconds = () => 0 } = {}) {
  const taken = minute => new Date(Date.parse(at(session, minute)) + seconds(minute) * 1000).toISOString();
  const files = {}, prefix = `publications/v1/collector-chain/${symbol}/`;
  const total = volumeAt ?? (minute => { let sum = 0; for (let m = FIRST; m < minute; m++) sum += perMinute(m); return sum; });
  let sequence = 5000, latest;
  for (let minute = FIRST; minute <= now; minute++) {
    if (skip.includes(minute)) continue;
    sequence++;
    const payload = { symbol, date: session, timestamp: taken(minute), underlying_market: { symbol, session_volume: total(minute + 1) }, rows: [] };
    const body = JSON.stringify(payload), sha256 = hash(Buffer.from(body));
    files[`${prefix}blobs/${sha256}`] = body;
    files[`${prefix}entries/${String(sequence).padStart(12, '0')}.json`] = JSON.stringify({ schema: 'one-clock.publication.v1', stream: `collector-chain/${symbol}`, sequence, records: [{ eventAt: taken(minute), session }],
      evidence: [{ schema: 'collector.snapshot.csv.v1', key: `${prefix}blobs/${'0'.repeat(64)}`, sha256: '0'.repeat(64) }, { schema: 'collector.snapshot.payload.v1', key: `${prefix}blobs/${sha256}`, sha256 }] });
    latest = { ...payload, one_clock_publication: { stream: `collector-chain/${symbol}`, sequence } };
  }
  files[symbol === 'QQQ' ? 'intraday/latest.json' : 'intraday/spy/latest.json'] = JSON.stringify(latest);
  files[`baselines/${symbol.toLowerCase()}_rvol_buckets.json`] = JSON.stringify(baseline(symbol, days, base));
  return files;
}
function call(args, files, now = at(SESSION, 11 * 60 + 3)) {
  const reads = [], source = new Source({ read: async key => { reads.push(key); if (!Object.hasOwn(files, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return files[key]; } });
  return new Consumer(source, { now: () => Date.parse(now) }).call('volume_pace', args).then(out => Object.assign(out, { reads }));
}
const byName = out => Object.fromEntries(out.rows.map(r => [r.window, r]));

test('each window compares the same minutes exactly', async () => {
  const out = await call({}, store({ perMinute: m => m >= 645 ? 300 : 150 })); // 10:45 onwards doubles
  assert.deepEqual(out.errors, []); assert.equal(out.status, 'available'); assert.equal(out.freshness.status, 'fresh'); assert.equal(out.actual.measured_through, '11:00');
  const w = byName(out); assert.deepEqual([w['15m'].from, w['15m'].through], ['10:45', '11:00']);
  assert.deepEqual([w['15m'].volume, w['15m'].typical_volume, w['15m'].ratio], [4500, 1500, 3]);
  assert.deepEqual([w['30m'].volume, w['30m'].ratio], [6750, 2.25]); assert.deepEqual([w['60m'].volume, w['60m'].ratio], [11250, 1.875]);
  assert.deepEqual([w.session_to_date.volume, w.session_to_date.typical_volume], [285 * 150 + 15 * 300, 30000]); assert.equal(w.session_to_date.ratio, 1.575);
  assert.ok(out.reads.length <= LIMITS.requests); assert.ok(out.sources.filter(s => s.locator.includes('/blobs/')).every(s => s.checksum_verification === 'matches_publication_record'));
});

test('every row names its exact baseline dates, and an early close is always excluded', async () => {
  const [row] = (await call({}, store())).rows;
  assert.deepEqual(row.baseline_dates, PRIOR.filter(d => d !== '2026-12-24')); assert.deepEqual(row.excluded_dates, [{ date: '2026-12-24', reason: 'shortened_session' }]);
  const loud = await call({}, store({ days: { ...Object.fromEntries(PRIOR.map(d => [d, 100])), '2026-12-24': 1e6 } })); assert.equal(loud.rows[0].ratio, 2, 'the early close cannot move the average');
});

test('a day nobody recorded is named, and too few sessions give no ratio', async () => {
  const days = Object.fromEntries(PRIOR.filter(d => d !== '2026-12-22').map(d => [d, 100]));
  assert.deepEqual((await call({}, store({ days }))).rows[0].excluded_dates, [{ date: '2026-12-22', reason: 'readings_missing' }, { date: '2026-12-24', reason: 'shortened_session' }]);
  const few = await call({}, store({ days: Object.fromEntries(PRIOR.slice(-5).map(d => [d, 100])) }));
  assert.equal(few.status, 'partial'); for (const r of few.rows) { assert.equal(r.ratio, null); assert.equal(r.typical_volume, null); assert.ok(r.reasons.includes('fewer_baseline_sessions_than_required')); }
});

test('missing baseline minutes remove that day from that window only', async () => {
  const files = store(), key = 'baselines/qqq_rvol_buckets.json', p = JSON.parse(files[key]);
  p.buckets['10:40'].samples = p.buckets['10:40'].samples.filter(s => s.date !== '2026-12-21'); files[key] = JSON.stringify(p);
  const w = byName(await call({}, files)); assert.ok(w['15m'].excluded_dates.some(d => d.date === '2026-12-21' && d.reason === 'readings_missing')); assert.ok(w['30m'].baseline_dates.includes('2026-12-21')); assert.equal(w['15m'].ratio, 2);
});

test('a missing reading today is null, never zero or a shorter window', async () => {
  const w = byName(await call({}, store({ skip: [10 * 60 + 44] }))); // the reading that starts the 15-minute window
  assert.equal(w['15m'].volume, null); assert.equal(w['15m'].ratio, null); assert.deepEqual(w['15m'].reasons, ['reading_missing']); assert.equal(w['30m'].ratio, 2, 'the gap is stepped over'); assert.equal(w['60m'].ratio, 2);
  const none = await call({}, store({ volumeAt: () => null })); assert.equal(none.status, 'partial'); assert.ok(none.rows.every(r => r.volume === null && r.ratio === null && r.reasons.includes('volume_not_published')));
});

test('the observation time is the reading that was retrieved, to the second', async () => {
  // Each capture lands on a different second; the 10:59 reading was taken at :31 and the newest at :47.
  const seconds = m => m === 659 ? 31 : m === 662 ? 47 : m % 7, out = await call({}, store({ seconds }), '2026-12-29T16:02:50Z');
  assert.equal(out.actual.snapshot_at, '2026-12-29T16:02:47.000Z'); assert.equal(out.freshness.observed_at, '2026-12-29T15:59:31.000Z'); assert.equal(out.freshness.age_seconds, 199); assert.equal(out.freshness.status, 'fresh');
  // When the newest snapshot is itself the reading, its own time is used.
  const own = await call({}, store({ now: 664, seconds: () => 12 }), '2026-12-29T16:04:30Z'); assert.equal(own.freshness.observed_at, '2026-12-29T16:04:12.000Z');
});

test('without a retrieved reading there is no time and no freshness', async () => {
  // The newest snapshot is current, but no per-minute record was published.
  const files = store({ seconds: () => 47 }); for (const k of Object.keys(files)) if (k.includes('/entries/')) delete files[k];
  const skipped = store({ seconds: () => 47, skip: [659] }), empty = store({ volumeAt: m => m === 660 ? null : m * 100 }), bare = store(), latest = JSON.parse(bare['intraday/latest.json']); delete latest.one_clock_publication; bare['intraday/latest.json'] = JSON.stringify(latest);
  for (const [name, f] of Object.entries({ files, skipped, empty, bare })) {
    const out = await call({}, f, '2026-12-29T16:02:50Z'); assert.deepEqual(out.errors, [], name); assert.ok(out.rows.every(r => r.volume === null && r.ratio === null), name);
    assert.equal(out.freshness.observed_at, null, name); assert.equal(out.freshness.status, 'unknown', name); assert.equal(out.freshness.age_seconds, null, name); assert.equal(out.status, 'partial', name);
  }
});

test('an outage earlier in the day does not shift later windows', async () => {
  const out = await call({}, store({ now: 13 * 60 + 2, skip: Array.from({ length: 22 }, (_, i) => 12 * 60 + 5 + i) }), at(SESSION, 13 * 60 + 3)), w = byName(out);
  assert.equal(w['60m'].from, '12:00'); assert.equal(w['60m'].ratio, 2); assert.equal(w['60m'].volume, 12000); assert.equal(w['30m'].ratio, 2); assert.ok(out.reads.length <= LIMITS.requests);
});

test('windows do not reach back before the open', async () => {
  const w = byName(await call({}, store({ now: 9 * 60 + 46 }), at(SESSION, 9 * 60 + 47)));
  assert.equal(w['15m'].from, '09:30'); assert.equal(w['15m'].ratio, 2); assert.deepEqual(w['30m'].reasons, ['window_starts_before_the_open']); assert.equal(w['30m'].volume, null); assert.equal(w.session_to_date.ratio, 2);
});

test('after the close the windows still end at 16:00', async () => {
  const out = await call({}, store({ now: 974 }), '2026-12-29T23:00:00Z'); assert.equal(out.actual.measured_through, '16:00'); assert.equal(out.freshness.status, 'idle'); assert.equal(byName(out)['60m'].ratio, 2);
});

test('an early-close day is measured to 13:00 and flagged', async () => {
  const session = '2026-12-24', days = Object.fromEntries(tradingDayList.filter(d => d < session).slice(-7).map(d => [d, 100]));
  const out = await call({}, store({ session, days, now: 13 * 60 + 14 }), '2026-12-24T18:30:00Z');
  assert.equal(out.actual.session_shortened, true); assert.equal(out.actual.measured_through, '13:00'); assert.equal(out.status, 'partial'); assert.equal(out.rows[0].ratio, 2); assert.ok(out.rows.every(r => r.reasons.includes('current_session_shortened')));
});

test('a real zero stays zero, and nothing is divided by zero', async () => {
  assert.equal((await call({}, store({ perMinute: () => 0 }))).rows[0].ratio, 0);
  const out = await call({}, store({ days: Object.fromEntries(PRIOR.map(d => [d, 0])) })); assert.equal(out.rows[0].ratio, null); assert.equal(out.rows[0].typical_volume, 0); assert.ok(out.rows[0].reasons.includes('baseline_volume_is_zero'));
  const falling = byName(await call({}, store({ volumeAt: m => 100000 - m }))); assert.equal(falling['15m'].ratio, null); assert.ok(falling['15m'].reasons.includes('cumulative_volume_decreased'));
});

test('SPY uses its own files, and an unpublished stream is explained', async () => {
  const out = await call({ symbol: 'SPY' }, store({ symbol: 'SPY' })); assert.equal(out.rows[0].ratio, 2); assert.ok(out.reads.every(k => !/qqq|QQQ/.test(k)));
  const files = store(), latest = JSON.parse(files['intraday/latest.json']); delete latest.one_clock_publication; files['intraday/latest.json'] = JSON.stringify(latest);
  const bare = await call({}, files); assert.equal(bare.status, 'partial'); assert.ok(bare.rows.every(r => r.reasons.includes('per_minute_records_not_published')));
});

test('a record that does not match its checksum is refused', async () => {
  const files = store(); for (const k of Object.keys(files)) if (k.includes('/blobs/')) files[k] = files[k].replace('"rows":[]', '"rows":[1]');
  const out = await call({}, files); assert.equal(out.status, 'failed'); assert.match(out.errors[0].message, /checksum/);
});

const etfRow = (over = {}) => ({ average: { volume: 1000, sessions: 20, from: '2026-11-30', to: '2026-12-28', shortened_dates: ['2026-12-24'] },
  pace: { session: SESSION, through: '2026-12-29T11:00:00-05:00', minutes: 90, volume: 50, typical_volume: 100, ratio: 0.5, baseline_dates: ['2026-12-22', '2026-12-23', '2026-12-28'], excluded_dates: [{ date: '2026-12-24', reason: 'shortened_session' }] }, reasons: [], observed_at: '2026-12-29T16:00:00+00:00', ...over });
const etfFile = (row, over = {}) => ({ [ETF_KEY]: JSON.stringify({ schema_version: 1, dataset: 'etf_volume_pace', source: 'yahoo_finance', generated_at: '2026-12-29T16:01:00+00:00', symbols: { SMH: row }, ...over }) });
test('ETFs are missing until published, then keep their reasons', async () => {
  for (const symbol of ETFS) assert.equal((await call({ symbol }, {})).status, 'missing');
  const out = await call({ symbol: 'SMH' }, etfFile(etfRow())); assert.deepEqual(out.errors, []); assert.equal(out.status, 'available'); assert.equal(out.rows[0].ratio, 0.5); assert.deepEqual(out.rows[0].average_shortened_dates, ['2026-12-24']);
  const blank = etfRow({ pace: { ratio: null, baseline_dates: [], excluded_dates: [] }, reasons: ['pace:minutes_missing'] }), partial = await call({ symbol: 'SMH' }, etfFile(blank)); assert.equal(partial.status, 'partial'); assert.equal(partial.rows[0].ratio, null); assert.deepEqual(partial.rows[0].reasons, ['pace:minutes_missing']);
  assert.match((await call({ symbol: 'SMH' }, etfFile({ ...blank, reasons: [] }))).errors[0].message, /null without a reason/);
  assert.equal((await call({ symbol: 'HYG' }, etfFile(etfRow()))).coverage.reason, 'symbol_not_in_file'); assert.equal((await call({ symbol: 'SMH' }, etfFile(etfRow(), { source: 'other' }))).status, 'failed');
});

test('bad requests and damaged baselines are refused', async () => {
  for (const args of [{ symbol: 'NVDA' }, { symbol: 'constructor' }, { symbol: ['QQQ'] }, { window: 15 }]) assert.equal((await call(args, store())).errors[0].code, 'invalid_filter');
  for (const base of [{ symbol: 'SPY' }, { bucket_minutes: 15 }, { buckets: { '10:41': { samples: [] } } }, { buckets: { '10:40': { samples: [{ date: '2026-12-21', cum_volume: -1 }] } } }, { buckets: { '10:40': { samples: [{ date: '2026-12-21', cum_volume: 1 }, { date: '2026-12-21', cum_volume: 2 }] } } }]) assert.equal((await call({}, store({ base }))).errors[0].code, 'incompatible_schema');
});

test('the early-close dates match the collector and the staged ETF builder', t => {
  const read = file => { try { return fs.readFileSync(path.join(__dirname, '..', file), 'utf8'); } catch { return null; } };
  const table = read('market_data/live_market/price_sessions.py'), etf = read('market_data/nasdaq_collector/etf_volume.py');
  if (!table || !etf) return t.skip('the collector source is not mounted here');
  const block = /EQUITY_EARLY_CLOSES[^{]*\{([^}]*)\}/.exec(table)[1];
  assert.deepEqual([...block.matchAll(/date\((\d+), (\d+), (\d+)\)/g)].map(m => `${m[1]}-${pad(m[2])}-${pad(m[3])}`), [...EARLY_CLOSES]);
  assert.deepEqual([.../SYMBOLS = \(([^)]*)\)/.exec(etf)[1].matchAll(/"(\w+)"/g)].map(m => m[1]), [...ETFS]);
});

test('the names are allowlisted exactly and the tool is read-only', () => {
  permitted('baselines/spy_rvol_buckets.json'); permitted(`publications/v1/collector-chain/SPY/entries/${'0'.repeat(12)}.json`); permitted(ETF_KEY);
  for (const key of ['baselines/iwm_rvol_buckets.json', 'publications/v1/collector-chain/QQQ/head.json', 'publications/v1/collector-chain/IBIT/entries/000000000001.json', 'publications/v1/collector-chain/QQQ/blobs/../x', ETF_KEY + 'x']) assert.throws(() => permitted(key));
  const tool = tools.find(t => t.name === 'volume_pace'); assert.equal(tool.annotations.readOnlyHint, true); assert.deepEqual(tool.inputSchema.properties.symbol.enum, [...SYMBOLS]);
});

test('MCP accepts one symbols entry or legacy symbol and rejects conflicts before any read', async () => {
  const { tools, reads, call } = await fixtureClient({ ...store(), ...store({ symbol: 'SPY' }) }, Date.parse(at(SESSION, 663)));
  const schema = tools.find(t => t.name === 'volume_pace').inputSchema;
  assert.deepEqual(schema.properties.symbols, { type: 'array', minItems: 1, maxItems: 1, items: { type: 'string', enum: SYMBOLS } });
  assert.deepEqual(schema.not.required, ['symbol', 'symbols']);
  assert.equal(schema.additionalProperties, false);
  for (const args of [{ symbols: [] }, { symbols: 'SPY' }, { symbols: ['QQQ', 'SPY'] }, { symbols: ['QQQ', 'QQQ'] },
    { symbols: ['NVDA'] }, { symbols: [1] }, { symbols: null }, { symbol: null }, { symbol: ['QQQ'] },
    { symbols: ['SPY'], symbol: 'QQQ' }, { symbols: ['QQQ'], symbol: 'QQQ' }, { symbols: ['QQQ'], extra: 1 }]) {
    const out = await call('volume_pace', args);
    assert.equal(out.errors[0].code, 'invalid_filter');
  }
  assert.deepEqual(reads, []);
  const run = async args => {
    const start = reads.length;
    const { rows, status, freshness, actual, coverage } = await call('volume_pace', args);
    return { rows, status, freshness, actual, coverage, keys: reads.slice(start) };
  };
  const spy = await run({ symbols: ['SPY'] });
  assert.equal(spy.status, 'available');
  assert.equal(spy.actual.symbol, 'SPY');
  assert.deepEqual(spy, await run({ symbol: 'SPY' }));
  assert.deepEqual(await run({ symbols: ['QQQ'] }), await run({}));
  assert.equal((await run({ symbols: ['SMH'] })).status, 'missing');
  const catalog = await call('discover_sources');
  assert.equal(catalog.volume_pace.max_symbols, 1);
  assert.deepEqual(catalog.volume_pace.symbols, SYMBOLS);
});
