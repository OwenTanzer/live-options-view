'use strict';
// #492: how the overview instruments moved over the last minutes and hours.
//
// market_overview reports only the newest price of each instrument. This reads
// the bounded history that market_data/overview_history.py builds from the same
// strip. Until that file is published the tool answers "missing"; it never
// rebuilds a history from anything else.
const { DataError } = require('./source');
const { INSTRUMENTS, universe, eastern, closeMinute } = require('./overview');
const { judge, lastOpenedSession } = require('./feed_health');

const KEY = 'intraday/overview_history_v1.json';
const MAX_SYMBOLS = 20, MAX_WINDOW = 600, DEFAULT_WINDOW = 60, DEFAULT_POINTS = 60, MAX_POINTS = 400, POINT_BUDGET = 3000;
const LIVE = 1, PROVIDER_TIME = 2, MIDPOINT = 4, EXTENDED = 8;
const POINT_COLUMNS = ['at', 'price', 'live', 'time_basis', 'price_basis'];
const MINUTE = 60000, OPEN = 570;
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const own = (o, k) => Object.hasOwn(o, k) ? o[k] : undefined;
const iso = ms => new Date(ms).toISOString();
const round = v => Number(v.toFixed(6));
const real = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;
function check(ok, message) { if (!ok) throw new DataError('incompatible_schema', message, KEY); }

function validate(p) {
  check(object(p) && p.schema_version === 1 && p.dataset === 'overview_history' && p.universe_version === universe.universe_version, 'Unsupported overview history contract.');
  check(Number.isInteger(p.cadence_seconds) && p.cadence_seconds >= 60 && p.cadence_seconds <= 300 && Number.isInteger(p.retention_minutes) && p.retention_minutes > 0 && p.retention_minutes <= 1440, 'Unsupported overview history cadence.');
  check(Array.isArray(p.cycles) && p.cycles.length <= 1500 && p.cycles.every((c, i) => Number.isSafeInteger(c) && c > 1e12 && (i === 0 || c > p.cycles[i - 1])), 'Overview history sample times are not increasing.');
  check(object(p.series) && object(p.dated), 'Unsupported overview history contract.');
  for (const [label, s] of Object.entries(p.series)) {
    check(Object.hasOwn(INSTRUMENTS, label) && object(s) && ['c', 'p', 'a', 'f'].every(k => Array.isArray(s[k]) && s[k].length === s.c.length), `Unsupported history for ${label}.`);
    check(s.c.every((c, i) => Number.isInteger(c) && c >= 0 && c < p.cycles.length && (i === 0 || c > s.c[i - 1])) && s.p.every(Number.isFinite) &&
      s.a.every(a => Number.isSafeInteger(a) && a >= 0) && s.f.every(f => Number.isInteger(f) && f >= 0 && f < 16), `Unsupported history for ${label}.`);
    // A live observation without a provider time would be a contradiction.
    check(s.f.every(f => !(f & LIVE) || f & PROVIDER_TIME), `History for ${label} claims a live price without a provider time.`);
  }
  for (const [label, d] of Object.entries(p.dated)) check(Object.hasOwn(INSTRUMENTS, label) && object(d) && Number.isFinite(d.price) && real(d.observation_date), `Unsupported dated value for ${label}.`);
}

// Stored values keep the provider's scale (a yield index times ten, for example).
function scaleOf(inst, source) { return inst.scale ? inst.scale[source] ?? null : 1; }
function observations(series, cycles, scale) {
  return series.c.map((c, i) => ({ at: cycles[c] - series.a[i], price: series.p[i] / scale, flags: series.f[i] })).sort((a, b) => a.at - b.at);
}
const point = o => [iso(o.at), round(o.price), Boolean(o.flags & LIVE), o.flags & PROVIDER_TIME ? 'provider_event' : 'collector_receipt', o.flags & MIDPOINT ? 'bid_ask_midpoint' : 'last_trade'];
const stamp = o => ({ price: round(o.price), at: iso(o.at), time_basis: point(o)[3] });

function change(inst, from, to) {
  const absolute = to.price - from.price, rates = inst.change_unit === 'bps' || inst.asset_class === 'rates';
  return { from: stamp(from), to: stamp(to), absolute: round(absolute), percent: rates || from.price === 0 ? null : round(100 * absolute / from.price), bps: rates ? round(absolute * 100) : null };
}
// Keeps the first, last, highest and lowest observation; the rest evenly spaced.
function thin(list, limit) {
  if (list.length <= limit) return list;
  const keep = new Set([0, list.length - 1, extreme(list, 1).index, extreme(list, -1).index]);
  const free = Math.max(0, limit - keep.size);
  for (let i = 1; i <= free; i++) keep.add(Math.round(i * (list.length - 1) / (free + 1)));
  return [...keep].sort((a, b) => a - b).map(i => list[i]);
}
// The first time the extreme was reached.
function extreme(list, sign) {
  let index = 0;
  list.forEach((o, i) => { if (sign * o.price > sign * list[index].price) index = i; });
  return { ...list[index], index };
}
const dayOf = ms => { const t = eastern(ms); return `${t.year}-${String(t.month).padStart(2, '0')}-${String(t.day).padStart(2, '0')}`; };
const minuteOf = ms => { const t = eastern(ms); return t.hour * 60 + t.minute; };
// An early close ends the session at 13:00; after that nothing counts towards its high and low.
const during = (ms, session) => dayOf(ms) === session && minuteOf(ms) >= OPEN && minuteOf(ms) < closeMinute(session);
const inSession = (o, session) => during(o.at, session) && !(o.flags & EXTENDED);

// Stretches with no sample at all: nothing is known about any instrument there.
function holes(cycles, from, cadence) {
  const out = [], inside = cycles.filter(c => c >= from);
  const before = cycles.filter(c => c < from).at(-1);
  const chain = before === undefined ? inside : [before, ...inside];
  for (let i = 1; i < chain.length; i++) if (chain[i] - chain[i - 1] > 2.5 * cadence) out.push({ from: iso(chain[i - 1]), to: iso(chain[i]), minutes: round((chain[i] - chain[i - 1]) / MINUTE) });
  return out;
}

// The same for a session, including the stretch from its last sample to the newest sample or
// the close, whichever is first: a session that stopped being sampled is not complete.
function sessionHoles(day, newest, session, cadence) {
  if (!day.length) return [];
  const last = day.at(-1), close = last - last % MINUTE + (closeMinute(session) - minuteOf(last)) * MINUTE;
  return holes([...day, Math.min(newest, close)], day[0], cadence);
}

function select(symbols) {
  const chosen = [], unmatched = [];
  for (const wanted of new Set(symbols)) {
    const inst = own(INSTRUMENTS, wanted) ?? universe.instruments.find(i => i.id === wanted);
    if (!inst) unmatched.push({ symbol: wanted, status: 'not_in_price_strip' });
    else if (!chosen.includes(inst)) chosen.push(inst);
  }
  return { chosen, unmatched };
}

function rowFor(inst, p, window, session, limit) {
  const base = { label: inst.label, id: inst.id, unit: inst.unit, asset_class: inst.asset_class, status: 'missing', reasons: [], points: [], points_available: 0, thinned: false,
    window_change: null, earlier_half: null, later_half: null, session_high: null, session_low: null, latest: null, dated_value: null };
  const dated = own(p.dated, inst.label), series = own(p.series, inst.label);
  if (dated) {
    const scale = scaleOf(inst, dated.source);
    base.dated_value = { price: scale === null ? null : round(dated.price / scale), observation_date: dated.observation_date, observation_timezone: dated.observation_timezone ?? null, source: dated.source ?? null, price_basis: dated.price_basis ?? null };
  }
  if (!series) return { ...base, status: dated ? 'dated_only' : 'missing', reasons: [dated ? 'daily_value_has_no_time_of_day' : 'no_observation_in_history'] };
  const scale = scaleOf(inst, 'dxlink');
  if (scale === null) return { ...base, reasons: ['unknown_source_scale'] };
  const all = observations(series, p.cycles, scale), inside = all.filter(o => o.at >= window.from && o.at <= window.to), day = all.filter(o => inSession(o, session));
  const row = { ...base, latest: point(all.at(-1)), points_available: inside.length };
  if (day.length) { row.session_high = stamp(extreme(day, 1)); row.session_low = stamp(extreme(day, -1)); }
  if (!inside.length) return { ...row, status: 'no_new_observation', reasons: ['no_observation_inside_window'] };
  const shown = thin(inside, limit), middle = (window.from + window.to) / 2;
  Object.assign(row, { status: 'ok', points: shown.map(point), thinned: shown.length < inside.length });
  if (inside.length === 1) return { ...row, status: 'partial', reasons: ['single_observation_in_window'] };
  row.window_change = change(inst, inside[0], inside.at(-1));
  // Both halves share the last observation at or before the middle, so they add up.
  const turn = inside.filter(o => o.at <= middle).at(-1);
  if (turn && turn !== inside[0] && turn !== inside.at(-1)) { row.earlier_half = change(inst, inside[0], turn); row.later_half = change(inst, turn, inside.at(-1)); }
  else row.reasons.push('too_few_observations_to_split_window');
  if (inside.some(o => !(o.flags & PROVIDER_TIME))) row.reasons.push('provider_time_unavailable_for_some_points');
  if (new Set(inside.map(o => o.flags & MIDPOINT)).size > 1) row.reasons.push('mixed_price_basis_in_window');
  return row;
}

async function read(q, now, { symbols, window_minutes, since_ts, points = DEFAULT_POINTS }) {
  const p = await q.json(KEY); validate(p);
  const { chosen, unmatched } = select(symbols), cadence = p.cadence_seconds * 1000;
  if (!p.cycles.length) return { rows: [], status: 'empty', unmatched_symbols: unmatched, coverage: { samples_in_window: 0, gaps: [] } };
  const newest = p.cycles.at(-1), oldest = p.cycles[0];
  // Windows end at the newest sample, so they still work after the close; freshness says how old that is.
  const window = { from: since_ts ?? newest - (window_minutes ?? DEFAULT_WINDOW) * MINUTE, to: newest };
  if (window.from >= newest) throw new DataError('invalid_filter', 'since_ts must be earlier than the newest sample.');
  const session = lastOpenedSession(newest), limit = Math.min(points, Math.floor(POINT_BUDGET / Math.max(1, chosen.length)));
  const rows = chosen.map(inst => rowFor(inst, p, window, session, limit));
  const day = session === null ? [] : p.cycles.filter(c => during(c, session));
  const gaps = holes(p.cycles, window.from, cadence), covered = oldest <= window.from + cadence;
  const sessionGaps = sessionHoles(day, newest, session, cadence);
  const fromOpen = day.length > 0 && minuteOf(day[0]) - OPEN <= Math.ceil(2 * p.cadence_seconds / 60);
  const verdict = judge({ at: iso(newest), lateAfter: Math.max(300, 3 * p.cadence_seconds), window: 'collector' }, now);
  const status = { ok: 'fresh', late: 'stale' }[verdict.status] ?? verdict.status;
  return { rows, unmatched_symbols: unmatched, point_columns: POINT_COLUMNS,
    status: !rows.length ? 'empty' : !covered || gaps.length || unmatched.length || ['stale', 'unknown'].includes(status) || rows.some(r => r.status !== 'ok') ? 'partial' : 'available',
    actual: { window: { from: iso(window.from), to: iso(window.to), minutes: round((window.to - window.from) / MINUTE) }, session, cadence_seconds: p.cadence_seconds, universe_version: p.universe_version },
    producer_times: { observation: null, acquisition_start: iso(oldest), acquisition_end: iso(newest), publication: null },
    freshness: { status, reasons: verdict.reasons, observed_at: iso(newest), age_seconds: verdict.age, stale_after_seconds: Math.max(300, 3 * p.cadence_seconds), basis: 'time of the newest sampled price strip' },
    coverage: { samples_in_window: p.cycles.filter(c => c >= window.from).length, window_start_covered: covered, history_from: iso(oldest), history_to: iso(newest), gaps,
      session: { date: session, samples: day.length, from_open: fromOpen, gaps: sessionGaps, complete_so_far: fromOpen && !sessionGaps.length } } };
}

const units = { price: 'row.unit', 'window_change.percent': 'percentage points', 'window_change.bps': 'basis points (yields only)', points: 'arrays in the order given by point_columns', at: 'UTC time of the observation: the provider event when time_basis is provider_event, otherwise collector receipt', live: 'the provider event was at most 120 seconds old, in an open session, when it was sampled' };
const warnings = ['Points are samples of the price strip, not every trade. A high or low between two samples is not seen, so session_high and session_low are the extremes of the samples.',
  'The session is 09:30 to 16:00 ET, or to 13:00 on an early close, for every row, including instruments that trade around the clock. Trades the provider marks extended-hours are left out of the high and low.',
  'An unchanged observation is stored once. A row without points in the window had no new observation there; its price is not known to have stayed flat.',
  'Daily bars and official series carry a date and no time of day, so they appear as dated_value and never as points.',
  'Instruments are observed at different moments, and moves do not establish a cause.'];
module.exports = { KEY, MAX_SYMBOLS, MAX_WINDOW, MAX_POINTS, POINT_COLUMNS, read, validate, units, warnings };
