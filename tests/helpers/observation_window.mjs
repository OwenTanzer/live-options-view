// Selected historical values, synthetic storage. No recorded publication IDs,
// digest bytes or D1 receipt times are implied by this offline replay.
import fs from 'node:fs';
import {createHash} from 'node:crypto';
import {makeStorage} from './d1_shim.mjs';
import api from '../../backend/index.js';
import gateway from '../../frontend/worker.mjs';
import {ROUTE} from '../../site/shared/one-clock-observation-query.js';
import {Protocol} from '../../market_mcp/server.js';
import {Source} from '../../market_mcp/source.js';
import {Consumer} from '../../market_mcp/consumer.js';

const hash = text => createHash('sha256').update(text).digest('hex');
const iso = at => new Date(at).toISOString();
const noon = 1797958800000;
export const qqq = {session:'2026-12-22',instrument:'QQQ',from:noon,through:noon+81171};
export const xrx = {session:'2026-12-24',instrument:'XRX',from:1798131600000,through:1798131671942};

// Only the native projection reaches the reader. The Python publisher test
// checks these values against last-only, midpoint and remembered inputs.
export function addSpotCases({native}) {
  const cases = JSON.parse(fs.readFileSync(new URL('../fixtures/one_clock_spots.json',import.meta.url),'utf8'));
  const from = Date.parse('2026-12-22T17:08:00Z');
  Object.values(cases).forEach(({value},i)=>{
    native(12481+i,from,from+500+i,{price:value},{receivedAt:from+1000});
  });
  return {...qqq,from,through:from+1000};
}

export async function archive() {
  const DB = makeStorage(), objects = new Map();
  await DB.exec(fs.readFileSync(new URL('../../backend/migrations/0011_one_clock_publications.sql',import.meta.url),'utf8'));
  const put = (key,at,value) => objects.set(key,{at,text:JSON.stringify(value)});
  const bucket = {
    async list({prefix}) {
      return {truncated:false,objects:[...objects].filter(([key])=>key.startsWith(prefix))
        .map(([key,{at}])=>({key,uploaded:new Date(at)}))};
    },
    async get(key) {
      const item = objects.get(key);
      if (!item) return null;
      return {size:Buffer.byteLength(item.text),etag:hash(item.text),uploaded:new Date(item.at),
        text:async()=>item.text,json:async()=>JSON.parse(item.text)};
    }
  };
  const env = {DB,PAPER_TRADES:bucket,ONE_CLOCK_PUBLICATIONS:'enabled'};
  const stream = 'collector-chain/QQQ';
  let previousDigest = 'a'.repeat(64);
  function native(sequence,eventAt,availableAt,values,{revision=1,id='fixture-'+sequence,receivedAt=qqq.through+60000}={}) {
    const publicationId = '00000000-0000-4000-8000-'+String(sequence).padStart(12,'0');
    const records = Object.entries(values).map(([source,value])=>({source,id,revision,value,session:qqq.session,eventAt:iso(eventAt)}));
    const body = JSON.stringify({schema:'one-clock.publication.v1',stream,sequence,owner:'market_data.live_market',
      createdAt:iso(eventAt),publicationId,previousDigest,records,evidence:[{key:'publications/v1/'+stream+'/blobs/'+hash('fixture'),
        sha256:hash('fixture'),bytes:7,contentType:'text/csv',schema:'fixture'}]});
    previousDigest = hash(body);
    DB.db.prepare('INSERT INTO one_clock_publication_entries VALUES(?,?,?,?,?,?,?)')
      .run(stream,sequence,publicationId,previousDigest,availableAt,receivedAt,body);
    for (const record of records) {
      DB.db.prepare('INSERT INTO one_clock_publication_records VALUES(?,?,?,?,?,?,?,?,?,?,?)')
        .run(stream,record.source,'native:'+stream+':'+id,revision,qqq.session,'QQQ',eventAt,availableAt,receivedAt,sequence,'{}');
    }
  }
  native(12479,noon+10,noon+10575,{price:{spot:665.96}});
  native(12480,noon+60018,noon+68527,{price:{spot:665.76},
    skew:{callOI:35697,putOI:86449,strikes:27,imbalance:(35697-86449)/(35697+86449)}});
  const flowKey = 'order-flow/qqq/regime/v1/1797958860000.json';
  put(flowKey,noon+63584,{session:qqq.session,capturedAt:noon+62745,lastPrintAt:noon+62604,
    bullish:1330000,bearish:1341018,unclassified:114815,partial:false,private:'not-for-output'});
  function scanner(run,started,finished,published,qualified,ticker) {
    const prefix = 'squeeze-scanner/v1/scheduled/';
    const directory = prefix+'publication-attempts/'+run+'/11111111-1111-4111-8111-111111111111/';
    const base = prefix+'runs/'+run;
    put(base+'/results.json',finished+50,[{ticker,comparison_eligible:true,private:'not-for-output',ranks:{combined:1},
      scores:ticker==='XRX'?{combined:.5815826919691433,factor:.7301612335012067,options:.35871487967104826}:{combined:.5}}]);
    const result = objects.get(base+'/results.json').text;
    put(base+'/manifest.json',finished+100,{schema_version:1,run_id:run,started_at:started,finished_at:iso(finished),
      status:'complete',files:{'results.json':{bytes:Buffer.byteLength(result),sha256:hash(result)}}});
    put(base+'/COMMITTED.json',finished+150,{run_id:run,manifest_sha256:hash(objects.get(base+'/manifest.json').text)});
    put(directory+'started.json',published-1000,{});
    put(directory+'finished.json',qualified,{run_id:run,archive:base,archive_verified:true,latest:'advanced',at:iso(published)});
  }
  scanner('00000000-0000-4000-8000-000000000001',iso(noon),noon+23064,qqq.through-500,qqq.through,'XYZ');
  scanner('2adf894f-8d86-49ec-bb8c-93c830d9ae56','2026-12-24T17:00:03.678864+00:00',
    xrx.from+22428,xrx.from+71315,xrx.through,'XRX');
  const fetchPage = url=>gateway.fetch(new Request(url),{ENVIRONMENT:'production',API:{fetch:req=>api.fetch(req,env)}});
  const get = query=>fetchPage('https://options.moopertonic.net'+ROUTE+'?'+new URLSearchParams(query));
  return {env,native,objects,flowKey,fetchPage,get,close:()=>DB.db.close()};
}

export async function connect(observationFetch) {
  const consumer = new Consumer(new Source({read:async()=>{throw new Error('unexpected artifact');},observationFetch}));
  const protocol = new Protocol(consumer);
  const rpc = (method,params)=>protocol.handle({jsonrpc:'2.0',id:1,method,params});
  await rpc('initialize',{protocolVersion:'2025-11-25',clientInfo:{name:'one-clock-test',version:'1'},capabilities:{}});
  await protocol.handle({jsonrpc:'2.0',method:'notifications/initialized'});
  return {list:()=>rpc('tools/list',{}),call:args=>rpc('tools/call',{name:'one_clock_observations',arguments:args})};
}
