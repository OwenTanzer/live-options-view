// Personality board (OA-253 follow-up): site/js/fed-board.js rendering the hand-curated
// site/js/fed-board-content.js inside the Fed Watch screen. A minimal fake DOM records what
// the board builds; its innerHTML setter throws, so any markup-injection path fails the test.
// Covers: the content validates (12 voters: 7 governors, 5 presidents); twelve portrait tiles
// render on the two-axis map; clicking a tile opens the detail view with contradictions and
// forces; opening another tile replaces it, and Close/Escape/toggle return focus to the tile;
// presidents show Bank and appointment, never a nominator or confirmation; invalid board
// content leaves Fed Watch usable; and the site wiring (?v= hashes, script order, scoped CSS,
// no new tab).
// Run from the staging layout (all seven PR files present):
//   node --test tests/fed_board.test.js
'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');

const SITE = path.join(__dirname, '../site');
const FedWatch = require('../site/js/fed-watch.js');
const FedBoard = require('../site/js/fed-board.js');
const BOARD = require('../site/js/fed-board-content.js');
const FW = require('../site/js/fed-watch-content.js');
const clone = o => JSON.parse(JSON.stringify(o));

// --- fake DOM --------------------------------------------------------------------------------
class FakeNode {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this._text = '';
    this.hidden = false;
    this.style = {};
    this.doc = doc;
    this.focused = 0;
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
  fire(t, ev) { (this.listeners[t] || []).forEach(fn => fn(ev || { type: t })); }
  focus() { this.focused++; this.doc.activeElement = this; }
  set innerHTML(_) { throw new Error('innerHTML is not allowed'); }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  descendants() { return [this].concat(...this.children.map(c => c.descendants())); }
  withClass(c) { return this.descendants().filter(n => n.className.split(/\s+/).includes(c)); }
  withTag(t) { return this.descendants().filter(n => n.tagName === t.toUpperCase()); }
}
function makeDoc() {
  const doc = { ids: {}, activeElement: null };
  doc.createElement = tag => new FakeNode(tag, doc);
  doc.getElementById = id => doc.ids[id] || null;
  return doc;
}
function openPage() {
  const doc = makeDoc();
  const entry = doc.createElement('div'); entry.setAttribute('id', 'fed-watch-entry'); entry.hidden = true;
  const news = doc.createElement('div'); news.setAttribute('id', 'news-panel');
  const screen = doc.createElement('section'); screen.setAttribute('id', 'fed-watch'); screen.hidden = true;
  const scrolls = [];
  const win = { scrollY: 640, scrollTo: (x, y) => scrolls.push(y) };
  return { doc, entry, news, screen, win, scrolls };
}
function renderScreen(content) {
  const doc = makeDoc();
  const box = doc.createElement('section');
  const state = FedWatch.render(doc, box, content === undefined ? clone(FW) : content);
  return { doc, box, state, text: box.textContent };
}
function renderBoardOnly(content) {
  const doc = makeDoc();
  const parent = doc.createElement('div');
  FedBoard.render(doc, parent, content === undefined ? clone(BOARD) : content);
  return { doc, parent };
}
function tileByName(board, name) {
  return board.withClass('fw-board-tile').find(t => t.withTag('strong')[0].textContent === name);
}

// --- content and validation --------------------------------------------------------------------
test('the shipped board content validates: 12 voters, 7 governors, 5 presidents', () => {
  assert.doesNotThrow(() => FedBoard.validate(clone(BOARD)));
  assert.equal(BOARD.mode, 'verified');
  assert.equal(BOARD.as_of, 'Dec 7, 2026');
  assert.equal(BOARD.voters.length, 12);
  assert.deepEqual(BOARD.voters.map(g => g.id), ['warsh', 'jefferson', 'bowman', 'barr', 'cook', 'powell', 'waller', 'williams', 'hammack', 'kashkari', 'logan', 'paulson']);
  assert.equal(BOARD.voters.filter(g => g.kind === 'governor').length, 7);
  assert.equal(BOARD.voters.filter(g => g.kind === 'president').length, 5);
  for (const g of BOARD.voters.filter(v => v.kind === 'president')) {
    assert.equal(g.nominator, undefined, g.id + ' has no nominator');
    assert.equal(g.confirmed, undefined, g.id + ' has no confirmation vote');
    assert.ok(g.bank && g.appointed && g.fomc, g.id + ' has bank/appointed/fomc');
  }
});

test('validation refuses bad board content', () => {
  const bad = clone(BOARD); bad.schema = 'nope';
  assert.throws(() => FedBoard.validate(bad), /schema must be/);
  const bad2 = clone(BOARD); bad2.voters = bad2.voters.slice(0, 7);
  assert.throws(() => FedBoard.validate(bad2), /exactly 12/);
  const bad3 = clone(BOARD); bad3.voters[1].id = bad3.voters[0].id;
  assert.throws(() => FedBoard.validate(bad3), /duplicate id/);
  const bad4 = clone(BOARD); bad4.voters[0].x = 120;
  assert.throws(() => FedBoard.validate(bad4), /\.x/);
  const bad5 = clone(BOARD); bad5.voters[0].contradictions = bad5.voters[0].contradictions.slice(0, 1);
  assert.throws(() => FedBoard.validate(bad5), /contradictions/);
  const bad6 = clone(BOARD); bad6.voters[0].forces[0].direction = '';
  assert.throws(() => FedBoard.validate(bad6), /forces\[0\]/);
  const bad7 = clone(BOARD); bad7.voters[0].nominator = 'Democrat';
  assert.throws(() => FedBoard.validate(bad7), /unknown nominator/);
  const bad8 = clone(BOARD); delete bad8.voters[0].quote.source;
  assert.throws(() => FedBoard.validate(bad8), /quote/);
  const bad9 = clone(BOARD); bad9.voters[7].nominator = 'Trump';
  assert.throws(() => FedBoard.validate(bad9), /no nominator/);
  const bad10 = clone(BOARD); delete bad10.voters[7].bank;
  assert.throws(() => FedBoard.validate(bad10), /bank, appointed and fomc/);
  const bad11 = clone(BOARD); delete bad11.voters[0].confirmed;
  assert.throws(() => FedBoard.validate(bad11), /confirmed required/);
  const bad12 = clone(BOARD); bad12.voters[7].kind = 'governor';
  assert.throws(() => FedBoard.validate(bad12), /board_term_end required/);
});

// --- rendering: the board ----------------------------------------------------------------------
test('twelve portrait tiles render on the map, positioned and coloured by kind/nominator', () => {
  const { box, state } = renderScreen();
  assert.equal(state, 'ready');
  assert.equal(box.getAttribute('data-state'), 'ready');
  const board = box.withClass('fw-board')[0];
  assert.ok(board, 'board section inside the screen');
  assert.equal(board.getAttribute('id'), 'fw-board');
  const tiles = board.withClass('fw-board-tile');
  assert.equal(tiles.length, 12);
  const names = tiles.map(t => t.withTag('strong')[0].textContent);
  for (const n of ['Kevin Warsh', 'Philip N. Jefferson', 'Michelle W. Bowman', 'Michael S. Barr', 'Lisa D. Cook', 'Jerome H. Powell', 'Christopher J. Waller', 'John C. Williams', 'Beth M. Hammack', 'Neel Kashkari', 'Lorie K. Logan', 'Anna Paulson']) {
    assert.ok(names.includes(n), n);
  }
  const monos = tiles.map(t => t.withClass('fw-board-mono')[0].textContent).sort();
  assert.deepEqual(monos, ['ALP', 'BMH', 'CW', 'JCW', 'JP', 'KW', 'LC', 'LKL', 'MB', 'MS', 'NK', 'PJ']);
  const nom = tiles.map(t => t.className.split(/\s+/).find(c => c.startsWith('fw-board-nom-') || c === 'fw-board-pres'));
  assert.equal(nom.filter(c => c === 'fw-board-nom-trump').length, 3, 'Trump 3');
  assert.equal(nom.filter(c => c === 'fw-board-nom-biden').length, 3, 'Biden 3');
  assert.equal(nom.filter(c => c === 'fw-board-nom-obama').length, 1, 'Obama 1');
  assert.equal(nom.filter(c => c === 'fw-board-pres').length, 5, 'presidents 5');
  for (const g of BOARD.voters) {
    const tile = tileByName(board, g.name);
    assert.equal(tile.style.left, g.x + '%', g.id + ' x');
    assert.equal(tile.style.top, g.y + '%', g.id + ' y');
    assert.equal(tile.getAttribute('aria-expanded'), 'false');
    assert.equal(tile.getAttribute('aria-controls'), 'fw-board-detail');
  }
  assert.ok(board.textContent.includes('Frozen'));
  assert.ok(board.textContent.includes('Profiles frozen before the Dec 8–9, 2026 FOMC meeting'));
  assert.ok(board.textContent.includes('All twelve FOMC voters'));
  assert.ok(board.textContent.includes('teal for regional presidents'));
  assert.ok(board.textContent.includes('Trump-aligned'));
  assert.ok(board.textContent.includes('Independence-defending'));
});

test('clicking a governor tile opens the detail view with contradictions, forces and links', () => {
  const { doc, box } = renderScreen();
  const board = box.withClass('fw-board')[0];
  const warsh = tileByName(board, 'Kevin Warsh');
  warsh.click();
  const detail = box.withClass('fw-board-detail')[0];
  assert.equal(detail.hidden, false);
  assert.equal(warsh.getAttribute('aria-expanded'), 'true');
  assert.equal(doc.activeElement && doc.activeElement.getAttribute('id'), 'fw-board-detail-title', 'focus moves to the detail heading');
  assert.ok(detail.textContent.includes('Kevin Warsh — Chair'));
  assert.ok(detail.textContent.includes('Board term ends 31 Jan 2040'));
  assert.ok(detail.textContent.includes('Chair to 21 May 2030'));
  assert.ok(detail.textContent.includes('Nominated by Trump'));
  assert.ok(detail.textContent.includes('Governor 12 May 2026, 51–45'));
  assert.ok(detail.textContent.includes('Hawk by office'));
  assert.ok(detail.textContent.includes('Chair Jun–Oct'));
  assert.ok(detail.textContent.includes('The expected cutter who governed as a hawk'));
  assert.ok(detail.textContent.includes('No cut under Warsh'));
  assert.ok(detail.textContent.includes('Outflanked on his own side'));
  assert.ok(detail.textContent.includes("Trump's expectation of quick cuts"));
  assert.ok(detail.textContent.includes('Balance-sheet review'));
  assert.ok(detail.textContent.includes('We will deliver price stability, no ifs ands or buts'));
  assert.ok(detail.textContent.includes('FOMC press conference, 28 Oct 2026'));
  const hrefs = detail.withTag('a').map(a => a.getAttribute('href'));
  assert.ok(hrefs.includes('https://app.notion.com/p/42f3c519147b81feb281e5f4c07349ef'));
  assert.ok(hrefs.includes('https://www.federalreserve.gov/aboutthefed/bios/board/warsh.htm'));
  for (const a of detail.withTag('a')) assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
});

test('clicking a president tile shows Bank and appointment, never a nominator or confirmation', () => {
  const { doc, box } = renderScreen();
  const board = box.withClass('fw-board')[0];
  const hammack = tileByName(board, 'Beth M. Hammack');
  hammack.click();
  const detail = box.withClass('fw-board-detail')[0];
  assert.equal(detail.hidden, false);
  assert.equal(hammack.getAttribute('aria-expanded'), 'true');
  assert.equal(doc.activeElement && doc.activeElement.getAttribute('id'), 'fw-board-detail-title', 'focus moves to the detail heading');
  assert.ok(detail.textContent.includes('Beth M. Hammack — President, Cleveland Fed'));
  assert.ok(detail.textContent.includes('Federal Reserve Bank of Cleveland'));
  assert.ok(detail.textContent.includes('2026 rotating FOMC voter'));
  assert.ok(detail.textContent.includes('Appointed: Took office 21 August 2024'));
  assert.ok(detail.textContent.includes('not Senate-confirmed'));
  assert.ok(!detail.textContent.includes('Nominated by'), 'no nominator line for a president');
  assert.ok(!detail.textContent.includes('Confirmed'), 'no confirmation line for a president');
  assert.ok(detail.textContent.includes('The committee’s most hawkish voter in 2026'));
  assert.ok(detail.textContent.includes('Dissented 3×'));
  assert.ok(detail.textContent.includes('Goldman trader turned top hawk'));
  assert.ok(detail.textContent.includes('Gradualist in method, maximalist in direction'));
  assert.ok(detail.textContent.includes('Administration pressure for rate cuts'));
  assert.ok(detail.textContent.includes('When feasible, I generally think it’s preferable to make smaller adjustments'));
  assert.ok(detail.textContent.includes('NABE Annual Meeting, Cleveland (Cleveland Fed), 12 Oct 2026'));
  const hrefs = detail.withTag('a').map(a => a.getAttribute('href'));
  assert.ok(hrefs.includes('https://www.clevelandfed.org/collections/press-releases/2024/pr-20240529-announcement'));
  assert.ok(hrefs.includes('https://www.clevelandfed.org/collections/speeches/sp-20261012-trimming-the-sails-communicating-my-reaction-function'));
  for (const a of detail.withTag('a')) assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
});

test('opening another tile replaces the detail; Close, Escape and toggle return focus', () => {
  const { doc, box } = renderScreen();
  const board = box.withClass('fw-board')[0];
  const warsh = tileByName(board, 'Kevin Warsh');
  const cook = tileByName(board, 'Lisa D. Cook');
  const detail = box.withClass('fw-board-detail')[0];
  warsh.click();
  assert.equal(detail.withTag('h3')[0].textContent, 'Kevin Warsh — Chair');
  cook.click();
  assert.equal(detail.withTag('h3')[0].textContent, 'Lisa D. Cook — Governor');
  assert.ok(detail.textContent.includes('Most embattled, most central'));
  assert.ok(detail.textContent.includes('Trump v. Cook continues'));
  assert.equal(warsh.getAttribute('aria-expanded'), 'false');
  assert.equal(cook.getAttribute('aria-expanded'), 'true');
  assert.equal(box.withClass('fw-board-detail').length, 1, 'one detail at a time');
  detail.withClass('fw-board-close')[0].click();
  assert.equal(detail.hidden, true);
  assert.equal(doc.activeElement, cook, 'Close returns focus to the tile');
  cook.click();
  assert.equal(detail.hidden, false);
  detail.fire('keydown', { key: 'Escape' });
  assert.equal(detail.hidden, true);
  assert.equal(doc.activeElement, cook, 'Escape returns focus to the tile');
  cook.click();
  assert.equal(detail.hidden, false);
  cook.click();
  assert.equal(detail.hidden, true, 'clicking the open tile closes it');
  assert.equal(cook.getAttribute('aria-expanded'), 'false');
});

test('text is never markup and non-https links are withheld', () => {
  const c = clone(BOARD);
  c.voters[0].lean = '<img src=x onerror=alert(1)>';
  c.voters[0].links[0].url = 'javascript:alert(1)';
  c.voters[0].links[1].url = 'http://example.com/plain-http';
  const { parent } = renderBoardOnly(c);
  const board = parent.withClass('fw-board')[0];
  assert.ok(board.textContent.includes('<img src=x onerror=alert(1)>'), 'rendered as text');
  tileByName(board, 'Kevin Warsh').click();
  const detail = parent.withClass('fw-board-detail')[0];
  const hrefs = detail.withTag('a').map(a => a.getAttribute('href'));
  assert.ok(!hrefs.some(h => /^(javascript|http):/i.test(h) || h.includes('@')), hrefs.join(' '));
  assert.equal(detail.withClass('fw-nolink').length, 2, 'both bad links withheld');
  for (const a of detail.withTag('a')) assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
});

test('invalid board content: the board renders nothing, Fed Watch is unaffected', () => {
  const bad = clone(BOARD); bad.schema = 'nope';
  const doc = makeDoc();
  const shell = doc.createElement('div');
  assert.equal(FedBoard.mount(doc, shell, { content: bad }), 'invalid');
  assert.equal(shell.withClass('fw-board').length, 0);
  assert.equal(FedBoard.mount(doc, shell, { content: null }), 'missing');
  assert.equal(shell.withClass('fw-board').length, 0);
  const saved = globalThis.FED_BOARD_CONTENT;
  try {
    globalThis.FED_BOARD_CONTENT = bad;
    const r = renderScreen();
    assert.equal(r.state, 'ready');
    assert.equal(r.box.withClass('fw-board').length, 0);
    assert.ok(r.box.withClass('fw-jobs')[0], 'jobs still render');
  } finally { globalThis.FED_BOARD_CONTENT = saved; }
});

test('the board mounts when Fed Watch opens from News', () => {
  const p = openPage();
  const api = FedWatch.attach(p.doc, { content: clone(FW), window: p.win });
  api.sync(true);
  p.entry.withTag('button')[0].click();
  assert.equal(p.screen.hidden, false);
  assert.equal(p.screen.withClass('fw-board').length, 1, 'board inside the screen');
  assert.equal(p.screen.withClass('fw-board-tile').length, 12);
});

test('safeUrl: https only, no credentials, no whitespace or format characters', () => {
  assert.equal(FedBoard.safeUrl('https://www.federalreserve.gov/aboutthefed/bios/board/warsh.htm'), 'https://www.federalreserve.gov/aboutthefed/bios/board/warsh.htm');
  for (const u of ['http://www.federalreserve.gov/', 'javascript:alert(1)', 'https://a b', '', 'https://u:p@x.y/', 'https://example.com/\u200b']) {
    assert.equal(FedBoard.safeUrl(u), null, JSON.stringify(u));
  }
});

// --- site wiring ---------------------------------------------------------------------------------
test('site wiring: hashed board scripts in order, scoped board CSS, no new tab', () => {
  const html = fs.readFileSync(path.join(SITE, 'index.html'), 'utf8');
  const hash = f => createHash('sha256').update(fs.readFileSync(path.join(SITE, 'js', f))).digest('hex').slice(0, 16);
  const at = s => { const i = html.indexOf(s); assert.ok(i > 0, s); return i; };
  assert.ok(html.includes('<script src="js/fed-board-content.js?v=' + hash('fed-board-content.js') + '"></script>'));
  assert.ok(html.includes('<script src="js/fed-board.js?v=' + hash('fed-board.js') + '"></script>'));
  assert.ok(at('js/fed-watch.js?v=') < at('js/fed-board-content.js?v=') &&
    at('js/fed-board-content.js?v=') < at('js/fed-board.js?v=') && at('js/fed-board.js?v=') < at('js/tab-switching.js?v='));
  assert.ok(!html.includes('tab-fed'), 'no new top-level tab');
  const block = /\/\* ── fed watch \(OA-253 I5\)[\s\S]*?\/\* ── end fed watch ── \*\//.exec(html);
  assert.ok(block, 'marked CSS block');
  assert.ok(block[0].includes('#fed-watch .fw-board-map'), 'board map rules in the block');
  assert.ok(block[0].includes('#fed-watch .fw-board-detail[hidden]'), 'detail hidden rule in the block');
  assert.ok(block[0].includes('#fed-watch .fw-board-pres'), 'president tile rule in the block');
  const css = block[0].replace(/\/\*[\s\S]*?\*\//g, '').replace(/@media[^{]*\{/g, '');
  const selectors = css.split('}').map(x => x.split('{')[0].trim()).filter(Boolean).flatMap(x => x.split(','));
  for (const sel of selectors.filter(s => s.includes('fw-board'))) {
    assert.ok(sel.trim().startsWith('#fed-watch'), 'unscoped board selector: ' + sel.trim());
  }
});
