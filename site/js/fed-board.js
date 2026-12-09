// Personality board (OA-253 follow-up): all twelve FOMC voters — seven governors and five
// regional Bank presidents — around a neutral circular table. Selecting a portrait updates
// the center; the profile button opens an accessible detail panel below the table with the
// contradictions and forces from the profiles. Mounted by js/fed-watch.js render(), right after
// the history panel. Text goes through textContent only; links are https only and re-checked
// with new URL(). If the content is missing or invalid, the board renders nothing and Fed Watch
// is unaffected. Governors carry a nominator and confirmation votes; presidents carry their Bank
// and appointment note instead — they are never Senate-confirmed.
(function (root) {
  'use strict';

  var SCHEMA = 'fed-board-content/v1';
  var URL_MAX = 2048;
  var BAD_URL_CHARS = /[\s\u0000-\u001f\u007f-\u009f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]/;
  var PORTRAITS = ['warsh', 'jefferson', 'bowman', 'barr', 'cook', 'powell', 'waller', 'williams', 'hammack', 'kashkari', 'logan', 'paulson'];
  var NOMINATORS = { Trump: 'trump', Biden: 'biden', Obama: 'obama' };

  function safeUrl(value) {
    if (typeof value !== 'string' || value === '' || value.length > URL_MAX) return null;
    if (BAD_URL_CHARS.test(value)) return null;
    var u;
    try { u = new URL(value); } catch (e) { return null; }
    if (u.protocol !== 'https:' || u.username || u.password) return null;
    return u.href;
  }

  // --- validation ---------------------------------------------------------------------------
  function ValidationError(msg) { this.name = 'ValidationError'; this.message = msg; }
  ValidationError.prototype = Object.create(Error.prototype);

  function need(cond, msg) { if (!cond) throw new ValidationError(msg); }
  function isObj(x) { return x !== null && typeof x === 'object' && !Array.isArray(x); }
  function isStr(x) { return typeof x === 'string' && x.length > 0; }
  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function checkLinks(list, where) {
    need(Array.isArray(list), where + ': list required');
    list.forEach(function (l, i) { need(isObj(l) && isStr(l.label) && isStr(l.url), where + '[' + i + ']: label and url required'); });
  }

  function validate(c) {
    need(isObj(c), 'content missing');
    need(c.schema === SCHEMA, 'schema must be ' + SCHEMA);
    need(c.mode === 'sample' || c.mode === 'verified', 'mode must be sample or verified');
    need(isStr(c.as_of) && isStr(c.banner) && isStr(c.frame) && isStr(c.legend), 'as_of, banner, frame and legend required');
    var a = c.axes;
    need(isObj(a), 'axes required');
    need(isStr(a.x) && isStr(a.x_left) && isStr(a.x_right) && isStr(a.y) && isStr(a.y_top) && isStr(a.y_bottom), 'axes labels required');
    need(Array.isArray(c.voters) && c.voters.length === 12, 'voters: exactly 12 required');
    var seen = {};
    var govs = 0;
    var pres = 0;
    c.voters.forEach(function (g, i) {
      var w = 'voters[' + i + ']';
      need(isObj(g), w + ': object required');
      need(isStr(g.id) && isStr(g.name) && isStr(g.initials) && isStr(g.role), w + ': id, name, initials and role required');
      need(!seen[g.id], w + ': duplicate id ' + g.id);
      seen[g.id] = true;
      need(g.kind === 'governor' || g.kind === 'president', w + ': kind must be governor or president');
      if (g.kind === 'governor') {
        govs++;
        need(isStr(g.board_term_end), w + ': board_term_end required');
        if (g.chair_term_end !== undefined) need(isStr(g.chair_term_end), w + '.chair_term_end');
        if (g.vice_chair_term_end !== undefined) need(isStr(g.vice_chair_term_end), w + '.vice_chair_term_end');
        if (g.former_role !== undefined) need(isStr(g.former_role), w + '.former_role');
        need(Object.prototype.hasOwnProperty.call(NOMINATORS, g.nominator), w + ': unknown nominator ' + JSON.stringify(g.nominator));
        need(isStr(g.confirmed), w + ': confirmed required');
        need(g.bank === undefined && g.appointed === undefined && g.fomc === undefined, w + ': governors carry no bank/appointed/fomc');
      } else {
        pres++;
        need(isStr(g.bank) && isStr(g.appointed) && isStr(g.fomc), w + ': bank, appointed and fomc required');
        need(g.nominator === undefined && g.confirmed === undefined && g.board_term_end === undefined, w + ': presidents carry no nominator/confirmed/board_term_end');
      }
      need(isStr(g.lean) && isStr(g.votes_2026) && isStr(g.position_rationale), w + ': lean, votes_2026 and position_rationale required');
      need(isNum(g.x) && g.x >= 0 && g.x <= 100, w + '.x: 0-100 required');
      need(isNum(g.y) && g.y >= 0 && g.y <= 100, w + '.y: 0-100 required');
      need(Array.isArray(g.contradictions) && g.contradictions.length >= 2 && g.contradictions.length <= 3, w + '.contradictions: 2-3 required');
      g.contradictions.forEach(function (t, k) {
        need(isObj(t) && isStr(t.tension) && isStr(t.pole_a) && isStr(t.pole_b), w + '.contradictions[' + k + ']');
      });
      need(Array.isArray(g.forces) && g.forces.length >= 2 && g.forces.length <= 4, w + '.forces: 2-4 required');
      g.forces.forEach(function (f, k) {
        need(isObj(f) && isStr(f.force) && isStr(f.direction), w + '.forces[' + k + ']');
      });
      need(isObj(g.quote) && isStr(g.quote.text) && isStr(g.quote.when) && isStr(g.quote.source), w + '.quote required');
      checkLinks(g.links, w + '.links');
    });
    need(govs === 7 && pres === 5, 'voters: 7 governors and 5 presidents required');
    return c;
  }

  // --- DOM helpers (textContent only) -----------------------------------------------------------
  function el(doc, tag, cls, text) {
    var n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function add(parent, child) { parent.appendChild(child); return child; }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function link(doc, label, url, cls) {
    var href = safeUrl(url);
    if (!href) { var span = el(doc, 'span', 'fw-nolink', label); span.setAttribute('title', 'Link withheld: not a valid https URL'); return span; }
    var a = el(doc, 'a', cls || null, label);
    a.setAttribute('href', href);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
    return a;
  }

  // --- rendering --------------------------------------------------------------------------------
  // Builds the board section into `parent`. Called once per Fed Watch render, after the
  // history panel. The detail panel is created once, hidden, and filled on selection.
  function renderBoard(doc, parent, c) {
    var sec = add(parent, el(doc, 'section', 'fw-card fw-board'));
    sec.setAttribute('id', 'fw-board');
    sec.setAttribute('aria-labelledby', 'fw-h-board');

    var head = add(sec, el(doc, 'div', 'fw-cardhead'));
    var h = add(head, el(doc, 'h2', null, 'The voting table'));
    h.setAttribute('id', 'fw-h-board');
    add(head, el(doc, 'span', 'fw-dim fw-small', 'As of ' + c.as_of));

    var b = add(sec, el(doc, 'p', 'fw-banner'));
    b.setAttribute('role', 'note');
    add(b, el(doc, 'strong', null, 'Frozen · '));
    add(b, el(doc, 'span', null, c.banner));

    add(sec, el(doc, 'p', 'fw-small', 'All twelve FOMC voters · December 8–9, 2026 meeting'));
    var map = add(sec, el(doc, 'div', 'fw-board-map'));
    map.setAttribute('role', 'group');
    map.setAttribute('aria-label', 'Twelve FOMC voting seats');

    var center = el(doc, 'div', 'fw-board-center');
    var summary = add(center, el(doc, 'div', 'fw-board-selection'));
    summary.setAttribute('aria-live', 'polite');
    summary.setAttribute('aria-atomic', 'true');
    var kind = add(summary, el(doc, 'p', 'fw-board-kind'));
    var name = add(summary, el(doc, 'h3', 'fw-board-name'));
    var role = add(summary, el(doc, 'p', 'fw-board-selected-role'));
    var profile = add(center, el(doc, 'button', 'fw-board-profile', 'Open profile'));
    profile.setAttribute('type', 'button');
    profile.setAttribute('aria-controls', 'fw-board-detail');
    profile.setAttribute('aria-expanded', 'false');

    var lg = add(sec, el(doc, 'div', 'fw-board-legend fw-small'));
    add(lg, el(doc, 'span', 'fw-board-key', '7 Board governors'));
    add(lg, el(doc, 'span', 'fw-board-key fw-board-pres', '5 Reserve Bank presidents'));
    add(lg, link(doc, 'Official voting roster ↗', 'https://www.federalreserve.gov/monetarypolicy/fomc.htm'));
    add(sec, el(doc, 'p', 'fw-dim fw-small', 'Seat order does not show a policy stance.'));

    var browse = add(sec, el(doc, 'details', 'fw-board-browse'));
    add(browse, el(doc, 'summary', null, 'Browse voters by name'));
    var list = add(browse, el(doc, 'ul', 'fw-board-roster'));

    var detail = add(sec, el(doc, 'div', 'fw-board-detail'));
    detail.setAttribute('id', 'fw-board-detail');
    detail.setAttribute('role', 'region');
    detail.setAttribute('aria-labelledby', 'fw-board-detail-title');
    detail.hidden = true;

    var tiles = Object.create(null);
    var picks = Object.create(null);
    var selected;

    function closeDetail(restoreFocus) {
      detail.hidden = true;
      clear(detail);
      profile.setAttribute('aria-expanded', 'false');
      if (restoreFocus && profile.focus) profile.focus({ preventScroll: true });
    }

    function select(g) {
      if (selected && selected.id !== g.id && !detail.hidden) closeDetail(false);
      selected = g;
      kind.textContent = g.kind === 'governor' ? 'Board of Governors' : 'Regional Reserve Bank';
      name.textContent = g.name;
      role.textContent = g.role + ' · 2026 voter';
      profile.setAttribute('aria-label', 'Open profile: ' + g.name);
      c.voters.forEach(function (other) {
        var pressed = String(other.id === g.id);
        tiles[other.id].setAttribute('aria-pressed', pressed);
        picks[other.id].setAttribute('aria-pressed', pressed);
      });
    }

    function openDetail(g) {
      clear(detail);
      var title = add(detail, el(doc, 'h3', null, g.name + ' — ' + g.role));
      title.setAttribute('id', 'fw-board-detail-title');
      title.setAttribute('tabindex', '-1');

      if (g.kind === 'governor') {
        var bits = ['Board term ends ' + g.board_term_end];
        if (g.chair_term_end) bits.push('Chair to ' + g.chair_term_end);
        if (g.vice_chair_term_end) bits.push('Vice Chair to ' + g.vice_chair_term_end);
        if (g.former_role) bits.push('Formerly ' + g.former_role);
        var meta = add(detail, el(doc, 'p', 'fw-small'));
        add(meta, el(doc, 'span', 'fw-dim', bits.join(' · ')));
        var nom = add(detail, el(doc, 'p', 'fw-small'));
        add(nom, el(doc, 'span', 'fw-dim', 'Nominated by ' + g.nominator + ' · Confirmed ' + g.confirmed));
      } else {
        var bank = add(detail, el(doc, 'p', 'fw-small'));
        add(bank, el(doc, 'span', 'fw-dim', g.bank + ' · ' + g.fomc));
        var appt = add(detail, el(doc, 'p', 'fw-small'));
        add(appt, el(doc, 'span', 'fw-dim', 'Appointed: ' + g.appointed));
      }
      add(detail, el(doc, 'p', 'fw-small', 'Lean: ' + g.lean));
      add(detail, el(doc, 'p', 'fw-small', '2026 votes: ' + g.votes_2026));
      add(detail, el(doc, 'p', 'fw-small', 'Why this position: ' + g.position_rationale));

      add(detail, el(doc, 'h4', null, 'Contradictions'));
      var cu = add(detail, el(doc, 'ul', 'fw-board-list'));
      g.contradictions.forEach(function (t) {
        var li = add(cu, el(doc, 'li'));
        add(li, el(doc, 'strong', null, t.tension));
        add(li, el(doc, 'span', 'fw-dim', ' — ' + t.pole_a + ' — against — ' + t.pole_b));
      });

      add(detail, el(doc, 'h4', null, 'Forces operating on them'));
      var fu = add(detail, el(doc, 'ul', 'fw-board-list'));
      g.forces.forEach(function (f) {
        var li = add(fu, el(doc, 'li'));
        add(li, el(doc, 'strong', null, f.force));
        add(li, el(doc, 'span', 'fw-dim', ' — ' + f.direction));
      });

      var q = add(detail, el(doc, 'p', 'fw-board-quote'));
      add(q, el(doc, 'span', null, '\u201C' + g.quote.text + '\u201D — ' + g.quote.source + ', ' + g.quote.when));

      if (g.kind === 'president') {
        add(detail, el(doc, 'p', 'fw-small', 'A separate long-form profile is unavailable. Public sources for this voter are linked below.'));
      }
      var lp = add(detail, el(doc, 'p', 'fw-links fw-small'));
      g.links.forEach(function (l) { add(lp, link(doc, l.label + ' ↗', l.url)); });

      var close = add(detail, el(doc, 'button', 'fw-board-close', 'Close'));
      close.setAttribute('type', 'button');
      close.addEventListener('click', function () { closeDetail(true); });

      detail.hidden = false;
      profile.setAttribute('aria-expanded', 'true');
      if (title.focus) title.focus();
    }

    detail.addEventListener('keydown', function (ev) {
      if (ev && ev.key === 'Escape' && !detail.hidden) closeDetail(true);
    });

    c.voters.forEach(function (g, index) {
      var cls = 'fw-board-tile ' + (g.kind === 'president' ? 'fw-board-pres' : 'fw-board-gov');
      var tile = add(map, el(doc, 'button', cls));
      tile.setAttribute('type', 'button');
      tile.setAttribute('aria-label', g.name);
      var angle = 2 * Math.PI * index / c.voters.length;
      tile.style.left = (50 + 40.5 * Math.sin(angle)).toFixed(3) + '%';
      tile.style.top = (50 - 40.5 * Math.cos(angle)).toFixed(3) + '%';
      var portrait = add(tile, el(doc, 'span', 'fw-board-portrait'));
      add(portrait, el(doc, 'span', 'fw-board-mono', g.initials)).setAttribute('aria-hidden', 'true');
      if (PORTRAITS.indexOf(g.id) !== -1) {
        var img = add(portrait, el(doc, 'img', 'fw-board-photo'));
        img.setAttribute('alt', '');
        img.setAttribute('width', '64');
        img.setAttribute('height', '64');
        img.setAttribute('decoding', 'async');
        img.addEventListener('error', function () { img.hidden = true; });
        img.setAttribute('src', '/img/fed-watch/' + g.id + '.jpg');
      }
      add(tile, el(doc, 'strong', null, g.name.split(' ').slice(-1)[0]));
      tiles[g.id] = tile;
      tile.addEventListener('click', function () { select(g); });
    });
    // Put the selected-name panel after the seats in keyboard order.
    add(map, center);
    c.voters.slice().sort(function (a, b) {
      return a.name.split(' ').slice(-1)[0].localeCompare(b.name.split(' ').slice(-1)[0]);
    }).forEach(function (g) {
      var pick = add(add(list, el(doc, 'li')), el(doc, 'button', null, g.name));
      pick.setAttribute('type', 'button');
      picks[g.id] = pick;
      pick.addEventListener('click', function () { select(g); openDetail(g); });
    });
    profile.addEventListener('click', function () {
      if (detail.hidden) openDetail(selected);
      else closeDetail(true);
    });
    select(c.voters[0]);

    return sec;
  }

  // Mounts the board into the Fed Watch shell. Returns 'ready', 'missing' or 'invalid'.
  // Never throws: bad content renders nothing and Fed Watch keeps working.
  function mount(doc, shell, opts) {
    opts = opts || {};
    var content = opts.content !== undefined ? opts.content : root.FED_BOARD_CONTENT;
    if (content === undefined || content === null) return 'missing';
    var c;
    try { c = validate(content); } catch (e) { return 'invalid'; }
    renderBoard(doc, shell, c);
    FedBoard.instance = { section: doc.getElementById('fw-board') };
    return 'ready';
  }

  var FedBoard = { SCHEMA: SCHEMA, validate: validate, mount: mount, render: renderBoard,
    safeUrl: safeUrl, ValidationError: ValidationError, instance: null };
  root.FedBoard = FedBoard;
  if (typeof module !== 'undefined' && module.exports) module.exports = FedBoard;
})(typeof window !== 'undefined' ? window : globalThis);
