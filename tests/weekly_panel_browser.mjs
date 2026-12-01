// Weekly tab in a real browser, desktop and phone, on synthetic archive
// fixtures (the repository is public): QQQ in the hourly legacy format, SPY in
// the 15-minute timed format with a blank quote and hostile text, IWM absent.
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const HEAD = 'TradeDate,Expiration,Strike,Type,OptionSymbol,DTE,OpenInterest,Volume,Bid,Mid,Ask,Last,IV,Delta,Gamma,Theta,Vega,UnderlyingPrice';
const TIMES = ',BidReceivedAt,AskReceivedAt,BidObservedAt,AskObservedAt';
const occ = (sym, exp, type, k) => `${sym}${exp.slice(2).replace(/-/g, '')}${type[0].toUpperCase()}${String(k * 1000).padStart(8, '0')}`;
function csv(sym, trade, exp, spot, strikes, {timed = false, quote = () => [1.1, 1.2], extra = () => ''} = {}) {
  const dte = Math.round((Date.parse(exp) - Date.parse(trade)) / 864e5);
  const lines = [HEAD + (timed ? TIMES : '')];
  for (const k of strikes) for (const type of ['call', 'put']) {
    const [bid, ask] = quote(k, type);
    const mid = bid != null && ask != null ? ((bid + ask) / 2).toFixed(3) : '';
    lines.push([trade, exp, k, type, occ(sym, exp, type, k), dte, 100 + k % 7 * 50, 3, bid ?? '', mid, ask ?? '', '', 0.21, 0.5, '', '', '', spot].join(',') +
      (timed ? ',' + (bid != null ? `${trade}T15:29:58+00:00` : '') + ',' + (ask != null ? `${trade}T15:29:59+00:00` : '') + ',' + extra(k, type) + ',' : ''));
  }
  return lines.join('\n') + '\n';
}
const objects = new Map();
const put = (key, body) => objects.set('/' + key, body);
// QQQ, hourly legacy archive: Mon two captures, Tue one after a $45 drop.
const qk = (trade, t) => `raw/weekly/20261204/qqq_chain_${trade.replace(/-/g, '')}_${t}00000123.csv`;
const qqqKeys = [qk('2026-11-30', '0931'), qk('2026-11-30', '1530'), qk('2026-12-01', '0930')];
put(qqqKeys[0], csv('QQQ', '2026-11-30', '2026-12-04', 652.4, [650, 651, 652, 653, 654]));
put(qqqKeys[1], csv('QQQ', '2026-11-30', '2026-12-04', 652.8, [650, 651, 652, 653, 654]));
put(qqqKeys[2], csv('QQQ', '2026-12-01', '2026-12-04', 607.2, [605, 606, 607, 608]));
put('manifest.json', JSON.stringify({dates: ['2026-11-27'], weekly_expirations: {'2026-12-04': qqqKeys}}));
// SPY, 15-minute timed archive with a blank quote and hostile provider text.
const sk = `raw/weekly-spy/20261204/spy_chain_20261130_103000000456.csv`;
put(sk, csv('SPY', '2026-11-30', '2026-12-04', 680.4, [679, 680, 681], {timed: true,
  quote: k => k === 681 ? [null, null] : [2, 2.1], extra: () => '<img src=x onerror="window.__xss=1">'}));
put('manifests/weekly/SPY.json', JSON.stringify({underlying: 'SPY', weekly_expirations: {'2026-12-04': [sk]}}));

async function run(viewport) {
  const browser = await chromium.launch({headless: true, ...(process.env.CHROME_BIN ? {executablePath: process.env.CHROME_BIN} : {})});
  try {
    const page = await browser.newPage({viewport});
    await page.clock.setFixedTime(new Date('2026-11-30T16:00:00Z'));
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('https://pub-*.r2.dev/**', route => {
      const body = objects.get(new URL(route.request().url()).pathname);
      return route.fulfill({status: body ? 200 : 404, body: body ?? 'missing',
        headers: body ? {'Last-Modified': 'Mon, 30 Nov 2026 15:30:01 GMT',
          'Content-Type': route.request().url().includes('.csv') ? 'text/csv' : 'application/json'} : {}});
    });
    await page.route('https://archive.test/**', route => {
      const path = new URL(route.request().url()).pathname;
      return path.startsWith('/api/') ? route.fulfill({status: 401, body: '{}'})
        : route.fulfill({path: fileURLToPath(new URL('../site' + path, import.meta.url))});
    });
    await page.goto('https://archive.test/index.html');
    await page.locator('#tab-weekly').click();
    const rack = page.locator('#weekly-view table.weekly-rack');
    await rack.waitFor();
    const stamp = () => page.locator('#weekly-stamp').innerText();
    // QQQ: newest capture first, labelled as an hourly-archive snapshot.
    assert.match(await stamp(), /hourly archive/);
    assert.match(await stamp(), /captured 09:30:00 ET · Tue, Dec 1/);
    assert.equal(await page.locator('#weekly-tape .weekly-tick').count(), 3, 'one tick per capture');
    assert.equal(await page.locator('#weekly-view .strike-cell.atm').innerText(), '607 ★');
    // An earlier capture via the tape, then a cell's full detail.
    await page.locator('#weekly-tape .weekly-tick').nth(1).click();
    await page.locator('#weekly-view .strike-cell.atm', {hasText: '653'}).waitFor();
    assert.match(await stamp(), /captured 15:30:00 ET · Mon, Nov 30/);
    await page.locator('#weekly-view .weekly-cell[data-sym="QQQ261204C00653000"]').press('Enter');
    const detail = page.locator('#weekly-detail');
    await detail.locator('h3', {hasText: 'QQQ261204C00653000'}).waitFor();
    assert.match(await detail.innerText(), /UnderlyingPrice[\s\S]*652\.8/);
    assert.match(await detail.innerText(), /Hourly-archive rows carry no per-quote times/);
    // Ledger for that contract: Tuesday's capture is outside the collected window.
    await detail.locator('#weekly-open-ledger').click();
    await page.locator('#weekly-view table.weekly-ledger').waitFor();
    assert.equal(await page.locator('#weekly-contract').inputValue(), 'QQQ261204C00653000');
    assert.equal(await page.locator('table.weekly-ledger tbody tr').count(), 3);
    assert.match(await page.locator('table.weekly-ledger tbody tr').nth(2).innerText(), /outside the collected strike window/);
    assert.equal(await page.locator('.weekly-chart .weekly-band').count(), 2);
    // Countdown: one column per session (its last capture).
    await page.locator('#weekly-view-countdown').click();
    await page.locator('#weekly-view table.weekly-board').waitFor();
    assert.equal(await page.locator('table.weekly-board thead th').count(), 3, 'strike + two sessions');
    const boardOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(boardOverflow <= 0, `countdown keeps its scroll inside the board at ${viewport.width}px (overflow ${boardOverflow}px)`);
    assert.match(await page.locator('table.weekly-board thead').innerText(), /Mon, Nov 30[\s\S]*15:30[\s\S]*Tue, Dec 1/i);
    // SPY: 15-minute archive, blank quote spelled out, provider text escaped.
    await page.locator('#weekly-view-rack').click();
    await page.locator('#weekly-underlying').selectOption('SPY');
    await page.locator('#weekly-view td[data-sym="SPY261204C00681000"]').waitFor();
    assert.match(await stamp(), /15-min archive/);
    assert.match(await stamp(), /available 30 min ago/);
    assert.match(await page.locator('#weekly-view td[data-sym="SPY261204C00681000"]').innerText(), /no quote/);
    await page.locator('#weekly-view td[data-sym="SPY261204C00680000"]').click();
    assert.match(await detail.innerText(), /BidObservedAt\s*<img src=x onerror="window.__xss=1">/);
    assert.equal(await page.evaluate(() => window.__xss), undefined, 'archive text must never execute');
    assert.equal(await page.locator('#weekly-stamp a').getAttribute('href'), 'https://pub-4d5c916b8cb74ffb8c0abd7dfadb02cf.r2.dev/' + sk);
    // IWM has no archive yet: an explicit empty state, not a blank panel.
    await page.locator('#weekly-underlying').selectOption('IWM');
    await page.locator('#weekly-view', {hasText: 'No IWM weekly snapshots yet'}).waitFor();
    assert.equal(await page.locator('#weekly-expiry').isDisabled(), true);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 0, `no horizontal page scroll at ${viewport.width}px (overflow ${overflow}px)`);
    // Simulate archive transitions in the running panel, including response bodies
    // that finish after a different ticker has already rendered.
    await page.evaluate(async ({sk, archive}) => {
      const original = window.fetch;
      const check = (ok, message) => { if (!ok) throw new Error(message); };
      const index = {underlying: 'SPY', weekly_expirations: {'2026-12-04': [sk]}};
      const empty = () => new Response(null, {status: 404});
      try {
        for (const [view, selector] of Object.entries({rack: '.weekly-rack', countdown: '.weekly-board', ledger: '.weekly-ledger'})) {
          weeklyState.view = view;
          window.fetch = async () => empty();
          await weeklySelectSymbol('SPY');
          check(!weeklyState.expiry, 'initial empty expiry');
          window.fetch = async url => url.includes('.csv') ? new Response(archive) : Response.json(index);
          await weeklyRefresh();
          check(document.querySelector(selector), 'first arrival in ' + view);
        }
        const historical = '2026-11-27';
        const oldKey = sk.replace('20261204', '20261127').replace('20261130', '20261125');
        index.weekly_expirations[historical] = [oldKey];
        weeklyState.view = 'rack';
        window.fetch = async url => url.includes('.csv') ? new Response(archive) : Response.json(index);
        await weeklyRefresh();
        weeklyState.expiry = historical;
        await weeklyRefresh();
        check(weeklyState.expiry === historical, 'preserve historical expiry');
        const checked = weeklyState.checkedAt;
        window.fetch = async () => new Response(null, {status: 503});
        await weeklyRefresh();
        check(weeklyState.checkedAt === checked && /503.*last successful/.test(document.querySelector('#weekly-status').textContent), 'retained index diagnostics');

        for (const stage of ['json', 'text']) {
          let release, started;
          const waiting = new Promise(resolve => { started = resolve; });
          const delayed = () => new Promise(resolve => { release = resolve; started(); });
          weeklyState.cache.clear();
          window.fetch = async url => url.includes('IWM') ? empty()
            : url.includes('.csv') ? {ok: true, headers: new Headers(), text: delayed}
            : {ok: true, json: stage === 'json' ? delayed : async () => index};
          const prior = weeklySelectSymbol('SPY');
          await waiting;
          await weeklySelectSymbol('IWM');
          release(stage === 'json' ? index : archive);
          await prior;
          check(!weeklyState.expiry && document.querySelector('#weekly-view').textContent.includes('No IWM'), 'late ' + stage);
        }
        for (const failed of [() => new Response(null, {status: 503}), () => new Response('bad csv')]) {
          weeklyState.cache.clear();
          window.fetch = async url => url.includes('.csv') ? failed() : Response.json(index);
          await weeklySelectSymbol('SPY');
          check(!weeklyState.cache.has(sk), 'failed snapshot cached');
          window.fetch = async url => url.includes('.csv') ? new Response(archive) : Response.json(index);
          await weeklyRefresh();
          check(document.querySelector('.weekly-rack') && weeklyState.cache.has(sk), 'snapshot retry');
        }
      } finally { window.fetch = original; }
    }, {sk, archive: objects.get('/' + sk)});
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
}
await run({width: 1440, height: 900});
await run({width: 390, height: 844});
console.log('weekly panel browser: QQQ hourly / SPY timed / IWM empty, rack, detail, ledger, countdown, escaping, desktop and phone passed');
