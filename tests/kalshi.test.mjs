import test from 'node:test';
import assert from 'node:assert/strict';
import { handleKalshi, captureKalshiMinute, kalshiTick, settleKalshiMarket } from '../backend/kalshi.js';
import { ACCOUNT, CREDIT_ORIGIN, SITE, OWNER_ID } from '../backend/kalshi-access.js';
import { kalshiFee, kalshiSnapshot } from '../backend/kalshi-model.js';
import { discover, fetchMarket, displayMarket, effectiveFee, publicRead } from '../backend/kalshi-source.js';
import { quoteEvent, compareEvent } from '../backend/prediction-model.js';
import { claimMinute, readState, writeMinuteCatalog, archive, getArchive, budget, pruneArchive } from '../backend/kalshi-store.js';
import { createStorage } from '../backend/storage.js';
import worker from '../backend/index.js';
import { fixture, envFixture, network, request, COOKIE, TICKER } from './helpers/kalshi_fixture.mjs';

async function scenario(fn) {
  const f = fixture(), env = envFixture(), saved = globalThis.fetch;
  globalThis.fetch = network(f);
  try { await fn(env, f); } finally { globalThis.fetch = saved; env.DB.db.close(); }
}
const intent = (changes = {}) => ({ execution_request_id: crypto.randomUUID(), market: TICKER, side: 'buy', outcome: 'YES', qty: 3, ...changes });
const order = (env, b) => handleKalshi(request('paper', b), env);

test('Cloudflare public read uses manual redirects and refuses redirects or non-200 success', async t => {
  const env = envFixture(); let status = 302, location = 'https://other.invalid';
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.redirect, 'manual');
    return Response.json({}, { status, headers: { ...(location ? { Location: location } : {}), Date: new Date().toUTCString() } });
  });
  try {
    for (status of [201, 301, 302, 303, 307, 308, 401]) await assert.rejects(publicRead(env, '/markets/fixture'));
    status = 200; await assert.rejects(publicRead(env, '/markets/fixture'));
    location = null; assert.deepEqual((await publicRead(env, '/markets/fixture')).data, {});
  } finally { env.DB.db.close(); }
});

test('official July 2026 fee formula fixtures: centicent rounding, quantity and series multiplier', () => {
  const fee = { type: 'quadratic', multiplier: '1' };
  // Formula examples derived from https://kalshi.com/docs/kalshi-fee-schedule.pdf (2026-07-07).
  for (const [price, qty, units] of [[5000,1,175],[5000,100,17500],[100,1,7],[500,100,3325],[4500,3,520],[9900,1,7]])
    assert.equal(kalshiFee(price, qty, fee), units);
  assert.equal(kalshiFee(5000, 1, { ...fee, multiplier: '2' }), 350);
  assert.equal(kalshiFee(5000, 1, { ...fee, multiplier: '0' }), 0);
  assert.equal(kalshiFee(5000, 1, { ...fee, type: 'quadratic_with_maker_fees' }), 175);
  for (const bad of ['flat','unknown']) assert.throws(() => kalshiFee(5000,1,{...fee,type:bad}));
  assert.throws(() => kalshiFee(5000, 1.5, fee));
});
test('event overrides, cleared overrides, future schedule and unknown multipliers', () => {
  const f = fixture(), row = { id: 'synthetic', event_ticker: f.raw.event_ticker, series_ticker: f.series.ticker,
    scheduled_ts: new Date(Date.now()-1000).toISOString(), fee_type_override: 'quadratic', fee_multiplier_override: 2 };
  f.fees.event_fee_changes.push(row);
  assert.equal(effectiveFee(f.series,f.fees,f.raw,Date.now()).multiplier,'2');
  row.fee_multiplier_override = null; row.fee_type_override = null;
  assert.equal(effectiveFee(f.series,f.fees,f.raw,Date.now()).multiplier,'1');
  row.scheduled_ts = new Date(Date.now()+10000).toISOString();
  assert.equal(effectiveFee(f.series,f.fees,f.raw,Date.now()).next_change,row.scheduled_ts);
  assert.throws(() => effectiveFee(f.series,{...f.fees,cursor:'more'},f.raw,Date.now()));
});
test('all endpoints deny anonymous, ordinary sessions, spoofed identities, other GitHub users and aliases', async () => scenario(async (env,f) => {
  const paths = ['status','markets','portfolio','archive','archive?one_clock_at=1700000000000','archive?id=00000000-0000-0000-0000-000000000000'];
  for (const cookie of ['', 'session=ordinary', '__Host-cds-session=short']) for (const p of paths)
    assert.equal((await worker.fetch(request(p,null,cookie),env)).status,401);
  assert.equal(f.requests.length,0);
  for (const id of [OWNER_ID+1, String(OWNER_ID), null]) {
    f.identity = id;
    for (const p of paths) assert.equal((await worker.fetch(request(p),env)).status,401);
    for (const p of ['discover','market','paper','quotes']) assert.equal((await worker.fetch(request(p,{}),env)).status,401);
  }
  f.identity = OWNER_ID;
  for (const origin of ['https://live-options-view.otmooper12.workers.dev','https://live-options-api.otmooper12.workers.dev','http://options.moopertonic.net'])
    assert.equal((await worker.fetch(request('portfolio',null,COOKIE,origin),env)).status,404);
  assert.equal((await handleKalshi(new Request(SITE+'/api/kalshi/paper',{method:'POST',headers:{Cookie:COOKIE},body:'{}'}),env)).status,403);
  assert.equal((await handleKalshi(request('status',null,COOKIE+'; '+COOKIE),env)).status,401);
  assert.ok(f.requests.every(r=>r.url===CREDIT_ORIGIN+'/api/private/identity'));
}));
test('owner introspection forwards only opaque session; disabled and preview never fetch market data', async () => scenario(async (env,f) => {
  env.KALSHI_PERSONAL_ENABLED = '0';
  const r = await handleKalshi(request('status',null,COOKIE+'; session=ordinary; __Host-cds-flow=neverforward'),env);
  assert.equal((await r.json()).enabled,false); assert.match(r.headers.get('Cache-Control'),/private, no-store/);
  assert.deepEqual(Object.keys(f.requests[0].options.headers).sort(),['Accept','Cookie']);
  assert.equal(f.requests[0].options.headers.Cookie,COOKIE);
  assert.equal(f.requests[0].options.redirect,'manual');
  assert.equal((await handleKalshi(request('market',{market:TICKER}),env)).status,503);
  await kalshiTick(env); assert.equal(f.requests.filter(x=>!x.url.startsWith(CREDIT_ORIGIN)).length,0);
  env.ENVIRONMENT='preview'; assert.equal((await handleKalshi(request('status'),env)).status,404);
}));
test('synthetic full handler flow: discovery, quote, sized fill, restart retry, replay and private ledger', async () => scenario(async (env,f) => {
  const discovery = await (await handleKalshi(request('discover',{}),env)).json();
  assert.equal(discovery.markets.length,1); assert.equal(discovery.markets[0].bid,undefined);
  const detail = await (await handleKalshi(request('market',{market:TICKER}),env)).json();
  assert.equal(detail.quotes.YES.ask,.45); assert.equal(detail.quotes.YES.ask_size,3); assert.equal(detail.exchange_ts,null);
  const b = intent(); const fill = await order(env,b); assert.equal(fill.status,201);
  const d = await fill.json(); assert.equal(d.balance_cash,9998.598); assert.equal(d.trade.fee_units,520);
  assert.equal(d.trade.provenance.book.exchange_ts,null);
  assert.equal(d.trade.provenance.evidence,undefined);
  env.DB.db.prepare("UPDATE kalshi_evidence SET received_at = '2000-01-01' WHERE id = ?").run(d.trade.provenance.archive.id);
  await pruneArchive(env);
  assert.equal((await getArchive(env,d.trade.provenance.archive.id)).market.rules.market,TICKER);
  const networkBefore=f.requests.length;
  assert.equal((await order(env,b)).status,200);
  assert.equal(f.requests.length,networkBefore+1); // Recheck identity, but never requote/redebit.
  assert.equal((await order(env,{...b,qty:2})).status,409);
  const replay = await (await handleKalshi(request('archive?id='+detail.archive.id),env)).json();
  assert.equal(replay.mode,'archived'); assert.equal(replay.evidence.market.rules.market,TICKER);
  const store=createStorage(env); assert.equal((await store.users.get(ACCOUNT)).trades.length,1);
  await store.sessions.create('ordinary',ACCOUNT,60);
  assert.equal((await worker.fetch(new Request(SITE+'/api/me',{headers:{Cookie:'session=ordinary'}}),env)).status,401);
  assert.equal((await worker.fetch(new Request(SITE+'/api/login',{method:'POST',headers:{Origin:SITE},body:JSON.stringify({username:ACCOUNT,password:'any'})}),env)).status,401);
}));
test('stale, future, aged, fractional, crossed, undersized, unsupported books and client prices cannot fill', async () => {
  const mutations = [f=>f.dateOffset=-20000,f=>f.dateOffset=20000,f=>f.age='10',
    f=>f.book.orderbook_fp.no_dollars[0][1]='1.50',f=>f.book.orderbook_fp.yes_dollars[0][0]='0.9000',
    f=>f.book.orderbook_fp.no_dollars=[],f=>f.raw.status='closed',f=>f.series.fee_type='flat',
    f=>f.raw.notional_value_dollars='10.0000',f=>f.raw.is_provisional=true];
  for (const mutate of mutations) await scenario(async(env,f)=>{
    mutate(f); assert.notEqual((await order(env,intent())).status,201);
    assert.equal((await createStorage(env).users.get(ACCOUNT)).trades.length,0);
  });
  await scenario(async env=>{
    assert.equal((await order(env,intent({qty:4}))).status,409);
    assert.equal((await order(env,intent({price:.01}))).status,400);
    assert.equal((await order(env,intent({market:'BTC-ANY'}))).status,503);
  });
});
test('quote expiry hides prices, opposite sides and unsupported comparison remain explicit', async () => scenario(async env=>{
  const evidence=await fetchMarket(env,TICKER),m=evidence.market;
  assert.equal(quoteEvent(m,'NO','buy',2,Date.now()).ask,.6);
  assert.equal(quoteEvent(m,'YES','sell',2,Date.now()).bid,.4);
  assert.equal(displayMarket(evidence,Date.now()+11000).quotes,null);
  assert.equal(compareEvent(m,null,null,Date.now()).eligible,false);
  assert.equal(m.rules.published_at,m.book.receive_ts);
  assert.notEqual(m.rules.published_at,m.rules.market_created_at);
  assert.equal((await fetchMarket(env,TICKER)).market.rules.version,m.rules.version);
  assert.throws(() => kalshiSnapshot({orderbook_fp:{yes_dollars:[['.40','3']],no_dollars:[]}}));
}));
test('concurrent closes serialize, insufficient cash and entry rollback preserve original fill', async () => scenario(async(env)=>{
  assert.equal((await order(env,intent())).status,201);
  env.KALSHI_ENTRIES='0'; assert.equal((await order(env,intent())).status,409);
  const closes=await Promise.all([order(env,intent({side:'sell'})),order(env,intent({side:'sell'}))]);
  assert.deepEqual(closes.map(x=>x.status).sort(),[201,409]);
  const r=await createStorage(env).users.get(ACCOUNT); assert.equal(r.trades.length,2);
  env.KALSHI_ENTRIES='1'; await createStorage(env).users.mutate(ACCOUNT,r=>({record:{...r,balance_cash:0},result:{}}));
  assert.equal((await order(env,intent())).status,409);
}));
test('official finalized YES/NO only; duplicate settlement and correction retain immutable fills', async () => scenario(async(env,f)=>{
  await order(env,intent());
  const store=createStorage(env), original=(await store.users.get(ACCOUNT)).trades[0];
  // Move the fixture contract cutoff into the past for official settlement tests.
  await store.users.mutate(ACCOUNT,r=>({record:{...r,trades:r.trades.map(t=>({...t,prediction:{...t.prediction,rules:{...t.prediction.rules,cutoff:new Date(Date.now()-10000).toISOString()}}}))},result:{}}));
  f.raw.status='finalized'; f.raw.result='yes'; f.raw.settlement_ts=new Date(Date.now()-1000).toISOString(); f.raw.settlement_value_dollars='1.0000';
  const evidence={receipts:[{data:{market:structuredClone(f.raw)},receive_ts:new Date().toISOString()}]};
  assert.equal((await settleKalshiMarket(env,evidence)).adjustments,1);
  assert.equal((await settleKalshiMarket(env,evidence)).adjustments,0);
  const after=await store.users.get(ACCOUNT); assert.equal(after.balance_cash,10001.598);
  assert.deepEqual(after.trades[0].provenance,original.provenance);
  evidence.receipts[0].data.market.result='no'; evidence.receipts[0].data.market.settlement_value_dollars='0.0000';
  assert.equal((await settleKalshiMarket(env,evidence)).adjustments,1);
  assert.equal((await store.users.get(ACCOUNT)).balance_cash,9998.598);
  evidence.receipts[0].data.market.settlement_value_dollars='0.5000';
  assert.equal((await settleKalshiMarket(env,evidence)).pending,true);
}));
test('private archive integrity, account separation and persistent request budgets', async () => scenario(async env=>{
  const receipt=await archive(env,TICKER,{synthetic:true}); assert.deepEqual(await getArchive(env,receipt.id),{synthetic:true});
  env.DB.db.prepare('UPDATE kalshi_evidence SET payload = ? WHERE id = ?').run('{}',receipt.id);
  await assert.rejects(()=>getArchive(env,receipt.id));
  await budget(env,'test',1,60000); await assert.rejects(()=>budget(env,'test',1,60000));
  assert.equal(env.DB.db.prepare('SELECT COUNT(*) AS n FROM kalshi_evidence WHERE account_id != ?').get(ACCOUNT).n,0);
}));
test('official early settlement pays promptly without rewriting the original scheduled cutoff', async () => scenario(async(env,f)=>{
  await order(env,intent());
  const before=await createStorage(env).users.get(ACCOUNT), original=structuredClone(before.trades[0]);
  f.raw.status='finalized'; f.raw.result='yes'; f.raw.close_time=new Date(Date.now()-10000).toISOString();
  f.raw.settlement_ts=new Date(Date.now()-1000).toISOString(); f.raw.settlement_value_dollars='1.0000';
  const outcome=await settleKalshiMarket(env,{receipts:[{data:{market:f.raw},receive_ts:new Date().toISOString()}]});
  assert.equal(outcome.adjustments,1);
  const after=await createStorage(env).users.get(ACCOUNT);
  assert.deepEqual(after.trades[0],original); assert.equal(after.balance_cash,10001.598);
}));
test('non-weather selected binary uses its subject, same conservative liquidity and official settlement rules', async () => scenario(async(env,f)=>{
  f.raw.ticker='KXELONMARS-SYNTHETIC'; f.raw.event_ticker='KXELONMARS';
  f.event.event_ticker=f.raw.event_ticker; f.event.series_ticker='KXELONMARS'; f.series.ticker='KXELONMARS';
  f.book.orderbook_fp.no_dollars[0][1]='1.99';
  const m=(await fetchMarket(env,f.raw.ticker)).market;
  assert.equal(m.rules.rule_type,'official_event_binary'); assert.equal(m.rules.underlying,'SPACE');
  assert.equal(quoteEvent(m,'YES','buy',1,Date.now()).size,1);
  assert.ok(quoteEvent(m,'YES','buy',2,Date.now()).error);
}));
test('failed evidence persistence never debits; revoked identity cannot replay a known fill', async () => scenario(async(env,f)=>{
  // Exhaust the persistent observation budget before an attempted fill.
  env.DB.db.prepare('INSERT INTO kalshi_budget VALUES (?, ?, ?, ?)').run(ACCOUNT,'archive',Math.floor(Date.now()/86400000),400);
  assert.equal((await order(env,intent())).status,503);
  const record=await createStorage(env).users.get(ACCOUNT); assert.equal(record.balance_cash,10000); assert.equal(record.trades.length,0);
  env.DB.db.prepare('DELETE FROM kalshi_budget WHERE scope = ?').run('archive');
  const b=intent(); assert.equal((await order(env,b)).status,201);
  f.identity=OWNER_ID+1; assert.equal((await order(env,b)).status,401);
}));

test('edge requests expose redirects to callers and reject them without following', async () => scenario(async env => {
  const calls = [];
  globalThis.fetch = async (url, options) => {
    assert.equal(options.redirect, 'manual');
    calls.push(url);
    return new Response(null, { status: 302, headers: { Location: 'https://example.invalid/' } });
  };
  assert.equal((await handleKalshi(request('status'), env)).status, 401);
  await assert.rejects(fetchMarket(env, TICKER), /source unavailable/);
  assert.equal(calls.length, 2);
}));

test('chain batch displays sized complementary books without authorizing fills', async () => scenario(async (env,f) => {
  const response=await handleKalshi(request('quotes',{markets:[TICKER]}),env);
  assert.equal(response.status,200);
  const d=await response.json(); assert.equal(d.mode,'display_only');
  assert.deepEqual(d.quotes[TICKER],{YES:{bid:.4,bid_size:3,ask:.45,ask_size:3},NO:{bid:.55,bid_size:3,ask:.6,ask_size:3}});
  assert.equal(f.requests.filter(r=>r.url.includes('/markets/orderbooks?')).length,1);
  const p=await (await handleKalshi(request('portfolio'),env)).json(); assert.equal(p.trades.length,0);
  f.book.orderbook_fp.no_dollars=[];
  const one=await (await handleKalshi(request('quotes',{markets:[TICKER]}),env)).json();
  assert.equal(one.quotes[TICKER].YES.ask,null); assert.equal(one.quotes[TICKER].YES.bid,.4);
  f.book.orderbook_fp.no_dollars=[['0.7000','4.00']];
  const crossed=await (await handleKalshi(request('quotes',{markets:[TICKER]}),env)).json();
  assert.equal(crossed.quotes[TICKER],null);
}));
test('chain batch refuses unsupported, repeated and oversized page inputs', async () => scenario(async (env,f) => {
  for(const markets of [[],[TICKER,TICKER],['OTHER-99'],['KXHIGHNY-../secret'],Array(17).fill(TICKER)]) {
    assert.notEqual((await handleKalshi(request('quotes',{markets}),env)).status,200);
  }
  assert.equal(f.requests.filter(r=>r.url.includes('/markets/orderbooks?')).length,0);
}));

test('chain protocol repeats ticker parameters and checks every response identity', async () => scenario(async (env,f) => {
  const tickers=[TICKER,'KXHIGHNY-FIXTURE2'];
  const result=await (await handleKalshi(request('quotes',{markets:tickers}),env)).json();
  assert.equal(Object.keys(result.quotes).length,2);
  const url=new URL(f.requests.find(r=>r.url.includes('/markets/orderbooks?')).url);
  assert.deepEqual(url.searchParams.getAll('tickers'),tickers);
}));

test('frozen private evidence enforces the same cutoff on indexes and details', async () => scenario(async env=>{
  const at=1700000000123, id=(await archive(env,TICKER,{synthetic:true})).id;
  env.DB.db.prepare('UPDATE kalshi_evidence SET received_at=? WHERE id=?').run(new Date(at).toISOString(),id);
  const read=(cutoff,suffix='')=>handleKalshi(request('archive?one_clock_at='+cutoff+suffix),env);
  assert.deepEqual((await (await read(at-1)).json()).archives,[]);
  assert.equal((await read(at-1,'&id='+id)).status,404);
  const result=await (await read(at)).json();
  assert.equal(result.archives[0].id,id);
  assert.deepEqual((await (await read(at,'&id='+id)).json()).evidence,{synthetic:true});
  assert.equal((await read(at,'&one_clock_at='+at)).status,400);
  assert.equal((await read(at,'&before_id='+id)).status,400);
  assert.equal((await read(at,'&before='+new Date(at+1).toISOString()+'&before_id='+id)).status,400);
  assert.equal(env.DB.db.prepare('SELECT count(*) AS n FROM users').get().n,0);
}));

for (const [series, asset] of Object.entries({ KXBTC15M: 'BTC', KXETH15M: 'ETH', KXSOL15M: 'SOL', KXXRP15M: 'XRP' })) {
  test(`${series} discovers the new window and rejects paper entries after cutoff`, async () => scenario(async (env, f) => {
    f.series.ticker = f.event.series_ticker = series;
    f.event.category = 'Crypto';
    f.series.settlement_sources = [{ name: 'Synthetic crypto index', url: 'https://example.invalid' }];
    f.raw.rules_primary = 'Synthetic index up/down contract';
    f.raw.title = `${asset} 15 min`;
    for (const window of ['FIRST', 'NEXT']) {
      f.event.event_ticker = f.raw.event_ticker = `${series}-${window}`;
      f.raw.ticker = f.raw.event_ticker + '-15';
      f.raw.close_time = new Date(Date.now() + 900000).toISOString();
      const { markets } = await discover(env);
      assert.deepEqual(markets.map(m => m.ticker), [f.raw.ticker]);
      const { market } = await fetchMarket(env, f.raw.ticker);
      assert.equal(market.rules.underlying, asset);
      assert.equal(market.rules.cutoff, f.raw.close_time);
      assert.equal(quoteEvent(market, 'YES', 'buy', 1, Date.now()).error, undefined);
      assert.ok(quoteEvent(market, 'YES', 'buy', 1, Date.parse(f.raw.close_time)).error);
    }
  }));
}

test('private One Clock captures with no browser, rolls BTC, preserves displayed quotes and refuses lookahead', async t => scenario(async (env,f) => {
  let now = Date.UTC(2026,10,24,2,14,1);
  // Archive timestamps use the actual wall clock; mock both Date constructors and Date.now.
  t.mock.timers.enable({apis:['Date'],now});
  env.KALSHI_MINUTE_CAPTURE = '1';
  function window(suffix) {
    f.event.series_ticker = f.series.ticker = 'KXBTC15M';
    f.raw.event_ticker = f.event.event_ticker = 'KXBTC15M-' + suffix;
    f.raw.ticker = f.raw.event_ticker + '-15';
    f.raw.close_time = new Date(now + 60000).toISOString();
  }
  const tick = () => worker.scheduled({cron:'* * * * *',scheduledTime:now},{...env},{waitUntil(){throw Error('Unexpected settlement work');}});
  const history = async at => (await (await handleKalshi(request('archive?one_clock_at='+at),env)).json()).archives;
  const read = async (at,id) => (await (await handleKalshi(request('archive?one_clock_at='+at+'&id='+id),env)).json()).evidence;
  window('FIRST');
  await tick();
  const oldTicker = f.raw.ticker, before = now;
  const first = (await history(now)).find(row => row.market === 'Minute chain');
  const snapshot = await read(now, first.id);
  assert.equal(snapshot.books[0].quotes[oldTicker].YES.ask, .45);
  assert.ok(!snapshot.gaps.includes('No open window: KXBTC15M'));
  assert.equal((await history(now-1)).length,0);
  const requests = f.requests.length;
  await tick();
  assert.equal(f.requests.length, requests);
  now += 60000; t.mock.timers.setTime(now);
  window('NEXT');
  await tick();
  const next = (await history(now)).find(row => row.market === 'Minute chain');
  assert.notEqual(next.id,first.id);
  assert.deepEqual(Object.keys((await read(now,next.id)).books[0].quotes), [f.raw.ticker]);
  assert.equal((await history(before)).some(row=>row.id===next.id),false);
  assert.equal((await read(now,snapshot.catalog_receipt)).markets[0].ticker,oldTicker);
  const live = await (await handleKalshi(request('quotes',{markets:[f.raw.ticker]}),env)).json();
  const receipt = (await history(now)).find(row => row.market === 'Displayed chain quotes');
  assert.deepEqual((await read(now,receipt.id)).quotes,live.quotes);
  assert.equal((await handleKalshi(request('archive?one_clock_at='+now,null,''),env)).status,401);
}));

test('deep crypto ladders preserve the best whole-contract levels in the displayed archive', async () => scenario(async (env,f) => {
  f.book.orderbook_fp.yes_dollars = Array.from({length:140}, (_,i) => [((i+1)/1000).toFixed(4),'3.00']);
  const response = await handleKalshi(request('quotes',{markets:[TICKER]}),env);
  assert.equal((await response.json()).quotes[TICKER].YES.bid,0.14);
  const row = env.DB.db.prepare("SELECT payload FROM kalshi_evidence WHERE market='Displayed chain quotes'").get();
  assert.equal(JSON.parse(row.payload).quotes[TICKER].NO.ask,0.86);
}));

test('overlapping ticks under shared provider load publish one successful minute', async t => scenario(async (env,f) => {
  const now = Date.UTC(2026,10,24,2,15,1);
  t.mock.timers.enable({apis:['Date'],now});
  f.raw.close_time = new Date(now+900000).toISOString();
  env.KALSHI_MINUTE_CAPTURE = '1';
  await budget(env,'provider-minute',60,60000,now,10);
  await Promise.all([captureKalshiMinute(env,now),captureKalshiMinute(env,now)]);
  const rows = env.DB.db.prepare("SELECT payload FROM kalshi_evidence WHERE market='Minute chain'").all();
  assert.equal(rows.length,1);
  assert.equal(JSON.parse(rows[0].payload).books[0].quotes[TICKER].YES.ask,.45);
  assert.equal(f.requests.filter(r=>r.url.includes('/markets/orderbooks?')).length,1);
  assert.equal(env.DB.db.prepare("SELECT used FROM kalshi_budget WHERE scope='minute-provider-day'").get().used,27);
}));

test('expired lease can be reclaimed; superseded writer cannot publish cache or evidence', async t => scenario(async env => {
  const now = Date.UTC(2026,10,24,2,15,1), minute = Math.floor(now/60000), id = crypto.randomUUID();
  t.mock.timers.enable({apis:['Date'],now});
  const lost = await claimMinute(env,minute,id);
  assert.equal(await claimMinute(env,minute,id),null);
  t.mock.timers.setTime(now+16000);
  const owner = await claimMinute(env,minute,id);
  assert.ok(owner);
  await assert.rejects(lost.renew());
  await writeMinuteCatalog(env,{receipt:'winner'},owner,minute);
  await writeMinuteCatalog(env,{receipt:'stale'},lost,minute);
  assert.equal((await readState(env,'minute-catalog')).receipt,'winner');
  await assert.rejects(archive(env,'Minute chain',{empty:true},'minute',id,lost));
  await archive(env,'Minute chain',{winner:true},'minute',id,owner);
  assert.deepEqual(await getArchive(env,id),{winner:true});
  t.mock.timers.setTime(now+32000);
  assert.equal(await claimMinute(env,minute,id),null);
}));

test('stale active BTC listing leaves a visible gap and recovers inside the same quarter', async t => scenario(async (env,f) => {
  let now = Date.UTC(2026,10,24,2,15,1);
  t.mock.timers.enable({apis:['Date'],now});
  env.KALSHI_MINUTE_CAPTURE = '1';
  f.event.series_ticker = f.series.ticker = 'KXBTC15M';
  f.raw.ticker = 'KXBTC15M-OLD-15';
  f.raw.close_time = new Date(now-1).toISOString();
  await captureKalshiMinute(env,now);
  const last = () => JSON.parse(env.DB.db.prepare("SELECT payload FROM kalshi_evidence WHERE market='Minute chain' ORDER BY received_at DESC LIMIT 1").get().payload);
  assert.deepEqual(last().books,[]);
  assert.ok(last().gaps.includes('No open window: KXBTC15M'));
  assert.ok((await readState(env,'minute-catalog')).retry.includes('KXBTC15M'));
  now += 60000; t.mock.timers.setTime(now);
  f.raw.ticker = 'KXBTC15M-NEXT-15';
  f.raw.close_time = new Date(now+840000).toISOString();
  await captureKalshiMinute(env,now);
  assert.deepEqual(Object.keys(last().books[0].quotes),[f.raw.ticker]);
  assert.ok(!(await readState(env,'minute-catalog')).retry.includes('KXBTC15M'));
}));

test('catalog survives through its last retained minute and ages out with that minute', async t => scenario(async env => {
  const start = Date.UTC(2026,10,24,2,0,0), day = 86400000;
  t.mock.timers.enable({apis:['Date'],now:start});
  const catalog = await archive(env,'Market catalog',{markets:[]},'minute');
  t.mock.timers.setTime(start+600000);
  const sample = await archive(env,'Minute chain',{catalog_receipt:catalog.id},'minute');
  t.mock.timers.setTime(start+7*day+300000);
  await pruneArchive(env);
  assert.deepEqual(await getArchive(env,catalog.id),{markets:[]});
  assert.equal((await getArchive(env,sample.id)).catalog_receipt,catalog.id);
  t.mock.timers.setTime(start+7*day+600001);
  await pruneArchive(env);
  await assert.rejects(getArchive(env,sample.id));
  await assert.rejects(getArchive(env,catalog.id));
}));

test('expiration pages keep dependent catalogs, use the receipt index and drain without touching current evidence', async () => scenario(async env => {
  const db = env.DB.db;
  const put = db.prepare('INSERT INTO kalshi_evidence VALUES (?,?,?,?,?,?)');
  const old = '2000-01-01', live = new Date().toISOString();
  put.run(ACCOUNT, 'catalog', old, 'Market catalog', 'd', '{}');
  put.run(ACCOUNT, 'other-catalog', old, 'Market catalog', 'd', '{}');
  put.run('other', 'foreign', old, 'Minute chain', 'd', '{}');
  for (let i = 0; i < 130; i++) {
    put.run(ACCOUNT, 'old-' + i, old, 'Minute chain', 'd', '{"catalog_receipt":"catalog"}');
    put.run(ACCOUNT, 'live-' + i, live, 'Minute chain', 'd', '{"catalog_receipt":"other-catalog"}');
  }
  const count = () => db.prepare("SELECT COUNT(*) n FROM kalshi_evidence WHERE id LIKE 'old-%'").get().n;
  const exists = id => !!db.prepare('SELECT 1 FROM kalshi_evidence WHERE id=?').get(id);
  await pruneArchive(env);
  const sql = env.DB.queries.find(q => q.includes('INDEXED BY kalshi_minute_catalog_ref'));
  const plan = db.prepare('EXPLAIN QUERY PLAN ' + sql).all(ACCOUNT, live, ACCOUNT);
  assert.ok(plan.some(r => /kalshi_minute_catalog_ref .*account_id=\? AND <expr>=\?/.test(r.detail)),
    JSON.stringify(plan));
  assert.equal(count(), 66);
  assert.ok(exists('catalog'));
  await pruneArchive(env);
  assert.equal(count(), 2);
  assert.ok(exists('catalog'));
  await pruneArchive(env);
  assert.equal(count(), 0);
  assert.ok(!exists('catalog'));
  assert.ok(exists('other-catalog') && exists('foreign'));
  assert.equal(db.prepare('SELECT COUNT(*) n FROM kalshi_evidence').get().n, 132);

  // A missing expression index must abort both pages, never fall back to a scan.
  db.exec('DROP INDEX kalshi_minute_catalog_ref');
  put.run(ACCOUNT, 'retry', old, 'Minute chain', 'd', '{}');
  await assert.rejects(pruneArchive(env));
  assert.ok(exists('retry'));
}));
