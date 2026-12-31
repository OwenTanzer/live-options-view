'use strict';
// #494, #495: is volume running above or below its usual pace?
//
// QQQ and SPY come from two files the main collector already publishes: its
// 5-minute cumulative volume baselines and the immutable per-minute records of
// its chain stream. The ETFs come from a separate staged file built by
// market_data/nasdaq_collector/etf_volume.py; until that is published they are
// reported missing. Nothing is estimated: a window with a missing reading is null.
const { DataError, LIMITS } = require('./source');
const { eastern, tradingDayList, EARLY_CLOSES } = require('./overview');
const { judge } = require('./feed_health');

const CHAINS = Object.freeze({
  QQQ: Object.freeze({ latest: 'intraday/latest.json', baseline: 'baselines/qqq_rvol_buckets.json' }),
  SPY: Object.freeze({ latest: 'intraday/spy/latest.json', baseline: 'baselines/spy_rvol_buckets.json' }),
});
const ETF_KEY = 'etf-volume/v1/latest.json';
const ETFS = Object.freeze(['SMH', 'HYG', 'LQD', 'IEF', 'TLT', 'IWM', 'RSP', 'KRE', 'XLV']);
const SYMBOLS = Object.freeze([...Object.keys(CHAINS), ...ETFS]);
const WINDOWS = Object.freeze([15, 30, 60]);
const OPEN = 570, CLOSE = 960, EARLY_CLOSE = 780, BUCKET = 5, LATE_AFTER = 720, ETF_LATE_AFTER = 7200;
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const count = v => Number.isSafeInteger(v) && v >= 0;
const real = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;
const pad = n => String(n).padStart(2, '0');
const clock = minutes => `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
const dayOf = ms => { const t = eastern(ms); return `${t.year}-${pad(t.month)}-${pad(t.day)}`; };
const minuteOf = ms => { const t = eastern(ms); return t.hour * 60 + t.minute; };
const round = (v, places) => v === null ? null : Number(v.toFixed(places));
const key = (symbol, sequence) => `publications/v1/collector-chain/${symbol}/entries/${String(sequence).padStart(12, '0')}.json`;
function check(ok, message, locator) { if (!ok) throw new DataError('incompatible_schema', message, locator); }

function baselineOf(p, symbol, locator) {
  check(object(p) && p.symbol === symbol && p.bucket_minutes === BUCKET && Number.isInteger(p.min_days_required) && p.min_days_required >= 1 && object(p.buckets) && (p.updated_through === null || real(p.updated_through)), 'Unsupported volume baseline.', locator);
  const byBucket = new Map();
  for (const [bucket, value] of Object.entries(p.buckets)) {
    check(/^([01]\d|2[0-3]):[0-5][05]$/.test(bucket) && object(value) && Array.isArray(value.samples) && value.samples.length <= 60, 'Unsupported volume baseline.', locator);
    const days = new Map();
    for (const s of value.samples) { check(object(s) && real(s.date) && count(s.cum_volume) && !days.has(s.date), 'Unsupported volume baseline.', locator); days.set(s.date, s.cum_volume); }
    byBucket.set(bucket, days);
  }
  return { byBucket, required: p.min_days_required, updated_through: p.updated_through };
}

// Each baseline value is the last reading of its 5-minute bucket, taken at minute 4 or 9.
// Readings of the current day are therefore taken at the same minutes.
const bucketOf = minute => clock(minute - minute % BUCKET);

// Volume between two readings of every earlier session, or the reason a session is left out.
function typical(baseline, session, from, through) {
  const end = baseline.byBucket.get(bucketOf(through)) ?? new Map(), start = from === null ? null : baseline.byBucket.get(bucketOf(from)) ?? new Map();
  const known = [...new Set([...baseline.byBucket.values()].flatMap(days => [...days.keys()]))].filter(d => d < session).sort();
  // Exchange sessions since the oldest one kept, so a day nobody recorded is named too.
  const oldest = [...end.keys()].filter(d => d < session).sort()[0];
  const days = oldest ? [...new Set([...known.filter(d => d >= oldest), ...tradingDayList.filter(d => d >= oldest && d < session)])].sort() : [];
  const used = [], excluded = [];
  for (const day of days) {
    const high = end.get(day), low = start === null ? 0 : start.get(day);
    const reason = !tradingDayList.includes(day) ? 'not_an_exchange_session' : EARLY_CLOSES.includes(day) ? 'shortened_session'
      : high === undefined || low === undefined ? 'readings_missing' : high < low ? 'cumulative_volume_decreased' : null;
    if (reason) excluded.push({ date: day, reason }); else used.push({ date: day, volume: high - low });
  }
  return { used, excluded };
}

function measure(name, minutes, volume, from, through, baseline, session, reasons = []) {
  const { used, excluded } = typical(baseline, session, from, through), why = [...reasons];
  const enough = used.length >= baseline.required, mean = enough ? used.reduce((a, b) => a + b.volume, 0) / used.length : null;
  if (!enough) why.push('fewer_baseline_sessions_than_required');
  if (volume === null && !reasons.length) why.push('reading_missing');
  if (mean === 0) why.push('baseline_volume_is_zero');
  return { window: name, minutes, from: from === null ? null : clock(from + 1), through: clock(through + 1), volume, typical_volume: round(mean, 1),
    ratio: volume === null || !mean ? null : round(volume / mean, 4), baseline_dates: used.map(d => d.date), excluded_dates: excluded, reasons: why };
}

// Finds the record of an exact minute. The stream normally advances once a minute, so
// the distance in minutes is the distance in records; one correction absorbs a gap.
function finder(q, symbol, latest, session, budget) {
  let missed = 0;
  return async minute => {
    let sequence = latest.sequence - (latest.minute - minute) + missed;
    for (let attempt = 0; attempt < 2; attempt++) {
      // One request is always kept back for the record's payload.
      if (budget.left < 2) return { volume: null, reason: 'request_limit_reached' };
      if (sequence < 1 || sequence > latest.sequence) return { volume: null, reason: 'reading_missing' };
      const locator = key(symbol, sequence); budget.left--;
      const { value: entry, error } = await q.optionalJson(locator);
      if (error?.code === 'missing_artifact') return { volume: null, reason: 'reading_missing' };
      if (error) throw new DataError(error.code, error.message, locator);
      const first = object(entry) && Array.isArray(entry.records) ? entry.records[0] : null, at = Date.parse(first?.eventAt);
      check(object(entry) && entry.schema === 'one-clock.publication.v1' && entry.stream === `collector-chain/${symbol}` && entry.sequence === sequence && Number.isFinite(at) && Array.isArray(entry.evidence), 'Unsupported collector record.', locator);
      const distance = dayOf(at) === session ? minute - minuteOf(at) : null;
      if (distance === 0) return payload(q, symbol, entry, at, session, budget, locator);
      if (distance === null || attempt) return { volume: null, reason: 'reading_missing' };
      sequence += distance; missed += distance;
    }
  };
}
async function payload(q, symbol, entry, at, session, budget, locator) {
  const proof = entry.evidence.find(e => e?.schema === 'collector.snapshot.payload.v1');
  check(object(proof) && /^[0-9a-f]{64}$/.test(proof.sha256) && proof.key === `publications/v1/collector-chain/${symbol}/blobs/${proof.sha256}`, 'Unsupported collector record.', locator);
  budget.left--;
  const p = await q.json(proof.key), read = q.evidence.at(-1);
  check(read.retrieved_sha256 === proof.sha256, 'A collector record does not match its published checksum.', proof.key);
  read.checksum_verification = 'matches_publication_record';
  check(object(p) && p.symbol === symbol && p.date === session && Math.abs(Date.parse(p.timestamp) - at) < 1000 && object(p.underlying_market), 'Unsupported collector snapshot.', proof.key);
  // The record's own time, seconds included: capture times drift within the minute.
  const volume = p.underlying_market.session_volume;
  return count(volume) ? { volume, reason: null, at: Date.parse(p.timestamp) } : { volume: null, reason: 'volume_not_published' };
}

async function chain(q, now, symbol) {
  const { latest: latestKey, baseline: baselineKey } = CHAINS[symbol];
  const p = await q.json(latestKey), at = Date.parse(p?.timestamp);
  check(object(p) && (p.symbol ?? 'QQQ') === symbol && real(p.date) && Number.isFinite(at) && dayOf(at) === p.date && object(p.underlying_market), 'Unsupported snapshot contract.', latestKey);
  const baseline = baselineOf(await q.json(baselineKey), symbol, baselineKey), session = p.date, shortened = EARLY_CLOSES.includes(session);
  const last = (shortened ? EARLY_CLOSE : CLOSE) - 1, newest = Math.min(minuteOf(at), last), anchor = newest - (newest + 1) % BUCKET;
  const link = p.one_clock_publication, notes = shortened ? ['current_session_shortened'] : [], budget = { left: LIMITS.requests - 2 };
  const readings = new Map();
  if (count(p.underlying_market.session_volume)) readings.set(minuteOf(at), { volume: p.underlying_market.session_volume, reason: null, at });
  if (object(link) && link.stream === `collector-chain/${symbol}` && count(link.sequence)) {
    const find = finder(q, symbol, { sequence: link.sequence, minute: minuteOf(at) }, session, budget);
    for (const minute of [anchor, ...WINDOWS.map(w => anchor - w).filter(m => m >= OPEN - 1)]) if (!readings.has(minute)) readings.set(minute, await find(minute));
  }
  const reading = minute => readings.get(minute) ?? { volume: null, reason: 'per_minute_records_not_published' };
  const end = reading(anchor), rows = [];
  for (const w of WINDOWS) {
    const from = anchor - w, early = from < OPEN - 1, start = early ? null : reading(from);
    const missing = early ? 'window_starts_before_the_open' : end.reason ?? start.reason;
    const volume = missing ? null : end.volume - start.volume;
    rows.push(measure(`${w}m`, w, volume < 0 ? null : volume, from, anchor, baseline, session, [...notes, ...(missing ? [missing] : volume < 0 ? ['cumulative_volume_decreased'] : [])]));
  }
  rows.push(measure('session_to_date', null, end.volume, null, anchor, baseline, session, [...notes, ...(end.reason ? [end.reason] : [])]));
  // Only a reading that was retrieved has a time. Without one the age is unknown, however new the snapshot is.
  const observed = end.reason ? null : new Date(end.at).toISOString(), verdict = judge({ at: observed, lateAfter: LATE_AFTER, window: 'regular' }, now);
  const status = { ok: 'fresh', late: 'stale' }[verdict.status] ?? verdict.status;
  return { rows, status: rows.every(r => r.ratio === null) ? 'partial' : rows.some(r => r.ratio === null) || shortened || ['stale', 'unknown'].includes(status) ? 'partial' : 'available',
    actual: { symbol, session, session_shortened: shortened, measured_through: clock(anchor + 1), snapshot_at: p.timestamp, baseline_updated_through: baseline.updated_through, sessions_required: baseline.required },
    freshness: { status, reasons: verdict.reasons, observed_at: observed, age_seconds: verdict.age, stale_after_seconds: LATE_AFTER, basis: 'newest reading that lines up with the 5-minute baseline' },
    coverage: { windows: rows.length, windows_with_ratio: rows.filter(r => r.ratio !== null).length } };
}

const positive = v => v === null || Number.isFinite(v) && v > 0;
// The multi-day and pace fields #504 adds to each stock row. Files from before it have
// neither, and a stock without enough history has null; both stay as published. A field that
// does not add up is withheld by itself: these extras must never take the prices down with them.
function invalidVolumeFields(r) {
  const bad = [], valid = (ok, field) => { if (!ok) bad.push(field); };
  const number = v => v === null || Number.isFinite(v), text = v => typeof v === 'string' && v.length > 0 && v.length <= 200;
  const d = r.daily_reference, v = r.volume_pace;
  if (d !== undefined && d !== null) valid(object(d) && text(d.basis) && real(d.session) && Number.isFinite(d.price) && d.price > 0 &&
    [5, 20].every(n => number(d[`change_${n}d_pct`]) && (d[`change_${n}d_pct`] === null ? d[`change_${n}d_from`] === null : real(d[`change_${n}d_from`]) && d[`change_${n}d_from`] < d.session)) &&
    positive(d.high_52w) && number(d.from_high_52w_pct) && positive(d.average_volume_20d) &&
    (d.average_volume_20d === null || real(d.average_volume_from) && real(d.average_volume_to) && d.average_volume_from <= d.average_volume_to && d.average_volume_to < d.session), 'daily_reference');
  if (v !== undefined && v !== null) valid(object(v) && text(v.basis) && real(v.session) && Number.isFinite(Date.parse(v.through)) && Number.isInteger(v.minutes) && v.minutes > 0 && v.minutes < 390 &&
    Number.isFinite(v.volume) && v.volume >= 0 && Number.isFinite(v.typical_volume) && v.typical_volume >= 0 &&
    // No division by zero dressed up as a ratio, and no ratio that disagrees with its own inputs.
    (v.typical_volume === 0 ? v.ratio === null : Number.isFinite(v.ratio) && Math.abs(v.ratio - v.volume / v.typical_volume) <= 1e-9 * Math.max(1, v.ratio)) &&
    Array.isArray(v.typical_sessions) && v.typical_sessions.length >= 3 && v.typical_sessions.length <= 30 && v.typical_sessions.every(s => real(s) && s < v.session), 'volume_pace');
  return bad;
}
function stockVolume(stocks) {
  const withheld = [];
  for (const r of stocks) for (const field of invalidVolumeFields(r)) { r[field] = null; withheld.push({ symbol: r.symbol, field }); }
  // Stock minutes come from Yahoo, not the QQQ/SPY stream. Never transfer
  // another symbol's missing days. The artifact lacks individual day totals,
  // so a contaminated average cannot be repaired by removing a date label.
  for (const r of stocks) {
    const v = r.volume_pace;
    if (!v) continue;
    const dates = v.typical_sessions;
    const reason = dates.some(day => EARLY_CLOSES.includes(day)) ? 'shortened_session'
      : new Set(dates).size !== dates.length ? 'duplicate_session'
      : dates.some(day => !tradingDayList.includes(day)) ? 'unverified_exchange_session' : null;
    if (reason) {
      r.volume_pace = null;
      withheld.push({ symbol: r.symbol, field: 'volume_pace', reason, typical_sessions: dates });
    }
  }
  const published = stocks.some(r => Object.hasOwn(r, 'daily_reference') || Object.hasOwn(r, 'volume_pace'));
  return { status: published ? 'published' : 'not_in_this_snapshot', with_daily_reference: stocks.filter(r => r.daily_reference).length, with_volume_pace: stocks.filter(r => r.volume_pace).length, withheld };
}
function etfRow(symbol, r) {
  const dates = v => Array.isArray(v) && v.length <= 30 && v.every(real);
  check(object(r) && Array.isArray(r.reasons) && r.reasons.every(x => typeof x === 'string' && x.length <= 80) && object(r.average) && object(r.pace), `Unsupported ETF volume row for ${symbol}.`, ETF_KEY);
  const { average: a, pace: p } = r;
  check(positive(a.volume) && a.sessions === 20 && dates(a.shortened_dates) && [a.from, a.to].every(d => a.volume === null ? d === null : real(d)), `Unsupported ETF volume average for ${symbol}.`, ETF_KEY);
  check(dates(p.baseline_dates) && Array.isArray(p.excluded_dates) && p.excluded_dates.every(e => object(e) && real(e.date) && typeof e.reason === 'string') &&
    (p.ratio === null || Number.isFinite(p.ratio) && p.ratio >= 0 && Number.isFinite(p.volume) && p.typical_volume > 0 && real(p.session) && Number.isFinite(Date.parse(p.through))), `Unsupported ETF volume pace for ${symbol}.`, ETF_KEY);
  // A missing number always says why.
  check((a.volume !== null && p.ratio !== null) || r.reasons.length > 0, `ETF volume row for ${symbol} is null without a reason.`, ETF_KEY);
  return { symbol, average_volume_20d: a.volume, average_from: a.from, average_to: a.to, average_shortened_dates: a.shortened_dates, session: p.session ?? null, through: p.through ?? null, minutes: p.minutes ?? null,
    volume: p.volume ?? null, typical_volume: p.typical_volume ?? null, ratio: p.ratio, baseline_dates: p.baseline_dates, excluded_dates: p.excluded_dates, observed_at: r.observed_at ?? null, reasons: r.reasons };
}
async function etf(q, now, symbol) {
  const p = await q.json(ETF_KEY);
  check(object(p) && p.schema_version === 1 && p.dataset === 'etf_volume_pace' && p.source === 'yahoo_finance' && Number.isFinite(Date.parse(p.generated_at)) && object(p.symbols) && Object.keys(p.symbols).every(s => ETFS.includes(s)), 'Unsupported ETF volume contract.', ETF_KEY);
  if (!Object.hasOwn(p.symbols, symbol)) return { rows: [], status: 'partial', coverage: { reason: 'symbol_not_in_file' }, freshness: { status: 'unknown' } };
  const row = etfRow(symbol, p.symbols[symbol]), verdict = judge({ at: row.observed_at, lateAfter: ETF_LATE_AFTER, window: 'regular' }, now);
  const status = { ok: 'fresh', late: 'stale' }[verdict.status] ?? verdict.status;
  return { rows: [row], status: row.ratio === null || row.average_volume_20d === null || ['stale', 'unknown'].includes(status) ? 'partial' : 'available',
    actual: { symbol, session: row.session, source: p.source, generated_at: p.generated_at },
    freshness: { status, reasons: verdict.reasons, observed_at: row.observed_at, age_seconds: verdict.age, stale_after_seconds: ETF_LATE_AFTER, basis: 'newest minute bar behind the row' }, coverage: { reasons: row.reasons } };
}
const read = (q, now, symbol) => Object.hasOwn(CHAINS, symbol) ? chain(q, now, symbol) : etf(q, now, symbol);

const units = { volume: 'shares', typical_volume: 'shares, mean of baseline_dates over the same minutes', ratio: 'multiple of typical_volume (1 = usual)', average_volume_20d: 'shares per session', from: 'New York time, start of the window', through: 'New York time, end of the window' };
const warnings = ['A window with a missing reading is null with a reason. It is never zero, shortened or interpolated.',
  'Early-close days are never used as a baseline and are listed in excluded_dates. On an early-close day the ratios still compare against full-length days, so they carry current_session_shortened.',
  'QQQ and SPY session_to_date is the day volume the feed reports, so it includes pre-market trading on both sides. The 15, 30 and 60 minute windows hold regular-session volume only.',
  'QQQ and SPY windows end at minutes that are a multiple of five, up to five minutes before the newest snapshot, because the baselines are recorded that way.',
  'Volume pace describes activity. It does not say who traded or which way price will move.'];
module.exports = { SYMBOLS, ETFS, ETF_KEY, WINDOWS, EARLY_CLOSES, CHAINS, read, stockVolume, units, warnings };
