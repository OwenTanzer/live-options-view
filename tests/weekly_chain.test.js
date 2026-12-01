// Weekly tab data shaping (site/shared/weekly-chain.js) and its page wiring.
// Synthetic fixtures only (the repository is public).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');

const site = path.join(__dirname, '..', 'site');
const html = fs.readFileSync(path.join(site, 'index.html'), 'utf8');
const w = require('../site/shared/weekly-chain.js');
const hash = rel => createHash('sha256').update(fs.readFileSync(path.join(site, rel))).digest('hex').slice(0, 16);

test('scripts are pinned to their content hashes and the tab exists', () => {
  for (const rel of ['shared/weekly-chain.js', 'js/weekly-panel.js']) {
    assert.ok(html.includes(`${rel}?v=${hash(rel)}`), `${rel} script URL must match its content hash`);
  }
  assert.ok(html.includes('id="tab-weekly"') && html.includes('id="weekly-panel" class="hidden"'));
  assert.ok(html.indexOf('<script src="shared/weekly-chain.js') < html.indexOf('<script src="js/weekly-panel.js'), 'shared logic loads first');
});

test('underlyings, index paths and the proxy allowlist agree', async () => {
  const { WEEKLY_UNDERLYINGS, isPublicBrowserDataKey } = await import('../backend/browser-data.js');
  assert.deepEqual(w.WEEKLY_UNDERLYINGS, WEEKLY_UNDERLYINGS);
  assert.equal(w.weeklyIndexPath('QQQ'), 'manifest.json');
  assert.equal(w.weeklyIndexPath('GOOGL'), 'manifests/weekly/GOOGL.json');
  assert.equal(w.weeklyIndexPath('BTC'), null);
  for (const sym of w.WEEKLY_UNDERLYINGS) {
    assert.ok(isPublicBrowserDataKey(w.weeklyIndexPath(sym)), `${sym} index must be readable`);
    const lower = sym.toLowerCase();
    const key = sym === 'QQQ' ? 'raw/weekly/20261204/qqq_chain_20261130_093107344670.csv'
      : `raw/weekly-${lower}/20261204/${lower}_chain_20261130_093107344670.csv`;
    assert.ok(isPublicBrowserDataKey(key), `${sym} snapshot must be readable`);
    assert.deepEqual(w.parseWeeklyKey(key, sym), { key, expiry: '2026-12-04', trade: '2026-11-30', time: '09:31:07' });
  }
});

test('keys of another underlying, impossible times or a later trade date never parse', () => {
  assert.equal(w.parseWeeklyKey('raw/weekly/20261204/qqq_chain_20261130_093107344670.csv', 'SPY'), null);
  assert.equal(w.parseWeeklyKey('raw/weekly-spy/20261204/qqq_chain_20261130_093107344670.csv', 'SPY'), null);
  assert.equal(w.parseWeeklyKey('raw/weekly-spy/20261204/spy_chain_20261130_246107344670.csv', 'SPY'), null);
  assert.equal(w.parseWeeklyKey('raw/weekly-spy/20261204/spy_chain_20261207_093107344670.csv', 'SPY'), null);
  assert.equal(w.parseWeeklyKey('raw/weekly-spy/20260230/spy_chain_20260227_093107344670.csv', 'SPY'), null);
});

test('index: per-expiry snapshots in order, foreign keys counted and dropped', () => {
  const k = (exp, trade, t) => `raw/weekly-spy/${exp}/spy_chain_${trade}_${t}000001.csv`;
  const doc = { underlying: 'SPY', weekly_expirations: {
    '2026-12-04': [k('20261204', '20261201', '103000'), k('20261204', '20261130', '093000'), k('20261204', '20261130', '093000'),
      k('20261211', '20261130', '093000'), 'raw/weekly/20261204/qqq_chain_20261130_093000000001.csv'],
    '2026-11-27': [k('20261127', '20261124', '153000')],
    '2026-12-11': 'not-a-list',
  } };
  const index = w.weeklyIndex(doc, 'SPY');
  assert.equal(index.error, null);
  assert.deepEqual(index.expiries.map(e => e.expiry), ['2026-11-27', '2026-12-04']);
  assert.deepEqual(index.expiries[1].snapshots.map(s => `${s.trade} ${s.time}`), ['2026-11-30 09:30:00', '2026-12-01 10:30:00']);
  assert.equal(index.rejected, 3, 'wrong expiry folder, QQQ key in SPY index, non-list entry');
  assert.match(w.weeklyIndex({ underlying: 'IWM', weekly_expirations: {} }, 'SPY').error, /belongs to IWM/);
  assert.deepEqual(w.weeklyIndex({ dates: [] }, 'QQQ').expiries, [], 'QQQ manifest without weekly entries is empty, not an error');
  assert.deepEqual(w.weeklyOpenExpiries(index, '2026-11-30').map(e => e.expiry), ['2026-12-04']);
  assert.deepEqual(w.weeklyOpenExpiries(index, '2026-12-20').map(e => e.expiry), ['2026-12-04'], 'after the last expiry: show the last one');
});

const head = 'TradeDate,Expiration,Strike,Type,OptionSymbol,DTE,OpenInterest,Volume,Bid,Mid,Ask,Last,IV,Delta,Gamma,Theta,Vega,UnderlyingPrice';
const meta = { key: 'raw/weekly-spy/20261204/spy_chain_20261130_103000000001.csv', expiry: '2026-12-04', trade: '2026-11-30', time: '10:30:00' };
const row = (o = {}) => ({ TradeDate: '2026-11-30', Expiration: '2026-12-04', Strike: '680', Type: 'call',
  OptionSymbol: 'SPY261204C00680000', DTE: '4', OpenInterest: '120', Volume: '7', Bid: '2.0', Mid: '2.05', Ask: '2.1',
  Last: '', IV: '0.2', Delta: '0.5', Gamma: '', Theta: '', Vega: '', UnderlyingPrice: '680.5',
  BidReceivedAt: '2026-11-30T15:29:58+00:00', AskReceivedAt: '2026-11-30T15:29:59+00:00', BidObservedAt: '', AskObservedAt: '', ...o });

test('snapshot rows: numbers, blanks as null, format, and a mixed file is refused whole', () => {
  const shaped = w.normalizeWeeklySnapshot([row(), row({ Strike: '681', OptionSymbol: 'SPY261204C00681000', Bid: '', Ask: '', Mid: '' })], meta, 'SPY');
  assert.equal(shaped.error, null);
  assert.equal(shaped.format, 'timed');
  assert.equal(shaped.spot, 680.5);
  assert.equal(shaped.rows[0].Bid, 2);
  assert.equal(shaped.rows[0].Last, null, 'blank is null, never zero');
  assert.equal(shaped.rows[0].AskObservedAt, null);
  assert.equal(w.weeklyQuoteState(shaped.rows[1]), 'no_quote');
  const legacy = w.normalizeWeeklySnapshot([Object.fromEntries(head.split(',').map(c => [c, row()[c]]))], meta, 'SPY');
  assert.equal(legacy.format, 'legacy');
  for (const [bad, why] of [[{ OptionSymbol: 'QQQ261204C00680000' }, /not a SPY option/], [{ Expiration: '2026-12-11' }, /expiry/],
    [{ TradeDate: '2026-12-01' }, /trade date/], [{ Type: 'x' }, /call\/put/], [{ Strike: '' }, /positive strike/]]) {
    const out = w.normalizeWeeklySnapshot([row(), row(bad)], meta, 'SPY');
    assert.match(out.error, why);
    assert.deepEqual(out.rows, []);
  }
  assert.match(w.normalizeWeeklySnapshot([], meta, 'SPY').error, /empty/);
});

test('quote states and absence reasons say only what the snapshot proves', () => {
  assert.equal(w.weeklyQuoteState({ Bid: 1, Ask: null }), 'missing_side');
  assert.equal(w.weeklyQuoteState({ Bid: 1.2, Ask: 1.1 }), 'crossed');
  assert.equal(w.weeklyQuoteState({ Bid: 0, Ask: 0.05 }), 'zero_bid');
  assert.equal(w.weeklyQuoteState({ Bid: 1, Ask: 1.1 }), 'ok');
  // QQQ ±$33 of rounded spot; others ±5.5% of spot (the collector's windows).
  assert.ok(!w.weeklyOutsideWindow(633, 600.4, 'QQQ') && w.weeklyOutsideWindow(634, 600.4, 'QQQ'));
  assert.ok(!w.weeklyOutsideWindow(717, 680, 'SPY') && w.weeklyOutsideWindow(718, 680, 'SPY'));
  assert.match(w.weeklyAbsence({ spot: 611, format: 'legacy' }, 653, 'QQQ'), /outside the collected strike window/);
  assert.match(w.weeklyAbsence({ spot: 640, format: 'legacy' }, 653, 'QQQ'), /hourly archive dropped stale quotes/);
  assert.match(w.weeklyAbsence({ spot: 640, format: 'timed' }, 653, 'QQQ'), /not listed/);
});

test('ledger follows one contract and explains every gap; one OI column per session', () => {
  const s1 = { ...meta, symbol: 'SPY', spot: 680, format: 'timed', rows: w.normalizeWeeklySnapshot([row()], meta, 'SPY').rows };
  const s2 = { ...meta, trade: '2026-12-01', time: '09:30:00', symbol: 'SPY', spot: 600, format: 'timed', rows: [] };
  const s3 = { ...meta, trade: '2026-12-01', time: '15:30:00', symbol: 'SPY', rows: null, error: 'HTTP 404' };
  const ledger = w.weeklyLedger([s1, s2, s3], 'SPY261204C00680000');
  assert.equal(ledger[0].row.Ask, 2.1);
  assert.match(ledger[1].reason, /outside the collected strike window/);
  assert.match(ledger[2].reason, /unreadable: HTTP 404/);
  assert.deepEqual(w.weeklyLastPerSession([s1, s2, s3]).map(s => s.time), ['10:30:00', '15:30:00']);
  assert.equal(w.weeklyCalendarDays('2026-11-30', '2026-12-04'), 4);
});

test('stamp states capture time and availability age, or that availability is unknown', () => {
  const now = Date.parse('2026-11-30T15:45:00Z');
  assert.deepEqual(w.weeklyStamp(meta, 'Mon, 30 Nov 2026 15:30:01 GMT', now),
    { text: 'captured 10:30:00 ET · Mon, Nov 30', age: 'available 15 min ago', ageMin: 15 });
  assert.equal(w.weeklyStamp(meta, null, now).age, 'availability time unknown');
});

test('panel escapes archive text before it reaches the page', () => {
  global.document = undefined;
  const panel = require('../site/js/weekly-panel.js');
  assert.equal(panel.weeklyEsc('<img src=x onerror=1>"\''), '&lt;img src=x onerror=1&gt;&quot;&#39;');
});
