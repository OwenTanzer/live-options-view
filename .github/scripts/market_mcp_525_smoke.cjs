// Run via node - in the staged runtime and then in the unmounted image.
'use strict';
const fs = require('node:fs');
const hash = bytes => require('node:crypto').createHash('sha256').update(bytes).digest('hex');
// Freeze every import and file byte before loading application code. Equivalent
// to LC_ALL=C sort of relative paths | xargs sha256sum | sha256sum.
const files = fs.readdirSync('.', {recursive:true}).sort();
const manifest = [];
for (const file of files) {
  const stat = fs.lstatSync(file);
  if (stat.isDirectory()) continue;
  if (!stat.isFile()) throw Error('Non-regular runtime input');
  const data = fs.readFileSync(file);
  if (/TASTY|TRADIER|AWS_|API_KEY|R2_SECRET|BROKER/.test(data.toString()))
    throw Error('Unexpected provider configuration in ' + file);
  manifest.push(hash(data) + '  ' + file + '\n');
}
require('node:assert/strict').equal(hash(manifest.join('')),
  '4a80e067320ae19d4a7bce66aab86efca37e4f87b29b62ef0adbcba843c795fd');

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
  assert.deepEqual(JSON.parse(guide.content[0].text), guide.structuredContent);
  assert.deepEqual(guide.structuredContent.inventory, expected);
  assert.equal(guide.structuredContent.interface_sha256,
    'eaac1979f181e9b7911493751086a79986f3744c1837311d5fa1246af6f1059a');
  assert.equal(reads, 0);
  const {result} = await call(query);
  assert.deepEqual(result.structuredContent,page);
  assert.deepEqual(JSON.parse(result.content[0].text),page);
  assert.equal((await call({...query,through:from+600001})).result.isError,true);
  assert.equal(reads,1);
  console.log('Verified 21 read-only tools, guide fingerprint and isolated One Clock GET');
})().catch(e => {console.error(e);process.exitCode=1;});
