'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const {Protocol, VERSION} = require('./server');
const {createHttpServer, HTTP_LIMITS} = require('./http');
const {testKeys, testAuth, request} = require('./test-auth');
const {render} = require('./render-guide');

const rpc = (method,params,id=1)=>({jsonrpc:'2.0',id,method,params});
const init = rpc('initialize',{protocolVersion:VERSION,capabilities:{},clientInfo:{name:'guide-test',version:'1'}});
const ready = {jsonrpc:'2.0',method:'notifications/initialized'};
const guide = args=>rpc('tools/call',{name:'market_tools_guide',arguments:args});
function read(message) {
  assert.ok(Buffer.byteLength(JSON.stringify(message)) < 32*1024);
  assert.equal(message.result.isError,false);
  const value = message.result.structuredContent;
  assert.deepEqual(JSON.parse(message.result.content[0].text),value);
  return value;
}

test('stdio guide follows the actual inventory and requires no artifacts',()=>{
  const messages = [init,ready,rpc('tools/list'),guide({}),guide({tool:'one_clock_observations'})];
  const p = spawnSync(process.execPath,[require.resolve('./server'),'--fixtures',__dirname+'/absent'],{
    encoding:'utf8',input:messages.map(m=>JSON.stringify(m)+'\n').join('')
  });
  assert.equal(p.status,0,p.stderr);
  const [hello,list,overview,detail] = p.stdout.trim().split('\n').map(JSON.parse);
  assert.match(hello.result.instructions,/market_tools_guide/);
  const page = read(overview), tools = list.result.tools;
  assert.deepEqual(page.serverInfo,hello.result.serverInfo);
  assert.equal(page.protocolVersion,hello.result.protocolVersion);
  assert.equal(page.schema,'market-tools-guide.v1');
  const stamp = __dirname + '/release-revision';
  assert.equal(page.release_revision,fs.existsSync(stamp) ? fs.readFileSync(stamp,'utf8') : null);
  assert.equal(page.request_allowance,null);
  assert.deepEqual(page.inventory,tools.map(t=>t.name));
  const entry = tools.find(t=>t.name==='market_tools_guide');
  assert.equal(entry.annotations.readOnlyHint,true);
  assert.equal(entry.annotations.openWorldHint,false);
  assert.deepEqual(read(detail).tool,tools.find(t=>t.name==='one_clock_observations'));
  assert.match(page.sections.availability,/build only/);
  assert.match(page.sections.start,/discover_sources.*feed_health/);
  const bundle = tools.find(t=>t.name==='monitor_bundle');
  for (const text of [bundle.description, page.sections.start]) {
    assert.doesNotMatch(text,/replaces?[^.]*market_overview/i);
    assert.match(text,/market_overview[^.]*volume[^.]*full per-symbol provenance/i);
    assert.match(text,/feed_health for health alone/i);
  }
});

test('every selector mirrors tools/list without Consumer calls or reflecting invalid input',async()=>{
  const protocol = new Protocol({call:()=>assert.fail('unexpected market query')});
  await protocol.handle(init);
  await protocol.handle(ready);
  const tools = (await protocol.handle(rpc('tools/list'))).result.tools;
  const page = read(await protocol.handle(guide({})));
  for (const tool of tools) {
    const detail = read(await protocol.handle(guide({tool:tool.name})));
    assert.deepEqual(detail.tool,tool);
    assert.equal(detail.interface_sha256,page.interface_sha256);
    assert.deepEqual(detail.example,page.examples[tool.name]??null);
  }
  for (const [name,args] of Object.entries(page.examples)) {
    const schema = tools.find(t=>t.name===name).inputSchema;
    for (const field of schema.required) assert.ok(Object.hasOwn(args,field));
    for (const field of Object.keys(args)) assert.ok(Object.hasOwn(schema.properties,field));
  }
  for (const args of [{tool:'private-example'},{tool:'constructor'},{tool:null},{tool:[]},
    {tool:'a'.repeat(5000)},{tool:'feed_health',extra:1},[],null]) {
    const failure = await protocol.handle(guide(args));
    assert.equal(failure.error.code,-32602);
    assert.doesNotMatch(JSON.stringify(failure),/private-example|a{100}/);
  }
  assert.equal(fs.readFileSync(__dirname+'/GUIDE.md','utf8'),await render());
});

test('authenticated loopback guide uses one normal HTTP request and no source access',async()=>{
  const keys = testKeys(), {settings,auth} = testAuth(keys);
  await auth.refresh();
  const server = createHttpServer({clearReferences(){},call:()=>assert.fail('unexpected market query')},{policy:settings,auth});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try {
    const token = keys.token();
    const {body} = await request(server,guide({}),{token});
    const page = read(body);
    assert.equal(page.request_allowance.remaining_today,HTTP_LIMITS.perDay-1);
    assert.equal(page.request_allowance.per_minute,HTTP_LIMITS.perMinute);
    assert.ok(!JSON.stringify(body).includes(token));
    const bad = await request(server,guide({tool:'unknown'}),{token});
    assert.equal(bad.body.error.code,-32602);
  } finally { await server.shutdown(); }
});

test('only a full image source SHA identifies a release, separately from the interface',t=>{
  const dir = fs.mkdtempSync(require('node:os').tmpdir()+'/guide-test-');
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const readBuild = (file,value)=>{
    const path = dir+'/'+file+'.js';
    fs.copyFileSync(__dirname+'/guide.js',path);
    if (value) fs.writeFileSync(dir+'/release-revision',value);
    return require(path).build([{name:'demo'}],{},'test',{});
  };
  const local = readBuild('local')({});
  assert.equal(local.release_revision,null);
  assert.equal(readBuild('bad','invalid')({}).release_revision,null);
  const sha = 'ab'.repeat(20), image = readBuild('image',sha);
  for(const args of [{},{tool:'demo'}]){
    assert.equal(image(args).release_revision,sha);
    assert.equal(image(args).interface_sha256,local.interface_sha256);
  }
});
