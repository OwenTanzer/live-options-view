// Fed Watch screen (OA-253 Subtask I5): site/js/fed-watch.js rendering the hand-curated
// site/js/fed-watch-content.js. A minimal fake DOM records what the screen builds; its innerHTML
// setter throws, so any markup-injection path fails the test. Covers the review bar in the I5
// spec: the button in News opens a dedicated screen and Back returns; jobs, inflation, revisions,
// the next release and source links render; missing figures never render as 0; sample labels
// stay visible; links are https only; invalid content leaves News usable; and the site wiring
// (?v= hashes, script order, scoped CSS, the tab-switching hook).
// Run: node --test tests/fed_watch.test.js
'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');

const SITE = path.join(__dirname, '../site');
const FedWatch = require('../site/js/fed-watch.js');
const CONTENT = require('../site/js/fed-watch-content.js');
const clone = o => JSON.parse(JSON.stringify(o));

// --- fake DOM --------------------------------------------------------------------------------
class Node {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.listeners = {};
    this.className = ''; this._text = ''; this.hidden = false; this.style = {}; this.doc = doc; this.focused = 0;
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) { this.children.push(c); c.parent = this; return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); c.parent = null; return c; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'id') this.doc.ids[v] = this; }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  hasAttribute(k) { return k in this.attributes; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  click() { (this.listeners.click || []).forEach(fn => fn({ type: 'click' })); }
  focus() { this.focused++; this.doc.activeElement = this; }
  set innerHTML(_) { throw new Error('innerHTML is not allowed'); }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  all() { return [this].concat(...this.children.map(c => c.all())); }
  byClass(c) { return this.all().filter(n => n.className.split(/\s+/).includes(c)); }
  byTag(t) { return this.all().filter(n => n.tagName === t.toUpperCase()); }
}
function makeDoc() {
  const doc = { ids: {}, activeElement: null };
  doc.createElement = tag => new Node(tag, doc);
  doc.getElementById = id => doc.ids[id] || null;
  return doc;
}
function page() {
  const doc = makeDoc();
  const entry = doc.createElement('div'); entry.setAttribute('id', 'fed-watch-entry'); entry.hidden = true;
  const news = doc.createElement('div'); news.setAttribute('id', 'news-panel');
  const screen = doc.createElement('section'); screen.setAttribute('id', 'fed-watch'); screen.hidden = true;
  const scrolls = [];
  const win = { scrollY: 640, scrollTo: (x, y) => scrolls.push(y) };
  return { doc, entry, news, screen, win, scrolls };
}
function rendered(content) {
  const doc = makeDoc();
  const box = doc.createElement('section');
  const state = FedWatch.render(doc, box, content === undefined ? clone(CONTENT) : content);
  return { doc, box, state, text: box.textContent };
}

// --- content and validation --------------------------------------------------------------------
test('the shipped hand-curated content validates', () => {
  assert.doesNotThrow(() => FedWatch.validate(clone(CONTENT)));
  assert.equal(CONTENT.mode, 'verified');
});

test('validation refuses a missing figure dressed as a number', () => {
  const bad = clone(CONTENT);
  bad.inflation.rows[0].yy = { value: 0, status: 'not_published' };
  assert.throws(() => FedWatch.validate(bad), /cannot carry a number/);
  const bad2 = clone(CONTENT);
  bad2.jobs.payrolls = { label: 'x', value: null };
  assert.throws(() => FedWatch.validate(bad2), /needs a status/);
  const bad3 = clone(CONTENT);
  bad3.jobs.unemployment.value = '4.0';
  assert.throws(() => FedWatch.validate(bad3), /finite number or null/);
  const bad4 = clone(CONTENT);
  bad4.timeline[0].state = 'live';
  assert.throws(() => FedWatch.validate(bad4), /unknown state/);
  const bad5 = clone(CONTENT);
  bad5.groups[2].empty = undefined;
  assert.throws(() => FedWatch.validate(bad5), /must say why/);
});

// --- rendering: the review bar -----------------------------------------------------------------
test('jobs lead: payrolls, unemployment, reference period vs release time, revisions before → after', () => {
  const { box, text, state } = rendered();
  assert.equal(state, 'ready');
  assert.equal(box.getAttribute('data-state'), 'ready');
  const jobs = box.byClass('fw-jobs')[0];
  assert.ok(jobs, 'jobs card');
  const big = jobs.byClass('fw-big').map(n => n.textContent);
  assert.deepEqual(big, ['−6,000', '4.0%']);
  assert.ok(jobs.textContent.includes('Reference period November 2026'));
  assert.ok(jobs.textContent.includes('Released Fri Dec 4'));
  const rev = jobs.byClass('fw-revlist')[0].textContent;
  assert.ok(rev.includes('Sep 2026+60,000 → +3,000 (−57,000)'), rev);
  assert.ok(rev.includes('Oct 2026+165,000 → +144,000 (−21,000)'), rev);
  assert.ok(jobs.textContent.includes('combined −78,000'));
  const chart = jobs.byClass('fw-bars')[0];
  assert.equal(chart.getAttribute('role'), 'img');
  assert.ok(chart.getAttribute('aria-label').includes('Sep · revised +3k (was +60k)'), 'chart has a text equivalent');
  assert.ok(text.includes('4.2% in September'));
});

test('inflation: monthly and annual on separate labelled scales; Not published is never 0', () => {
  const { box } = rendered();
  const infl = box.byClass('fw-infl')[0];
  const heads = infl.byTag('th').filter(n => n.getAttribute('scope') === 'col').map(n => n.textContent);
  assert.deepEqual(heads, ['Measure · ref. period', 'Monthly (m/m) · scale 0–0.5%', 'Annual (y/y, 12-mo) · scale 0–4%']);
  const rows = infl.byTag('tbody')[0].byTag('tr').map(r => r.byClass('fw-num').map(n => n.textContent));
  assert.deepEqual(rows, [
    ['+0.4%', 'Not published'], ['+0.3%', 'Not published'], ['+0.3%', '3.8%'], ['+0.3%', '3.3%']
  ]);
  for (const n of infl.byClass('fw-num')) assert.notEqual(n.textContent.trim(), '0', 'no zero stands in for a missing figure');
  assert.equal(infl.byClass('fw-hatch').length, 2, 'missing annual CPI cells are hatched, not empty bars');
  assert.deepEqual(infl.byClass('fw-big').map(n => n.textContent), ['3.3%', '+0.4%']);
});

test('timeline: next release, decision line, before vs after, every row an official link', () => {
  const { box } = rendered();
  const tl = box.byClass('fw-timeline')[0];
  const markers = tl.byClass('fw-marker').map(n => n.textContent);
  assert.equal(markers.length, 2);
  assert.ok(markers[1].startsWith('FOMC decision'));
  const rows = tl.byClass('fw-tlrow');
  assert.equal(rows.length, CONTENT.timeline.filter(t => !t.marker).length);
  const order = tl.byTag('li').map(n => n.textContent);
  const decision = order.findIndex(t => t.startsWith('FOMC decision'));
  assert.ok(order.findIndex(t => t.includes('Productivity and Costs')) < decision, 'productivity before the decision');
  assert.ok(order.findIndex(t => t.includes('Ref. Nov 2026 · BLS · after the decision')) > decision, 'November CPI after it');
  for (const r of rows) {
    const a = r.byTag('a')[0];
    assert.ok(a, 'row links its official release');
    assert.match(a.getAttribute('href'), /^https:\/\/www\.(bls|bea|federalreserve)\.gov\//);
  }
  const next = box.byClass('fw-next')[0].textContent;
  assert.ok(next.includes('Tue Dec 8') && next.includes('Scheduled'));
  assert.ok(next.includes('Decision pending'));
});

test('Fed context: dated prior range, pending meeting, grouped official document links', () => {
  const { box } = rendered();
  const fed = box.byClass('fw-fed')[0];
  assert.ok(fed.textContent.includes('3.75–4.00%'));
  assert.ok(fed.textContent.includes('Set Wed Oct 28'));
  assert.ok(fed.byClass('fw-pending')[0].textContent.includes('decision pending'));
  const kinds = fed.byTag('dt').map(n => n.textContent);
  assert.deepEqual(kinds, ['Statement', 'Implementation note', 'Projections (SEP)', 'Minutes', 'Press conference', 'Transcript', 'Standing strategy']);
  const hrefs = fed.byTag('a').map(a => a.getAttribute('href'));
  for (const href of hrefs) assert.match(href, /^https:\/\/www\.federalreserve\.gov\//);
  assert.ok(hrefs.includes('https://www.federalreserve.gov/monetarypolicy/files/fomcminutes20261028.pdf'));
  assert.ok(hrefs.includes('https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm'));
  assert.ok(hrefs.includes('https://www.federalreserve.gov/monetarypolicy/files/fomc_longerrungoals.pdf'));
  assert.ok(hrefs.includes('https://www.federalreserve.gov/newsevents/pressreleases/monetary20260128b.htm'));
  assert.match(fed.textContent, /Reaffirmed Jan 27; announced Jan 28, 2026/);
  assert.match(fed.byClass('fw-pending')[0].textContent, /not yet published at this briefing’s cutoff/);
});

test('coverage groups stay distinct; reporting is attributed, OFAC is secondary, empty groups say why', () => {
  const { box } = rendered();
  const names = box.byClass('fw-group').map(g => g.byTag('h3')[0].textContent);
  assert.deepEqual(names, ['Official releases & data', 'Fed speakers & testimony', 'Balance sheet & liquidity', 'Treasury & market context', 'Related reporting']);
  const reporting = box.byClass('fw-g-reporting')[0];
  assert.equal(reporting.byClass('fw-s-reported').length, 2);
  assert.ok(box.byClass('fw-g-treasury')[0].byClass('fw-s-secondary')[0].textContent.includes('Secondary context'));
  assert.ok(box.byClass('fw-g-balance')[0].textContent.includes('Not connected'));
  assert.equal(box.byClass('fw-big').filter(n => reporting.all().includes(n)).length, 0, 'no big number in coverage');
});

test('curation, release cutoff and actual coverage gaps are visible', () => {
  const { box, text } = rendered();
  assert.ok(box.byClass('fw-banner')[0].textContent.startsWith('Manually updated'));
  for (const s of ['verified', 'scheduled', 'not_published', 'not_connected']) {
    assert.ok(box.byClass('fw-s-' + s).length > 0, s);
  }
  const sources = box.byClass('fw-sources')[0];
  assert.equal(sources.tagName, 'DETAILS');
  assert.ok(sources.textContent.includes('FRED and FRASER'));
  assert.ok(sources.byClass('fw-s-not_connected').length === 1);
  assert.ok(text.includes('As of Dec 6, 2026'));
});

test('text is never markup and non-https links are withheld', () => {
  const c = clone(CONTENT);
  c.groups[4].items[0].title = '<img src=x onerror=alert(1)>';
  c.groups[4].items[0].url = 'javascript:alert(1)';
  c.groups[4].items[1].url = 'http://example.com/plain-http';
  c.jobs.links[0].url = 'https://user:pw@example.com/';
  const { box } = rendered(c);
  const reporting = box.byClass('fw-g-reporting')[0];
  assert.ok(reporting.textContent.includes('<img src=x onerror=alert(1)>'), 'rendered as text');
  const hrefs = box.byTag('a').map(a => a.getAttribute('href'));
  assert.ok(!hrefs.some(h => /^(javascript|http):/i.test(h) || h.includes('@')), hrefs.join(' '));
  assert.equal(box.byClass('fw-nolink').length, 3);
  for (const a of box.byTag('a')) assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
});

test('invalid content: a visible message, News untouched, button says not available', () => {
  const bad = clone(CONTENT); bad.schema = 'nope';
  const r = rendered(bad);
  assert.equal(r.state, 'invalid');
  assert.ok(r.text.includes('Fed Watch content is not available'));
  assert.ok(r.text.includes('News headlines are unaffected'));
  const p = page();
  const api = FedWatch.attach(p.doc, { content: null, window: p.win });
  assert.ok(api);
  api.sync(true);
  assert.equal(p.entry.hidden, false, 'the button still shows');
  assert.ok(!p.news.hasAttribute('data-fw-away'), 'headlines stay visible');
  p.entry.byTag('button')[0].click();
  assert.equal(p.screen.getAttribute('data-state'), 'invalid', 'the screen explains instead of failing silently');
  p.screen.byClass('fw-back')[0].click();
  assert.ok(!p.news.hasAttribute('data-fw-away'));
  assert.equal(p.entry.getAttribute('data-state'), 'unavailable');
  assert.ok(p.entry.textContent.includes('not available'));
});

// --- wiring: open from News, back to News --------------------------------------------------
test('the News button opens the dedicated screen and Back returns to the same place', () => {
  const p = page();
  const api = FedWatch.attach(p.doc, { content: clone(CONTENT), window: p.win });
  assert.ok(p.entry.hidden && p.screen.hidden, 'nothing shows before the News tab is active');
  api.sync(true);
  assert.equal(p.entry.hidden, false);
  assert.equal(p.screen.hidden, true);
  const btn = p.entry.byTag('button')[0];
  assert.ok(btn.textContent.startsWith('Fed Watch'));
  assert.ok(btn.textContent.includes('next: FOMC Wed Dec 9'));
  assert.equal(btn.getAttribute('aria-expanded'), 'false');
  btn.click();
  assert.equal(p.screen.hidden, false, 'screen open');
  assert.equal(p.entry.hidden, true);
  assert.ok(p.news.hasAttribute('data-fw-away'), 'headlines hidden while open, not re-rendered');
  assert.equal(p.news.children.length, 0);
  assert.equal(p.doc.activeElement && p.doc.activeElement.getAttribute('id'), 'fw-title', 'focus moves to the heading');
  // Leaving News while open hides both; coming back shows Fed Watch again.
  api.sync(false);
  assert.ok(p.screen.hidden && p.entry.hidden);
  api.sync(true);
  assert.equal(p.screen.hidden, false);
  const back = p.screen.byClass('fw-back')[0];
  assert.equal(back.tagName, 'BUTTON');
  back.click();
  assert.equal(p.screen.hidden, true);
  assert.equal(p.entry.hidden, false);
  assert.ok(!p.news.hasAttribute('data-fw-away'));
  assert.equal(p.scrolls[p.scrolls.length - 1], 640, 'scroll position restored');
  assert.equal(p.doc.activeElement, btn, 'focus returns to the button');
  btn.click();
  assert.equal(p.screen.byClass('fw-shell').length, 1, 'rendered once, not stacked');
});

test('formatting: minus sign, grouping, signed percentages', () => {
  assert.equal(FedWatch.fmtJobs(-6000), '−6,000');
  assert.equal(FedWatch.fmtJobs(144000, true), '+144,000');
  assert.equal(FedWatch.fmtPct(0.4, true), '+0.4%');
  assert.equal(FedWatch.fmtPct(4, false), '4.0%');
  assert.equal(FedWatch.safeUrl('https://www.bls.gov/x'), 'https://www.bls.gov/x');
  for (const u of ['http://www.bls.gov/', 'javascript:alert(1)', 'https://a b', '', 'https://u:p@x.y/']) assert.equal(FedWatch.safeUrl(u), null, u);
});

// --- site wiring ---------------------------------------------------------------------------------
test('site wiring: hashed scripts in order, markup in News, scoped CSS, tab-switching hook', () => {
  const html = fs.readFileSync(path.join(SITE, 'index.html'), 'utf8');
  const hash = f => createHash('sha256').update(fs.readFileSync(path.join(SITE, 'js', f))).digest('hex').slice(0, 16);
  const at = s => { const i = html.indexOf(s); assert.ok(i > 0, s); return i; };
  assert.ok(html.includes('<script src="js/fed-watch-content.js?v=' + hash('fed-watch-content.js') + '"></script>'));
  assert.ok(html.includes('<script src="js/fed-watch.js?v=' + hash('fed-watch.js') + '"></script>'));
  assert.ok(html.includes('<script src="js/fed-board-content.js?v=' + hash('fed-board-content.js') + '"></script>'));
  assert.ok(html.includes('<script src="js/fed-board.js?v=' + hash('fed-board.js') + '"></script>'));
  assert.ok(at('js/news-panel.js?v=') < at('js/fed-watch-content.js?v=') &&
    at('js/fed-watch-content.js?v=') < at('js/fed-watch.js?v=') && at('js/fed-watch.js?v=') < at('js/fed-board-content.js?v=') &&
    at('js/fed-board-content.js?v=') < at('js/fed-board.js?v=') && at('js/fed-board.js?v=') < at('js/tab-switching.js?v='));
  assert.ok(/<div id="fed-watch-entry" hidden><\/div>[^\n]*\n<div id="news-panel" class="hidden"/.test(html), 'button sits right above the headlines');
  assert.ok(/<div id="news-research"[^\n]*\n<section id="fed-watch" hidden aria-label="Fed Watch"><\/section>/.test(html), 'screen sits after the research view');
  assert.ok(!html.includes('tab-fed'), 'no new top-level tab');
  const block = /\/\* ── fed watch \(OA-253 I5\)[\s\S]*?\/\* ── end fed watch ── \*\//.exec(html);
  assert.ok(block, 'marked CSS block');
  const css = block[0].replace(/\/\*[\s\S]*?\*\//g, '').replace(/@media[^{]*\{/g, '');
  const selectors = css.split('}').map(x => x.split('{')[0].trim()).filter(Boolean).flatMap(x => x.split(','));
  for (const sel of selectors) assert.ok(/^(#fed-watch|#fed-watch-entry|#news-panel\[data-fw-away\])/.test(sel.trim()), 'unscoped selector: ' + sel.trim());
  assert.ok(!/\.fw-/.test(html.replace(block[0], '')), 'no Fed Watch rules outside the block');
  const tabs = fs.readFileSync(path.join(SITE, 'js/tab-switching.js'), 'utf8');
  assert.ok(tabs.includes("FedWatch.instance.sync(tab === 'news')"));
});


test('the historical snapshot preserves official identities, receipts and the briefing values', () => {
  const rows = JSON.parse(fs.readFileSync(path.join(SITE, 'data/fed-watch-history-20261206.json'), 'utf8'));
  const byId = new Map(rows.map(row => [row.id, row]));
  assert.equal(byId.size, 679);
  assert.equal(rows.length, byId.size);
  for (const row of rows) {
    assert.match(row.source_sha256, /^[a-f0-9]{64}$/);
    assert.ok(Date.parse(row.backfill_received_at));
    assert.ok(FedWatch.safeUrl(row.source_url));
    if (row.source === 'New York Fed') {
      assert.ok(row.notice && row.affiliation_disclaimer && row.terms_url);
      assert.equal(row.published_at, null);
    }
  }
  const jobs = byId.get('BLS-jobs/2026-11/2026-12-04');
  assert.equal(jobs.establishment.payroll_change_jobs, CONTENT.jobs.payrolls.value);
  assert.equal(jobs.household.unemployment_rate_percent, CONTENT.jobs.unemployment.value);
  const ids = ['BLS-CPI/2026-10/2026-11-10', 'BEA-PCE/2026-10/2026-11-25'];
  const metrics = ids.flatMap(id => Object.values(byId.get(id).metrics));
  CONTENT.inflation.rows.forEach((row, i) => {
    assert.deepEqual(row.mm, metrics[i].month_over_month);
    assert.deepEqual(row.yy, metrics[i].year_over_year);
  });
  const urls = new Set(rows.map(r => r.document_url).filter(Boolean));
  for (const doc of CONTENT.fed.documents) assert.ok(urls.has(doc.url) || urls.has(doc.alternate?.url), doc.label);
});
