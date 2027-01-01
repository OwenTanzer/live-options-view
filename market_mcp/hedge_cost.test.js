'use strict';
// qqq_hedge_cost on made-up chains priced from a known volatility and forward,
// so the right contract, IV and delta are all known in advance.
const test = require('node:test');
const { fixtureClient } = require('./fixtures');
const assert = require('node:assert/strict');
const { Consumer } = require('./consumer');
const { Source, DataError } = require('./source');
const { tools } = require('./server');
const ts = require('./term_structure');
const { isWeekly, measure } = require('./hedge_cost');

const NOW = Date.parse('2026-12-29T16:50:00Z'), CAPTURE = Date.parse('2026-12-29T16:45:02Z'), SPOT = 600.2, FORWARD = 600.8, VOL = 0.2; // Tuesday 11:50 ET
const HEAD = 'TradeDate,Expiration,Strike,Type,OptionSymbol,Bid,Ask,IV,Delta,UnderlyingPrice,BidReceivedAt,AskReceivedAt';
const name = (e, day = '20261229', time = '114502000000') => `raw/weekly/${e.replaceAll('-', '')}/qqq_chain_${day}_${time}.csv`;
const symbol = (e, type, strike) => `QQQ${e.slice(2).replaceAll('-', '')}${type === 'call' ? 'C' : 'P'}${String(strike * 1000).padStart(8, '0')}`;
function chain(e, { edit = r => r, capture = CAPTURE, low = 560, high = 640 } = {}) {
  const years = (ts.closeOf(e) - capture) / (365 * 86400000), at = new Date(capture - 2000).toISOString(), lines = [HEAD];
  for (let strike = low; strike <= high; strike++) for (const type of ['call', 'put']) {
    const mid = ts.price(FORWARD, strike, VOL, years, type), half = mid / 50, r = edit({ strike, type, bid: mid - half, ask: mid + half, bidAt: at, askAt: at });
    if (r) lines.push(['2026-12-29', e, r.strike, r.type, symbol(e, type, strike), r.bid, r.ask, 9.99, 0.77, SPOT, r.bidAt, r.askAt].join(','));
  }
  return lines.join('\n') + '\n';
}
const minute = (over = {}) => JSON.stringify({ symbol: 'QQQ', date: '2026-12-29', expiration: '2026-12-29', timestamp: '2026-12-29T16:49:30Z', underlying_price: SPOT,
  rows: [598, 599, 600, 601].flatMap(k => ['call', 'put'].map(type => ({ Expiration: '2026-12-29', Strike: k, Type: type, OptionSymbol: symbol('2026-12-29', type, k), Bid: 1.1, Ask: 1.12 }))), ...over });
function store(expirations = ['2026-12-30', '2026-12-31', '2027-01-06'], edits = {}) {
  const files = { 'intraday/latest.json': minute(), 'manifest.json': JSON.stringify({ weekly_expirations: Object.fromEntries(expirations.map(e => [e, [name(e)]])) }) };
  for (const e of expirations) files[name(e)] = chain(e, edits[e]); return files;
}
async function call(files = store(), args = {}, now = NOW) {
  const reads = [], source = new Source({ read: async key => { reads.push(key); if (!Object.hasOwn(files, key)) throw new DataError('missing_artifact', 'Fixture is absent.', key); return files[key]; } });
  return Object.assign(await new Consumer(source, { now: () => now }).call('qqq_hedge_cost', args), { reads });
}
const find = (row, bucket, type) => row.contracts.find(c => c.bucket === bucket && c.type === type);
const rowOf = async edit => (await call(store(undefined, { '2026-12-31': { edit } }))).rows.find(r => r.expiration === '2026-12-31');

test('expirations and contracts are the representative ones', async () => {
  const out = await call(); assert.deepEqual(out.errors, []); assert.ok(out.reads.length <= 4);
  assert.deepEqual(out.rows.map(r => [r.expiration, r.roles, r.days_to_expiry, r.sessions_to_expiry]), [['2026-12-29', ['same_day'], 0, 0], ['2026-12-30', ['next_session'], 1, 1], ['2026-12-31', ['nearest_weekly'], 2, 2]], 'January 1 is a holiday, so the weekly is Thursday');
  for (const row of out.rows.slice(1)) {
    assert.equal(row.status, 'ok'); assert.equal(row.freshness, 'fresh'); assert.ok(Math.abs(row.forward - FORWARD) < 0.01); assert.equal(row.contracts.length, 6);
    assert.equal(find(row, 'atm', 'put').strike, 600); assert.equal(find(row, 'atm', 'call').strike, 600);
    const years = (ts.closeOf(row.expiration) - CAPTURE) / (365 * 86400000);
    for (const [bucket, target] of [['25_delta', 0.25], ['10_delta', 0.1]]) for (const type of ['put', 'call']) {
      const c = find(row, bucket, type); let best = null;
      for (let k = 560; k <= 640; k++) { if (type === 'put' ? k >= FORWARD : k <= FORWARD) continue; const n = ts.normal(ts.d1(FORWARD, k, VOL, years)), d = Math.abs((type === 'call' ? n : 1 - n) - target); if (!best || d < best[1]) best = [k, d]; }
      assert.equal(c.strike, best[0], `${row.expiration} ${bucket} ${type}`); assert.ok(Math.abs(c.iv - VOL) < 2e-3, 'not the 9.99 in the feed column'); assert.equal(Math.sign(c.delta), type === 'put' ? -1 : 1); assert.ok(Math.abs(Math.abs(c.delta) - target) < 0.07);
      assert.equal(c.option_symbol, symbol(row.expiration, type, c.strike));
    }
  }
});

test('spread, cost and quote age are exact', async () => {
  const at = new Date(CAPTURE - 7000).toISOString(), c = find(await rowOf(r => r.strike === 600 && r.type === 'put' ? { ...r, bid: 2.9, ask: 3.1, bidAt: at } : r), 'atm', 'put');
  assert.deepEqual([c.bid, c.ask, c.mid, c.spread, c.spread_pct_of_mid, c.mid_pct_of_spot], [2.9, 3.1, 3, 0.2, 6.67, 0.4998]); assert.equal(c.bid_received_at, at); assert.equal(c.ask_received_at, new Date(CAPTURE - 2000).toISOString()); assert.equal(c.quote_age_at_capture_seconds, 7);
});

test('an at-the-money contract without a usable quote is unavailable, never its neighbour', async () => {
  const cases = [[{ ask: '' }, 'ask_missing'], [{ bid: '' }, 'bid_missing'], [{ bid: 0 }, 'bid_is_zero'], [{ bid: '', ask: '' }, 'no_quote'], [{ ask: 0.01 }, 'crossed_quote'], [{ bidAt: '' }, 'quote_time_missing'], [{ askAt: new Date(CAPTURE - 600000).toISOString() }, 'quote_stale_at_capture'], [null, 'not_listed_in_capture']];
  for (const [change, reason] of cases) {
    const row = await rowOf(r => r.strike === 600 && r.type === 'put' ? change && { ...r, ...change } : r), c = find(row, 'atm', 'put');
    assert.equal(c.status, 'unavailable'); assert.deepEqual(c.reasons, [reason]); assert.equal(c.strike, 600); for (const k of ['bid', 'ask', 'mid', 'spread', 'iv', 'delta', 'bid_received_at']) assert.equal(c[k], null, `${reason} ${k}`);
    assert.equal(find(row, 'atm', 'call').status, 'ok', 'the other side is unaffected'); assert.equal(row.status, 'partial');
  }
});

test('a delta contract names neighbours that had no quote, and an empty region is unavailable', async () => {
  const strike = find(await rowOf(r => r), '25_delta', 'put').strike;
  const row = await rowOf(r => r.strike === strike && r.type === 'put' ? { ...r, ask: '' } : r), c = find(row, '25_delta', 'put'); assert.equal(c.status, 'ok'); assert.equal(Math.abs(c.strike - strike), 1); assert.deepEqual(c.neighbours_without_quote, [strike]);
  const bare = await rowOf(r => r.type === 'put' && r.strike < 597 ? { ...r, bid: '' } : r); assert.deepEqual(find(bare, '10_delta', 'put').reasons, ['no_current_quote_near_this_delta']); assert.equal(find(bare, '10_delta', 'put').strike, null);
  assert.deepEqual(find(await rowOf(r => r.strike < 597 ? null : r), '10_delta', 'put').reasons, ['no_listed_contract_near_this_delta']);
});

test('without a forward the quotes stay and the derived values are null', async () => {
  const row = await rowOf(r => r.type === 'call' && r.strike !== 600 ? { ...r, bid: '' } : r), c = find(row, 'atm', 'put');
  assert.equal(row.forward, null); assert.equal(c.status, 'partial'); assert.ok(c.mid > 0); assert.equal(c.iv, null); assert.equal(c.delta, null); assert.deepEqual(find(row, '25_delta', 'put').reasons, ['too_few_paired_quotes_near_spot']);
});

test('same-day quotes have no times, so nothing is computed from them', async () => {
  const row = (await call()).rows[0]; assert.equal(row.quote_times, 'not_published'); assert.equal(row.status, 'unavailable'); assert.deepEqual(row.reasons, ['quote_times_not_published']); assert.ok(row.contracts.every(c => c.mid === null && c.iv === null)); assert.equal(row.freshness, 'unknown');
  assert.deepEqual(row.at_the_money_as_published, { snapshot_at: '2026-12-29T16:49:30.000Z', quote_times: 'not_published', contracts: [{ type: 'put', strike: 600, option_symbol: symbol('2026-12-29', 'put', 600), bid: 1.1, ask: 1.12 }, { type: 'call', strike: 600, option_symbol: symbol('2026-12-29', 'call', 600), bid: 1.1, ask: 1.12 }] });
  const old = store(); old['intraday/latest.json'] = minute({ date: '2026-12-28', expiration: '2026-12-28' }); assert.deepEqual((await call(old)).rows[0].reasons, ['no_same_day_snapshot_yet']);
  const evening = await call(store(), {}, Date.parse('2026-12-29T21:30:00Z')); assert.deepEqual(evening.rows[0].reasons, ['expired']); assert.ok(!evening.reads.includes('intraday/latest.json'));
});

test('on the weekly expiration day the timed archive covers the same-day chain', async () => {
  const day = '2026-12-31', capture = Date.parse('2026-12-31T16:45:02Z'), key = name(day, '20261231'), next = name('2027-01-04', '20261231');
  const files = { [key]: chain(day, { capture }), [next]: chain('2027-01-04', { capture }), 'manifest.json': JSON.stringify({ weekly_expirations: { [day]: [name(day), key], '2027-01-04': [next] } }) };
  const out = await call(files, {}, capture + 120000), row = out.rows[0]; assert.deepEqual(out.errors, []); assert.equal(row.quote_times, 'per_quote'); assert.equal(row.status, 'ok'); assert.equal(find(row, 'atm', 'put').strike, 600);
  assert.deepEqual(out.coverage.missing_expirations, [{ role: 'nearest_weekly', reason: 'not_published' }]); assert.equal(out.status, 'partial');
  files['manifest.json'] = JSON.stringify({ weekly_expirations: { [day]: [name(day)], '2027-01-04': [next] } }); files['intraday/latest.json'] = minute({ date: day, expiration: day, rows: [], timestamp: '2026-12-31T16:46:00Z' });
  assert.equal((await call(files, {}, capture + 120000)).rows[0].quote_times, 'not_published', "an earlier day's capture is not today's");
});

test('time to expiry ends at the 13:00 close on a shortened day', () => {
  // Priced with 20% volatility and the hours really left, spot and forward 500, 0.001 either side of the midpoint.
  const quoted = (e, capture, hours) => { const at = new Date(capture - 1000).toISOString(), rows = [];
    for (let k = 497; k <= 503; k++) for (const type of ['call', 'put']) { const mid = ts.price(500, k, 0.2, hours * 3600000 / ts.YEAR_MS, type); rows.push({ Expiration: e, Strike: k, Type: type, OptionSymbol: symbol(e, type, k), Bid: mid - 0.001, Ask: mid + 0.001, UnderlyingPrice: 500, BidReceivedAt: at, AskReceivedAt: at }); } return measure(rows, e, 'k', capture); };
  const short = quoted('2026-12-24', Date.parse('2026-12-24T17:00:00Z'), 1), normal = quoted('2026-12-31', Date.parse('2026-12-31T17:00:00Z'), 4);
  for (const m of [short, normal]) for (const type of ['put', 'call']) { const c = find(m, 'atm', type); assert.equal(c.status, 'ok'); assert.equal(c.strike, 500); assert.ok(Math.abs(c.iv - 0.2) < 1e-3, `${c.iv}`); }
  const after = quoted('2026-12-24', Date.parse('2026-12-24T18:00:00Z'), 1); assert.equal(after.status, 'unavailable'); assert.deepEqual(after.reasons, ['expired_at_capture']); assert.ok(after.contracts.every(c => c.mid === null && c.iv === null));
});

test('a contract that expired at an early close is not offered for the rest of the afternoon', async () => {
  const day = '2026-12-24', capture = Date.parse('2026-12-24T16:45:02Z'), key = name(day, '20261224'), next = name('2026-12-28', '20261224');
  const files = { [key]: chain(day, { capture }), [next]: chain('2026-12-28', { capture }), 'manifest.json': JSON.stringify({ weekly_expirations: { [day]: [key], '2026-12-28': [next] } }) };
  const before = await call(files, {}, Date.parse('2026-12-24T17:59:00Z')); assert.deepEqual(before.errors, []); assert.equal(before.rows[0].expiration, day); assert.equal(before.rows[0].status, 'ok');
  for (const when of ['2026-12-24T18:00:00Z', '2026-12-24T20:30:00Z']) { const out = await call(files, {}, Date.parse(when)); assert.deepEqual(out.rows[0].reasons, ['expired'], when); assert.ok(out.rows[0].contracts.every(c => c.bid === null)); assert.ok(!out.reads.includes(key)); }
  assert.equal((await call(store(), {}, Date.parse('2026-12-29T20:59:00Z'))).rows[0].reasons[0], 'quote_times_not_published', 'a normal session runs to 16:00');
});

test('an expiration whose close is not known is withheld', async () => {
  const far = '2028-01-21', files = store(['2026-12-30', '2026-12-31']), key = name(far); files['manifest.json'] = JSON.stringify({ weekly_expirations: { [far]: [key] } });
  const out = await call(files, { expiration: far }); assert.deepEqual(out.errors, []); assert.deepEqual(out.rows[0].reasons, ['expiration_cutoff_unverified']); assert.ok(out.rows[0].contracts.every(c => c.mid === null && c.iv === null)); assert.equal(out.status, 'partial'); assert.ok(!out.reads.includes(key));
});

test('one expiration can be asked for, and staleness follows its quotes', async () => {
  const one = await call(store(), { expiration: '2027-01-06' }); assert.deepEqual(one.rows.map(r => [r.expiration, r.roles]), [['2027-01-06', ['requested']]]); assert.equal(one.status, 'available'); assert.equal(one.reads.length, 2);
  const late = await call(store(), { expiration: '2027-01-06' }, NOW + 3600000); assert.equal(late.freshness.status, 'stale'); assert.equal(late.status, 'partial');
  const none = await call(store(), { expiration: '2027-02-19' }); assert.equal(none.status, 'empty'); assert.equal(none.coverage.requested_expiration, 'not_published');
  for (const args of [{ expiration: '2026-13-01' }, { expiration: ['2027-01-06'] }, { strike: 600 }]) assert.equal((await call(store(), args)).errors[0].code, 'invalid_filter');
  assert.equal((await call({})).status, 'missing');
});

test('the weekly expiration is the last session of its week', () => {
  assert.deepEqual(['2026-12-31', '2027-01-04', '2027-01-08', '2027-01-06', '2027-03-25'].map(isWeekly), [true, false, true, false, true]); // Good Friday is March 26
});

test('the tool is read-only and says it is not advice', () => {
  const tool = tools.find(t => t.name === 'qqq_hedge_cost'); assert.equal(tool.annotations.readOnlyHint, true); assert.match(tool.description, /not advice/);
});

// Selected timing and schema evidence from intraday/latest.json, Dec 30,
// 2d586a12083403af82e1513ed0343fc370f9251c8cf791af586d8b9aa6b26132.
// Keep the real cutoff and missing fields, substitute all prices and strikes.
test('134 legacy rows have no clocks and a post-expiry file cannot reopen the chain', async () => {
  const day = '2026-12-30', timestamp = '2026-12-30T21:14:00.008360+00:00';
  const rows = Array.from({length:134},(_,i)=>{
    const Type = i%2 ? 'put':'call', Strike = 567+Math.floor(i/2);
    return {Type,Strike,Expiration:day,OptionSymbol:symbol(day,Type,Strike),UnderlyingPrice:SPOT,Bid:1,Ask:1.1};
  });
  const files = store([]);
  files['intraday/latest.json'] = minute({date:day,expiration:day,timestamp,rows});
  const expired = await call(files,{expiration:day},Date.parse(timestamp));
  assert.deepEqual(expired.rows[0].reasons,['expired']);
  assert.ok(!expired.reads.includes('intraday/latest.json'));
  // Exercise the same schema with an explicitly synthetic in-session capture.
  files['intraday/latest.json'] = minute({date:day,expiration:day,timestamp:day+'T16:49:00Z',rows});
  const legacy = (await call(files,{expiration:day},Date.parse(day+'T16:50:00Z'))).rows[0];
  assert.equal(legacy.quote_times,'not_published');
  assert.ok(legacy.contracts.every(c=>c.mid===null));
});

const CLOCKS = {BidObservedAt:'DXLink.Quote.bidTime',AskObservedAt:'DXLink.Quote.askTime',
  BidReceivedAt:'collector.Quote.bid_ts',AskReceivedAt:'collector.Quote.ask_ts'};
const EXP = '2026-12-29', stamp = seconds => new Date(CAPTURE-seconds*1000).toISOString();
async function observed(edit=()=>{}, source=CLOCKS, now=NOW, multi=false) {
  const rows = chain(EXP).trim().split('\n').slice(1).map(line=>{
    const r = Object.fromEntries(HEAD.split(',').map((key,i)=>[key,line.split(',')[i]]));
    for(const k of ['Strike','Bid','Ask','UnderlyingPrice']) r[k] = Number(r[k]);
    r.BidObservedAt = stamp(9);
    r.AskObservedAt = stamp(4);
    edit(r);
    return r;
  });
  const files = multi ? store() : store([]);
  files['intraday/latest.json'] = minute({timestamp:stamp(0),rows,quote_time_source:source});
  return (await fixtureClient(files, now)).call('qqq_hedge_cost', multi ? {} : { expiration: EXP });
}

test('DXLink observations date the ATM, forward, delta buckets and minute freshness', async () => {
  const out = await observed(), row = out.rows[0];
  assert.deepEqual(out.errors,[]);
  assert.equal(row.quote_times,'per_quote');
  assert.deepEqual(row.quote_time_source,CLOCKS);
  assert.equal(row.observed_pairs,162);
  assert.equal(row.time_basis, 'provider_event');
  assert.equal(row.capture_cadence_seconds, 60);
  assert.equal(row.capture_age_seconds, 298);
  assert.equal(row.age_seconds, 307);
  assert.equal(row.oldest_input_at,stamp(9));
  assert.equal(row.stale_after_seconds,300);
  assert.equal(out.freshness.status,'stale'); // capture 298 s ago, older side 307 s
  assert.equal((await observed(undefined,CLOCKS,CAPTURE+20000)).freshness.status,'fresh');
  for(const c of row.contracts.filter(c=>c.mid!==null)){
    assert.equal(c.bid_received_at,stamp(2));
    assert.equal(c.ask_received_at,stamp(2));
    assert.equal(c.bid_observed_at,stamp(9));
    assert.equal(c.ask_observed_at,stamp(4));
    assert.equal(c.quote_age_at_capture_seconds,9);
  }
  assert.ok(find(row,'atm','put').mid>0);
  assert.ok(row.contracts.some(c=>c.bucket!=='atm' && c.mid>0));
});

test('each ATM side fails independently and cannot use receipt or capture as its observation', async () => {
  for(const side of ['Bid','Ask']) for(const bad of [null,stamp(121),stamp(-1),stamp(1),'2026-12-29','2026-02-30T16:45:00Z',stamp(2).replace('.000Z','.000001+00:00')]){
    const out = await observed(r=>{if(r.Strike===600 && r.Type==='put') r[side+'ObservedAt']=bad});
    const row = out.rows[0], put = find(row,'atm','put');
    const stale = bad===stamp(121);
    assert.equal(put.mid,null);
    assert.equal(put.iv,null);
    assert.equal(put[side.toLowerCase()+'_observed_at'],stale?bad:null);
    assert.equal(put[side.toLowerCase()+'_received_at'],stamp(2));
    assert.deepEqual(put.reasons,[stale?'quote_stale_at_capture':'quote_time_missing']);
    assert.ok(find(row,'atm','call').mid>0);
  }
});

test('no provider pair means no derived prices, even with recent receipts', async () => {
  for(const edit of [r=>{r.BidObservedAt=null},r=>{r.AskReceivedAt=null},r=>{r.BidReceivedAt=stamp(-1)}]){
    const row = (await observed(edit)).rows[0];
    assert.equal(row.quote_times,'not_published');
    assert.equal(row.oldest_input_at,null);
    assert.equal(row.age_seconds, null);
    assert.equal(row.time_basis, null);
    assert.equal(row.freshness, 'unknown');
    assert.equal(row.forward,null);
    assert.ok(row.contracts.every(c=>c.mid===null && c.delta===null));
  }
  const wrong = await observed(undefined,{...CLOCKS,BidObservedAt:'collector.Quote.bid_ts'});
  assert.equal(wrong.rows[0].quote_times,'not_published');
  assert.deepEqual((await observed(undefined,CLOCKS,CAPTURE-1000)).rows[0].reasons,['invalid_capture_time']);
});

test('minute identity failures withhold just the affected contract before parity', async () => {
  const clean = await observed(undefined,CLOCKS,NOW,true);
  for (const bad of ['', 'QQQ261230C00600000', 'SPY261229P00600000',
    'QQQ261230P00600000','QQQ261229C00600000','QQQ261229P00600500',null]) {
    const out = await observed(r=>{
      if (r.Strike===600 && r.Type==='put') r.OptionSymbol=bad;
    },CLOCKS,NOW,true);
    assert.deepEqual(out.errors,[],String(bad));
    assert.equal(out.rows.length,3);
    assert.deepEqual(out.rows.slice(1),clean.rows.slice(1));
    const row = out.rows[0], put = find(row,'atm','put');
    assert.deepEqual(put.reasons,['invalid_contract_identity']);
    assert.equal(put.option_symbol,null);
    for (const field of ['mid','iv','delta']) assert.equal(put[field],null);
    assert.equal(row.observed_pairs,161);
    assert.equal(find(row,'atm','call').status,'ok');
  }
});
