// tab switching — extracted from docs/index.html (B2, readability quest,
// Nov 2026). Classic script, loaded by index.html in the same position the
// inline section occupied, so the page's script order — and the shared global
// scope — is unchanged. No ESM conversion.
// `historyLoaded` is declared here and assigned by the historical panel
// (loadHistoryManifest failure path) — the page's shared scope keeps it
// visible to the later section, same mechanism as `ranges` (slice 3) and
// `lastTs`/`lastData` (slice 5). `loadHistoryManifest` and `setBotsPolling`
// are defined by the later historical / bot sections and are only called
// at runtime, after all scripts load. `loadNewsPanel` is defined by
// js/news-panel.js, loaded just before this file. `loadNasdaqPanel` is defined
// by js/nasdaq-panel.js, loaded just before this file. `showTab` is wired up by boot.
// ── tab switching ────────────────────────────────────────────────────────────
let historyLoaded = false;
// The News panel (js/news-panel.js) mounts once, on first open, like history.
let newsLoaded = false;
// The Crypto panel (js/crypto-panel.js) mounts once, on first open, like news.
let cryptoLoaded = false;
// The Stocks panel (js/nasdaq-panel.js) mounts once, on first open, like News.
let nasdaqLoaded = false;
// The Weekly panel (js/weekly-panel.js) mounts once, on first open, and only
// refreshes its archive index while its tab is on screen.
let weeklyLoaded = false;

// tab id -> [panel element id, tab button id]
const TABS = {
  live:    ['live-panel',    'tab-live'],
  history: ['history-panel', 'tab-history'],
  bots:    ['bots-panel',    'tab-bots'],
  squeeze: ['squeeze-panel', 'tab-squeeze'],
  news:    ['news-panel',    'tab-news'],
  crypto:  ['crypto-panel',  'tab-crypto'],
  nasdaq: ['nasdaq-panel',  'tab-nasdaq'],
  weekly: ['weekly-panel',  'tab-weekly'],
};

function showTab(tab) {
  if (!TABS[tab]) tab = 'live';
  for (const [name, [panelId, btnId]] of Object.entries(TABS)) {
    const active = name === tab;
    document.getElementById(panelId).classList.toggle('hidden', !active);
    document.getElementById(btnId).classList.toggle('active', active);
  }
  if (tab === 'history' && !historyLoaded) {
    historyLoaded = true;
    loadHistoryManifest();
  }
  if (tab === 'news' && !newsLoaded) {
    newsLoaded = true;
    loadNewsPanel();
  }
  // OA-253 I5: the Fed Watch button and screen (js/fed-watch.js) show only with the News tab.
  if (typeof FedWatch !== 'undefined' && FedWatch.instance) FedWatch.instance.sync(tab === 'news');
  if (tab === 'crypto' && !cryptoLoaded) {
    cryptoLoaded = true;
    loadCryptoPanel();
  }
  if (tab === 'nasdaq' && !nasdaqLoaded) {
    nasdaqLoaded = true;
    if (typeof loadNasdaqPanel === 'function') loadNasdaqPanel();
  }
  if (tab === 'weekly' && !weeklyLoaded) {
    weeklyLoaded = true;
    if (typeof loadWeeklyPanel === 'function') loadWeeklyPanel();
  } else if (weeklyLoaded && typeof weeklyPanelVisible === 'function') {
    weeklyPanelVisible(tab === 'weekly');
  }
  // The bot roster is only polled while its tab is on screen -- no point
  // holding an extra request cycle open behind a hidden panel.
  if (typeof PanelMinute !== 'undefined') PanelMinute.refresh(tab);
  const replay = typeof window !== 'undefined' && window.oneClockDashboard?.showTab(tab);
  setBotsPolling(tab === 'bots' && !replay);
}

// boot.js wires the other five tab buttons; the Stocks button is wired here,
// next to the tab map that owns it, so this panel's change stays in its own
// files. Guarded: the tab-switching test drives showTab with a stub document
// that has no tab-nasdaq element, and showTab itself is the wiring boot uses.
if (typeof document !== 'undefined' && document.getElementById) {
  const nasdaqBtn = document.getElementById('tab-nasdaq');
  if (nasdaqBtn) nasdaqBtn.onclick = () => showTab('nasdaq');
}
