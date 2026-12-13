import {requireSession, readJsonBody, jsonResponse} from './common.js';
import {authorizeJournalViewer} from './journal-passkeys.js';
import {journalSnapshots} from './one-clock-journal.js';

const revisionSql = '(SELECT COALESCE(MAX(snapshot_id),0) FROM trade_journal_history)';
const ttl = 120000;
const owner = 'https://options.moopertonic.net';
const fields = new Set(['symbol','qty','cost','entry_time','mark','pnl','valuation_time']);

function validSymbol(symbol) {
  if (typeof symbol !== 'string') return false;
  if (/^[A-Z]{1,6}(?:\.[A-Z])?$/.test(symbol)) return true;
  const m = /^([A-Z0-9.]{1,6})(\d\d)(\d\d)(\d\d)[CP](\d{8})$/.exec(symbol);
  if (!m || Number(m[5]) === 0) return false;
  const day = '20'+m[2]+'-'+m[3]+'-'+m[4];
  const date = Date.parse(day+'T00:00:00Z');
  return Number.isFinite(date) && new Date(date).toISOString().startsWith(day+'T');
}

function validPosition(row, now) {
  if (!row || typeof row !== 'object' || Object.keys(row).some(k => !fields.has(k))) return false;
  if (!validSymbol(row.symbol) || !Number.isFinite(row.qty) || row.qty === 0 || Math.abs(row.qty)>1e9) return false;
  if (/\d$/.test(row.symbol) && !Number.isInteger(row.qty)) return false;
  for (const key of ['cost','mark','pnl']) {
    if (key in row && (!Number.isFinite(row[key]) || Math.abs(row[key])>1e12 || (key!=='pnl' && row[key]<0))) return false;
  }
  for (const key of ['valuation_time','entry_time']) {
    if (!(key in row)) continue;
    if (typeof row[key]!=='string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(row[key])) return false;
    const at=Date.parse(row[key]);
    if (!Number.isFinite(at) || at>now || (key==='valuation_time' && now-at>ttl)) return false;
  }
  return ('mark' in row || 'pnl' in row) === ('valuation_time' in row);
}

function candidates(rows) {
  const list=[];
  for (const p of rows) {
    if (!p.supported || p.source_status!=='active' || p.owner!=='Owen' || p.actor_kind!=='human' || p.mode!=='live') continue;
    for (const leg of p.legs ?? [p]) {
      const symbol=leg.contract?.occ_symbol ?? leg.contract?.underlying;
      if (leg.closed || !validSymbol(symbol) || !Number.isFinite(leg.open_qty) || !leg.open_qty) continue;
      const divisor=Math.abs(leg.open_qty)*leg.contract.multiplier;
      const row={symbol,qty:leg.open_qty};
      if (divisor>0 && Number.isFinite(leg.open_cost_basis)) row.cost=Number((leg.open_cost_basis/divisor).toFixed(6));
      list.push({row, recorded_at:p.app_read_at});
    }
  }
  return list;
}

export async function handlePositionConfirmation(request, env, now=Date.now()) {
  if (!['GET','POST'].includes(request.method)) return jsonResponse({error:'Method unavailable'},405);
  const viewer=await requireSession(request,env);
  if (!viewer || viewer.record.is_bot) return jsonResponse({error:'Sign in to Options View.'},401);
  const journal=await authorizeJournalViewer(request,env);
  if (journal.session?.member!=='Owen') return jsonResponse({error:'Sign in to the private journal with Owen’s passkey.'},403);
  const params=new URL(request.url).searchParams;
  const rehearsal=params.get('mode')==='rehearsal';
  if (params.size && !(params.size===1 && rehearsal)) return jsonResponse({error:'Invalid mode.'},400);
  const slot=rehearsal ? 2 : 1;
  const revision=rehearsal ? '0' : revisionSql;
  const db=env.DB.withSession?.('first-primary') ?? env.DB;
  const metadata=db.prepare('SELECT '+revision+' AS revision, c.* FROM (SELECT 1) LEFT JOIN owen_position_confirmation c ON c.singleton=?').bind(slot);
  if (request.method==='GET') {
    const before=await metadata.first();
    const suggestions=rehearsal ? [{row:{symbol:'XYZ301220P00045000',qty:2,cost:1.25},
      recorded_at:'2030-12-20 · synthetic example'}] : candidates(await journalSnapshots(db,{cutoff:now}));
    const current=await metadata.first();
    if (before.revision!==current.revision || before.version!==current.version)
      return jsonResponse({error:'The journal or confirmation changed. Reload and review again.'},409);
    const confirmed=current.version && current.journal_revision===current.revision && now>=current.confirmed_at && now-current.confirmed_at<ttl;
    const report=confirmed ? {source:rehearsal?'synthetic-rehearsal':'owen-confirmed',as_of:new Date(current.confirmed_at).toISOString(),positions:JSON.parse(current.positions)} : null;
    return jsonResponse({revision:current.revision,version:current.version??0,candidates:suggestions,report,
      expiresAt:confirmed ? current.confirmed_at+ttl : null},200);
  }
  if (request.headers.get('Origin')!==owner) return jsonResponse({error:'Invalid origin.'},403);
  const {body,error}=await readJsonBody(request);
  if (error) return error;
  if (!body || !Number.isSafeInteger(body.revision) || !Number.isSafeInteger(body.version) ||
      !Array.isArray(body.positions) || body.positions.length>50 ||
      !body.positions.every(row=>validPosition(row,now)) ||
      new Set(body.positions.map(row=>row.symbol)).size!==body.positions.length ||
      body.attest !== (body.positions.length?'confirm-all-open':'confirm-account-flat')) {
    return jsonResponse({error:'Review the complete list, quantities, prices and UTC timestamps.'},400);
  }
  const write=await db.prepare(`INSERT INTO owen_position_confirmation(singleton,version,journal_revision,confirmed_at,positions)
    SELECT ?,?, ?, ?, ? WHERE ${revision}=? AND COALESCE((SELECT version FROM owen_position_confirmation WHERE singleton=?),0)=?
    ON CONFLICT(singleton) DO UPDATE SET version=excluded.version,journal_revision=excluded.journal_revision,
    confirmed_at=excluded.confirmed_at,positions=excluded.positions`)
    .bind(slot,body.version+1,body.revision,now,JSON.stringify(body.positions),body.revision,slot,body.version).run();
  if (!write.meta.changes) return jsonResponse({error:'The journal or confirmation changed. Reload and review again.'},409);
  return jsonResponse({saved:true},200);
}
