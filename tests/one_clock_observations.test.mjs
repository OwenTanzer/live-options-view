import test from 'node:test';
import assert from 'node:assert/strict';
import {addSpotCases,archive,connect,qqq,xrx} from './helpers/observation_window.mjs';
import {ROUTE} from '../site/shared/one-clock-observation-query.js';
import {API_PATHS} from '../frontend/preview-policy.mjs';
import api from '../backend/index.js';

async function setup(t) {
  const a = await archive();
  t.after(a.close);
  const mcp = await connect((url,init)=>{
    assert.equal(url.origin,'https://options.moopertonic.net');
    assert.equal(url.pathname,ROUTE);
    assert.equal(init.credentials,'omit');
    assert.equal(init.redirect,'error');
    assert.deepEqual(init.headers,{Accept:'application/json'});
    return a.fetchPage(url);
  });
  const both = async query=>{
    const res = await a.get(query);
    assert.equal(res.status,200);
    const page = await res.json(), {result} = await mcp.call(query);
    assert.equal(result.isError,false,JSON.stringify(result.structuredContent.errors));
    assert.deepEqual(page,result.structuredContent);
    assert.deepEqual(page,JSON.parse(result.content[0].text));
    assert.doesNotMatch(JSON.stringify(page),/not-for-output/);
    return page;
  };
  return {...a,both,mcp};
}

test('One Clock · API and MCP share eligibility, tie-breaks and original units',async t=>{
  const {both,mcp} = await setup(t);
  const listed = (await mcp.list()).result.tools.find(tool=>tool.name==='one_clock_observations');
  assert.ok(listed.annotations.readOnlyHint);
  assert.ok(API_PATHS.has(ROUTE));
  const page = await both(qqq);
  assert.deepEqual(page.rows.map(r=>r.source),['price','regime-flow','price','skew','shortlist']);
  const [early,flow,late,skew,shortlist] = page.rows;
  assert.equal(early.publication.sequence,12479);
  assert.equal(early.value.spot,665.96);
  assert.equal(late.publication.sequence,12480);
  assert.equal(late.value.spot,665.76);
  assert.equal(late.units.spot,'USD/share');
  assert.equal(late.receiptState,'after-cutoff');
  assert.equal(late.availableAt-flow.availableAt,4943);
  assert.ok(late.eventAt<flow.eventAt);
  assert.equal(flow.value.bullish,1330000);
  assert.equal(flow.receivedAt,null);
  assert.ok([skew,flow,shortlist].every(r=>!('priceBasis' in r)));
  assert.equal(skew.id,late.id);
  assert.notEqual(skew.identity,late.identity);
  assert.equal(skew.value.imbalance.toFixed(3),'-0.416');
  assert.equal(shortlist.value.listed,false);
  assert.equal(page.complete,false);
  const atFlow = await both({...qqq,through:flow.availableAt});
  assert.deepEqual(atFlow.rows.map(r=>r.publication.sequence??r.source),[12479,'regime-flow']);
  assert.equal((await both({...qqq,from:late.availableAt,through:late.availableAt})).rows.length,2);
});

test('Last-only, midpoint and remembered spot have indistinguishable native prices in API and MCP',async t=>{
  const a = await setup(t);
  const page = await a.both(addSpotCases(a));
  assert.equal(page.rows.length,3);
  for (const row of page.rows) {
    assert.equal(row.measure,'Underlying spot');
    assert.equal(row.priceBasis,'unknown');
    assert.deepEqual(row.value,{spot:101});
    assert.equal(row.freshness.basis,'snapshot');
    assert.equal(row.publication.basis,'immutable-publication-upload');
  }
});

test('XRX · unresolved at .941, eligible at .942, never backdate to the pointer',async t=>{
  const {both} = await setup(t);
  const before = await both({...xrx,through:xrx.through-1});
  assert.equal(before.rows.length,0);
  assert.equal(before.coverage.at(-1).reason,'unresolved-publication-attempt');
  assert.equal(before.coverage[0].state,'unsupported');
  const after = await both(xrx);
  assert.equal(after.rows.length,1);
  const [row] = after.rows;
  assert.equal(row.availableAt,1798131671942);
  assert.equal(row.publication.finishedAt,1798131622428);
  assert.equal(row.value.listed,true);
  assert.equal(row.value.rank,1);
  assert.equal(row.value.combined,.5815826919691433);
  assert.equal(row.publication.runId,'2adf894f-8d86-49ec-bb8c-93c830d9ae56');
  assert.equal((await both({...xrx,through:xrx.through-1})).rows.length,0);
});

test('Snapshot pin binds every page and rejects changed evidence and scope',async t=>{
  const {both,get,objects,flowKey,mcp} = await setup(t);
  const query = {...qqq,limit:2}, first = await both(query);
  const second = await both({...query,cursor:first.pagination.next});
  const last = await both({...query,cursor:second.pagination.next});
  assert.equal(last.pagination.next,null);
  assert.deepEqual([...first.rows,...second.rows,...last.rows],(await both(qqq)).rows);
  const next = {...query,cursor:first.pagination.next};
  assert.equal((await get({...next,limit:3})).status,409);
  assert.equal((await get({...next,instrument:'SPY'})).status,409);
  objects.delete(flowKey);
  assert.equal((await get(next)).status,409);
  assert.equal((await mcp.call(next)).result.structuredContent.errors[0].code,'snapshot_changed');
  const partial = await both(qqq);
  assert.equal(partial.coverage[2].state,'missing');
  assert.equal(partial.coverage[2].cause.state,'unknown');
  assert.equal(partial.rows.length,4);
});

test('Late corrections, withdrawal and stale cutoffs preserve original observation identity',async t=>{
  const {both,native} = await setup(t);
  const opts = {id:'fixture-12479',revision:2};
  native(12481,qqq.from+10,qqq.through+1000,{price:{spot:665.93}},opts);
  native(12482,qqq.from+10,qqq.through+2000,{price:null},{...opts,revision:3});
  const page = await both({...qqq,through:qqq.through+160000});
  const revisions = page.rows.filter(r=>r.identity===page.rows[0].identity);
  assert.deepEqual(revisions.map(r=>r.revision),[1,2,3]);
  assert.equal(revisions.at(-1).state,'withdrawn');
  assert.equal(revisions.at(-1).value,null);
  assert.equal(revisions[1].freshness.state,'stale');
  assert.deepEqual(page.coverage[0].quietIntervals,[{from:qqq.through+1000,through:qqq.through+160000}]);
  assert.equal(page.rows.filter(r=>r.source==='regime-flow').length,1);
  assert.ok((await both(qqq)).rows.every(r=>r.revision===1));
});

test('Native storage has a hard read ceiling and retained entry corruption fails locally',async t=>{
  const {env,native,both} = await setup(t);
  const original = env.DB;
  env.DB = {prepare(sql) {
    const statement = original.prepare(sql);
    if (!sql.includes('digest')) return statement;
    return {bind(...params) { return {async all() {
      const page = await statement.bind(...params).all();
      page.results[0].digest = 'e'.repeat(64);
      return page;
    }}; }};
  }};
  const damaged = await both(qqq);
  assert.equal(damaged.coverage[0].reason,'native-integrity-failed');
  assert.deepEqual(damaged.rows.map(r=>r.source),['regime-flow','shortlist']);
  env.DB = original;
  for (let i=0;i<130;i++) native(12481+i,qqq.through-1,qqq.through,{price:{spot:640}});
  const bounded = await both(qqq);
  assert.equal(bounded.coverage[0].reason,'native-read-bound');
  assert.equal(bounded.coverage[0].count,0);
});

test('Storage faults stay local, preserve valid readers and never infer why data is missing',async t=>{
  const {both,env,objects,flowKey} = await setup(t);
  objects.get(flowKey).text = 'x';
  env.ONE_CLOCK_PUBLICATIONS='disabled';
  const page = await both(qqq);
  assert.equal(page.coverage[0].state,'unavailable');
  assert.equal(page.coverage[0].cause.state,'known');
  assert.equal(page.coverage[0].cause.scope,'read-path');
  assert.equal(page.coverage[2].probes.at(-1).state,'unverifiable');
  assert.equal(page.coverage[2].cause.state,'unknown');
  assert.deepEqual(page.rows.map(r=>r.source),['shortlist']);
  const holiday = await both({...qqq,session:'2026-12-25',from:qqq.from+259200000,through:qqq.through+259200000});
  assert.equal(holiday.sessionBounds,'closed');
  assert.equal(holiday.status,'unavailable');
});

test('Reject invalid, repeated, extra, cross-session or oversized scopes before I/O',async()=>{
  const env = new Proxy({},{get(){assert.fail('unexpected storage');}});
  const mcp = await connect(()=>assert.fail('unexpected transport'));
  const url = 'https://test'+ROUTE+'?'+new URLSearchParams(qqq);
  for (const extra of [{limit:21},{from:qqq.from-600000},{through:qqq.from-1},{session:'2026-12-23'},
    {instrument:'../'},{cursor:'bad'},{url:'https://test'},{through:9999999999999}]) {
    const query = {...qqq,...extra};
    assert.equal((await api.fetch(new Request('https://test'+ROUTE+'?'+new URLSearchParams(query)),env)).status,400);
    assert.equal((await mcp.call(query)).result.isError,true);
  }
  assert.equal((await api.fetch(new Request(url+'&instrument=QQQ'),env)).status,400);
  assert.equal((await api.fetch(new Request(url,{method:'POST'}),env)).status,405);
  for (const response of [Response.json({schema:'spoof'}),Response.json('x'.repeat(270000)),Response.redirect('https://test')]) {
    const broken = await connect(async()=>response);
    assert.equal((await broken.call(qqq)).result.isError,true);
  }
});
