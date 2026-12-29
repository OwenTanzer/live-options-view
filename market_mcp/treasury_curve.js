'use strict';
// #492: the official daily Treasury par yield curve published by the main
// collector. End-of-day values with a date, never an intraday yield.
const { DataError } = require('./source');

const KEY = 'intraday/treasury_curve.json';
const TENORS = Object.freeze(['1M', '2M', '3M', '4M', '6M', '1Y', '2Y', '3Y', '5Y', '7Y', '10Y', '20Y', '30Y']);
const SPREADS = Object.freeze([['2s10s', '2Y', '10Y'], ['5s30s', '5Y', '30Y'], ['3m10y', '3M', '10Y']]);
const MAX_DAYS = 40, DAY_MS = 86400000, FUTURE_TOLERANCE_MS = 30000;
// The producer's exact identity (market_data/live_market/overview_sources.py,
// #503). Nothing is called U.S. Treasury data unless all of it matches.
const IDENTITY = Object.freeze({ schema_version: 1, dataset: 'treasury_par_curve', source: 'treasury', source_series: 'daily_treasury_yield_curve',
  unit: 'percent', observation_granularity: 'day', observation_timezone: 'America/New_York' });
const INSTANT = /^(\d{4}-\d\d-\d\d)T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:0\d|1[0-4]):[0-5]\d)$/;
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const bp = (to, from) => Number.isFinite(to) && Number.isFinite(from) ? Number(((to - from) * 100).toFixed(2)) : null;
const realDate = d => typeof d === 'string' && /^\d{4}-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;

// Date.parse turns Feb 30 into Mar 2, so the written date is checked first.
const realInstant = v => typeof v === 'string' && realDate(INSTANT.exec(v)?.[1]) && Number.isFinite(Date.parse(v));
const refuse = (ok, message) => { if (!ok) throw new DataError('incompatible_schema', message, KEY); };
// dayOf turns an instant into its New York date, the zone the dates are in.
function validate(p, now, dayOf) {
  refuse(object(p), 'Unsupported Treasury curve contract.');
  for (const [field, value] of Object.entries(IDENTITY)) refuse(p[field] === value, `Treasury curve ${field} is not the published ${JSON.stringify(value)}.`);
  const ok = realInstant(p.acquired_at) && Array.isArray(p.days) && p.days.length > 0 && p.days.length <= MAX_DAYS &&
    p.days.every((d, i) => object(d) && realDate(d.date) && (i === 0 || d.date > p.days[i - 1].date) && object(d.yields) &&
      Object.entries(d.yields).every(([tenor, value]) => TENORS.includes(tenor) && Number.isFinite(value)));
  refuse(ok, 'Unsupported Treasury curve contract.');
  const acquired = Date.parse(p.acquired_at);
  refuse(acquired <= now + FUTURE_TOLERANCE_MS, 'Treasury curve acquisition time is in the future.');
  // Days are sorted, so the last one bounds them all. The clock tolerance is for
  // the acquisition time only: near midnight it must not admit tomorrow's date.
  const latest = p.days.at(-1).date;
  refuse(latest <= dayOf(acquired), 'Treasury curve holds an observation dated after it was acquired.');
  refuse(latest <= dayOf(now), 'Treasury curve holds an observation dated after today in New York.');
  return p;
}
function weekdaysAfter(date, today) {
  let count = 0;
  for (let t = Date.parse(date) + DAY_MS; t <= Date.parse(today); t += DAY_MS) if (![0, 6].includes(new Date(t).getUTCDay())) count++;
  return count;
}
async function read(q, now, dayOf, days = 5) {
  const p = validate(await q.json(KEY), now, dayOf), all = p.days, latest = all.at(-1), behind = weekdaysAfter(latest.date, dayOf(now));
  const rows = all.map((d, i) => {
    const prior = all[i - 1];
    return { date: d.date, yields: Object.fromEntries(TENORS.map(t => [t, d.yields[t] ?? null])),
      previous_date: prior?.date ?? null, change_bp: Object.fromEntries(TENORS.map(t => [t, bp(d.yields[t], prior?.yields[t])])),
      spreads_bp: Object.fromEntries(SPREADS.map(([name, short, long]) => [name, bp(d.yields[long], d.yields[short])])) };
  }).slice(-days).reverse();
  const missing = TENORS.filter(t => latest.yields[t] === undefined);
  return { rows, status: missing.length ? 'partial' : 'available',
    // Two weekdays behind is normal around a bond-market holiday; three is not.
    freshness: { status: behind > 2 ? 'stale' : 'fresh', observation_date: latest.date, weekdays_since_observation: behind, acquired_at: p.acquired_at,
      basis: 'official end-of-day date; published after the bond market closes, so today is normally absent until evening' },
    coverage: { returned_days: rows.length, published_days: all.length, first_date: all[0].date, last_date: latest.date, missing_tenors: missing },
    actual: { source: 'U.S. Treasury daily par yield curve', source_series: p.source_series, acquired_at: p.acquired_at } };
}
const units = { yields: 'percent per year, par yield', change_bp: 'basis points from previous_date', spreads_bp: 'basis points, longer minus shorter tenor' };
const warnings = ['Official end-of-day par yields. They are not live quotes and must not be compared with an intraday price as if taken at the same time.',
  'A tenor the Treasury did not publish for a date is null; it is never interpolated.'];
module.exports = { KEY, MAX_DAYS, TENORS, IDENTITY, read, validate, units, warnings };
