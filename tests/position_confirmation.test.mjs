import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import worker from '../backend/index.js';
import {handlePositionConfirmation} from '../backend/position-confirmation.js';
import {makeStorage} from './helpers/d1_shim.mjs';
import {createStorage} from '../backend/storage.js';

const origin='https://options.moopertonic.net';
const url=origin+'/api/trade-journal/confirmation';
const cookie='session=user; __Host-journal=Owen';

test('owner reviews journal candidates and explicitly confirms a time-limited private position list',async t=>{
  const db=makeStorage(),env={DB:db};
  t.after(()=>db.db.close());
  for (const file of ['0003_trade_journal','0009_one_clock_journal','0017_owen_position_confirmation']) {
    await db.exec(await readFile(new URL('../backend/migrations/'+file+'.sql',import.meta.url),'utf8'));
  }
  const store=createStorage(env);
  for(const member of ['Owen','Jayden']){
    await db.prepare('INSERT INTO trade_journal_members(member,credential_id) VALUES(?,?)').bind(member,member).run();
    const token=createHash('sha256').update(member).digest('hex');
    await db.prepare('INSERT INTO trade_journal_sessions VALUES(?,?,?,unixepoch()+3600)').bind(token,member,member).run();
  }
  for(const name of ['user','bot']){
    await store.users.insert(name,{username:name,version:0,is_bot:name==='bot'});
    await store.sessions.create(name,name,3600);
  }
  const request=(body,auth=cookie,source=origin)=>new Request(url,{method:body?'POST':'GET',
    headers:{Cookie:auth,Origin:source,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
  const call=(...args)=>worker.fetch(request(...args),env);
  const get=async()=>{const r=await call();assert.equal(r.status,200);return r.json();};
  for (const auth of ['', 'session=user','__Host-journal=Owen','session=bot; __Host-journal=Owen','session=user; __Host-journal=Jayden']) {
    for(const body of [null,{}]) assert.ok([401,403].includes((await call(body,auth)).status));
  }
  const stale=Date.now()-86400000;
  const contract={underlying:'XYZ',instrument_type:'option',occ_symbol:'XYZ261218P00045000',multiplier:100};
  async function insert(id,rev,qty,kind='human',status='active') {
    const p={position_id:id,supported:true,owner:'Owen',actor_kind:kind,mode:'live',account:'PRIVATE-MARKER',
      executions:[{execution_id:'PRIVATE-MARKER',side:'buy',qty,price:1.25,fee:0,instrument:contract,
        ts:new Date(stale-10000).toISOString(),ts_kind:'execution-alert'}]};
    await db.prepare('INSERT INTO trade_journal_history(page_id,position_id,source_status,revision,content_hash,position_json,recorded_at) VALUES(?,?,?,?,?,?,?)')
      .bind(id,id,status,rev,'hash',JSON.stringify(p),stale+rev).run();
  }
  assert.equal((await get()).report,null);
  await insert('one',1,3);
  await insert('two',1,2,'bot');
  let view=await get();
  assert.equal(view.report,null);
  assert.equal(view.candidates.length,1);
  assert.deepEqual(view.candidates[0].row,{symbol:contract.occ_symbol,qty:3,cost:1.25});
  assert.ok(!JSON.stringify(view).includes('PRIVATE-MARKER'));
  const row=view.candidates[0].row;
  const make=(v,positions,attest)=>({revision:v.revision,version:v.version,positions,attest});
  const open=make(view,[row],'confirm-all-open');
  assert.equal((await call(open,cookie,'https://example.test')).status,403);
  for(const invalid of [make(view,[],'confirm-all-open'),make(view,[{...row,account:'private'}],'confirm-all-open'),
      make(view,[{...row,mark:1,valuation_time:new Date(stale).toISOString()}],'confirm-all-open')])
    assert.equal((await call(invalid)).status,400);
  assert.equal((await call(open)).status,200);
  assert.equal((await call(open)).status,409);
  view=await get();
  assert.deepEqual(view.report.positions,[row]);
  assert.deepEqual(Object.keys(view.report).sort(),['as_of','positions','source']);
  assert.ok(!(await handlePositionConfirmation(request(),env,view.expiresAt)).headers.has('Access-Control-Allow-Origin'));
  assert.equal((await (await handlePositionConfirmation(request(),env,view.expiresAt)).json()).report,null);
  const old=make(view,[],'confirm-account-flat');
  await insert('one',2,1); // late correction to the same private row
  view=await get();
  assert.equal(view.report,null);
  assert.equal(view.candidates[0].row.qty,1);
  assert.equal((await call(old)).status,409);
  await insert('one',3,1,'human','removed');
  view=await get();
  assert.deepEqual(view.candidates,[]);
  assert.equal(view.report,null);
  assert.equal((await call(make(view,[],'confirm-account-flat'))).status,200);
  assert.deepEqual((await get()).report.positions,[]);
  const rehearsalReq=body=>new Request(url+'?mode=rehearsal',request(body));
  assert.equal((await worker.fetch(new Request(url+'?mode=rehearsal'),env)).status,401);
  const rehearsal=await (await worker.fetch(rehearsalReq(),env)).json();
  assert.equal(rehearsal.report,null);
  assert.equal(rehearsal.revision,0);
  const synthetic=rehearsal.candidates[0].row;
  assert.equal((await worker.fetch(rehearsalReq(make(rehearsal,[synthetic],'confirm-all-open')),env)).status,200);
  assert.deepEqual((await get()).report.positions,[]);
  assert.equal((await (await worker.fetch(rehearsalReq(),env)).json()).report.source,'synthetic-rehearsal');
  const originalPrepare=db.prepare.bind(db);
  db.prepare=sql=>{
    const stmt=originalPrepare(sql);
    if(sql.includes('ROW_NUMBER() OVER')) {
      const bind=stmt.bind.bind(stmt);
      stmt.bind=(...args)=>{
        const q=bind(...args), all=q.all.bind(q);
        q.all=async()=>{const result=await all();await insert('one',4,3);return result;};
        return q;
      };
    }
    return stmt;
  };
  assert.equal((await call()).status,409);
  db.prepare=originalPrepare;
  assert.equal((await get()).report,null);
});
