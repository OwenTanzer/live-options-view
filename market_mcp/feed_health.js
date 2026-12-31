'use strict';
// #494: one read that says, per published feed, whether it is current, idle
// because its market is closed, or late. Every judgement uses that feed's own
// cadence and the shared exchange calendar. Producer files are read as they are:
// this module never contacts a provider, restarts anything or infers a cause.
const { DataError, errorRecord } = require('./source');
const { equitySession, eastern, tradingDayList } = require('./overview');
const { formatSqueezeScheduleStatus } = require('../site/shared.js');

const FUTURE_TOLERANCE_MS = 30000;
const HEALTH_FILE_SECONDS = 300; // both health files are rewritten far more often than this
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const list = v => Array.isArray(v) ? v : [];
function check(ok, message) { if (!ok) throw new DataError('incompatible_schema', message); }
const instant = v => { const ms = typeof v === 'number' ? v : typeof v === 'string' ? Date.parse(v) : NaN; return Number.isFinite(ms) ? ms : null; };
const dayOf = ms => { const t = eastern(ms); return `${t.year}-${String(t.month).padStart(2, '0')}-${String(t.day).padStart(2, '0')}`; };
const minutesOf = ms => { const t = eastern(ms); return t.hour * 60 + t.minute; };
const REGULAR_OPEN = 570;

// The latest exchange session whose 09:30 ET open has passed, or null when the
// calendar does not cover the date (unknown is never treated as a holiday).
function lastOpenedSession(now) {
  if (equitySession(now) === 'unknown' && !tradingDayList.includes(dayOf(now))) return null;
  const today = dayOf(now), opened = minutesOf(now) >= REGULAR_OPEN;
  return tradingDayList.filter(d => d < today || (d === today && opened)).at(-1) ?? null;
}

// window: 'always'    the feed publishes around the clock
//         'collector' main collector hours, judged from 06:30 to 16:15 ET
//         'regular'   regular session hours only
// expected: an explicit producer statement that overrides the calendar.
// empty: the file holds nothing usable. A recent timestamp cannot make that ok,
// and a closed market cannot make it idle.
function judge({ empty = [], ...evidence }, now) {
  const verdict = judgeTime({ ...evidence, problems: [...empty, ...(evidence.problems ?? [])] }, now);
  return empty.length && ['ok', 'idle'].includes(verdict.status) ? { ...verdict, status: 'degraded' } : verdict;
}
function judgeTime({ at, lateAfter, window, expected = null, problems = [] }, now) {
  const ms = instant(at);
  if (ms === null) return { status: 'unknown', reasons: ['no_usable_timestamp', ...problems], age: null };
  if (ms > now + FUTURE_TOLERANCE_MS) return { status: 'unknown', reasons: ['timestamp_in_future', ...problems], age: null };
  const age = Math.max(0, (now - ms) / 1000);
  const as = (status, ...reasons) => ({ status, reasons: [...reasons, ...problems], age });
  if (age <= lateAfter) return as(problems.length ? 'degraded' : 'ok');
  if (expected === true || window === 'always') return as('late', 'older_than_cadence_allows');
  const last = lastOpenedSession(now);
  const sinceOpen = (minutesOf(now) - REGULAR_OPEN) * 60;
  const justOpened = last === dayOf(now) && window === 'regular' && sinceOpen < lateAfter;
  const covered = justOpened ? tradingDayList[tradingDayList.indexOf(last) - 1] ?? null : last;
  if (covered !== null && dayOf(ms) < covered) return as('late', `nothing_since_before_session_${covered}`);
  if (expected === false) return as('idle', 'producer_reports_not_scheduled');
  if (justOpened) return as('idle', 'session_just_opened');
  const session = equitySession(now);
  if (session === 'unknown') return as('unknown', 'session_hours_unverified');
  if (session === 'regular' || (window === 'collector' && ['premarket', 'postmarket'].includes(session))) return as('late', 'older_than_cadence_allows');
  return as('idle', 'market_closed');
}

// Published counts of usable rows. Which provider supplied a price is detail:
// a complete Yahoo fallback is covered, a missing price is not.
function coverage(available, total) {
  if (!Number.isInteger(available) || !Number.isInteger(total)) return { empty: ['coverage_not_reported'] };
  if (available <= 0 || total <= 0) return { empty: ['no_usable_rows'] };
  return { problems: available < total ? ['some_rows_unavailable'] : [] };
}
function chainSnapshot(symbol) {
  return p => {
    check(object(p) && typeof p.timestamp === 'string' && Array.isArray(p.rows) && (p.symbol ?? 'QQQ') === symbol, 'Unsupported snapshot contract.');
    const quoted = p.rows.filter(r => r?.Bid > 0 && r.Ask >= r.Bid).length, at = instant(p.timestamp);
    // Options are not quoted before 09:30 ET, so missing quotes are a fault only in the session.
    return { at: p.timestamp, empty: !p.rows.length ? ['no_rows'] : !quoted && at !== null && equitySession(at) === 'regular' ? ['no_two_sided_quotes'] : [],
      detail: { session: p.date ?? null, rows: p.rows.length, two_sided_rows: quoted, snapshot_key: p.snapshot_key ?? null } };
  };
}

// Each reader returns the evidence time and any fault the producer itself reports.
const FEEDS = Object.freeze([
  { id: 'chain_collector', name: 'Main option-chain collector', key: 'intraday/health.json', cadence: 60, lateAfter: 180, window: 'collector',
    basis: 'collector health heartbeat',
    read: p => {
      check(object(p) && object(p.collector) && object(p.feed) && typeof p.updated_at === 'string', 'Unsupported collector health contract.');
      const problems = [];
      if (p.collector.loop_alive === false) problems.push('collector_loop_not_alive');
      for (const flag of ['connected', 'authorized', 'channel_open']) if (p.feed[flag] === false) problems.push(`feed_not_${flag}`);
      if (p.feed.feed_stale === true) problems.push('producer_marked_feed_stale');
      // After its scheduled 16:15 ET stop the collector disconnects on purpose.
      return { at: p.updated_at, problems: p.collector.past_stop === true ? [] : problems,
        empty: p.collector.past_stop !== true && p.symbols?.price_symbols_with_data === 0 ? ['no_symbols_with_data'] : [],
        detail: { trade_date: p.trade_date ?? null, past_stop: p.collector.past_stop ?? null, last_error: p.feed.last_error ?? null,
          reconnects: p.feed.reconnect_count ?? null, missed_snapshots_today: p.cadence?.missed_snapshot_count ?? null,
          upload_failures_today: p.uploads?.failure_count ?? null, last_snapshot_upload_at: p.uploads?.last_snapshot_upload_time ?? null,
          stream_symbols_without_last_or_bid: list(p.symbols?.no_data_symbols),
          scope: 'Collector stream only. Check market_overview for independently dated daily closes.' } };
    } },
  { id: 'qqq_chain', name: 'QQQ option chain', key: 'intraday/latest.json', cadence: 60, lateAfter: 180, window: 'collector', basis: 'snapshot collection time', read: chainSnapshot('QQQ') },
  { id: 'spy_chain', name: 'SPY option chain', key: 'intraday/spy/latest.json', cadence: 60, lateAfter: 180, window: 'collector', basis: 'snapshot collection time', read: chainSnapshot('SPY') },
  { id: 'price_lane', name: 'Overview price strip', key: 'intraday/price_lane_health.json', cadence: 10, lateAfter: 120, window: 'collector',
    basis: 'newest provider price time in the last published cycle',
    read: (p, now) => {
      check(object(p) && typeof p.state === 'string' && typeof p.updated_at === 'string', 'Unsupported price lane health contract.');
      const heartbeat = instant(p.updated_at), alive = heartbeat !== null && now - heartbeat <= HEALTH_FILE_SECONDS * 1000;
      const eligible = object(p.lane) && typeof p.lane.eligible === 'boolean' ? p.lane.eligible : null;
      const problems = [];
      if (eligible !== false && p.state !== 'streaming') problems.push(`state_${p.state}`);
      if (eligible !== false && p.feed_stale === true) problems.push('producer_marked_feed_stale');
      if (p.consecutive_failures > 0) problems.push('recent_cycle_failures');
      if (!alive) problems.push('health_file_not_updating');
      return { at: p.latest_price_observed_at ?? p.updated_at, expected: alive ? eligible : null, problems, empty: eligible !== false && p.published_rows === 0 ? ['no_usable_rows'] : [],
        detail: { state: p.state, updated_at: p.updated_at, published_rows: p.published_rows ?? null, last_error: p.last_error ?? null,
          groups_open: p.lane?.groups_open ?? null, next_transition_at: p.lane?.next_transition_at ?? null } };
    } },
  { id: 'qqq_order_flow', name: 'QQQ option trades', key: 'order-flow/qqq/v1/recent.json', cadence: 3, lateAfter: 120, window: 'regular', basis: 'provider time of the last trade received',
    read: p => {
      check(object(p) && Array.isArray(p.rows) && (p.session === null || object(p.session)), 'Unsupported order-flow contract.');
      const gaps = list(p.session?.gaps), problems = [];
      if (gaps.some(g => g?.end === null)) problems.push('open_gap');
      if (p.session && p.session.rebuilt?.status !== 'rebuilt') problems.push('session_history_incomplete');
      const contracts = object(p.session?.contracts) ? Object.keys(p.session.contracts).length : null;
      return { at: p.lastReceived, problems, empty: contracts ? [] : ['no_contracts'],
        detail: { session: p.session?.day ?? null, trades: p.session?.prints ?? null, contracts, gaps_today: gaps.length } };
    } },
  { id: 'options_scanner', name: 'Options return scanner', key: now => `oa203/scanner/${lastOpenedSession(now) ?? dayOf(now)}/inprogress/latest.json`, cadence: 1800, lateAfter: 3600, window: 'regular',
    basis: 'in-progress snapshot publication time',
    read: p => {
      check(object(p) && typeof p.published_at === 'string' && Number.isInteger(p.sweep), 'Unsupported scanner pointer contract.');
      return { at: p.published_at, detail: { session: p.trade_date ?? null, sweep: p.sweep } };
    } },
  { id: 'nasdaq_snapshot', name: 'Nasdaq-100 snapshot', key: 'nasdaq/latest.json', cadence: 3600, lateAfter: 7200, window: 'regular', basis: 'collector receipt time',
    read: p => {
      check(object(p) && p.dataset === 'nasdaq_snapshot' && typeof p.as_of === 'string', 'Unsupported NASDAQ snapshot contract.');
      return { at: p.as_of, ...coverage(p.coverage?.available, p.coverage?.listings), detail: { listings: p.coverage?.listings ?? null, available: p.coverage?.available ?? null, price_providers: p.price_coverage ?? null } };
    } },
  { id: 'crypto_snapshot', name: 'Crypto snapshot', key: 'crypto/latest.json', cadence: 3600, lateAfter: 7200, window: 'always', basis: 'collector construction time',
    read: p => {
      check(object(p) && p.schema_version === 'crypto_snapshot.v1' && typeof p.constructed_at === 'string', 'Unsupported crypto snapshot contract.');
      return { at: p.constructed_at, ...coverage(p.counts?.available, p.counts?.coins), detail: { coins: p.counts?.coins ?? null, available: p.counts?.available ?? null } };
    } },
  // Publisher cycles with nothing new leave the index unchanged (#412), so only
  // an age of more than a day is called late.
  { id: 'news_views', name: 'News pages', key: 'news/v2/views/index.json', cadence: 1800, lateAfter: 86400, window: 'always', basis: 'news build cutoff time',
    read: p => {
      check(object(p) && p.schema_version === 'news-view-index/v2' && typeof p.build_as_of === 'string' && Array.isArray(p.views), 'Unsupported news index contract.');
      return { at: p.build_as_of, problems: p.complete === true ? [] : ['producer_marked_incomplete'], empty: p.views.length ? [] : ['no_pages'],
        detail: { state: p.state ?? null, latest_date: p.views.map(v => v?.date).filter(d => typeof d === 'string').sort().at(-1) ?? null, label: p.data_label ?? null } };
    } },
]);
const SQUEEZE = Object.freeze({ id: 'squeeze_scan', name: 'Scheduled squeeze scan', key: 'squeeze-scanner/v1/scheduled/latest.json',
  attempt: 'squeeze-scanner/v1/scheduled/latest-attempt.json', schedule: 'squeeze-scanner/v1/scheduled/latest-schedule.json' });

// The scan runs at fixed exchange-calendar slots, so its age alone says
// nothing. It is current when the latest due slot finished and published.
function squeezeState(pointer, attempt, schedule, calendar, now) {
  const state = formatSqueezeScheduleStatus(pointer, attempt, schedule, calendar, now);
  const status = state.warning === null ? 'ok' : /calendar/i.test(state.warning) ? 'unknown'
    : /acquiring or awaiting|waiting for the scan|Waiting for the first/.test(state.warning) ? 'pending' : 'late';
  return { status, message: state.warning ?? state.text };
}

const row = (feed, key, fields) => ({ id: feed.id, name: feed.name, status: 'unknown', reasons: [], last_evidence_at: null,
  basis: feed.basis ?? null, age_seconds: null, cadence_seconds: feed.cadence ?? null, late_after_seconds: feed.lateAfter ?? null,
  source_locator: key, error: null, detail: null, ...fields });
const failed = (feed, key, error) => row(feed, key, { status: error.code === 'missing_artifact' ? 'missing' : 'failed', reasons: [error.code], error });

// `given` replaces one feed's file with evidence the caller has already read, by feed id.
async function read(q, now, calendar, given = {}) {
  const rows = [];
  for (const feed of FEEDS) {
    const key = given[feed.id]?.key ?? (typeof feed.key === 'function' ? feed.key(now) : feed.key);
    const probe = given[feed.id] ?? await q.optionalJson(key);
    if (probe.error) {
      // The scanner writes no in-progress file until its first six sweeps finish.
      const early = feed.id === 'options_scanner' && probe.error.code === 'missing_artifact' &&
        lastOpenedSession(now) === dayOf(now) && (minutesOf(now) - REGULAR_OPEN) * 60 < feed.lateAfter;
      rows.push(early ? row(feed, key, { status: 'pending', reasons: ['first_publication_not_due'] }) : failed(feed, key, probe.error));
      continue;
    }
    try {
      const evidence = (given[feed.id]?.read ?? feed.read)(probe.value, now);
      const verdict = judge({ ...evidence, lateAfter: feed.lateAfter, window: feed.window }, now);
      const at = instant(evidence.at);
      rows.push(row(feed, key, { status: verdict.status, reasons: verdict.reasons, age_seconds: verdict.age,
        last_evidence_at: at === null ? null : new Date(at).toISOString(), detail: evidence.detail ?? null }));
    } catch (e) { rows.push(failed(feed, key, errorRecord(e, key))); }
  }
  const docs = [];
  for (const key of [SQUEEZE.key, SQUEEZE.attempt, SQUEEZE.schedule]) docs.push(await q.optionalJson(key));
  const [pointer, attempt, schedule] = docs;
  if (pointer.error) rows.push(failed(SQUEEZE, SQUEEZE.key, pointer.error));
  else {
    const state = squeezeState(pointer.value, attempt.value, schedule.value, calendar, now);
    const at = instant(pointer.value?.finished_at);
    rows.push(row(SQUEEZE, SQUEEZE.key, { status: state.status, reasons: state.status === 'ok' ? [] : [state.message], basis: 'exchange-calendar slots at 09:00 and 12:00 ET, not elapsed time',
      last_evidence_at: at === null ? null : new Date(at).toISOString(), age_seconds: at === null || at > now ? null : (now - at) / 1000,
      detail: { scheduled_for: pointer.value?.scheduled_for ?? null, schedule_status: schedule.value?.status ?? null, message: state.message } }));
  }
  const counts = {};
  for (const r of rows) counts[r.status] = (counts[r.status] ?? 0) + 1;
  const attention = rows.filter(r => !['ok', 'idle', 'pending'].includes(r.status)).map(r => r.id);
  return { rows, counts, attention, session: { equity: equitySession(now), last_opened: lastOpenedSession(now) } };
}
const warnings = ['A status describes the published file only. It does not say why a feed is late, and a current file can still contain gaps for individual symbols.',
  'idle means the market is closed and the last evidence comes from the latest session. late means the feed should be newer than it is.',
  'Early-close days are reported as unknown after the feed ages, because the shared calendar carries no closing times.'];
module.exports = { FEEDS, SQUEEZE, read, judge, squeezeState, lastOpenedSession, warnings };
