'use strict';
// #495: a small watchlist for names the 100-symbol overview does not carry.
// Its own schema, version and file: market-overview-100-v1 is not read or changed.
// Built by market_data/theme_watchlist/fetcher.py; missing until that is published.
const { DataError } = require('./source');
const { judge } = require('./feed_health');
const { eastern } = require('./overview');

const KEY = 'theme-watchlist/v1/latest.json', SCHEMA = 'theme-watchlist-v1', MAX_SYMBOLS = 20, LATE_AFTER = 2400, CLOCK_TOLERANCE = 30000;
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const text = (v, max = 120) => typeof v === 'string' && v.length > 0 && v.length <= max;
const positive = v => Number.isFinite(v) && v > 0, optional = (v, ok) => v === null || ok(v);
const day = v => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) && new Date(v).toISOString().slice(0, 10) === v;
const instant = v => typeof v === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v));
const exchangeDay = ms => { const t = eastern(ms); return `${t.year}-${String(t.month).padStart(2, '0')}-${String(t.day).padStart(2, '0')}`; };
const close = (a, b) => Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b));
// The only sources the selector may name, each with the one basis it can have.
const SOURCES = Object.freeze({ nasdaq: 'nasdaq_last_sale', yahoo_finance: 'yahoo_regular_market_price' });
function check(ok, message) { if (!ok) throw new DataError('incompatible_schema', message, KEY); }

// `latest` is when the file was made: nothing in it can be newer than that.
const reference = (d, latest) => object(d) && text(d.basis) && day(d.session) && d.session <= exchangeDay(latest) && positive(d.price) && optional(d.high_52w, positive) && optional(d.from_high_52w_pct, Number.isFinite) &&
  [5, 20].every(n => d[`change_${n}d_pct`] === null ? d[`change_${n}d_from`] === null : Number.isFinite(d[`change_${n}d_pct`]) && day(d[`change_${n}d_from`]) && d[`change_${n}d_from`] < d.session) &&
  (d.average_volume_20d === null || positive(d.average_volume_20d) && day(d.average_volume_from) && day(d.average_volume_to) && d.average_volume_to < d.session);
const pace = (v, latest) => object(v) && text(v.basis) && day(v.session) && instant(v.through) && Date.parse(v.through) <= latest && exchangeDay(Date.parse(v.through)) === v.session && Number.isInteger(v.minutes) && v.minutes > 0 && v.minutes < 390 && v.volume >= 0 && v.typical_volume >= 0 &&
  (v.typical_volume === 0 ? v.ratio === null : Number.isFinite(v.ratio) && close(v.ratio, v.volume / v.typical_volume)) &&
  Array.isArray(v.typical_sessions) && v.typical_sessions.length >= 3 && v.typical_sessions.every(s => day(s) && s < v.session);
// A price needs a source the selector may name, that source's own basis, and times in the
// order they happen: observed, received, then written to the file.
const priced = (r, latest) => positive(r.price) && typeof r.price_source === 'string' && Object.hasOwn(SOURCES, r.price_source) && r.price_basis === SOURCES[r.price_source] &&
  instant(r.observed_at) && instant(r.received_at) && Date.parse(r.observed_at) <= Date.parse(r.received_at) && Date.parse(r.received_at) <= latest;
// The previous close is separate evidence: it must be from before the day the price was observed.
const previous = r => positive(r.previous_close) && day(r.previous_close_date) && r.previous_close_date < exchangeDay(Date.parse(r.observed_at)) && close(r.change_pct, (r.price / r.previous_close - 1) * 100);

function validate(p) {
  check(object(p) && p.schema === SCHEMA && Number.isInteger(p.revision) && p.revision >= 1 && instant(p.generated_at) && Array.isArray(p.themes) && Array.isArray(p.rows), 'Unsupported theme watchlist.');
  check(p.rows.length >= 1 && p.rows.length <= MAX_SYMBOLS, `A theme watchlist holds 1 to ${MAX_SYMBOLS} symbols.`);
  const themes = new Set(p.themes.map(t => { check(object(t) && text(t.id, 40) && text(t.label), 'Unsupported watchlist theme.'); return t.id; }));
  check(themes.size === p.themes.length && new Set(p.rows.map(r => r?.symbol)).size === p.rows.length, 'Watchlist symbols and themes must be unique.');
  for (const r of p.rows) check(object(r) && /^[A-Z][A-Z.]{0,5}$/.test(r.symbol) && themes.has(r.theme) && Array.isArray(r.reasons) && r.reasons.every(x => text(x, 80)), 'Unsupported watchlist row.');
  return p;
}

// A part of a row that does not add up is withheld with a reason; the rest of the row stays.
function row(r, latest, verdictFor) {
  const reasons = [...r.reasons], keep = (value, ok, name) => { if (value === null || value === undefined) return null; if (ok(value, latest)) return value; reasons.push(`${name}_failed_validation`); return null; };
  const claimed = r.price !== null || r.status === 'available', good = priced(r, latest) && r.status === 'available';
  if (claimed && !good) reasons.push('price_failed_validation');
  if (!good && !reasons.length) reasons.push('price_unavailable');
  const against = good && [r.previous_close, r.previous_close_date, r.change_pct].some(v => v !== null && v !== undefined), compared = against && previous(r);
  if (against && !compared) reasons.push('previous_close_failed_validation');
  const observed = good ? r.observed_at : null;
  return { symbol: r.symbol, name: text(r.name) ? r.name : null, theme: r.theme, status: good ? 'available' : 'unavailable', price: good ? r.price : null, price_source: good ? r.price_source : 'unavailable', price_basis: good ? r.price_basis : 'none',
    observed_at: observed, received_at: good ? r.received_at : null, freshness: verdictFor(observed).status, change_pct: compared ? r.change_pct : null, previous_close: compared ? r.previous_close : null, previous_close_date: compared ? r.previous_close_date : null,
    daily_reference: keep(r.daily_reference, reference, 'daily_reference'), volume_pace: keep(r.volume_pace, pace, 'volume_pace'), reasons };
}

async function read(q, now, { symbols = null, theme = null } = {}) {
  const p = validate(await q.json(KEY)), latest = Math.min(Date.parse(p.generated_at), now + CLOCK_TOLERANCE);
  if (theme !== null && !p.themes.some(t => t.id === theme)) throw new DataError('invalid_filter', `theme must be one of ${p.themes.map(t => t.id).join(', ')}.`);
  const verdictFor = at => { const v = judge({ at, lateAfter: LATE_AFTER, window: 'regular' }, now); return { ...v, status: { ok: 'fresh', late: 'stale' }[v.status] ?? v.status }; };
  const rows = p.rows.filter(r => (!symbols || symbols.includes(r.symbol)) && (theme === null || r.theme === theme)).map(r => row(r, latest, verdictFor));
  // The oldest price decides, so one stuck symbol cannot hide behind the others.
  const oldest = rows.map(r => r.observed_at).filter(Boolean).sort((a, b) => Date.parse(a) - Date.parse(b))[0] ?? null, verdict = verdictFor(oldest);
  return { rows, status: !rows.length ? 'empty' : rows.some(r => r.status !== 'available' || r.reasons.some(x => x.endsWith('_failed_validation'))) || ['stale', 'unknown'].includes(verdict.status) ? 'partial' : 'available',
    actual: { schema: p.schema, revision: p.revision, generated_at: p.generated_at, themes: p.themes.map(t => ({ id: t.id, label: t.label, symbols: p.rows.filter(r => r.theme === t.id).map(r => r.symbol) })) },
    freshness: { status: verdict.status, reasons: verdict.reasons, observed_at: oldest, age_seconds: verdict.age, stale_after_seconds: LATE_AFTER, basis: 'oldest price observation among the returned rows' },
    coverage: { symbols_in_watchlist: p.rows.length, max_symbols: MAX_SYMBOLS, returned: rows.length, priced: rows.filter(r => r.price !== null).length, with_previous_close: rows.filter(r => r.previous_close !== null).length, with_daily_reference: rows.filter(r => r.daily_reference).length, with_volume_pace: rows.filter(r => r.volume_pace).length },
    unmatched_symbols: symbols ? symbols.filter(s => !p.rows.some(r => r.symbol === s)).map(symbol => ({ symbol, status: 'not_in_watchlist' })) : [] };
}

const units = { price: 'USD/share', previous_close: 'USD/share', change_pct: 'percentage points against previous_close', 'daily_reference.*_pct': 'percentage points', 'daily_reference.average_volume_20d': 'shares per session', 'volume_pace.volume': 'shares', 'volume_pace.ratio': 'multiple of typical_volume over the same minutes (1 = usual)' };
const warnings = ['Prices are regular-session prices from the named source with the time they were observed. Outside the regular session the last of them is kept, not updated.',
  'previous_close and daily_reference come from Yahoo daily bars: split-adjusted, not dividend-adjusted.',
  'volume_pace needs every minute of the day so far. A stock with a minute that had no trade has no pace, and early-close days are left out of the usual volume.',
  'The watchlist is fixed and versioned. A symbol outside it is reported as not_in_watchlist; it is never looked up on request.'];
module.exports = { KEY, SCHEMA, MAX_SYMBOLS, validate, read, units, warnings };
