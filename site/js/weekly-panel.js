// Weekly tab — the weekly-archive chains (PR #464) for every collected
// underlying. Classic script, loaded after shared/weekly-chain.js,
// shared/csv-ranges.js (parseCsv, oiBucket), shared/heatmap.js (fmtOI, fmtQ)
// and shared/chain.js (relativeOiRanges); mounted by showTab on first open.
//
// Three views of the same archive, one question each:
//   Rack       what does this expiry's chain look like at this capture?
//              (the 0DTE heatmap's form; a tape of every capture above it)
//   Countdown  how did open interest build toward this expiry?
//              (one column per session: OI is prior-day settled, so a
//              session has one OI reading)
//   Ledger     what happened to one contract's premium until expiry?
// Every reading is an archived snapshot with its capture time and its
// availability (the archive object's Last-Modified). Nothing is live and
// nothing is interpolated; any cell opens to every archived field.

const WEEKLY_REFRESH_MS = 120000;
const WEEKLY_VIEWS = { rack: 'Rack', countdown: 'Countdown', ledger: 'Ledger' };
const weeklyState = {
  symbol: 'QQQ', view: 'rack', index: null, indexError: null, expiry: null, snap: null,
  contract: null, side: 'call', cache: new Map(), checkedAt: null, timer: null, visible: false, loading: 0, indexRequest: 0,
};

function weeklyEsc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function weeklyEl(id) { return document.getElementById(id); }
function weeklySaved(name, value) {
  try {
    if (value === undefined) return localStorage.getItem('weekly-' + name);
    localStorage.setItem('weekly-' + name, value);
  } catch { /* storage unavailable: selection is not remembered */ }
  return null;
}
function weeklyToday() {
  return new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' });
}
function weeklyDay(iso) {
  return new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
}
function weeklyPrice(v) { return v == null ? '—' : v.toFixed(2); }

async function weeklyFetchIndex() {
  const symbol = weeklyState.symbol;
  const request = ++weeklyState.indexRequest;
  try {
    const resp = await fetch(`${BROWSER_DATA}/${weeklyIndexPath(symbol)}?_=${Date.now()}`);
    if (!resp.ok && resp.status !== 404) throw new Error(`HTTP ${resp.status}`);
    const index = resp.status === 404 ? { expiries: [], rejected: 0 } : weeklyIndex(await resp.json(), symbol);
    if (request !== weeklyState.indexRequest) return false;
    if (index.error) throw new Error(index.error);
    weeklyState.index = index;
    weeklyState.indexError = null;
    weeklyState.checkedAt = new Date();
  } catch (e) {
    if (request !== weeklyState.indexRequest) return false;
    weeklyState.indexError = `index could not be loaded (${e.message})`;
  }
  return true;
}

// One immutable snapshot, cached by key; records the archive's Last-Modified.
async function weeklyLoadSnapshot(meta, symbol) {
  if (weeklyState.cache.has(meta.key)) return weeklyState.cache.get(meta.key);
  const entry = { ...meta, symbol, rows: null, error: null, lastModified: null };
  try {
    const resp = await fetch(`${BROWSER_DATA}/${meta.key}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    entry.lastModified = resp.headers.get('Last-Modified');
    const shaped = normalizeWeeklySnapshot(parseCsv(await resp.text()), meta, entry.symbol);
    if (shaped.error) throw new Error(shaped.error);
    Object.assign(entry, { rows: shaped.rows, format: shaped.format, spot: shaped.spot });
    weeklyState.cache.set(meta.key, entry);
  } catch (e) {
    entry.error = e.message;
  }
  return entry;
}

async function weeklyLoadAll(metas, onProgress) {
  const symbol = weeklyState.symbol;
  let done = 0;
  const queue = [...metas];
  const out = new Map();
  const worker = async () => {
    while (queue.length) {
      const meta = queue.shift();
      out.set(meta.key, await weeklyLoadSnapshot(meta, symbol));
      onProgress?.(++done, metas.length);
    }
  };
  await Promise.all([worker(), worker(), worker(), worker()]);
  return metas.map(m => out.get(m.key));
}

function weeklyExpiry() {
  return weeklyState.index?.expiries.find(e => e.expiry === weeklyState.expiry) || null;
}

function weeklySetStatus(text, state = '') {
  const el = weeklyEl('weekly-status');
  el.textContent = text;
  el.dataset.state = state;
}

function weeklyRenderControls() {
  const select = weeklyEl('weekly-expiry');
  const index = weeklyState.index;
  const expiries = index ? index.expiries : [];
  const open = new Set(weeklyOpenExpiries({ expiries }, weeklyToday()).map(e => e.expiry));
  select.innerHTML = expiries.slice().reverse().map(e => {
    const state = open.has(e.expiry) && e.expiry >= weeklyToday() ? '' : ' · expired';
    return `<option value="${weeklyEsc(e.expiry)}">exp ${weeklyEsc(weeklyDay(e.expiry))}${state} · ${e.snapshots.length} snapshot${e.snapshots.length === 1 ? '' : 's'}</option>`;
  }).join('');
  select.disabled = !expiries.length;
  if (weeklyState.expiry) select.value = weeklyState.expiry;
  for (const [view] of Object.entries(WEEKLY_VIEWS)) {
    const b = weeklyEl(`weekly-view-${view}`);
    b.setAttribute('aria-selected', String(view === weeklyState.view));
    b.tabIndex = view === weeklyState.view ? 0 : -1;
  }
}

function weeklyRenderTape() {
  const tape = weeklyEl('weekly-tape');
  const entry = weeklyExpiry();
  if (!entry || weeklyState.view === 'countdown') { tape.innerHTML = ''; tape.hidden = true; return; }
  tape.hidden = false;
  const days = new Map();
  entry.snapshots.forEach((s, i) => { if (!days.has(s.trade)) days.set(s.trade, []); days.get(s.trade).push([s, i]); });
  tape.innerHTML = [...days.entries()].map(([day, list]) =>
    `<div class="weekly-day"><span>${weeklyEsc(weeklyDay(day))} · ${list.length}</span><div class="weekly-ticks">${
      list.map(([s, i]) => `<button type="button" class="weekly-tick" data-i="${i}" aria-pressed="${i === weeklyState.snap}" title="${weeklyEsc(s.time)} ET" aria-label="${weeklyEsc(weeklyDay(day))} ${weeklyEsc(s.time)} ET"></button>`).join('')
    }</div></div>`).join('');
  tape.querySelectorAll('.weekly-tick').forEach(b => {
    b.onclick = () => { weeklyState.snap = Number(b.dataset.i); weeklyRender(); };
  });
}

function weeklyRenderStamp(snapshot) {
  const el = weeklyEl('weekly-stamp');
  if (!snapshot) { el.innerHTML = ''; return; }
  const stamp = weeklyStamp(snapshot, snapshot.lastModified);
  const cadence = snapshot.format === 'timed' ? '15-min archive' : 'hourly archive';
  const days = weeklyCalendarDays(snapshot.trade, snapshot.expiry);
  el.innerHTML = `<span class="weekly-chip" title="An archived capture, not a live quote">snapshot · ${cadence}</span>
    <span><b>${weeklyEsc(stamp.text)}</b></span><span>${weeklyEsc(stamp.age)}</span>
    <span>spot <b>${snapshot.spot ? '$' + weeklyPrice(snapshot.spot) : 'unavailable'}</b></span>
    <span>${days} cal. day${days === 1 ? '' : 's'} to ${weeklyEsc(snapshot.expiry)}</span>
    <span>${snapshot.rows ? snapshot.rows.length + ' rows' : ''}</span>
    <a href="${weeklyEsc(BROWSER_DATA + '/' + snapshot.key)}" target="_blank" rel="noopener">raw CSV</a>`;
}

function weeklyCell(row, side, ranges) {
  const cls = side === 'call' ? 'c' : 'p';
  if (!row) return `<td class="${cls}-cell weekly-absent">·</td>`;
  const bucket = ranges ? oiBucket(row.OpenInterest || 0, ranges['0DTE_Regular'][0][side]) : 0;
  const state = weeklyQuoteState(row);
  const quote = state === 'ok' || state === 'zero_bid' ? `<span class="quote">${fmtQ(row.Bid)} × ${fmtQ(row.Ask)}</span>`
    : `<span class="quote weekly-noquote">${weeklyEsc(WEEKLY_QUOTE_TEXT[state])}</span>`;
  const label = `${row.Type} ${row.Strike}: open interest ${row.OpenInterest ?? 'unknown'}, ${WEEKLY_QUOTE_TEXT[state]}`;
  return `<td class="${side}-cell ${cls}${bucket} weekly-cell" tabindex="0" role="button" data-sym="${weeklyEsc(row.OptionSymbol)}" aria-label="${weeklyEsc(label)}">${
    row.OpenInterest == null ? '—' : fmtOI(row.OpenInterest) || '0'}${quote}</td>`;
}

function weeklyRenderRack(snapshot) {
  const view = weeklyEl('weekly-view');
  if (snapshot.error) { view.innerHTML = `<p class="weekly-empty">This snapshot can't be shown: ${weeklyEsc(snapshot.error)}.</p>`; return; }
  const byStrike = new Map();
  for (const r of snapshot.rows) {
    if (!byStrike.has(r.Strike)) byStrike.set(r.Strike, {});
    byStrike.get(r.Strike)[r.Type] = r;
  }
  const strikes = [...byStrike.keys()].sort((a, b) => b - a);
  const atm = snapshot.spot ? strikes.reduce((a, k) => Math.abs(k - snapshot.spot) < Math.abs(a - snapshot.spot) ? k : a, strikes[0]) : null;
  const ranges = relativeOiRanges(snapshot.rows);
  view.innerHTML = `<div class="weekly-scroll weekly-rack-scroll"><table class="weekly-rack"><thead><tr><th style="text-align:right">Calls · OI · bid × ask</th><th>Strike</th><th style="text-align:left">Puts</th></tr></thead><tbody>${
    strikes.map(k => `<tr class="${k === atm ? 'atm-row' : ''}">${weeklyCell(byStrike.get(k).call, 'call', ranges)}<td class="strike-cell${k === atm ? ' atm' : ''}">${k}${k === atm ? ' ★' : ''}</td>${weeklyCell(byStrike.get(k).put, 'put', ranges)}</tr>`).join('')
  }</tbody></table></div><p class="weekly-note">OI colours are relative to this snapshot. OI is prior-day settled positioning. Select a cell for every archived field.</p>`;
  weeklyWireCells(view, snapshot);
  // Centre the ATM strike inside the rack's own scroller, never by scrolling the page.
  const scroller = view.querySelector('.weekly-rack-scroll');
  const atmRow = view.querySelector('.atm-row');
  if (scroller && atmRow) scroller.scrollTop = Math.max(0, atmRow.offsetTop - scroller.clientHeight / 2);
}

function weeklyWireCells(container, snapshot) {
  container.querySelectorAll('.weekly-cell').forEach(td => {
    const open = () => weeklyShowDetail(snapshot, td.dataset.sym);
    td.onclick = open;
    td.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } };
  });
}

function weeklyShowDetail(snapshot, optionSymbol) {
  const row = snapshot.rows?.find(r => r.OptionSymbol === optionSymbol);
  const pane = weeklyEl('weekly-detail');
  if (!row) { pane.hidden = true; return; }
  weeklyState.contract = optionSymbol;
  const fields = Object.keys(row).filter(k => !['TradeDate'].includes(k));
  pane.hidden = false;
  pane.innerHTML = `<h3>${weeklyEsc(row.OptionSymbol)} <span class="weekly-chip">${weeklyEsc(WEEKLY_QUOTE_TEXT[weeklyQuoteState(row)])}</span></h3>
    <p class="weekly-note">From ${weeklyEsc(snapshot.key)} (${weeklyEsc(weeklyStamp(snapshot, snapshot.lastModified).text)}).${
      snapshot.format === 'timed' ? '' : ' Hourly-archive rows carry no per-quote times.'}</p>
    <dl>${fields.map(k => `<dt>${weeklyEsc(k)}</dt><dd>${row[k] == null ? '<i>blank</i>' : weeklyEsc(row[k])}</dd>`).join('')}</dl>
    <div class="weekly-actions"><button type="button" id="weekly-open-ledger">Ledger for this contract</button>
    <button type="button" id="weekly-close-detail">Close</button></div>`;
  weeklyEl('weekly-open-ledger').onclick = () => { weeklyState.view = 'ledger'; weeklySaved('view', 'ledger'); weeklyRender(); };
  weeklyEl('weekly-close-detail').onclick = () => { pane.hidden = true; };
  pane.querySelector('h3').tabIndex = -1;
  pane.querySelector('h3').focus();
}

async function weeklyRenderCountdown(entry) {
  const view = weeklyEl('weekly-view');
  const metas = weeklyLastPerSession(entry.snapshots);
  view.innerHTML = '<p class="weekly-empty">Loading each session’s last snapshot…</p>';
  const token = ++weeklyState.loading;
  const snaps = await weeklyLoadAll(metas);
  if (token !== weeklyState.loading) return;
  const side = weeklyState.side;
  const usable = snaps.filter(s => s.rows);
  const strikes = [...new Set(usable.flatMap(s => s.rows.map(r => r.Strike)))].sort((a, b) => b - a);
  const ranges = relativeOiRanges(usable.flatMap(s => s.rows.filter(r => r.Type === side)));
  const cls = side === 'call' ? 'c' : 'p';
  view.innerHTML = `<div class="weekly-side" role="group" aria-label="Side">${['call', 'put'].map(s =>
    `<button type="button" data-side="${s}" aria-pressed="${s === side}">${s === 'call' ? 'Calls' : 'Puts'}</button>`).join('')}</div>
    <div class="weekly-scroll"><table class="weekly-board"><thead><tr><th>Strike</th>${snaps.map(s =>
      `<th scope="col">${weeklyEsc(weeklyDay(s.trade))}<br><span>${weeklyCalendarDays(s.trade, s.expiry)} cal. days · ${weeklyEsc(s.time.slice(0, 5))}</span></th>`).join('')}</tr></thead><tbody>${
    strikes.map(k => `<tr><th scope="row" class="strike-cell">${k}</th>${snaps.map(s => {
      if (!s.rows) return `<td class="weekly-absent" title="${weeklyEsc(s.error)}">unreadable</td>`;
      const r = s.rows.find(x => x.Strike === k && x.Type === side);
      if (!r) return `<td class="weekly-absent" title="${weeklyEsc(weeklyAbsence(s, k, s.symbol))}">·</td>`;
      const bucket = ranges ? oiBucket(r.OpenInterest || 0, ranges['0DTE_Regular'][0][side]) : 0;
      return `<td class="${cls}${bucket} weekly-num" title="${weeklyEsc(r.OptionSymbol)} · OI ${weeklyEsc(r.OpenInterest)} at ${weeklyEsc(s.time)}">${r.OpenInterest == null ? '—' : weeklyEsc(r.OpenInterest.toLocaleString('en-US'))}</td>`;
    }).join('')}</tr>`).join('')}</tbody></table></div>
    <p class="weekly-note">One column per session that has snapshots: its last capture. Open interest is prior-day settled, so it changes between sessions, not within one. “·” means no row for that strike at that capture (hover for why). Colours are relative to this board.</p>`;
  view.querySelectorAll('[data-side]').forEach(b => { b.onclick = () => { weeklyState.side = b.dataset.side; weeklyRender(); }; });
}

async function weeklyRenderLedger(entry) {
  const view = weeklyEl('weekly-view');
  const token = ++weeklyState.loading;
  view.innerHTML = '<p class="weekly-empty" id="weekly-ledger-progress">Loading snapshots…</p>';
  const snaps = await weeklyLoadAll(entry.snapshots, (n, total) => {
    const p = weeklyEl('weekly-ledger-progress');
    if (p && token === weeklyState.loading) p.textContent = `Loading snapshots: ${n} of ${total}`;
  });
  if (token !== weeklyState.loading) return;
  const contracts = new Map();
  for (const s of snaps) for (const r of s.rows || []) contracts.set(r.OptionSymbol, r);
  const list = [...contracts.values()].sort((a, b) => a.Strike - b.Strike || a.Type.localeCompare(b.Type));
  if (!list.length) { view.innerHTML = '<p class="weekly-empty">No readable snapshots for this expiry.</p>'; return; }
  if (!contracts.has(weeklyState.contract)) {
    const first = snaps.find(s => s.rows && s.spot) || snaps.find(s => s.rows);
    const atm = first.rows.reduce((a, r) => Math.abs(r.Strike - first.spot) < Math.abs(a.Strike - first.spot) ? r : a, first.rows[0]);
    weeklyState.contract = (first.rows.find(r => r.Strike === atm.Strike && r.Type === 'call') || atm).OptionSymbol;
  }
  const ledger = weeklyLedger(snaps, weeklyState.contract);
  const firstAsk = ledger.find(p => p.row?.Ask != null)?.row.Ask ?? null;
  const vals = ledger.flatMap(p => p.row ? [p.row.Bid, p.row.Ask] : []).filter(v => v != null);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const W = 720, H = 190, L = 44, R = 8, T = 10, B = 24;
  const x = i => L + i * (W - L - R) / Math.max(1, ledger.length - 1);
  const y = v => T + (hi - v) / ((hi - lo) || 1) * (H - T - B);
  let marks = '', prev = '';
  ledger.forEach((p, i) => {
    if (p.snapshot.trade !== prev) {
      prev = p.snapshot.trade;
      marks += `<line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${H - B}" class="weekly-daysep"/><text x="${x(i) + 3}" y="${H - 8}">${weeklyEsc(weeklyDay(prev))}</text>`;
    }
    if (p.row && p.row.Bid != null && p.row.Ask != null) {
      marks += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(p.row.Ask)}" y2="${y(p.row.Bid)}" class="weekly-band"><title>${weeklyEsc(p.snapshot.trade)} ${weeklyEsc(p.snapshot.time)} bid ${p.row.Bid} ask ${p.row.Ask}</title></line>`;
    } else {
      marks += `<text x="${x(i) - 3}" y="${H - B - 3}" class="weekly-gap"><title>${weeklyEsc(p.reason || WEEKLY_QUOTE_TEXT[weeklyQuoteState(p.row)])}</title>×</text>`;
    }
  });
  const chart = vals.length ? `<svg viewBox="0 0 ${W} ${H}" class="weekly-chart" role="img" aria-label="Bid to ask range of ${weeklyEsc(weeklyState.contract)} at each archived snapshot; the table below has every value">
    <text x="2" y="${y(hi) + 4}">${weeklyPrice(hi)}</text><text x="2" y="${y(lo) + 4}">${weeklyPrice(lo)}</text>${marks}</svg>` : '<p class="weekly-empty">No two-sided quote for this contract in any snapshot.</p>';
  const rows = ledger.map(p => {
    const s = p.snapshot, r = p.row;
    const when = `${weeklyDay(s.trade)} ${s.time}`;
    if (!r) return `<tr><td>${weeklyEsc(when)}</td><td>${weeklyPrice(s.spot)}</td><td colspan="7" class="weekly-absent">${weeklyEsc(p.reason)}</td></tr>`;
    const vsEntry = r.Bid != null && firstAsk ? `${((r.Bid / firstAsk - 1) * 100).toFixed(0)}%` : '—';
    return `<tr><td>${weeklyEsc(when)}</td><td>${weeklyPrice(s.spot)}</td><td>${weeklyPrice(r.Bid)}</td><td>${weeklyPrice(r.Ask)}</td><td>${vsEntry}</td><td>${weeklyEsc(WEEKLY_QUOTE_TEXT[weeklyQuoteState(r)])}</td><td>${weeklyEsc(r.BidReceivedAt || '—')}</td><td>${weeklyEsc(r.OpenInterest ?? '—')}</td><td>${r.IV == null ? '—' : r.IV.toFixed(3)}</td></tr>`;
  }).join('');
  view.innerHTML = `<div class="weekly-ledger-head"><label>Contract <select id="weekly-contract">${list.map(r =>
      `<option value="${weeklyEsc(r.OptionSymbol)}">${r.Strike} ${r.Type}</option>`).join('')}</select></label>
    <button type="button" id="weekly-ledger-csv">Download ledger CSV</button></div>
    ${chart}
    <div class="weekly-scroll"><table class="weekly-ledger"><thead><tr><th>Captured (ET)</th><th>Spot</th><th>Bid</th><th>Ask</th><th>Bid vs first ask</th><th>Quote</th><th>Bid received</th><th>OI</th><th>IV</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="weekly-note">Every archived capture of this expiry, in order. Bars are bid–ask ranges; × marks a capture with no two-sided quote (reason in the table). “Bid vs first ask” compares each bid with the first archived ask, as a holding would be marked; it is not a fill.</p>`;
  const sel = weeklyEl('weekly-contract');
  sel.value = weeklyState.contract;
  sel.onchange = () => { weeklyState.contract = sel.value; weeklyRender(); };
  weeklyEl('weekly-ledger-csv').onclick = () => weeklyDownloadLedger(ledger);
}

function weeklyDownloadLedger(ledger) {
  const cols = ['TradeDate', 'Expiration', 'Strike', 'Type', 'OptionSymbol', 'DTE', 'OpenInterest', 'Volume', 'Bid', 'Mid',
    'Ask', 'Last', 'IV', 'Delta', 'Gamma', 'Theta', 'Vega', 'UnderlyingPrice', ...WEEKLY_TIME_COLUMNS];
  const cell = v => v == null ? '' : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const lines = [['CaptureKey', 'CapturedET', 'Absent', ...cols].join(',')];
  for (const p of ledger) {
    lines.push([p.snapshot.key, `${p.snapshot.trade} ${p.snapshot.time}`, p.row ? '' : p.reason,
      ...cols.map(c => p.row ? p.row[c] : '')].map(cell).join(','));
  }
  const url = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], { type: 'text/csv' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: `${weeklyState.contract}-ledger.csv` });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function weeklyRender() {
  const token = ++weeklyState.loading;
  weeklyRenderControls();
  const view = weeklyEl('weekly-view');
  const lastCheck = weeklyState.checkedAt?.toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit' });
  const failure = weeklyState.indexError && (lastCheck ? `${weeklyState.indexError} · last successful check ${lastCheck} ET` : weeklyState.indexError);
  if (failure && !weeklyState.index?.expiries.length) {
    weeklyRenderTape(); weeklyRenderStamp(null);
    view.innerHTML = `<p class="weekly-empty">${weeklyEsc(weeklyState.symbol)} weekly snapshots are unavailable: ${weeklyEsc(weeklyState.indexError)}.</p>`;
    weeklySetStatus(failure, 'stale');
    return;
  }
  const entry = weeklyExpiry();
  if (!entry) {
    weeklyRenderTape(); weeklyRenderStamp(null);
    view.innerHTML = `<p class="weekly-empty">No ${weeklyEsc(weeklyState.symbol)} weekly snapshots yet. The collector archives every listed expiry 1–5 sessions out (and next week’s weekly, Wednesday–Friday) every 15 minutes of the regular session; the first ones appear here after its first session.</p>`;
    weeklySetStatus('no snapshots yet', 'stale');
    weeklyEl('weekly-detail').hidden = true;
    return;
  }
  if (weeklyState.snap == null || weeklyState.snap >= entry.snapshots.length) weeklyState.snap = entry.snapshots.length - 1;
  weeklyRenderTape();
  const rejected = weeklyState.index.rejected ? ` · ${weeklyState.index.rejected} index entr${weeklyState.index.rejected === 1 ? 'y' : 'ies'} ignored (wrong underlying or expiry)` : '';
  weeklySetStatus(failure || `index checked ${lastCheck} ET${rejected}`, failure ? 'stale' : 'retained');
  if (weeklyState.view === 'countdown') { weeklyRenderStamp(null); weeklyEl('weekly-detail').hidden = true; await weeklyRenderCountdown(entry); return; }
  if (weeklyState.view === 'ledger') { weeklyRenderStamp(null); weeklyEl('weekly-detail').hidden = true; await weeklyRenderLedger(entry); return; }
  const snapshot = await weeklyLoadSnapshot(entry.snapshots[weeklyState.snap], weeklyState.symbol);
  if (token !== weeklyState.loading) return;
  weeklyRenderStamp(snapshot);
  weeklyRenderRack(snapshot);
}

async function weeklySelectSymbol(symbol) {
  ++weeklyState.loading;
  weeklyState.symbol = WEEKLY_UNDERLYINGS.includes(symbol) ? symbol : 'QQQ';
  weeklySaved('symbol', weeklyState.symbol);
  Object.assign(weeklyState, { index: null, indexError: null, checkedAt: null, expiry: null, snap: null, contract: null });
  weeklyRenderControls();
  weeklyRenderTape();
  weeklyRenderStamp(null);
  weeklySetStatus('loading');
  weeklyEl('weekly-detail').hidden = true;
  weeklyEl('weekly-view').innerHTML = '<p class="weekly-empty">Loading…</p>';
  if (!await weeklyFetchIndex()) return;
  weeklyChooseExpiry();
  await weeklyRender();
}

function weeklyChooseExpiry() {
  if (weeklyExpiry()) return;
  weeklyState.snap = null;
  const open = weeklyOpenExpiries(weeklyState.index || { expiries: [] }, weeklyToday());
  weeklyState.expiry = open[0]?.expiry ?? null;
}

async function weeklyRefresh() {
  if (!weeklyState.visible) return;
  const previous = weeklyState.index;
  if (!await weeklyFetchIndex()) return;
  const before = previous?.expiries.find(e => e.expiry === weeklyState.expiry);
  const follow = before && weeklyState.snap === before.snapshots.length - 1;
  weeklyChooseExpiry();
  const next = weeklyExpiry();
  if (follow && before.expiry === next?.expiry) weeklyState.snap = next.snapshots.length - 1;
  await weeklyRender();
}

function weeklyPanelVisible(visible) {
  const returning = visible && !weeklyState.visible;
  weeklyState.visible = visible;
  if (returning && weeklyState.checkedAt) weeklyRefresh();
  clearInterval(weeklyState.timer);
  weeklyState.timer = visible ? setInterval(weeklyRefresh, WEEKLY_REFRESH_MS) : null;
}

function loadWeeklyPanel() {
  const sym = weeklyEl('weekly-underlying');
  sym.innerHTML = WEEKLY_UNDERLYINGS.map(s => `<option value="${s}">${weeklyEsc(WEEKLY_LABELS[s] || s)}</option>`).join('');
  const saved = weeklySaved('symbol');
  const savedView = weeklySaved('view');
  if (savedView && WEEKLY_VIEWS[savedView]) weeklyState.view = savedView;
  sym.value = WEEKLY_UNDERLYINGS.includes(saved) ? saved : 'QQQ';
  sym.onchange = () => weeklySelectSymbol(sym.value);
  weeklyEl('weekly-expiry').onchange = e => {
    Object.assign(weeklyState, { expiry: e.target.value, snap: null });
    weeklyEl('weekly-detail').hidden = true;
    weeklyRender();
  };
  const tabs = Object.keys(WEEKLY_VIEWS);
  for (const view of tabs) {
    const b = weeklyEl(`weekly-view-${view}`);
    b.onclick = () => { weeklyState.view = view; weeklySaved('view', view); weeklyRender(); };
    b.onkeydown = e => {
      const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (!step) return;
      const next = tabs[(tabs.indexOf(view) + step + tabs.length) % tabs.length];
      weeklyEl(`weekly-view-${next}`).focus();
      weeklyEl(`weekly-view-${next}`).click();
    };
  }
  weeklyPanelVisible(true);
  weeklySelectSymbol(sym.value);
}

if (typeof module !== 'undefined') {
  module.exports = { weeklyState, loadWeeklyPanel, weeklyPanelVisible, weeklySelectSymbol, weeklyRender, weeklyEsc };
}
