'use strict';
// #493: at-the-money and 25-delta implied volatility per published QQQ
// expiration, from the collector's chain files (raw/weekly/).
//
// Volatility is derived here from two-sided quotes instead of copied from the
// feed's IV column. The feed prices options with a zero interest rate: on
// 2026-12-29 its call IV sat 1.5 to 1.9 points above its put IV at the same
// strike, as large as the skew itself and growing with time to expiry. It also
// carries no timestamp. Using the forward price implied by put-call parity
// removes the gap, and quotes carry receipt times.
const { DataError } = require('./source');
const { judge } = require('./feed_health');
const { tradingDayList, closeMinute } = require('./overview');

const KEY = 'manifest.json';
const FILE = /^raw\/weekly\/(\d{8})\/qqq_chain_(\d{8})_(\d{12})\.csv$/;
const MAX_EXPIRATIONS = 8, MAX_HISTORY = 8, LATE_AFTER = 2400;
// The one- and three-month expirations are captured hourly, everything closer every 15 minutes.
const HOURLY_BEYOND_DAYS = 14, HOURLY_LATE_AFTER = 5400;
const daysBetween = (from, to) => Math.round((Date.parse(to) - Date.parse(from)) / 86400000);
const captureCadence = (day, expiration) => daysBetween(day, expiration) > HOURLY_BEYOND_DAYS ? 3600 : 900;
const lateAfter = (today, expiration) => daysBetween(today, expiration) > HOURLY_BEYOND_DAYS ? HOURLY_LATE_AFTER : LATE_AFTER;
// Every quote used is judged against its own file's capture time. In 127 files from
// Sep 9 to Dec 29 2026 the oldest of 16,225 two-sided quotes was 68 seconds old at
// capture, and none within 5% of spot was older than 11, so two minutes is a fault.
const MAX_QUOTE_AGE_MS = 120000, CLOCK_TOLERANCE_MS = 5000;
const PARITY_STRIKES = 5, MIN_PARITY = 3, MIN_VOL = 0.005, MAX_VOL = 5;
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

// A New York wall-clock time as a UTC instant.
const newYork = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hour: 'numeric', hourCycle: 'h23' });
function fromNewYork(date, time) {
  for (const offset of [4, 5]) {
    const ms = Date.parse(`${date}T${time}Z`) + offset * 3600000;
    if (Number(newYork.format(ms)) === Number(time.slice(0, 2))) return ms;
  }
  return NaN;
}
// QQQ options expire at the close of their expiration day: 16:00 ET, or 13:00 on a verified
// early close. NaN when the calendar does not know that day's close.
function closeOf(expiration) {
  const minute = closeMinute(expiration);
  return minute === null ? NaN : fromNewYork(expiration, `${Math.floor(minute / 60)}:00:00`);
}
// Chain files are named with the New York time of their capture.
const captureOf = (day, t) => fromNewYork(day, `${t.slice(0, 2)}:${t.slice(2, 4)}:${t.slice(4, 6)}.${t.slice(6, 9)}`);

function quotes(rows, expiration, key, captured, timeFields = ['BidReceivedAt','AskReceivedAt']) {
  const strikes = new Map(); let count = 0, stale = 0, spot = null;
  for (const r of rows) {
    check(r.Expiration === expiration && ['call', 'put'].includes(r.Type) && Number(r.Strike) > 0 && /^QQQ\d{6}[CP]\d{8}$/.test(r.OptionSymbol ?? ''), 'Unsupported QQQ chain file.', key);
    spot ??= Number(r.UnderlyingPrice) || null;
    const bid = Number(r.Bid), ask = Number(r.Ask), times = timeFields.map(field => Date.parse(r[field]));
    // Weekly CSV uses receipts. Same-day JSON requires provider times: a one-sided or undated row is
    // never priced from its last trade.
    if (r.Bid === null || r.Ask === null || !(bid > 0) || !(ask >= bid) || !times.every(Number.isFinite)) continue;
    // The older side dates the quote, so one fresh side cannot vouch for the other.
    const at = Math.min(...times), strike = Number(r.Strike), fresh = captured - at <= MAX_QUOTE_AGE_MS && Math.max(...times) <= captured + CLOCK_TOLERANCE_MS;
    if (!strikes.has(strike)) strikes.set(strike, { strike });
    strikes.get(strike)[r.Type] = { bid, ask, mid: (bid + ask) / 2, at, times, fresh, symbol: r.OptionSymbol };
    count++; if (!fresh) stale++;
  }
  return { strikes: [...strikes.values()].sort((a, b) => a.strike - b.strike), count, stale, spot };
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

// A level comes from current quotes only. When a stale quote sits at or inside the
// bracket the level is withheld: skipping to a wider pair of strikes would hide it.
function level(points, stale, target, field, name) {
  const value = bracket(points.filter(p => p.fresh), target, field);
  if (value && !stale.some(strike => strike > value.between[0] && strike < value.between[1])) return { value, reasons: [] };
  return { value: null, reasons: [value || bracket(points, target, field) ? `${name}_quotes_stale` : `${name}_not_bracketed`] };
}

// Years left and the forward price implied by put-call parity near spot, or the reason there is none.
function parityOf({ strikes, count, spot }, expiration, captured) {
  if (!count || spot === null) return { reason: 'no_two_sided_quotes' };
  const years = (closeOf(expiration) - captured) / YEAR_MS;
  if (!Number.isFinite(years)) return { reason: 'expiration_cutoff_unverified' };
  if (!(years > 0)) return { reason: 'expired_at_capture' };
  const paired = strikes.filter(s => s.call && s.put).sort((a, b) => Math.abs(a.strike - spot) - Math.abs(b.strike - spot)).slice(0, PARITY_STRIKES);
  if (paired.length < MIN_PARITY) return { reason: 'too_few_paired_quotes_near_spot' };
  const parity = paired.filter(s => s.call.fresh && s.put.fresh);
  if (parity.length < MIN_PARITY) return { reason: 'quotes_near_spot_stale' };
  return { reason: null, years, parity, forward: median(parity.map(s => s.strike + s.call.mid - s.put.mid)) };
}

function measure(rows, expiration, key, captured) {
  const chain = quotes(rows, expiration, key, captured), { strikes, count, stale, spot } = chain;
  const base = { status: 'unavailable', reasons: [], captured_at: Number.isFinite(captured) ? new Date(captured).toISOString() : null, oldest_input_at: null, two_sided_quotes: count, stale_quotes: stale,
    spot, forward: null, days_to_expiry: null, atm_iv: null, put_25_delta: null, call_25_delta: null, skew_25_delta: null, source_locator: key };
  // Captures from before receipt times were added cannot be dated, so they are not used.
  if (rows.length && !Object.hasOwn(rows[0], 'BidReceivedAt')) return { ...base, reasons: ['quote_times_not_recorded'] };
  check(Number.isFinite(captured), 'Unsupported chain capture time.', key);
  const { reason, years, parity, forward } = parityOf(chain, expiration, captured);
  if (reason) return { ...base, reasons: [reason] };
  // Out-of-the-money side only: tighter quotes and negligible early exercise.
  const points = [], staleStrikes = [];
  for (const s of strikes) {
    const type = s.strike > forward ? 'call' : 'put', quote = s[type];
    if (quote && !quote.fresh) staleStrikes.push(s.strike);
    const iv = quote && impliedVol(quote.mid, forward, s.strike, years, type);
    if (iv) points.push({ strike: s.strike, type, iv, at: quote.at, fresh: quote.fresh, delta: normal(d1(forward, s.strike, iv, years)) - (type === 'put' ? 1 : 0) });
  }
  const levels = [level(points, staleStrikes, forward, 'strike', 'atm'), level(points.filter(p => p.type === 'put'), staleStrikes, -0.25, 'delta', 'put_25_delta'),
    level(points.filter(p => p.type === 'call'), staleStrikes, 0.25, 'delta', 'call_25_delta')];
  const [atm, put, call] = levels.map(l => l.value), reasons = levels.flatMap(l => l.reasons);
  if (reasons.length === 3) return { ...base, reasons };
  const inputs = [...parity.flatMap(s => [s.call.at, s.put.at]), ...[atm, put, call].filter(Boolean).map(l => Date.parse(l.oldest_quote_at))];
  return { ...base, status: reasons.length ? 'partial' : 'ok', reasons, oldest_input_at: new Date(Math.min(...inputs)).toISOString(), forward: round(forward, 4), days_to_expiry: round(years * 365, 3),
    atm_iv: atm, put_25_delta: put, call_25_delta: call, skew_25_delta: put && call ? round(put.iv - call.iv) : null };
}

function files(manifest) {
  check(object(manifest) && object(manifest.weekly_expirations), 'Unsupported chain manifest.', KEY);
  const out = {};
  for (const [expiration, keys] of Object.entries(manifest.weekly_expirations)) {
    check(/^\d{4}-\d{2}-\d{2}$/.test(expiration) && Array.isArray(keys) && keys.length <= 2000, 'Unsupported chain manifest.', KEY);
    out[expiration] = keys.map(key => { const m = FILE.exec(key); check(m && dashed(m[1]) === expiration, 'Unsupported chain file name.', KEY); return { key, day: dashed(m[2]), time: m[3], captured: captureOf(dashed(m[2]), m[3]) }; })
      .sort((a, b) => a.day.localeCompare(b.day) || a.time.localeCompare(b.time));
  }
  return out;
}

// Expirations after today, split into those still being captured and those that left the
// collection. A one-month contract is replaced as it ages, but its old files stay in the
// manifest until it expires: they are history, not a feed that has fallen behind.
// Anything within five sessions is always collected, so there a gap is a real delay.
const COLLECTED_SESSIONS = 5, REPLACEMENT_DAYS = 21;
const sessionsBetween = (from, to) => tradingDayList.filter(d => d > from && d <= to).length;
function collected(byExpiration, today) {
  const ahead = Object.keys(byExpiration).filter(e => e > today && byExpiration[e].length).sort(), last = e => byExpiration[e].at(-1).day;
  const newest = ahead.map(last).sort().at(-1), far = e => daysBetween(newest, e) > HOURLY_BEYOND_DAYS;
  const left = e => {
    const behind = sessionsBetween(last(e), newest);
    if (!behind || sessionsBetween(newest, e) <= COLLECTED_SESSIONS) return false;
    return behind > 1 || far(e) && ahead.some(o => o !== e && far(o) && last(o) === newest && Math.abs(daysBetween(e, o)) <= REPLACEMENT_DAYS);
  };
  return { live: ahead.filter(e => !left(e)), dormant: ahead.filter(left) };
}
const tenorOf = (live, today, [, min, max]) => live.find(e => daysBetween(today, e) >= min && daysBetween(today, e) <= max) ?? null;

function verdictFor(at, limit, now) {
  const v = judge({ at, lateAfter: limit, window: 'regular' }, now);
  return { ...v, status: { ok: 'fresh', late: 'stale' }[v.status] ?? v.status };
}

// Capture cadence belongs to the file's trade date. The existing query-time
// late threshold can differ as an expiration moves into the near window.
function timing(result, now, cadence, limit, basis) {
  const capture = Date.parse(result.captured_at);
  const verdict = verdictFor(result.oldest_input_at, limit, now);
  return {
    capture_cadence_seconds: cadence,
    capture_age_seconds: capture <= now ? (now - capture) / 1000 : null,
    time_basis: result.oldest_input_at ? basis : null,
    age_seconds: verdict.age, stale_after_seconds: limit,
    freshness: verdict.status
  };
}

async function read(q, now, today, csv, { expiration = null, history_days = null } = {}) {
  const byExpiration = files(await q.json(KEY));
  // The same-day expiration has its own minute file (market_context).
  const { live, dormant } = collected(byExpiration, today);
  // The furthest tenors are kept even when many nearer expirations are published.
  const tenors = new Set(TENORS.map(t => tenorOf(live, today, t)).filter(Boolean)), nearest = live.filter(e => !tenors.has(e)).slice(0, MAX_EXPIRATIONS - tenors.size);
  const wanted = expiration ? [...live, ...dormant].filter(e => e === expiration) : live.filter(e => tenors.has(e) || nearest.includes(e));
  const jobs = [];
  if (history_days) {
    const days = new Map(); for (const f of byExpiration[expiration] ?? []) days.set(f.day, f); // last capture of each day
    for (const f of [...days.values()].slice(-history_days)) jobs.push([expiration, f]);
  } else for (const e of wanted) jobs.push([e, byExpiration[e].at(-1)]);
  // Judged on the oldest quote behind the row's own numbers, never on the newest
  // receipt in the file. A row without numbers has nothing to call fresh.
  const rows = [];
  for (const [e, f] of jobs) {
    const result = measure(csv(await q.get(f.key)), e, f.key, f.captured);
    const clock = timing(result, now, captureCadence(f.day, e), lateAfter(today, e), 'collector_receipt');
    if (history_days) clock.freshness = 'historical';
    rows.push({ expiration: e, trade_date: f.day, view: history_days ? 'historical' : 'latest', ...clock, ...result });
  }
  // Latest view: the expiration that is furthest behind decides. History: only the
  // newest day can be current; earlier days are records, whatever today's feed does.
  // How far behind is relative to each expiration's own cadence.
  const dated = rows.filter(r => r.oldest_input_at), behind = r => (now - Date.parse(r.oldest_input_at)) / lateAfter(today, r.expiration);
  const decisive = history_days ? rows.at(-1) : dated.sort((a, b) => behind(b) - behind(a))[0];
  const observed = decisive?.oldest_input_at ?? null, limit = decisive ? lateAfter(today, decisive.expiration) : LATE_AFTER;
  const verdict = verdictFor(observed, limit, now);
  const daysOut = e => daysBetween(today, e);
  const missing = TENORS.filter(t => tenorOf(live, today, t) === null).map(([tenor]) => ({ tenor, reason: 'not_collected' }));
  return { rows, status: !rows.length ? 'empty' : missing.length || rows.some(r => r.status !== 'ok') || ['stale', 'unknown'].includes(verdict.status) ? 'partial' : 'available',
    actual: { underlying: 'QQQ', newest_capture_at: rows.map(r => r.captured_at).filter(Boolean).sort().at(-1) ?? null, view: history_days ? 'daily_history' : 'latest' },
    freshness: { status: history_days && verdict.status === 'fresh' ? 'historical' : verdict.status, reasons: verdict.reasons, observed_at: observed, age_seconds: verdict.age, stale_after_seconds: limit,
      basis: history_days ? 'oldest receipt used on the newest returned day only. All rows are historical.' : 'oldest receipt in the row furthest behind relative to its threshold',
      time_basis: observed ? 'collector_receipt' : null, capture_cadence_seconds: decisive?.capture_cadence_seconds ?? null },
    coverage: { requested_expiration: expiration && !rows.length ? 'not_published' : expiration, expirations_available: live, no_longer_collected: dormant, furthest_days: live.length ? daysOut(live.at(-1)) : null, missing_tenors: missing } };
}
const units = { '*.iv': 'annualized volatility as a fraction (0.16 = 16%)', skew_25_delta: 'put 25-delta IV minus call 25-delta IV, as a fraction', forward: 'USD/share', spot: 'USD/share', oldest_input_at: 'receipt time of the oldest quote behind this row', stale_quotes: 'two-sided quotes more than 120 seconds old at capture; never used', days_to_expiry: 'calendar days from the capture to the 16:00 ET close' };
const warnings = ['Volatility is computed from quote midpoints with the forward price implied by put-call parity, not copied from the feed. The feed assumes a zero interest rate, which lifts its call IV and lowers its put IV.',
  'Values between listed strikes are linear interpolations; between names the strikes used. A level that is not bracketed is null, never extrapolated.',
  'Quotes are checked one by one against the capture time of their file. A level that needs a stale quote is null with a *_stale reason instead of falling back to wider strikes.',
  'Black-76 with calendar time and no discounting or early exercise. At one month that lowers IV by about 0.4% of its value at a 5% rate, at three months by about 1.2% (0.2 points on 20%).',
  'Latest excludes same-day. CSV captures run every 15 minutes in the regular session, hourly beyond 14 days. Fresh refers to the receipt threshold, never proof of live provider quotes. History ages refer to the original receipts.'];
module.exports = { KEY, FILE, MAX_HISTORY, TENORS, YEAR_MS, files, collected, tenorOf, daysBetween, sessionsBetween, lateAfter, captureCadence, verdictFor, timing, quotes, parityOf, d1, read, measure, impliedVol, price, normal, closeOf, captureOf, units, warnings };
