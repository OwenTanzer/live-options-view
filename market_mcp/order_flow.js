'use strict';
// #494: bounded QQQ option-trade summary. Reads the producer's session totals
// (order-flow/qqq/v1/recent.json) and its once-a-minute cumulative samples
// (order-flow/qqq/regime/v1/<minute>.json). It returns totals, never raw prints,
// and applies the producer's own direction rule (market_data/tradier/recent.py
// minute_flow): only sides set against a quote at most five seconds old count.
const { DataError } = require('./source');
const { FEEDS, judge } = require('./feed_health');

const FEED = FEEDS.find(f => f.id === 'qqq_order_flow');
const KEY = FEED.key;
const MINUTE = 60000;
const WINDOWS = Object.freeze([5, 15, 30, 60]);
const SORTS = Object.freeze(['volume', 'strike']);
const OCC = /^QQQ(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/;
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const count = v => Number.isSafeInteger(v) && v >= 0;
const pair = v => Array.isArray(v) && v.length === 2 && v.every(count);
const stamp = v => Number.isSafeInteger(v) && v >= 1e12;
const iso = ms => new Date(ms).toISOString();
const sum = values => values.reduce((a, b) => a + b, 0);
const share = (part, whole) => whole > 0 ? part / whole : null;
function check(ok, message) { if (!ok) throw new DataError('incompatible_schema', message, KEY); }

function validate(p) {
  check(object(p) && Array.isArray(p.rows) && p.rows.length <= 4096 && (p.session === null || object(p.session)), 'Unsupported order-flow contract.');
  if (p.session === null) return;
  const s = p.session;
  check(/^\d{4}-\d{2}-\d{2}$/.test(s.day) && object(s.contracts) && Object.keys(s.contracts).length <= 2000 && count(s.prints) && Array.isArray(s.gaps), 'Unsupported order-flow session.');
  check(s.gaps.every(g => object(g) && stamp(g.start) && (g.end === null || stamp(g.end))), 'Unsupported order-flow gaps.');
  check(p.rows.every(r => object(r) && stamp(r.t) && count(r.size) && Number.isFinite(r.price) && r.price > 0 && ['C', 'P'].includes(r.type)), 'Unsupported order-flow trades.');
  for (const [symbol, c] of Object.entries(s.contracts)) {
    check(OCC.test(symbol) && object(c) && [c.B, c.S, c.U, c.prints].every(count) && object(c.label) && pair(c.label.q1) && pair(c.label.q5) && pair(c.label.low) && count(c.label.U), 'Unsupported order-flow contract totals.');
    check(c.B + c.S + c.U === sum([...c.label.q1, ...c.label.q5, ...c.label.low, c.label.U]), 'Order-flow side totals do not add up to the traded volume.');
  }
}
function contractRow(symbol, c) {
  const [, yy, mm, dd, type, strike] = OCC.exec(symbol);
  return { symbol, type: type === 'C' ? 'call' : 'put', strike: Number(strike) / 1000, expiration: `20${yy}-${mm}-${dd}`,
    volume: c.B + c.S + c.U, trades: c.prints, bought: c.label.q1[0] + c.label.q5[0], sold: c.label.q1[1] + c.label.q5[1],
    weak_side: sum(c.label.low), unsigned: c.label.U };
}
function side(rows) {
  const total = field => sum(rows.map(r => r[field]));
  const out = { volume: total('volume'), trades: total('trades'), bought: total('bought'), sold: total('sold'), weak_side: total('weak_side'), unsigned: total('unsigned') };
  return { ...out, classified_share: share(out.bought + out.sold, out.volume) };
}
const direction = (bullish, bearish, unclassified) => ({ bullish, bearish, unclassified, total: bullish + bearish + unclassified,
  bullish_share: share(bullish, bullish + bearish) });

// The producer marks a sample partial when any gap or incomplete rebuild came
// before it. The trades it lacks cancel out of the difference only if the totals
// now still lack the same ones: every recorded gap ended before the sample, and
// the last rebuild finished before it too. Anything else is not established.
function continuous(session, from) {
  return session.rebuilt?.status === 'rebuilt' && stamp(session.rebuilt.at) && session.rebuilt.at <= from &&
    session.gaps.length > 0 && session.gaps.every(g => g.end !== null && g.end <= from);
}

// Difference between the session totals now and the producer sample nearest to
// `minutes` earlier. A missing sample falls back one minute, then the window is
// unavailable; nothing is interpolated and `seconds` states the real length.
async function windowFlow(q, minutes, session, totals, through, open) {
  const base = { minutes, status: 'unavailable', reasons: [], from: null, through: iso(through), seconds: null, flow: null };
  const target = through - minutes * MINUTE;
  let from, start, caveat = null;
  if (open !== null && target <= open) {
    if (session.rebuilt?.status !== 'rebuilt') return { ...base, reasons: ['session_history_incomplete'] };
    [from, start] = [open, { bullish: 0, bearish: 0, unclassified: 0 }]; base.reasons.push('session_shorter_than_window');
  } else {
    for (const minute of [0, 1].map(back => (Math.round(target / MINUTE) - back) * MINUTE)) {
      const key = `order-flow/qqq/regime/v1/${minute}.json`, probe = await q.optionalJson(key), v = probe.value;
      if (probe.error?.code === 'missing_artifact') continue;
      if (probe.error) return { ...base, reasons: [probe.error.code] };
      const valid = object(v) && v.session === session.day && stamp(v.capturedAt) && v.capturedAt >= minute && v.capturedAt < minute + 2 * MINUTE && typeof v.partial === 'boolean' &&
        ['bullish', 'bearish', 'unclassified'].every(k => count(v[k]) && v[k] <= totals[k]);
      if (!valid) return { ...base, reasons: ['sample_does_not_match_session'] };
      [from, start] = [v.capturedAt, v];
      if (v.partial) caveat = continuous(session, from) ? 'earlier_gap_outside_window' : 'baseline_incomplete';
      break;
    }
    if (from === undefined) return { ...base, reasons: ['sample_not_published'] };
  }
  const gap = session.gaps.some(g => g.start < through && (g.end ?? Infinity) > from);
  if (gap) base.reasons.push('collection_gap_inside_window');
  if (caveat) base.reasons.push(caveat);
  return { ...base, status: gap || caveat === 'baseline_incomplete' ? 'partial' : 'ok', from: iso(from), seconds: (through - from) / 1000,
    flow: direction(totals.bullish - start.bullish, totals.bearish - start.bearish, totals.unclassified - start.unclassified) };
}

// Premium exists only for the producer's short tail of individual trades.
function latestTrades(rows) {
  if (!rows.length) return null;
  const times = rows.map(r => r.t), from = Math.min(...times), through = Math.max(...times);
  const of = type => { const picked = rows.filter(r => r.type === type); return { trades: picked.length, volume: sum(picked.map(r => r.size)), premium_usd: Math.round(sum(picked.map(r => r.size * r.price * 100))) }; };
  return { from: iso(from), through: iso(through), seconds: (through - from) / 1000, calls: of('C'), puts: of('P') };
}

async function read(q, now, { type = null, sort = 'volume' } = {}) {
  const p = await q.json(KEY); validate(p);
  if (p.session === null || !stamp(p.lastReceived)) return { status: 'empty', rows: [], actual: { session: p.session?.day ?? null, last_trade_at: null } };
  const { session } = p, all = Object.entries(session.contracts).map(([symbol, c]) => contractRow(symbol, c));
  const calls = side(all.filter(r => r.type === 'call')), puts = side(all.filter(r => r.type === 'put'));
  const totals = direction(calls.bought + puts.sold, calls.sold + puts.bought, calls.weak_side + calls.unsigned + puts.weak_side + puts.unsigned);
  const through = session.last ?? p.lastReceived, open = stamp(session.rebuilt?.session_open) ? session.rebuilt.session_open : null;
  const windows = [];
  for (const minutes of WINDOWS) windows.push(await windowFlow(q, minutes, session, totals, through, open));
  const { empty, ...evidence } = FEED.read(p), verdict = judge({ ...evidence, lateAfter: FEED.lateAfter, window: FEED.window }, now);
  const strikes = all.map(r => r.strike), problems = [...empty, ...evidence.problems, ...(session.gaps.length ? ['collection_gaps_today'] : [])];
  const rows = all.filter(r => !type || r.type === type)
    .sort((a, b) => (sort === 'volume' ? b.volume - a.volume : 0) || a.strike - b.strike || a.type.localeCompare(b.type) || a.expiration.localeCompare(b.expiration));
  return {
    status: problems.length || windows.some(w => w.status !== 'ok') || ['late', 'unknown'].includes(verdict.status) ? 'partial' : 'available',
    actual: { session: session.day, last_trade_at: iso(p.lastReceived), trades: session.prints },
    freshness: { status: { ok: 'fresh', degraded: 'fresh', late: 'stale' }[verdict.status] ?? verdict.status, reasons: verdict.reasons,
      observed_at: iso(p.lastReceived), age_seconds: verdict.age, stale_after_seconds: FEED.lateAfter, basis: FEED.basis },
    session_totals: { calls, puts, put_call_volume_ratio: share(puts.volume, calls.volume), direction: totals },
    windows, latest_trades: latestTrades(p.rows),
    premium: { session: null, windows: null, reason: 'the producer publishes sizes, not dollar totals, beyond the latest trades' },
    coverage: { contracts: all.length, expirations: [...new Set(all.map(r => r.expiration))].sort(), min_strike: strikes.length ? Math.min(...strikes) : null,
      max_strike: strikes.length ? Math.max(...strikes) : null, session_history: session.rebuilt?.status ?? 'unknown', problems,
      gaps: session.gaps.slice(-20).map(g => ({ from: iso(g.start), through: g.end === null ? null : iso(g.end), reason: g.reason ?? null })), gaps_total: session.gaps.length },
    rows };
}
const units = { volume: 'contracts', bought: 'contracts traded above the midpoint of a quote at most 5 s old', sold: 'contracts traded below the midpoint of a quote at most 5 s old',
  weak_side: 'contracts whose side rests on an older quote or the previous trade price; close to a coin flip in the 2026-11-23 audit', unsigned: 'contracts with no usable side',
  'flow.bullish': 'contracts: calls bought plus puts sold', 'flow.bearish': 'contracts: calls sold plus puts bought', premium_usd: 'USD, price x size x 100', '*_share': 'fraction (1 = 100%)' };
const warnings = ['Side is inferred from the quote before each trade. It does not say who traded, whether a position was opened or closed, or where price will go.',
  'Covers the QQQ contracts the collector subscribes to, listed under coverage, not every QQQ expiration.',
  'Windows end at the last trade received and start at the producer sample named in from. They are not aligned to clock boundaries; seconds gives the real length.',
  'A window is partial when a collection gap falls inside it, or when its starting sample was incomplete and nothing shows the same trades are still missing now (baseline_incomplete). Its flow may then include trades from before the window.',
  'latest_trades covers only the newest trades the producer keeps, often about a minute in active trading.'];
module.exports = { KEY, WINDOWS, SORTS, read, validate, units, warnings };
