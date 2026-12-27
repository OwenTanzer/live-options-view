// Public research only. This is an availability log, not a latest-state selector.
// Retain eligible revisions (including nulls) in the order they became knowable.
import {jsonResponse} from './common.js';
import {observation, observationKey, selectAsOf} from '../site/shared/one-clock.js';
import {parseScope,VERSION} from '../site/shared/one-clock-observation-query.js';
import {archivedChainSource} from '../site/shared/one-clock-chain-source.js';
import {regimeFlowSource} from '../site/shared/one-clock-regime.js';
import {squeezeSource} from '../site/shared/one-clock-squeeze-source.js';
import {collectorPublication} from './one-clock-publication-sources.js';
import {decodePublication, publicationDigest, publicationStream} from './one-clock-publication-contract.js';
import {regimeFlow} from './one-clock-regime-flow.js';
import {handleOneClockSqueeze} from './one-clock-squeeze.js';
import {equitySession} from './one-clock-calendar.js';

const MINUTE = 60000;
const chain = archivedChainSource();
const squeeze = squeezeSource();
const sources = {
  price: {adapter:chain, measure:'Underlying spot', units:{spot:'USD/share'},
    window:'Chain snapshot · provider event time unknown', cadence:'Snapshot · nominally every minute'},
  skew: {adapter:chain, measure:'Reference OI skew', units:{imbalance:'ratio',strikes:'strikes',callOI:'contracts',putOI:'contracts'},
    window:'Near-money band · settled OI as of unknown provider time', cadence:'Per chain snapshot'},
  'regime-flow': {adapter:regimeFlowSource, measure:'Session flow', units:{bullish:'contracts',bearish:'contracts',unclassified:'contracts',partial:'boolean'},
    window:'Session cumulative through last print', cadence:'Minute sample'},
  shortlist: {adapter:squeeze, measure:'Squeeze top ten', units:{listed:'boolean',rank:'ordinal',combined:'score 0–1',factor:'score 0–1',options:'score 0–1'},
    window:'One published top ten · scores are not probabilities', cadence:'09:00 and 12:00 ET on exchange days · publication changes only'}
};

const bytes = text => new TextEncoder().encode(text);
const failed = (reason, state='unverifiable') => ({rows:[],reason,state});
const skipped = reason => failed(reason,'unsupported');

// Use the existing indexed receipt seek. Receipt cannot precede availability,
// and ingestion enforces nondecreasing availability in stream sequence order.
// Bound the seek BEFORE filtering or joining. No scan over the session, no
// new index or write path. Re-read only in-window immutable entry bodies.
async function native(env, {session,instrument,from,through}) {
  if (!collectorPublication.instruments.includes(instrument)) return skipped('outside-native-coverage');
  if (env.ONE_CLOCK_PUBLICATIONS !== 'enabled') return failed('publication-reader-disabled','unavailable');
  const stream = publicationStream(collectorPublication,instrument);
  const page = (await env.DB.prepare(`SELECT sequence, available_at FROM one_clock_publication_records
    INDEXED BY one_clock_publication_record_page WHERE stream=? AND session=? AND instrument=? AND received_at>=?
    ORDER BY received_at,sequence,source,record_id LIMIT 129`).bind(stream,session,instrument,from).all()).results;
  if (page.length === 129 && page.at(-1).available_at <= through) return failed('native-read-bound');
  const sequences = [...new Set(page.filter(r=>r.available_at>=from && r.available_at<=through).map(r=>r.sequence))];
  if (sequences.length > 48) return failed('native-entry-bound');
  if (!sequences.length) return {rows:[]};
  const entries = (await env.DB.prepare(`SELECT sequence, digest, available_at, received_at, payload
    FROM one_clock_publication_entries WHERE stream=? AND sequence IN (SELECT value FROM json_each(?))
    ORDER BY sequence`).bind(stream,JSON.stringify(sequences)).all()).results;
  if (entries.length!==sequences.length) return failed('native-entry-missing');
  const rows = [];
  for (const entry of entries) {
    // Ingestion checked predecessor continuity. Check the retained digest and
    // public descriptor again. This query does not read referenced chain blobs.
    const raw = JSON.parse(entry.payload);
    const publication = await decodePublication(bytes(entry.payload), {
      descriptor:collectorPublication,instrument,sequence:entry.sequence,
      previousDigest:raw.previousDigest,uploaded:entry.available_at,cutoff:through
    });
    if (publication.digest!==entry.digest || !Number.isSafeInteger(entry.received_at) ||
        entry.received_at<entry.available_at) return failed('native-integrity-failed');
    for (const [i,row] of publication.rows.entries()) {
      if (row.session===session) rows.push({...row,receivedAt:entry.received_at,digest:entry.digest,
        nativeEventAt:raw.records[i].eventAt});
    }
  }
  return {rows};
}

// Delegate qualification to the same readers Historical uses. No network,
// forwarding of caller credentials, writes, or access to private datasets.
async function read(handler, env, params) {
  const url = new URL('https://reader.invalid/?'+new URLSearchParams(params));
  const response = await handler(new Request(url),env,url);
  if (!response.ok) throw new Error('unavailable');
  return response.json();
}
async function shortlist(env,{session,instrument,through}) {
  const {rows,coverage} = await read(handleOneClockSqueeze,env,{session,instrument,cutoff:through});
  if (!coverage.publicationComplete) return failed(coverage.reason ?? 'unverified-receipts');
  return {rows,reason:coverage.reason,indexBasis:coverage.indexBasis};
}
async function flow(env,{session,instrument,from,through}) {
  if (instrument!=='QQQ') return skipped('QQQ-only');
  // This adapter exposes current/previous minute state, not all publishes.
  // Probe every minute end plus the exact cutoff. Never interpolate.
  const rows = [], probes = [];
  for (let minute=Math.floor(from/MINUTE)*MINUTE; minute<=through; minute+=MINUTE) {
    const cutoff = Math.min(through,minute+MINUTE-1);
    try {
      const result = await read(regimeFlow,env,{session,cutoff});
      const row = result.rows[0];
      if (row) rows.push(row);
      probes.push({cutoff,state:!row?'missing':row.eventAt<minute?'previous-minute':'sample'});
    } catch { probes.push({cutoff,state:'unverifiable'}); }
  }
  const invalid = probes.some(p=>p.state==='unverifiable');
  return {rows,probes,...(invalid?{reason:'flow-probe-failed',state:rows.length?'partial':'unverifiable'}:{})};
}
async function safe(reader,env,scope) {
  try { return await reader(env,scope); }
  catch { return failed('reader-failed'); }
}

function provenance(row) {
  if (row.source==='shortlist') {
    const {runId,publicationReceipt,startedAt,finishedAt,scoringVersion,digestVerification} = row.details;
    return {runId,publicationReceipt,startedAt,finishedAt,scoringVersion,digestVerification,
      manifestSha256:row.id.split(':')[1],basis:'successful-publication-receipt'};
  }
  if (row.source==='regime-flow') return {basis:'sample-object-upload'};
  const {sequence,publicationId,originalRecordId,evidenceVerification} = row.details;
  return {stream:'collector-chain/'+row.instrument,sequence,publicationId,originalRecordId,
    nativeEventAt:row.nativeEventAt,digest:row.digest,evidenceVerification,basis:'immutable-publication-upload'};
}

function project(row,through) {
  const spec = sources[row.source], value = row.value;
  const basis = row.source==='shortlist'?'scan-finish':row.valueAt==null?'snapshot':'last-print';
  const at = row.source==='shortlist' ? row.details.finishedAt : row.valueAt ?? row.eventAt;
  const ageMs = through-at, maxAgeMs = spec.adapter.maxAgeMs;
  const missing = value===null || Object.values(value).some(v=>v===null) && row.source!=='shortlist';
  return {
    identity:observationKey(row),id:row.id,revision:row.revision,source:row.source,session:row.session,
    instrument:row.instrument,origin:row.origin,kind:'derived',measure:spec.measure,units:spec.units,
    // The native v1 price projection retains spot but drops the collector's selection basis.
    ...(row.source==='price'?{priceBasis:'unknown'}:{}),
    window:spec.window,value,eventAt:row.eventAt,valueAt:row.valueAt??null,
    eventBasis:row.source==='shortlist'?'proven-publication-state':row.source==='regime-flow'?'sample-capture':'snapshot',
    availableAt:row.availableAt,receivedAt:row.receivedAt??null,
    receiptState:row.receivedAt==null?'unknown':row.receivedAt>through?'after-cutoff':'by-cutoff',
    producer:spec.adapter.owner,evidence:row.evidence,publication:provenance(row),
    state:value===null?(row.revision>1?'withdrawn':'unavailable'):missing||value.partial?'partial':'published',
    freshness:{basis,ageMs,maxAgeMs,state:missing?'unknown':ageMs>maxAgeMs?'stale':'within-limit'}
  };
}

function group(source,result,scope) {
  const {session,instrument,from,through} = scope;
  const spec = sources[source], unique = new Map();
  const {rows,reason,state,probes,indexBasis} = result;
  const selected = rows.filter(row=>row.source===source).map(observation)
    .filter(row=>row.availableAt!==null && row.availableAt>=from && row.availableAt<=through);
  // Same conflict and eligibility rules as Historical, but keep the revision
  // history. Repeated reads of one immutable revision make only one mark.
  selectAsOf(selected,{session,instrument,origin:'recorded',cutoff:through});
  for (const row of selected) {
    if (row.session!==session || row.instrument!==instrument || row.origin!=='recorded') throw new Error('scope');
    unique.set(JSON.stringify([observationKey(row),row.revision]),project(row,through));
  }
  const observations = [...unique.values()];
  // Report long intervals without a qualifying update. These are windows
  // between available marks, not assertions that the provider was offline.
  const quietIntervals = [];
  if (source!=='shortlist' && observations.length) {
    const times = [from,...observations.filter(row=>row.value!==null)
      .map(row=>row.availableAt).sort((a,b)=>a-b),through];
    for (let i=1;i<times.length;i++) {
      if (times[i]-times[i-1]>spec.adapter.maxAgeMs) quietIntervals.push({from:times[i-1],through:times[i]});
    }
  }
  const limited = source!=='shortlist' || observations.some(o=>o.state!=='published');
  const status = state ?? (!observations.length?'missing':limited?'partial':'observed');
  return {observations,coverage:{
    source,state:status,count:observations.length,reason:reason ?? (!observations.length?'no-eligible-record-in-window':null),
    // A missing publication is not proof of provider maintenance. The only
    // positive attribution here is to this reader's own disabled read path.
    cause:reason==='publication-reader-disabled'
      ? {state:'known',scope:'read-path',evidence:'native reader configuration'}
      : {state:status==='unsupported'?'not-applicable':'unknown',evidence:null},
    cadence:spec.cadence,maxAgeMs:spec.adapter.maxAgeMs,
    basis:source==='shortlist'?'Qualified top-ten changes only':source==='regime-flow'
      ?'Minute-end and cutoff probes only · late or intermediate samples can be absent'
      :'Retained native publications only · observer lag and legacy-only snapshots can leave gaps',
    probes,indexBasis,quietIntervals
  }};
}

export async function observations(request,env,url) {
  if (request.method!=='GET') return jsonResponse({error:'GET required'},405);
  const scope = parseScope(url.searchParams);
  if (!scope) return jsonResponse({error:'Invalid observation window or cursor'},400);
  const {cursor,...query} = scope;
  const [collector,samples,changes] = await Promise.all([native,flow,shortlist].map(reader=>safe(reader,env,scope)));
  const coverage = [], rows = [];
  for (const [source,result] of Object.entries({price:collector,skew:collector,'regime-flow':samples,shortlist:changes})) {
    let part;
    try { part = group(source,result,scope); }
    catch { part = group(source,failed('conflict-or-invalid-record'),scope); }
    coverage.push(part.coverage);
    rows.push(...part.observations);
  }
  rows.sort((a,b)=>a.availableAt-b.availableAt || a.eventAt-b.eventAt ||
    (a.identity<b.identity?-1:a.identity>b.identity?1:0) || a.revision-b.revision);
  let sessionBounds;
  try { sessionBounds = equitySession(query.session); } catch { sessionBounds = undefined; }
  const context = {schema:VERSION,query,clock:'source availability · inclusive UTC epoch ms · America/New_York session',
    order:['availableAt','eventAt','identity','revision'],receipt:'D1 observer, retrospective when known · not client receipt',
    sessionBounds:sessionBounds??(sessionBounds===null?'closed':'unknown'),coverage,complete:false,
    status:rows.length?'partial':'unavailable'};
  const snapshot = await publicationDigest(bytes(JSON.stringify({context,rows})));
  const [pin,position] = cursor?.split('.') ?? [snapshot,'0'];
  const offset = +position;
  if (pin!==snapshot || (offset && (offset>=rows.length || offset%query.limit!==0))) {
    return jsonResponse({error:'Observation snapshot changed or invalid page. Restart the window.'},409);
  }
  const next = offset+query.limit;
  const page = {...context,rows:rows.slice(offset,next),pagination:{snapshot,offset,total:rows.length,
    next:next<rows.length?snapshot+'.'+next:null}};
  if (bytes(JSON.stringify(page)).length>256*1024) return jsonResponse({error:'Observation page too large'},503);
  return jsonResponse(page,200);
}
