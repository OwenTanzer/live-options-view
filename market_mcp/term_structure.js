'use strict';
// #493: at-the-money and 25-delta implied volatility per published QQQ
// expiration, from the collector's 15-minute chain files (raw/weekly/).
//
// Volatility is derived here from two-sided quotes instead of copied from the
// feed's IV column. The feed prices options with a zero interest rate: on
// 2026-12-29 its call IV sat 1.5 to 1.9 points above its put IV at the same
// strike, as large as the skew itself and growing with time to expiry. It also
// carries no timestamp. Using the forward price implied by put-call parity
// removes the gap, and quotes carry receipt times.
const { DataError } = require('./source');
const { judge } = require('./feed_health');

const KEY = 'manifest.json';
const FILE = /^raw\/weekly\/(\d{8})\/qqq_chain_(\d{8})_(\d{12})\.csv$/;
const MAX_EXPIRATIONS = 8, MAX_HISTORY = 8, LATE_AFTER = 2400;
const PARITY_STRIKES = 5, MIN_VOL = 0.005, MAX_VOL = 5;
const YEAR_MS = 365 * 86400000;
// Tenors requested in #493 and the calendar-day range that would satisfy each.
const TENORS = Object.freeze([['nearest_week', 1, 10], ['about_one_month', 21, 45], ['about_three_months', 70, 110]]);
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const dashed = d => `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`;
const round = (v, places = 6) => v === null ? null : Number(v.toFixed(places));
function check(ok, message, key = null) { if (!ok) throw new DataError('incompatible_schema', message, key); }

// Standard normal CDF through the Chebyshev-fitted complementary error function
// (fractional error below 1.2e-7 everywhere, tails included).
function normal(x) {
  const z = Math.abs(x) / Math.SQRT2, t = 1 / (1 + 0.5 * z);
  const tail = 0.5 * t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (-0.18628806 +
    t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))))))));
  return x > 0 ? 1 - tail : tail;
}
const d1 = (forward, strike, vol, years) => Math.log(forward / strike) / (vol * Math.sqrt(years)) + vol * Math.sqrt(years) / 2;
function price(forward, strike, vol, years, type) {
  const a = d1(forward, strike, vol, years), b = a - vol * Math.sqrt(years);
  return type === 'call' ? forward * normal(a) - strike * normal(b) : strike * normal(-b) - forward * normal(-a);
}
function impliedVol(target, forward, strike, years, type) {
  let low = MIN_VOL, high = MAX_VOL;
  if (!(price(forward, strike, low, years, type) < target && target < price(forward, strike, high, years, type))) return null;
  for (let i = 0; i < 60; i++) { const mid = (low + high) / 2; if (price(forward, strike, mid, years, type) < target) low = mid; else high = mid; }
  return (low + high) / 2;
}
const median = values => { const s = [...values].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

// QQQ options expire at the 16:00 ET close; find that instant in UTC.
function closeOf(expiration) {
  for (const hour of [20, 21]) {
    const ms = Date.parse(`${expiration}T${hour}:00:00Z`);
    if (new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hour: 'numeric', hourCycle: 'h23' }).format(ms) === '16') return ms;
  }
  return NaN;
}

function quotes(rows, expiration, key) {
  const strikes = new Map(); let latest = null, oldest = null, spot = null;
  for (const r of rows) {
    check(r.Expiration === expiration && ['call', 'put'].includes(r.Type) && Number(r.Strike) > 0 && /^QQQ\d{6}[CP]\d{8}$/.test(r.OptionSymbol ?? ''), 'Unsupported QQQ chain file.', key);
    spot ??= Number(r.UnderlyingPrice) || null;
    const bid = Number(r.Bid), ask = Number(r.Ask), times = [Date.parse(r.BidReceivedAt), Date.parse(r.AskReceivedAt)];
    // Two-sided quotes with receipt times only: a one-sided or undated row is
    // never priced from its last trade.
    if (r.Bid === null || r.Ask === null || !(bid > 0) || !(ask >= bid) || !times.every(Number.isFinite)) continue;
    const at = Math.min(...times), strike = Number(r.Strike);
    if (!strikes.has(strike)) strikes.set(strike, { strike });
    strikes.get(strike)[r.Type] = { mid: (bid + ask) / 2, spread: ask - bid, at };
    latest = Math.max(latest ?? 0, ...times); oldest = Math.min(oldest ?? Infinity, at);
  }
  return { strikes: [...strikes.values()].sort((a, b) => a.strike - b.strike), latest, oldest, spot };
}

// Linear interpolation between the two neighbours that bracket `target`.
function bracket(points, target, field) {
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]], lo = Math.min(a[field], b[field]), hi = Math.max(a[field], b[field]);
    if (target < lo || target > hi || hi === lo) continue;
    const w = (target - a[field]) / (b[field] - a[field]);
    return { iv: round(a.iv + w * (b.iv - a.iv)), strike: round(a.strike + w * (b.strike - a.strike), 2), between: [a.strike, b.strike], oldest_quote_at: new Date(Math.min(a.at, b.at)).toISOString() };
  }
  return null;
}

function measure(rows, expiration, key) {
  const { strikes, latest, oldest, spot } = quotes(rows, expiration, key);
  const base = { status: 'unavailable', reasons: [], captured_at: latest === null ? null : new Date(latest).toISOString(), oldest_quote_at: oldest === null ? null : new Date(oldest).toISOString(),
    spot, forward: null, days_to_expiry: null, atm_iv: null, put_25_delta: null, call_25_delta: null, skew_25_delta: null, source_locator: key };
  // Captures from before receipt times were added cannot be dated, so they are not used.
  if (rows.length && !Object.hasOwn(rows[0], 'BidReceivedAt')) return { ...base, reasons: ['quote_times_not_recorded'] };
  if (latest === null || spot === null) return { ...base, reasons: ['no_two_sided_quotes'] };
  const years = (closeOf(expiration) - latest) / YEAR_MS;
  if (!(years > 0)) return { ...base, reasons: ['expired_at_capture'] };
  const paired = strikes.filter(s => s.call && s.put).sort((a, b) => Math.abs(a.strike - spot) - Math.abs(b.strike - spot)).slice(0, PARITY_STRIKES);
  if (paired.length < 3) return { ...base, reasons: ['too_few_paired_quotes_near_spot'] };
  const forward = median(paired.map(s => s.strike + s.call.mid - s.put.mid));
  // Out-of-the-money side only: tighter quotes and negligible early exercise.
  const points = [];
  for (const s of strikes) {
    const type = s.strike > forward ? 'call' : 'put', quote = s[type];
    const iv = quote && impliedVol(quote.mid, forward, s.strike, years, type);
    if (iv) points.push({ strike: s.strike, type, iv, at: quote.at, delta: normal(d1(forward, s.strike, iv, years)) - (type === 'put' ? 1 : 0) });
  }
  const atm = bracket(points, forward, 'strike');
  const put = bracket(points.filter(p => p.type === 'put'), -0.25, 'delta'), call = bracket(points.filter(p => p.type === 'call'), 0.25, 'delta');
  const reasons = [...(atm ? [] : ['atm_not_bracketed']), ...(put ? [] : ['put_25_delta_not_bracketed']), ...(call ? [] : ['call_25_delta_not_bracketed'])];
  return { ...base, status: reasons.length === 3 ? 'unavailable' : reasons.length ? 'partial' : 'ok', reasons, forward: round(forward, 4), days_to_expiry: round(years * 365, 3),
    atm_iv: atm, put_25_delta: put, call_25_delta: call, skew_25_delta: put && call ? round(put.iv - call.iv) : null };
}

function files(manifest) {
  check(object(manifest) && object(manifest.weekly_expirations), 'Unsupported chain manifest.', KEY);
  const out = {};
  for (const [expiration, keys] of Object.entries(manifest.weekly_expirations)) {
    check(/^\d{4}-\d{2}-\d{2}$/.test(expiration) && Array.isArray(keys) && keys.length <= 2000, 'Unsupported chain manifest.', KEY);
    out[expiration] = keys.map(key => { const m = FILE.exec(key); check(m && dashed(m[1]) === expiration, 'Unsupported chain file name.', KEY); return { key, day: dashed(m[2]), time: m[3] }; })
      .sort((a, b) => a.day.localeCompare(b.day) || a.time.localeCompare(b.time));
  }
  return out;
}

async function read(q, now, today, csv, { expiration = null, history_days = null } = {}) {
  const byExpiration = files(await q.json(KEY));
  // The same-day expiration has its own minute file (market_context).
  const live = Object.keys(byExpiration).filter(e => e > today && byExpiration[e].length).sort();
  const wanted = expiration ? live.filter(e => e === expiration) : live.slice(0, MAX_EXPIRATIONS);
  const jobs = [];
  if (history_days) {
    const days = new Map(); for (const f of byExpiration[expiration] ?? []) days.set(f.day, f); // last capture of each day
    for (const f of [...days.values()].slice(-history_days)) jobs.push([expiration, f]);
  } else for (const e of wanted) jobs.push([e, byExpiration[e].at(-1)]);
  const rows = [];
  for (const [e, f] of jobs) {
    const result = measure(csv(await q.get(f.key)), e, f.key);
    rows.push({ expiration: e, trade_date: f.day, ...result });
  }
  const newest = rows.map(r => r.captured_at).filter(Boolean).sort().at(-1) ?? null;
  const verdict = judge({ at: newest, lateAfter: LATE_AFTER, window: 'regular' }, now);
  const daysOut = e => Math.round((Date.parse(e) - Date.parse(today)) / 86400000);
  const missing = TENORS.filter(([, min, max]) => !live.some(e => daysOut(e) >= min && daysOut(e) <= max)).map(([tenor]) => ({ tenor, reason: 'not_collected' }));
  return { rows, status: !rows.length ? 'empty' : missing.length || rows.some(r => r.status !== 'ok') || ['late', 'unknown'].includes(verdict.status) ? 'partial' : 'available',
    actual: { underlying: 'QQQ', newest_capture_at: newest, view: history_days ? 'daily_history' : 'latest' },
    freshness: { status: { ok: 'fresh', late: 'stale' }[verdict.status] ?? verdict.status, reasons: verdict.reasons, observed_at: newest, age_seconds: verdict.age, stale_after_seconds: LATE_AFTER,
      basis: 'latest quote receipt in the newest 15-minute capture' },
    coverage: { requested_expiration: expiration && !rows.length ? 'not_published' : expiration, expirations_available: live, furthest_days: live.length ? daysOut(live.at(-1)) : null, missing_tenors: missing } };
}
const units = { '*.iv': 'annualized volatility as a fraction (0.16 = 16%)', skew_25_delta: 'put 25-delta IV minus call 25-delta IV, as a fraction', forward: 'USD/share', spot: 'USD/share', days_to_expiry: 'calendar days from the capture to the 16:00 ET close' };
const warnings = ['Volatility is computed from quote midpoints with the forward price implied by put-call parity, not copied from the feed. The feed assumes a zero interest rate, which lifts its call IV and lowers its put IV.',
  'Values between listed strikes are linear interpolations; between names the strikes used. A level that is not bracketed is null, never extrapolated.',
  'Black-76 with calendar time and no discounting or early exercise. That is close for the expirations collected now; longer ones would need a rate.',
  'Captures run every 15 minutes in the regular session and expirations are captured a few seconds apart.'];
module.exports = { KEY, FILE, MAX_HISTORY, read, measure, impliedVol, price, normal, closeOf, units, warnings };
