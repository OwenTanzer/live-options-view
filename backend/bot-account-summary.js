// A fresh roster read reconstructs lifecycle from durable account state and values
// only books whose complete cash, history and market evidence can be checked.
import { fetchLiveQuotes, MAX_LIVE_QUOTE_SYMBOLS } from './browser-data.js';
import { BOT_USERNAME_RE, jsonResponse, readJsonBody, withUserRecord } from './common.js';
import { RUNNER_TTL_MS } from './bot-runner-status.js';
import { settlementAsOfNY } from './settlement.js';

const MARK_AGE_MS = 60_000;
const OPTION = /^[A-Z]+\d{6}[CP]\d{8}$/;
const SHARE = /^[A-Z][A-Z0-9.\-]*$/;
function validTrade(t) {
  if (!t || typeof t !== 'object') return false;
  if ('adjustment_units' in t) return Number.isFinite(t.adjustment_units);
  const share = t.instrument_type === 'share';
  return (share || (t.instrument_type ?? 'option') === 'option') &&
    typeof t.sym === 'string' && (share ? SHARE : OPTION).test(t.sym) &&
    (t.side === 'buy' || t.side === 'sell') && Number.isInteger(t.qty) && t.qty > 0 &&
    Number.isFinite(t.price) && t.price >= 0 &&
    (t.multiplier ?? (share ? 1 : 100)) === (share ? 1 : 100);
}

// The quote service accepts at most 100 symbols per call. Separate provisional
// and primary contracts as fetchLiveQuotes selects its provider per batch.
export async function rosterMarks(symbols, env) {
  const groups = [[], []];
  for (const symbol of new Set(symbols)) {
    groups[Number(/^(SLV|DRAM)\d{6}[CP]\d{8}$/.test(symbol))].push(symbol);
  }
  const rows = new Map();
  await Promise.all(groups.filter(group => group.length).map(async group => {
    try {
      // Bound work per public roster request. Any overflow remains unverified.
      const batch = group.sort().slice(0, MAX_LIVE_QUOTE_SYMBOLS);
      const response = await fetchLiveQuotes(batch, env, AbortSignal.timeout(5000));
      if (!response.ok) return;
      const payload = await response.json();
      for (const row of payload.quotes ?? []) {
        if (batch.includes(row.symbol)) rows.set(row.symbol, { row, server_ts: payload.server_ts });
      }
    } catch { /* Quote failure must leave lifecycle available. */ }
  }));
  return rows;
}

export function accountSummary(record, positions, marks, now, readAt = now, runner) {
  const retiredAt = record.loss_retirement?.retired_at ?? null;
  const observed = Number.isFinite(runner?.at) && runner.at <= now.getTime() ? runner.at : null;
  const deadline = observed == null ? null : observed + RUNNER_TTL_MS;
  const live = runner?.status === 'checked' && deadline > now.getTime();
  const status = record.account_closed ? 'closed' : retiredAt ? 'retired' : live ? 'active' : 'unknown';
  const cutoff = settlementAsOfNY(now);
  const expired = positions.some(p => p.instrument_type === 'option' && p.exp && p.exp < cutoff);
  const summary = { status, runner_verified_at: observed == null ? null : new Date(observed).toISOString(),
    runner_valid_until: deadline == null ? null : new Date(deadline).toISOString(), retired_at: retiredAt, settlement_status: expired ? 'pending' : 'clear',
    valuation_status: 'pending', equity: null, return_pct: null, verified_at: null, valid_until: null };
  const seed = record.starting_balance;
  if (expired || !Number.isFinite(seed) || seed <= 0 || !Number.isFinite(record.balance_cash) ||
      !Array.isArray(record.trades) || !record.trades.every(validTrade)) return summary;

  let equity = record.balance_cash;
  let oldest = readAt.getTime();
  for (const p of positions) {
    const mark = marks.get(p.sym);
    if (!mark) return summary;
    const { row, server_ts } = mark;
    if (!Number.isFinite(row.bid) || !Number.isFinite(row.ask) || row.bid < 0 || row.ask < row.bid) return summary;
    const times = [server_ts, row.quote_ts, row.bid_ts, row.ask_ts].map(Date.parse);
    if (times.some(t => !Number.isFinite(t) || t > now.getTime())) return summary;
    oldest = Math.min(oldest, ...times);
    equity += p.qty * p.multiplier * ((row.bid + row.ask) / 2);
  }
  if (!Number.isFinite(equity)) return summary;
  const returnPct = ((equity - seed) / seed) * 100;
  if (!Number.isFinite(returnPct)) return summary;
  const final = status === 'closed' && !positions.length;
  const markDeadline = oldest + MARK_AGE_MS;
  // Old marks can come from different historical books. They are a freshness
  // diagnostic only and cannot establish a verified historical valuation.
  if (!final && now.getTime() > markDeadline) return { ...summary, valuation_status: 'stale' };
  return { ...summary, valuation_status: 'verified', equity, return_pct: returnPct,
    verified_at: new Date(oldest).toISOString(), valid_until: final ? null : new Date(markDeadline).toISOString() };
}

// Runner receipts carry Python Decimal strings. Comparing JS floats would
// round a legitimate value just below one percent of seed up to equality.
function decimal(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  const raw = String(value);
  if (raw.length > 128) return null;
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(raw);
  if (!match) return null;
  const scale = Number(match[4] ?? 0) - (match[3]?.length ?? 0);
  if (!Number.isSafeInteger(scale) || Math.abs(scale) > 512) return null;
  return { units: BigInt(match[1] + match[2] + (match[3] ?? '')), scale };
}

function belowThreshold(value, seed) {
  const equity = decimal(value), start = decimal(seed);
  if (!equity || !start || start.units <= 0n) return false;
  const scale = Math.min(equity.scale + 2, start.scale);
  return equity.units * 10n ** BigInt(equity.scale + 2 - scale) <
    start.units * 10n ** BigInt(start.scale - scale);
}

export async function handleBotRetirement(request, env) {
  const key = request.headers.get('X-Bot-Registration-Key');
  if (!env.BOT_REGISTRATION_KEY || key !== env.BOT_REGISTRATION_KEY) {
    return jsonResponse({ error: 'Invalid bot registration key' }, 403);
  }
  const body = await readJsonBody(request);
  if (body.error) return body.error;
  const { username, receipt } = body.body ?? {};
  const v = receipt?.valuation;
  const at = Date.parse(receipt?.retired_at);
  const fetched = Date.parse(v?.account_fetched_at);
  if (typeof username !== 'string' || !BOT_USERNAME_RE.test(username) || receipt?.username !== username ||
      receipt.origin !== new URL(request.url).origin || receipt.reason !== 'account_return_below_minus_99_percent' ||
      !Number.isFinite(at) || at > Date.now() || !Number.isFinite(fetched) || fetched > at || at - fetched > MARK_AGE_MS ||
      v?.below_threshold !== true || !belowThreshold(v.net_equity, v.starting_balance)) {
    return jsonResponse({ error: 'Invalid loss retirement receipt' }, 400);
  }
  const outcome = await withUserRecord(env, username, record => {
    if (!record.is_bot || record.username !== username) return { error: 'identity' };
    if (record.loss_retirement) {
      if (record.loss_retirement.retired_at !== receipt.retired_at) return { error: 'receipt_conflict' };
      return { result: { username, retired_at: receipt.retired_at } };
    }
    if (record.starting_balance !== Number(v.starting_balance)) return { error: 'seed' };
    const stored = { retired_at: receipt.retired_at, reason: receipt.reason, origin: receipt.origin,
      account_fetched_at: v.account_fetched_at, net_equity: v.net_equity, starting_balance: v.starting_balance };
    return { record: { ...record, loss_retirement: stored }, result: { username, retired_at: receipt.retired_at } };
  });
  if (outcome.error) {
    const status = outcome.error === 'not_found' ? 404 : outcome.error === 'conflict' ? 503 : 409;
    return jsonResponse({ error: outcome.error }, status);
  }
  return jsonResponse(outcome.result, 200);
}
