// Account state and valuations come from the same complete /api/bots snapshot.
// Browser quotes are only indicative marks on individual position rows.
const BOTS_POLL_MS = 30_000;
const BOT_MARK_MAX_AGE_MS = 60_000;
let botsTimer = null;
let botsData  = null;
let botsInFlight = false;
let botsRefreshQueued = false;
let botsError = null;
let lastSeenBotValuations = new Map();

function setBotsPolling(on) {
  if (on) {
    if (botsTimer) return;
    botsTimer = setInterval(refreshVisibleBots, BOTS_POLL_MS);
    refreshVisibleBots();
  } else {
    if (botsTimer) clearInterval(botsTimer);
    botsTimer = null;
    // Stop paying for bot-only quotes once the tab is off screen.
    liveQuotes.setBotPositions([]);
  }
}

// Reconcile from the full roster when a suspended or disconnected tab returns.
function refreshVisibleBots() {
  if (!botsTimer || document.hidden) return;
  renderBots(); // age out old valuations even while the next request is in flight
  if (botsInFlight) {
    botsRefreshQueued = true;
    return;
  }
  return fetchBots();
}

if (typeof window !== 'undefined' && window.addEventListener) {
  for (const event of ['online', 'focus', 'pageshow']) window.addEventListener(event, refreshVisibleBots);
  document.addEventListener('visibilitychange', refreshVisibleBots);
}

async function fetchBots() {
  if (botsInFlight) return;
  botsInFlight = true;
  try {
    const res = await fetch('/api/bots', { cache: 'no-store', signal: AbortSignal.timeout(BOTS_POLL_MS) });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const roster = await res.json();
    if (!Array.isArray(roster.bots) || !Number.isFinite(Date.parse(roster.as_of))) {
      throw new Error('Invalid roster');
    }
    const seen = new Map();
    for (const bot of roster.bots) {
      const summary = bot.account_summary;
      const previous = lastSeenBotValuations.get(bot.username);
      const verifiedAt = Date.parse(summary?.verified_at);
      if (Number.isFinite(verifiedAt) && Number.isFinite(summary?.equity)
          && (!previous || verifiedAt >= Date.parse(previous.at))) {
        seen.set(bot.username, { at: summary.verified_at, equity: summary.equity });
      } else if (previous) {
        seen.set(bot.username, previous);
      }
    }
    lastSeenBotValuations = seen;
    botsData = roster;
    botsError = null;
  } catch (err) {
    botsError = err.message;
  } finally {
    botsInFlight = false;
    if (botsTimer) renderBots();
    if (botsRefreshQueued) {
      botsRefreshQueued = false;
      refreshVisibleBots();
    }
  }
}

function botMark(sym) {
  const q = liveQuotes.get(sym);
  if (!q || q.mid == null) return null;
  const age = Date.now() - Date.parse(q.observedAt);
  // A non-finite age means no usable timestamp; a large negative one means
  // clock skew. Neither is evidence of freshness, so neither is trusted.
  if (!Number.isFinite(age) || age > BOT_MARK_MAX_AGE_MS || age < -30_000) return null;
  return q.mid;
}

function botsRosterFresh(now) {
  const age = now - Date.parse(botsData?.as_of);
  return !botsError && age >= -30_000 && age <= 2 * BOTS_POLL_MS;
}

function scoreBot(bot, now, rosterFresh) {
  const summary = bot.account_summary;
  let status = bot.account_closed === true ? 'closed' : summary?.status || 'unknown';
  if (status === 'active' && (!rosterFresh || !(now <= Date.parse(summary.runner_valid_until)))) status = 'unknown';
  const final = status === 'closed' && summary?.settlement_status === 'clear' && bot.positions.length === 0;
  const validUntil = Date.parse(summary?.valid_until);
  const verifiedAt = Date.parse(summary?.verified_at);
  const complete = (status === 'active' || status === 'retired' || final)
    && summary?.settlement_status === 'clear' && summary.valuation_status === 'verified' && Number.isFinite(summary.equity)
    && Number.isFinite(summary.return_pct) && Number.isFinite(verifiedAt)
    && verifiedAt <= now + 30_000 && (final || (rosterFresh && now <= validUntil));
  return { bot, status, complete, final, equity: complete ? summary.equity : null,
    returnPct: complete ? summary.return_pct : null };
}

// Aggregate PnL per strategy. With more than one strategy in play (#22 added
// reddit_sentiment_qqq alongside smoke_atm_roundtrip) the interesting
// comparison is strategy-vs-strategy, not just account-vs-account -- six
// accounts running one strategy only tell you about variance.
//
// A strategy with any unmarked leg is reported as partial rather than given a
// confident total, for the same reason individual cards are.
function renderStrategyRollup(scored) {
  const el = document.getElementById('bots-by-strategy');
  const byStrategy = new Map();
  for (const s of scored) {
    const id = s.bot.strategy_id || 'unassigned';
    const agg = byStrategy.get(id) || { id, accounts: 0, rankable: 0, pnl: 0, staked: 0, pending: 0 };
    agg.accounts++;
    // Only complete accounts contribute to the aggregate. Folding in an
    // account whose equity nobody could compute would rank a strategy on a
    // number that is partly missing.
    if (s.complete) {
      agg.rankable++;
      agg.pnl += s.equity - s.bot.starting_balance;
      agg.staked += s.bot.starting_balance;
    } else {
      agg.pending++;
    }
    byStrategy.set(id, agg);
  }

  // One strategy across the board means the rollup restates the cards below.
  if (byStrategy.size < 2) { el.innerHTML = ''; return; }

  // A strategy is only ranked when *every* one of its accounts is marked.
  // Ranking a subtotal from the complete accounts would order strategies on
  // figures covering different fractions of their books -- a 2-of-3 subtotal
  // sitting above a fully-marked rival says nothing about which is ahead.
  // Partial strategies still show their subtotal, explicitly labelled with the
  // coverage it represents, but are excluded from ordering and parked after
  // the ranked ones.
  el.innerHTML = [...byStrategy.values()]
    .sort((a, b) => {
      const aFull = a.pending === 0;
      const bFull = b.pending === 0;
      if (aFull !== bFull) return aFull ? -1 : 1;
      if (!aFull) return a.id.localeCompare(b.id);
      return b.pnl - a.pnl;
    })
    .map(a => {
      const full = a.pending === 0;
      const pct = a.staked ? (a.pnl / a.staked) * 100 : 0;
      const accounts = `${a.accounts} account${a.accounts === 1 ? '' : 's'}`;
      if (full) {
        return `<div class="strat-tile">
          <span class="strat-name">${escapeHtml(a.id)}</span>
          <span class="${pnlClass(a.pnl)}"> ${fmtMoney(a.pnl)}</span>
          <span class="strat-meta"> (${pct >= 0 ? '+' : '−'}${Math.abs(pct).toFixed(2)}%) · ${accounts}</span>
        </div>`;
      }
      // Nothing marked at all: there is no subtotal to show, partial or not.
      const subtotal = a.rankable
        ? `<span class="${pnlClass(a.pnl)}"> ${fmtMoney(a.pnl)}</span>
           <span class="strat-meta"> (${pct >= 0 ? '+' : '−'}${Math.abs(pct).toFixed(2)}%) subtotal</span>`
        : '';
      return `<div class="strat-tile">
        <span class="strat-name">${escapeHtml(a.id)}</span>
        ${subtotal}
        <span class="strat-meta bot-unmarked"> · ${a.rankable}/${a.accounts} marked — unranked</span>
      </div>`;
    }).join('');
}

// A roster fetch failure outranks anything the cards have to say: whatever is
// on screen came from an earlier successful poll and is no longer current.
function botsStatusLine(suffix) {
  const last = botsData?.as_of ? formatBotLastTrade(botsData.as_of) : 'unavailable';
  if (botsError) return `roster unavailable — ${botsError} · showing last known · last verified ${last}`;
  if (botsData && !botsRosterFresh(Date.now())) return `roster stale · last verified ${last}`;
  return suffix;
}

// Display only: retain the original trade timestamp and financial history.
const botTradeDateFormat = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', year: 'numeric', month: 'short', day: 'numeric',
  hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true,
  timeZoneName: 'short',
});
function formatBotLastTrade(value) {
  if (value == null || (typeof value === 'string' && !value.trim())) return 'Not recorded';
  if (typeof value !== 'string' && typeof value !== 'number') return 'Invalid timestamp';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return 'Invalid timestamp';
  return `${botTradeDateFormat.format(date)} (New York)`;
}

function renderBots() {
  if (typeof window !== 'undefined' && window.oneClockDashboard && !window.oneClockDashboard.isLive()) return;
  if (!botsData) {
    if (botsError) {
      document.getElementById('bots-status').textContent = botsStatusLine('');
    }
    return;
  }
  const grid = document.getElementById('bots-grid');
  const bots = botsData.bots || [];

  liveQuotes.setBotPositions(bots.filter(b => !b.account_closed && b.account_summary?.status !== 'closed')
    .flatMap(b => b.positions.map(p => p.sym)));

  if (!bots.length) {
    grid.innerHTML = '';
    // Clear the rollup too, or tiles from the last populated render survive
    // the liquidation of the final bot and read as live.
    document.getElementById('bots-by-strategy').innerHTML = '';
    document.getElementById('bots-status').textContent =
      botsStatusLine('no automated accounts registered yet');
    if (typeof renderBotFloor === 'function') renderBotFloor([], botsData, botMark);
    return;
  }

  const now = Date.now();
  const rosterFresh = botsRosterFresh(now);
  const scored = bots.map(b => scoreBot(b, now, rosterFresh));
  const active = scored.filter(s => s.status === 'active').sort((a, b) => {
    if (a.complete !== b.complete) return a.complete ? -1 : 1;
    if (a.complete) return b.returnPct - a.returnPct;
    return a.bot.alias.localeCompare(b.bot.alias);
  });
  const retired = scored.filter(s => s.status === 'retired');
  const closed = scored.filter(s => s.status === 'closed');
  const unknown = scored.filter(s => !['active', 'retired', 'closed'].includes(s.status));
  const rankable = active.filter(s => s.complete);
  const best = rankable[0]?.returnPct;
  renderStrategyRollup(active);

  function card({ bot, status, equity, returnPct, complete, final }) {
    const summary = bot.account_summary;
    const pnl = complete ? equity - bot.starting_balance : null;
    const pct = returnPct;
    const dir = !complete ? 'flat' : pnl > 0 ? 'up' : pnl < 0 ? 'down' : 'flat';
    const isLeader = status === 'active' && complete && rankable.length > 1 && pct === best;
    let label = '';
    if (status === 'closed') label = final && complete ? 'Closed · final return' : 'Closed · final return pending verification';
    if (status === 'retired') label = bot.positions.length ? 'Retired · exits only' : 'Retired · flat';
    if (!['active', 'retired', 'closed'].includes(status)) {
      label = 'Runner status unverified';
      if (summary?.runner_verified_at) label += ' · last confirmed ' + escapeHtml(formatBotLastTrade(summary.runner_verified_at));
    }

    const staleValue = !complete && summary?.verified_at
      && (summary.valuation_status === 'stale' || summary.valuation_status === 'verified');
    const previous = lastSeenBotValuations.get(bot.username);
    const observed = summary?.verified_at || previous?.at;
    const lastEquity = Number.isFinite(summary?.equity) ? summary.equity : previous?.equity;
    const posRows = bot.positions.map(p => {
      const mark = status === 'closed' ? null : botMark(p.sym);
      const mult = p.multiplier ?? 100;
      const ppnl = mark != null && p.avg_price != null
        ? (mark - p.avg_price) * p.qty * mult : null;
      const label = p.instrument_type === 'share'
        ? escapeHtml(p.sym)
        : escapeHtml(`${occRoot(p.sym || p.symbol) || p.underlying || 'QQQ'} ${p.exp || ''} ${p.strike} ${p.type === 'call' ? 'C' : 'P'}`);
      return `<tr>
        <td>${label}</td>
        <td>${p.qty > 0 ? '+' : ''}${p.qty}</td>
        <td>${p.avg_price != null ? fmtQ(p.avg_price) : '—'}</td>
        <td>${mark != null ? fmtQ(mark) : '—'}</td>
        <td class="${ppnl != null ? pnlClass(ppnl) : ''}">${ppnl != null ? fmtMoney(ppnl) : '—'}</td>
      </tr>`;
    }).join('');

    const state = status === 'active' && bot.strategy_state && typeof bot.strategy_state === 'object'
      ? bot.strategy_state : null;
    const stateText = state
      ? `<div class="bot-strategy-state">${[
          state.signal_date ? `Bar ${escapeHtml(String(state.signal_date))}` : '',
          state.signal ? `Signal ${escapeHtml(String(state.signal))}` : '',
          state.close != null ? `Close ${Number(state.close).toFixed(2)}` : '',
          state.sma != null ? `SMA ${Number(state.sma).toFixed(2)}` : '',
          state.target ? `Target ${escapeHtml(String(state.target))}` : '',
          state.position ? `Position ${escapeHtml(String(state.position))}` : '',
          state.reason ? escapeHtml(String(state.reason)) : '',
        ].filter(Boolean).join(' · ')}</div>`
      : '';

    return `<div class="bot-card${isLeader ? ' leader' : ''}">
      <h4><span>${escapeHtml(bot.alias)}</span><span class="bot-user">${escapeHtml(bot.username)}</span></h4>
      <div class="bot-strategy">${bot.strategy_id ? escapeHtml(bot.strategy_id) : 'no strategy recorded'}</div>
      ${label ? `<div class="bot-strategy">${label}</div>` : ''}
      ${summary?.settlement_status === 'pending' ? '<div class="bot-unmarked">Settlement pending</div>' : ''}
      ${stateText}
      <div class="bot-equity">${complete ? `$${equity.toFixed(2)}` : '<span class="bot-unmarked">pending</span>'}</div>
      <div class="bot-pnl ${dir}">${complete
        ? `${fmtMoney(pnl)} (${pct >= 0 ? '+' : '−'}${Math.abs(pct).toFixed(2)}%)`
        : (staleValue ? '<span class="bot-unmarked">last verified value only · unranked</span>'
          : '<span class="bot-unmarked">valuation pending verification</span>')}</div>
      <div class="bot-meta">
        Cash ${bot.balance_cash < 0 ? '−$' + Math.abs(bot.balance_cash).toFixed(2) : '$' + bot.balance_cash.toFixed(2)} · ${bot.trade_count} trade${bot.trade_count === 1 ? '' : 's'}
        <br><span class="bot-last-trade">Last trade: ${escapeHtml(formatBotLastTrade(bot.last_trade_ts))}</span>
        <br>Last verified valuation: ${observed
          ? `${!complete && Number.isFinite(lastEquity) ? '$' + lastEquity.toFixed(2) + ' · ' : ''}${escapeHtml(formatBotLastTrade(observed))}`
          : 'Unavailable'}
      </div>
      ${bot.positions.length
        ? `<table><tr><th>Contract</th><th>Pos</th><th>Avg</th><th>Mark</th><th>PnL</th></tr>${posRows}</table>`
        : '<div class="bot-nopos">flat — no open positions</div>'}
    </div>`;
  }
  const group = (title, rows) => rows.length
    ? `<h3 class="bots-group">${title}</h3>${rows.map(card).join('')}` : '';
  grid.innerHTML = active.map(card).join('') + group('Retired accounts', retired)
    + group('Account history', closed) + group('Status unavailable', unknown);

  // Floor / session-lane views (js/bot-floor.js) draw from the same scored
  // roster; they are no-ops while the card view is selected.
  if (typeof renderBotFloor === 'function') renderBotFloor([...active, ...retired.filter(s => s.bot.positions.length)], botsData, botMark);

  const asOf = botsData.as_of ? new Date(botsData.as_of).toLocaleTimeString() : '—';
  document.getElementById('bots-status').textContent =
    botsStatusLine(`${bots.length} account${bots.length === 1 ? '' : 's'} · updated ${asOf}`);
}
