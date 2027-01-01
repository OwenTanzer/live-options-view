// Run via node - in the staged runtime and then in the unmounted image.
'use strict';
const fs = require('node:fs');
const hash = bytes => require('node:crypto').createHash('sha256').update(bytes).digest('hex');
// Freeze every import and file byte before loading application code. Equivalent
// to LC_ALL=C sort of relative paths | xargs sha256sum | sha256sum.
const files = fs.readdirSync('.', {recursive:true}).sort();
// Only the final image has a build stamp. Check it separately against the
// reviewed source revision passed by the publisher, before loading code.
const expectedRevision = process.argv[2] ?? null;
if (expectedRevision !== null) {
  require('node:assert/strict').match(expectedRevision,/^[a-f0-9]{40}$/);
  require('node:assert/strict').equal(fs.readFileSync('market_mcp/release-revision','utf8'),expectedRevision);
}
const manifest = [];
// Reproduce the independent Windows review receipt without modifying any
// runtime bytes. The site JS files are pinned to LF by .gitattributes.
const reviewManifest = [];
for (const file of files) {
  const stat = fs.lstatSync(file);
  if (stat.isDirectory()) continue;
  if (!stat.isFile()) throw Error('Non-regular runtime input');
  if (expectedRevision && file === 'market_mcp/release-revision') continue;
  const data = fs.readFileSync(file);
  if (/TASTY|TRADIER|AWS_|API_KEY|R2_SECRET|BROKER/.test(data.toString()))
    throw Error('Unexpected provider configuration in ' + file);
  const reviewBytes = file.startsWith('site/') && file.endsWith('.js') ? data :
    Buffer.from(data.toString('utf8').replace(/\n/g, '\r\n'));
  reviewManifest.push(hash(reviewBytes) + '  ' + file + '\n');
  manifest.push(hash(data) + '  ' + file + '\n');
}
require('node:assert/strict').equal(hash(manifest.join('')),
  '7c49b74e5295774fabe9ca8fc4ec78f53f366d4dc94e3a687fbaf60f3b20e48f');
require('node:assert/strict').equal(hash(reviewManifest.join('')),
  'c6f8cc6236a74c8ca68fe6167360ab1b05a4e83992613d1541ec0919df5fe694');

const assert = require('node:assert/strict');
const { Protocol, tools } = require('./market_mcp/server');
const { Consumer } = require('./market_mcp/consumer');
const { Source } = require('./market_mcp/source');
const expected = [
  'discover_sources', 'market_context', 'monitor_bundle', 'squeeze_results',
  'return_rankings', 'active_rankings', 'window_rankings', 'theme_watchlist',
  'market_overview', 'overview_history', 'nasdaq_snapshot', 'result_detail',
  'crypto_snapshot', 'feed_health', 'order_flow', 'volume_pace', 'qqq_term_structure',
  'qqq_hedge_cost', 'treasury_curve', 'one_clock_observations', 'market_tools_guide'
];
assert.deepEqual(tools.map(t => t.name), expected);
assert.ok(tools.every(t => t.annotations.readOnlyHint && !t.annotations.destructiveHint));
const from = Date.parse('2026-12-22T17:00:00Z');
const query = {session:'2026-12-22', instrument:'QQQ', from, through:from+60000, limit:1};
const page = {schema:'one-clock.observations.v1', status:'partial', query,
  coverage:[], pagination:{snapshot:'a'.repeat(64), offset:0},
  rows:[{session:query.session, instrument:'QQQ', eventAt:from-1000, availableAt:from, origin:'recorded'}]};
let reads = 0;
const protocol = new Protocol(new Consumer(new Source({ publicAccess:true,
  observationFetch: async (url, opts) => {
    reads++;
    assert.equal(url.origin + url.pathname, 'https://options.moopertonic.net/api/one-clock/observations/v1');
    assert.equal(opts.method, 'GET');
    assert.equal(opts.redirect, 'error');
    assert.equal(opts.credentials, 'omit');
    return Response.json(page);
  }
})));
const rpc = (method, params) => protocol.handle({jsonrpc:'2.0',id:1,method,params});
const call = args => rpc('tools/call', {name:'one_clock_observations', arguments:args});
(async () => {
  await rpc('initialize',{protocolVersion:'2025-11-25',clientInfo:{name:'fixture',version:'1'},capabilities:{}});
  await protocol.handle({jsonrpc:'2.0',method:'notifications/initialized'});
  const listed = (await rpc('tools/list', {})).result.tools;
  assert.deepEqual(listed.map(t => t.name), expected);
  const guide = (await rpc('tools/call', {name:'market_tools_guide',arguments:{}})).result;
  assert.equal(guide.isError, false);
  assert.equal(guide.structuredContent.release_revision,expectedRevision);
  assert.deepEqual(JSON.parse(guide.content[0].text), guide.structuredContent);
  assert.deepEqual(guide.structuredContent.inventory, expected);
  assert.equal(guide.structuredContent.interface_sha256,
    '95fee93bf7728b61033af1a65c98dee00bfe4f333ccd6c5c428116f1dd4886c8');
  assert.equal(reads, 0);
  const {result} = await call(query);
  assert.deepEqual(result.structuredContent,page);
  assert.deepEqual(JSON.parse(result.content[0].text),page);
  assert.equal((await call({...query,through:from+600001})).result.isError,true);
  assert.equal(reads,1);
  // Exercise the reader in the actual isolated image with a retained afternoon file.
  const asOf = '2026-11-30T20:12:34Z';
  const captured = {status:'available', price_provider:'yahoo_finance', provider_observed_at:asOf,
    freshness:{status:'fresh'}, percent_change:null};
  const snapshot = {schema_version:1, dataset:'nasdaq_snapshot', as_of:asOf,
    universe:{listings:1, as_of:'2026-11-30'}, coverage:{},
    stocks:[{...captured, symbol:'AAPL', name:'Fixture', price:100, news:[], percent_change_basis:'stock'}],
    index:{...captured, symbol:'NDX', level:100, percent_change_basis:'index',
      market_status:{status:'open'}, breadth:{advancers:0,decliners:0,unchanged:0}}};
  const reader = new Consumer(new Source({read:async key => {
    assert.equal(key,'nasdaq/latest.json');
    return JSON.stringify(snapshot);
  }}), {now:()=>Date.parse('2026-12-01T09:00:00Z')});
  const result534 = await reader.call('nasdaq_snapshot');
  assert.equal(result534.index.market_status.status,'closed');
  assert.equal(result534.index.market_status_at_capture.status,'open');
  assert.equal(result534.index.breadth,null);
  for (const row of [result534.index, result534.rows[0]]) {
    assert.equal(row.freshness.status,'stale');
    assert.equal(row.freshness_at_capture.status,'fresh');
    assert.equal(row.price_provider,'yahoo_finance');
  }
  console.log('Verified 21 read-only tools, guide fingerprint, isolated One Clock GET and Nasdaq freshness');
})().catch(e => {console.error(e);process.exitCode=1;});
