'use strict';
// #493: what QQQ puts and calls cost right now, near the money and further out.
//
// Representative contracts only: at the money, about 25 delta and about 10 delta,
// for the same-day, next-session and nearest weekly expirations. Quote context,
// not a recommendation. Implied volatility and delta come from term_structure.js
// (forward from put-call parity), never from the feed's own IV or Delta columns.
const { DataError } = require('./source');
const { tradingDayList } = require('./overview');
const term = require('./term_structure');

const SNAPSHOT = 'intraday/latest.json';
// How far a contract's delta may be from the one asked for.
const BUCKETS = Object.freeze([['25_delta', 0.25, 0.07], ['10_delta', 0.10, 0.04]]);
const LATE_AFTER = 2400, SNAPSHOT_LATE_AFTER = 300;
const round = (v, places) => v === null ? null : Number(v.toFixed(places));
const iso = ms => new Date(ms).toISOString();
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
function check(ok, message, key) { if (!ok) throw new DataError('incompatible_schema', message, key); }
const side = v => v === null || v === undefined || v === '' ? null : Number(v);

const blank = (bucket, type, reasons, over = {}) => ({ bucket, type, status: 'unavailable', reasons, strike: null, option_symbol: null, bid: null, ask: null, mid: null, spread: null, spread_pct_of_mid: null,
  mid_pct_of_spot: null, bid_received_at: null, ask_received_at: null, quote_age_at_capture_seconds: null, iv: null, delta: null, ...over });

// One expiration with no contract that can be quoted.
const unavailable = (reason, over = {}) => ({ captured_at: null, spot: null, forward: null, oldest_input_at: null, source_locator: null, status: 'unavailable', reasons: [reason], contracts: ['atm', ...BUCKETS.map(b => b[0])].flatMap(b => ['put', 'call'].map(t => blank(b, t, [reason]))), ...over });

// Why a listed contract cannot be quoted, or null when it can.
function problem(row, quote) {
  if (!row) return 'not_listed_in_capture';
  if (row.invalidIdentity) return 'invalid_contract_identity';
  const bid = side(row.Bid), ask = side(row.Ask);
  if (bid === null && ask === null) return 'no_quote';
  if (bid === null) return 'bid_missing';
  if (!(bid > 0)) return 'bid_is_zero';
  if (ask === null) return 'ask_missing';
  if (ask < bid) return 'crossed_quote';
  if (!quote) return 'quote_time_missing';
  return quote.fresh ? null : 'quote_stale_at_capture';
}

function contract(bucket, type, strike, quote, { spot, captured, forward, years }) {
  const iv = forward === null ? null : term.impliedVol(quote.mid, forward, strike, years, type);
  const call = iv === null ? null : term.normal(term.d1(forward, strike, iv, years)), delta = call === null ? null : type === 'call' ? call : call - 1;
  const spread = quote.ask - quote.bid;
  return blank(bucket, type, iv === null ? ['iv_unavailable'] : [], { status: iv === null ? 'partial' : 'ok', strike, option_symbol: quote.symbol, bid: quote.bid, ask: quote.ask, mid: round(quote.mid, 4), spread: round(spread, 4),
    spread_pct_of_mid: round(100 * spread / quote.mid, 2), mid_pct_of_spot: round(100 * quote.mid / spot, 4),
    quote_age_at_capture_seconds: round(Math.max(0, captured - quote.at) / 1000, 1), iv: round(iv, 6), delta: round(delta, 4) });
}

function measure(rows, expiration, key, captured, provider = false) {
  // Retain the listing for ATM selection and gap reporting, never for parity.
  const eligible = provider ? rows.filter(r=>!r.invalidIdentity) : rows;
  const chain = term.quotes(eligible, expiration, key, captured, provider ? ['BidObservedAt','AskObservedAt'] : undefined), { strikes, spot } = chain, base = { captured_at: Number.isFinite(captured) ? iso(captured) : null, spot, forward: null, oldest_input_at: null, source_locator: key };
  const all = reason => unavailable(reason, base);
  if (provider && !eligible.length) return all('invalid_contract_identity');
  if (!provider && rows.length && !Object.hasOwn(rows[0], 'BidReceivedAt')) return all('quote_times_not_recorded');
  check(Number.isFinite(captured), 'Unsupported chain capture time.', key);
  if (!rows.length || spot === null) return all('no_two_sided_quotes');
  const { reason, forward = null, years, parity = [] } = term.parityOf(chain, expiration, captured);
  // Without a known cutoff a quote may already belong to an expired contract.
  if (['expired_at_capture', 'expiration_cutoff_unverified'].includes(reason)) return all(reason);
  const usable = new Map(strikes.map(s => [s.strike, s])), listed = new Map();
  for (const r of rows) { const k = Number(r.Strike); if (!listed.has(k)) listed.set(k, {}); listed.get(k)[r.Type] = r; }
  const context = { spot, captured, forward, years }, contracts = [], used = [];
  const clocks = row => provider ? {
    bid_observed_at: row?.BidObservedAt ?? null, ask_observed_at: row?.AskObservedAt ?? null,
    bid_received_at: row?.BidReceivedAt ?? null, ask_received_at: row?.AskReceivedAt ?? null
  } : {};
  const add = (bucket, type, strike, extra = {}) => {
    const quote = usable.get(strike)[type];
    const dates = provider ? clocks(listed.get(strike)[type])
      : {bid_received_at:iso(quote.times[0]),ask_received_at:iso(quote.times[1])};
    used.push(quote.at);
    contracts.push({...contract(bucket,type,strike,quote,context), ...dates, ...extra});
  };
  // At the money is the listed strike nearest spot. If it has no usable quote the answer
  // is unavailable: a neighbour would be a different contract under the same name.
  const atm = [...listed.keys()].sort((a, b) => Math.abs(a - spot) - Math.abs(b - spot) || a - b)[0];
  for (const type of ['put', 'call']) {
    const row = listed.get(atm)[type], why = problem(row, usable.get(atm)?.[type]);
    if (why) contracts.push(blank('atm', type, [why], { strike: atm, option_symbol: row?.OptionSymbol ?? null, ...clocks(row) })); else add('atm', type, atm);
  }
  for (const [bucket, target, tolerance] of BUCKETS) for (const type of ['put', 'call']) {
    if (forward === null) { contracts.push(blank(bucket, type, [reason])); continue; }
    // Out-of-the-money contracts with a current two-sided quote, by distance from the target delta.
    const outside = k => type === 'put' ? k < forward : k > forward, points = [], gaps = [];
    for (const k of listed.keys()) {
      if (!outside(k)) continue;
      const quote = usable.get(k)?.[type];
      if (problem(listed.get(k)[type], quote)) { gaps.push(k); continue; }
      const iv = term.impliedVol(quote.mid, forward, k, years, type); if (iv === null) continue;
      const call = term.normal(term.d1(forward, k, iv, years)); points.push({ strike: k, delta: type === 'call' ? call : 1 - call });
    }
    const best = points.sort((a, b) => Math.abs(a.delta - target) - Math.abs(b.delta - target))[0];
    if (!best || Math.abs(best.delta - target) > tolerance) { contracts.push(blank(bucket, type, [gaps.length ? 'no_current_quote_near_this_delta' : 'no_listed_contract_near_this_delta'])); continue; }
    // A contract without a usable quote right beside the chosen one might have been closer; say so.
    const below = Math.max(-Infinity, ...points.map(p => p.strike).filter(k => k < best.strike)), above = Math.min(Infinity, ...points.map(p => p.strike).filter(k => k > best.strike));
    const near = gaps.filter(k => k > below && k < above).sort((a, b) => Math.abs(a - best.strike) - Math.abs(b - best.strike));
    add(bucket, type, best.strike, near.length ? { neighbours_without_quote: near.slice(0, 5) } : {});
  }
  const ok = contracts.filter(c => c.status === 'ok').length;
  // The forward behind every IV and delta is an input too.
  const inputs = [...used, ...(used.length && forward !== null ? parity.flatMap(s => [s.call.at, s.put.at]) : [])];
  return { ...base, forward: round(forward, 4), oldest_input_at: inputs.length ? iso(Math.min(...inputs)) : null, status: ok === contracts.length ? 'ok' : contracts.some(c => c.mid !== null) ? 'partial' : 'unavailable', reasons: reason ? [reason] : [], contracts };
}

// #542 JSON contract. Match the producer mapping before using either side.
// Neither a receipt nor snapshot publication can substitute for a provider time.
const SOURCE = Object.freeze({
  BidObservedAt:'DXLink.Quote.bidTime', AskObservedAt:'DXLink.Quote.askTime',
  BidReceivedAt:'collector.Quote.bid_ts', AskReceivedAt:'collector.Quote.ask_ts'
});
function micros(s) {
  if (typeof s !== 'string' || !/^20\d\d-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(s)) return NaN;
  const ms = Date.parse(s);
  // Date.parse truncates Python's microseconds. Keep them for clock order.
  if (!Number.isFinite(ms) || iso(ms).slice(0,10) !== s.slice(0,10)) return NaN;
  return ms * 1000 + Number((s.match(/\.(\d+)/)?.[1] ?? '').padEnd(6,'0').slice(3));
}
function identityMatches(row, today) {
  const id = typeof row.OptionSymbol === 'string' && /^QQQ(\d{6})([CP])(\d{8})$/.exec(row.OptionSymbol);
  return Boolean(id && row.Expiration === today && id[1] === today.slice(2).replaceAll('-','') &&
    id[2] === (row.Type === 'call' ? 'C' : 'P') && Number(id[3])/1000 === row.Strike);
}

function validated(row, captured, spot, today) {
  if (!identityMatches(row,today)) return {Strike:row.Strike, Type:row.Type, invalidIdentity:true};
  const result = {...row, UnderlyingPrice:spot, invalidIdentity:false};
  for (const field of ['Bid','Ask']) {
    const receipt = field+'ReceivedAt', observation = field+'ObservedAt';
    const received = micros(row[receipt]), observed = micros(row[observation]);
    const valid = Number.isFinite(row[field]) && row[field] >= 0 && received <= captured;
    result[receipt] = valid ? row[receipt] : null;
    result[observation] = valid && observed <= received ? row[observation] : null;
  }
  return result;
}

function minuteSnapshot(p, today, now) {
  const at = Date.parse(p?.timestamp);
  check(object(p) && (p.symbol ?? 'QQQ') === 'QQQ' && Array.isArray(p.rows) && Number.isFinite(at), 'Unsupported snapshot contract.', SNAPSHOT);
  const none = reason => unavailable(reason, { captured_at: iso(at), source_locator: SNAPSHOT });
  if (p.date !== today || p.expiration !== today) return none('no_same_day_snapshot_yet');
  const spot = Number.isFinite(p.underlying_price) && p.underlying_price > 0 ? p.underlying_price : null, out = none('quote_times_not_published');
  if (spot === null || !p.rows.length) return out;
  if (Object.entries(SOURCE).every(([k,v]) => p.quote_time_source?.[k] === v)) {
    const captured = micros(p.timestamp);
    if (!Number.isFinite(captured) || at > now) return none('invalid_capture_time');
    const rows = p.rows.filter(r=>object(r) && Number.isFinite(r.Strike) && r.Strike>0 &&
      ['call','put'].includes(r.Type)).map(r=>validated(r, captured, spot, today));
    const invalid = p.rows.length - rows.filter(r=>!r.invalidIdentity).length;
    const measured = measure(rows, today, SNAPSHOT, at, true);
    const pairs = rows.filter(r=>r.BidObservedAt && r.AskObservedAt).length;
    return {...measured, quote_times:pairs ? 'per_quote' : 'not_published',
      quote_time_source:SOURCE, observed_pairs:pairs, invalid_contract_identities:invalid,
      reasons:pairs ? measured.reasons : ['quote_times_not_published',...measured.reasons]};
  }
  check(p.rows.every(r => object(r) && r.Expiration === today && Number(r.Strike) > 0 && ['call', 'put'].includes(r.Type)), 'Unsupported snapshot rows.', SNAPSHOT);
  const atm = p.rows.map(r => Number(r.Strike)).sort((a, b) => Math.abs(a - spot) - Math.abs(b - spot) || a - b)[0], shown = [];
  for (const type of ['put', 'call']) { const r = p.rows.find(x => Number(x.Strike) === atm && x.Type === type); if (r) shown.push({ type, strike: atm, option_symbol: r.OptionSymbol, bid: side(r.Bid), ask: side(r.Ask) }); }
  return { ...out, spot, at_the_money_as_published: { snapshot_at: iso(at), quote_times: 'not_published', contracts: shown } };
}

// The weekly expiration is the last session of its week, so a Friday holiday moves it to Thursday.
const weekOf = d => Math.floor((Date.parse(d) / 86400000 + 3) / 7);
const isWeekly = d => { const i = tradingDayList.indexOf(d); return i >= 0 && i + 1 < tradingDayList.length && weekOf(tradingDayList[i + 1]) !== weekOf(d); };

async function read(q, now, today, csv, { expiration = null } = {}) {
  const byExpiration = term.files(await q.json(term.KEY)), { live, dormant } = term.collected(byExpiration, today), picks = new Map(), rows = [], missing = [];
  const pick = (e, role) => picks.set(e, [...(picks.get(e) ?? []), role]);
  if (expiration) { if (expiration === today || [...live, ...dormant].includes(expiration)) pick(expiration, 'requested'); }
  else {
    if (tradingDayList.includes(today)) pick(today, 'same_day');
    const next = live[0], weekly = live.find(isWeekly), session = tradingDayList.find(d => d > today);
    if (next) pick(next, next === session ? 'next_session' : 'nearest_published');
    if (next !== session) missing.push({ role: 'next_session', reason: 'not_published' });
    if (weekly) pick(weekly, 'nearest_weekly'); else missing.push({ role: 'nearest_weekly', reason: 'not_published' });
  }
  for (const [e, roles] of picks) {
    // On its expiry day the weekly chain is still captured with quote times; otherwise check the minute JSON contract.
    const file = byExpiration[e]?.filter(f => e !== today || f.day === today).at(-1), timed = Boolean(file);
    const cutoff = term.closeOf(e), result = !Number.isFinite(cutoff) ? unavailable('expiration_cutoff_unverified') : now >= cutoff ? unavailable('expired') : timed ? measure(csv(await q.get(file.key)), e, file.key, file.captured) : minuteSnapshot(await q.json(SNAPSHOT), today, now);
    const limit = timed ? term.lateAfter(today, e) : SNAPSHOT_LATE_AFTER;
    const cadence = timed ? term.captureCadence(file.day, e) : 60;
    const clock = term.timing(result, now, cadence, limit, timed ? 'collector_receipt' : 'provider_event');
    rows.push({ expiration: e, roles, days_to_expiry: term.daysBetween(today, e), sessions_to_expiry: term.sessionsBetween(today, e),
      quote_times: timed ? 'per_quote' : 'not_published', ...clock, ...result });
  }
  const dated = rows.filter(r => r.oldest_input_at), oldest = dated.sort((a, b) => (Date.parse(a.oldest_input_at) + a.stale_after_seconds * 1000) - (Date.parse(b.oldest_input_at) + b.stale_after_seconds * 1000))[0] ?? null;
  const limit = oldest?.stale_after_seconds ?? LATE_AFTER, verdict = term.verdictFor(oldest?.oldest_input_at ?? null, limit, now);
  return { rows, status: !rows.length ? 'empty' : missing.length || rows.some(r => r.status !== 'ok') || ['stale', 'unknown'].includes(verdict.status) ? 'partial' : 'available', actual: { underlying: 'QQQ', exchange_date: today },
    freshness: { status: verdict.status, reasons: verdict.reasons, observed_at: oldest?.oldest_input_at ?? null, age_seconds: verdict.age, stale_after_seconds: limit, basis: 'oldest input in the row with the earliest freshness deadline',
      time_basis: oldest?.time_basis ?? null, capture_cadence_seconds: oldest?.capture_cadence_seconds ?? null },
    coverage: { requested_expiration: expiration && !rows.length ? 'not_published' : expiration, missing_expirations: missing, contracts_quoted: rows.flatMap(r => r.contracts).filter(c => c.mid !== null).length, contracts_requested: rows.length * 6 } };
}

const units = { bid: 'USD/share', ask: 'USD/share', mid: 'USD/share; one contract covers 100 shares', spread_pct_of_mid: 'percent of the midpoint', mid_pct_of_spot: 'percent of the QQQ price', iv: 'annualized volatility as a fraction (0.16 = 16%)', delta: 'share-equivalent per share; puts are negative', quote_age_at_capture_seconds: 'age of the older side when the chain was captured' };
const warnings = ['Representative contracts for quote context. This is not a recommendation to trade or a choice of strike.',
  'Same-day minute JSON requires both DXLink observations with valid receipts. Legacy snapshots show only raw ATM quotes separately. Weekly archive quotes use collector receipts, including on weekly expiration day.',
  'IV and delta are solved from the quote midpoint with the forward price implied by put-call parity. The IV and Delta columns of the feed are not used.',
  'The 25 and 10 delta rows are the listed contract closest to that delta, within 0.07 and 0.04. Outside that range the row is unavailable.',
  'A midpoint is not a fill price. CSV captures run every 15 minutes in the regular session, hourly beyond 14 days. Fresh refers to each row\'s threshold. Collector receipts cannot establish provider quote age.'];
module.exports = { BUCKETS, SNAPSHOT, read, measure, minuteSnapshot, isWeekly, units, warnings };
