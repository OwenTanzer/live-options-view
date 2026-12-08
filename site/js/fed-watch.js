// Fed Watch screen (OA-253 Subtask I5, layout C). Classic script, loaded after
// js/fed-watch-content.js and before js/tab-switching.js. It adds one button to the News tab
// (#fed-watch-entry) and a dedicated screen (#fed-watch) that replaces the headlines while open;
// "Back to News headlines" restores them where they were. The headlines panel itself is never
// re-rendered or changed: while Fed Watch is open, #news-panel only carries data-fw-away, which
// the scoped stylesheet hides.
// Content is hand-curated (FED_WATCH_CONTENT). validate() refuses anything that would let a
// missing figure render as a number: a value is a finite number or null, a null value needs a
// status, and a status of not_published / scheduled / not_connected never carries a number.
// Text goes through textContent only; links are https only and re-checked with new URL().
// If the content is missing or invalid, News keeps working and the button says so.
(function (root) {
  'use strict';

  var SCHEMA = 'fed-watch-content/v1';
  var URL_MAX = 2048;
  var BAD_URL_CHARS = /[\s\u0000-\u001f\u007f-\u009f­​-‏‪-‮⁠-⁤﻿]/;
  var MINUS = '−';

  // One look per state, everywhere (spec item 5). The word carries the meaning; colour only helps.
  var STATES = {
    verified: '✓ Verified',
    sample: 'Sample',
    scheduled: '◷ Scheduled',
    pending: '◷ Decision pending',
    not_published: '— Not published',
    stale: '⧗ Stale',
    not_connected: '⊘ Not connected',
    link_only: 'Link only',
    prototype: 'Prototype feed',
    reusable: '✓ Reusable today',
    reported: 'Reported expectation',
    commentary: 'Commentary',
    secondary: 'Secondary context'
  };
  var VALUE_STATUSES = { published: true, not_published: true, scheduled: true, not_connected: true, stale: true };
  var NO_NUMBER = { not_published: true, scheduled: true, not_connected: true };
  var TOPICS = { jobs: 'Jobs', inflation: 'Inflation', fed: 'Fed' };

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
  function state(x, where) { need(Object.prototype.hasOwnProperty.call(STATES, x), where + ': unknown state ' + JSON.stringify(x)); }

  function checkValue(v, where) {
    need(isObj(v), where + ': value object required');
    var status = v.status === undefined ? 'published' : v.status;
    need(VALUE_STATUSES[status] === true, where + ': unknown value status ' + JSON.stringify(status));
    if (v.value === null) {
      need(status !== 'published', where + ': a missing value needs a status other than published');
    } else {
      need(typeof v.value === 'number' && isFinite(v.value), where + ': value must be a finite number or null');
      need(!NO_NUMBER[status], where + ': status ' + status + ' cannot carry a number');
    }
  }
  function checkLinks(list, where) {
    need(Array.isArray(list), where + ': list required');
    list.forEach(function (l, i) { need(isObj(l) && isStr(l.label) && isStr(l.url), where + '[' + i + ']: label and url required'); });
  }
  function checkArray(x, where) { need(Array.isArray(x), where + ': list required'); return x; }

  function validate(c) {
    need(isObj(c), 'content missing');
    need(c.schema === SCHEMA, 'schema must be ' + SCHEMA);
    need(c.mode === 'sample' || c.mode === 'verified', 'mode must be sample or verified');
    need(isStr(c.as_of) && isStr(c.banner) && isStr(c.entry_hint), 'as_of, banner and entry_hint required');
    checkArray(c.next, 'next').forEach(function (n, i) { need(isStr(n.kind) && isStr(n.title), 'next[' + i + ']'); state(n.state, 'next[' + i + ']'); });

    var j = c.jobs; need(isObj(j), 'jobs required'); state(j.state, 'jobs');
    need(isStr(j.reference_period) && isStr(j.released), 'jobs: reference_period and released required');
    checkValue(j.payrolls, 'jobs.payrolls'); checkValue(j.unemployment, 'jobs.unemployment');
    checkArray(j.revisions, 'jobs.revisions').forEach(function (r, i) {
      need(isStr(r.period) && typeof r.previous === 'number' && typeof r.revised === 'number', 'jobs.revisions[' + i + ']');
    });
    checkArray(j.trend, 'jobs.trend').forEach(function (t, i) {
      need(isStr(t.label) && typeof t.value === 'number' && isFinite(t.value), 'jobs.trend[' + i + ']: label and value required');
      need(t.previous === null || t.previous === undefined || typeof t.previous === 'number', 'jobs.trend[' + i + '].previous');
    });
    checkLinks(j.links, 'jobs.links');
    (j.gaps || []).forEach(function (g, i) { state(g.state, 'jobs.gaps[' + i + ']'); });

    var f = c.inflation; need(isObj(f), 'inflation required'); state(f.state, 'inflation');
    need(isObj(f.scales) && f.scales.month_over_month > 0 && f.scales.year_over_year > 0, 'inflation.scales required');
    checkArray(f.headline, 'inflation.headline').forEach(function (h, i) { need(isStr(h.label), 'inflation.headline[' + i + ']'); checkValue(h, 'inflation.headline[' + i + ']'); });
    checkArray(f.rows, 'inflation.rows').forEach(function (r, i) {
      need(isStr(r.name), 'inflation.rows[' + i + '].name'); checkValue(r.mm, 'inflation.rows[' + i + '].mm'); checkValue(r.yy, 'inflation.rows[' + i + '].yy');
    });
    checkLinks(f.links, 'inflation.links');
    (f.gaps || []).forEach(function (g, i) { state(g.state, 'inflation.gaps[' + i + ']'); });

    checkArray(c.timeline, 'timeline').forEach(function (t, i) {
      if (t.marker !== undefined) { need(t.marker === 'now' || t.marker === 'decision', 'timeline[' + i + '].marker'); need(isStr(t.label), 'timeline[' + i + '].label'); return; }
      need(isStr(t.when) && isStr(t.title), 'timeline[' + i + ']: when and title required');
      need(Object.prototype.hasOwnProperty.call(TOPICS, t.topic), 'timeline[' + i + ']: unknown topic ' + JSON.stringify(t.topic));
      state(t.state, 'timeline[' + i + ']');
    });

    var fed = c.fed; need(isObj(fed) && isObj(fed.range) && isObj(fed.next_meeting), 'fed.range and fed.next_meeting required');
    need(typeof fed.range.low === 'number' && typeof fed.range.high === 'number' && fed.range.low <= fed.range.high, 'fed.range low/high');
    state(fed.range.state, 'fed.range'); state(fed.next_meeting.state, 'fed.next_meeting');
    checkArray(fed.documents, 'fed.documents').forEach(function (d, i) {
      need(isStr(d.kind) && isStr(d.label) && isStr(d.url), 'fed.documents[' + i + ']');
      if (d.alternate !== undefined) need(isObj(d.alternate) && isStr(d.alternate.label) && isStr(d.alternate.url), 'fed.documents[' + i + '].alternate');
    });

    checkArray(c.groups, 'groups').forEach(function (g, i) {
      need(isStr(g.name), 'groups[' + i + '].name');
      checkArray(g.items, 'groups[' + i + '].items').forEach(function (it, k) { need(isStr(it.title), 'groups[' + i + '].items[' + k + ']'); state(it.state, 'groups[' + i + '].items[' + k + ']'); });
      if (g.items.length === 0) { need(isObj(g.empty), 'groups[' + i + ']: an empty group must say why'); state(g.empty.state, 'groups[' + i + '].empty'); }
    });
    checkArray(c.sources, 'sources').forEach(function (s, i) { need(isStr(s.name), 'sources[' + i + ']'); state(s.state, 'sources[' + i + ']'); });
    return c;
  }

  // --- formatting -----------------------------------------------------------------------------
  function group3(n) { return String(Math.round(Math.abs(n))).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function fmtJobs(n, signed) {
    if (n === 0) return '0';
    var sign = n < 0 ? MINUS : (signed ? '+' : '');
    return sign + group3(n);
  }
  function fmtThousands(n) { return (n < 0 ? MINUS : n > 0 ? '+' : '') + group3(n / 1000) + 'k'; }
  function fmtPct(n, signed) {
    var sign = n < 0 ? MINUS : (signed && n > 0 ? '+' : '');
    return sign + Math.abs(n).toFixed(1) + '%';
  }
  // A value box: the number when there is one, otherwise the state word. Never 0 for missing.
  function valueText(v, kind, signed) {
    var status = v.status === undefined ? 'published' : v.status;
    if (v.value === null) return { text: STATES[status] ? STATES[status].replace(/^\S+ /, '') : status, missing: true, status: status };
    var text = kind === 'jobs' ? fmtJobs(v.value, signed) : fmtPct(v.value, signed);
    return { text: text, missing: false, status: status };
  }
  function chipText(s, detail) { return STATES[s] + (detail ? ' · ' + detail : ''); }

  // --- DOM helpers (textContent only) -----------------------------------------------------------
  function el(doc, tag, cls, text) {
    var n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function add(parent, child) { parent.appendChild(child); return child; }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function chip(doc, s, detail) { var c = el(doc, 'span', 'fw-chip fw-s-' + s, chipText(s, detail)); return c; }
  function link(doc, label, url, cls) {
    var href = safeUrl(url);
    if (!href) { var span = el(doc, 'span', 'fw-nolink', label); span.setAttribute('title', 'Link withheld: not a valid https URL'); return span; }
    var a = el(doc, 'a', cls || null, label);
    a.setAttribute('href', href);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
    return a;
  }
  function heading(doc, parent, level, text, id) { var h = add(parent, el(doc, 'h' + level, null, text)); if (id) h.setAttribute('id', id); return h; }
  function section(doc, parent, cls, labelId) { var s = add(parent, el(doc, 'section', cls)); if (labelId) s.setAttribute('aria-labelledby', labelId); return s; }
  function metric(doc, parent, label, v, kind, signed, note) {
    var box = add(parent, el(doc, 'div', 'fw-metric'));
    add(box, el(doc, 'div', 'fw-label', label));
    var t = valueText(v, kind, signed);
    add(box, el(doc, 'div', t.missing ? 'fw-big fw-missing' : 'fw-big', t.text));
    if (note) add(box, el(doc, 'div', 'fw-dim fw-small', note));
    return box;
  }
  function gaps(doc, parent, list) {
    (list || []).forEach(function (g) {
      var p = add(parent, el(doc, 'p', 'fw-gap fw-small'));
      add(p, el(doc, 'span', 'fw-dim', g.label + ': '));
      add(p, chip(doc, g.state));
      if (g.reason) add(p, el(doc, 'span', 'fw-dim', ' ' + g.reason));
    });
  }
  function links(doc, parent, list) {
    var p = add(parent, el(doc, 'p', 'fw-links fw-small'));
    list.forEach(function (l) { add(p, link(doc, l.label + ' ↗', l.url)); });
  }

  // --- sections ---------------------------------------------------------------------------------
  function renderJobs(doc, parent, j) {
    var card = section(doc, parent, 'fw-card fw-jobs', 'fw-h-jobs');
    var head = add(card, el(doc, 'div', 'fw-cardhead'));
    heading(doc, head, 2, 'Jobs', 'fw-h-jobs');
    add(head, chip(doc, j.state, 'dated release'));
    var grid = add(card, el(doc, 'div', 'fw-pair'));
    metric(doc, grid, j.payrolls.label, j.payrolls, 'jobs', false, j.payrolls.note);
    metric(doc, grid, j.unemployment.label, j.unemployment, 'pct', false, j.unemployment.note);
    var meta = add(card, el(doc, 'p', 'fw-meta fw-small'));
    add(meta, el(doc, 'span', 'fw-dim', 'Reference period '));
    add(meta, el(doc, 'strong', null, j.reference_period));
    add(meta, el(doc, 'span', 'fw-dim', ' · Released '));
    add(meta, el(doc, 'span', 'fw-mono', j.released));
    if (j.first_received) { add(meta, el(doc, 'span', 'fw-dim', ' · First received ')); add(meta, el(doc, 'span', 'fw-mono', j.first_received)); }

    if (j.trend.length) renderTrend(doc, card, j.trend);

    if (j.revisions.length) {
      var rev = add(card, el(doc, 'div', 'fw-revisions'));
      var total = j.revisions.reduce(function (s, r) { return s + (r.revised - r.previous); }, 0);
      var rh = add(rev, el(doc, 'div', 'fw-rowhead'));
      add(rh, el(doc, 'strong', null, 'Revisions in this release'));
      add(rh, el(doc, 'span', 'fw-dim', 'combined ' + fmtJobs(total, true)));
      var ul = add(rev, el(doc, 'ul', 'fw-revlist fw-mono'));
      j.revisions.forEach(function (r) {
        var li = add(ul, el(doc, 'li'));
        add(li, el(doc, 'span', 'fw-dim fw-period', r.period));
        add(li, el(doc, 'span', null, fmtJobs(r.previous, true)));
        add(li, el(doc, 'span', 'fw-dim', ' → '));
        add(li, el(doc, 'strong', null, fmtJobs(r.revised, true)));
        add(li, el(doc, 'span', 'fw-dim', ' (' + fmtJobs(r.revised - r.previous, true) + ')'));
      });
      if (j.revision_note) add(rev, el(doc, 'p', 'fw-dim fw-small', j.revision_note));
    }
    if (j.history_note) add(card, el(doc, 'p', 'fw-small', j.history_note));
    gaps(doc, card, j.gaps);
    links(doc, card, j.links);
  }

  function renderTrend(doc, parent, trend) {
    var wrap = add(parent, el(doc, 'div', 'fw-trend'));
    var cap = add(wrap, el(doc, 'p', 'fw-small'));
    add(cap, el(doc, 'strong', null, 'Payrolls, last ' + trend.length + ' months'));
    add(cap, el(doc, 'span', 'fw-dim', ' · thousands · dashed = earlier estimate'));
    var max = 1;
    trend.forEach(function (t) { max = Math.max(max, Math.abs(t.value), typeof t.previous === 'number' ? Math.abs(t.previous) : 0); });
    var described = trend.map(function (t) {
      return t.label + ' ' + fmtThousands(t.value) + (typeof t.previous === 'number' ? ' (was ' + fmtThousands(t.previous) + ')' : '');
    }).join('; ');
    var chart = add(wrap, el(doc, 'div', 'fw-bars'));
    chart.setAttribute('role', 'img');
    chart.setAttribute('aria-label', 'Payroll change: ' + described);
    var POS = 110, NEG = 22;
    trend.forEach(function (t) {
      var col = add(chart, el(doc, 'div', 'fw-col'));
      var pos = add(col, el(doc, 'div', 'fw-pos'));
      pos.style.height = POS + 'px';
      if (typeof t.previous === 'number' && t.previous > 0) {
        var ghost = add(pos, el(doc, 'div', 'fw-ghost'));
        ghost.style.height = Math.max(2, Math.round(POS * t.previous / max)) + 'px';
      }
      var lab = add(pos, el(doc, 'span', 'fw-barlabel fw-mono', (typeof t.previous === 'number' ? fmtThousands(t.previous) + ' → ' : '') + fmtThousands(t.value)));
      lab.setAttribute('aria-hidden', 'true');
      if (t.value > 0) { var b = add(pos, el(doc, 'div', 'fw-bar')); b.style.height = Math.max(2, Math.round(POS * t.value / max)) + 'px'; }
      var neg = add(col, el(doc, 'div', 'fw-neg'));
      neg.style.height = NEG + 'px';
      if (t.value < 0) { var nb = add(neg, el(doc, 'div', 'fw-bar')); nb.style.height = Math.max(2, Math.round(POS * -t.value / max)) + 'px'; }
      add(col, el(doc, 'div', 'fw-dim fw-small fw-collabel', t.label));
    });
  }

  function renderInflation(doc, parent, f) {
    var card = section(doc, parent, 'fw-card fw-infl', 'fw-h-infl');
    var head = add(card, el(doc, 'div', 'fw-cardhead'));
    heading(doc, head, 2, 'Inflation', 'fw-h-infl');
    add(head, chip(doc, f.state, 'dated releases'));
    var grid = add(card, el(doc, 'div', 'fw-pair'));
    f.headline.forEach(function (h) { metric(doc, grid, h.label, h, 'pct', !!h.signed, h.note); });

    var wrap = add(card, el(doc, 'div', 'fw-table-wrap'));
    var table = add(wrap, el(doc, 'table', 'fw-table'));
    add(table, el(doc, 'caption', 'fw-sr', 'Inflation by measure: monthly and annual rates on separate scales'));
    var thead = add(table, el(doc, 'thead'));
    var tr = add(thead, el(doc, 'tr'));
    add(tr, el(doc, 'th', null, 'Measure · ref. period')).setAttribute('scope', 'col');
    add(tr, el(doc, 'th', null, 'Monthly (m/m) · scale 0–' + f.scales.month_over_month + '%')).setAttribute('scope', 'col');
    add(tr, el(doc, 'th', null, 'Annual (y/y, 12-mo) · scale 0–' + f.scales.year_over_year + '%')).setAttribute('scope', 'col');
    var tbody = add(table, el(doc, 'tbody'));
    f.rows.forEach(function (r) {
      var row = add(tbody, el(doc, 'tr'));
      var th = add(row, el(doc, 'th'));
      th.setAttribute('scope', 'row');
      add(th, el(doc, 'strong', null, r.name));
      if (r.ref) add(th, el(doc, 'span', 'fw-dim fw-small fw-block', r.ref));
      inflCell(doc, row, r.mm, f.scales.month_over_month, true);
      inflCell(doc, row, r.yy, f.scales.year_over_year, false);
    });
    var rel = add(card, el(doc, 'div', 'fw-meta fw-small'));
    f.releases.forEach(function (x) { var p = add(rel, el(doc, 'p')); add(p, el(doc, 'span', 'fw-dim', x.label + ' ')); add(p, el(doc, 'span', null, x.text)); });
    add(rel, el(doc, 'p', 'fw-dim', '“Not published” means the agency did not publish that figure in this release. It is never shown as 0 and never filled from coverage.'));
    if (f.history_note) add(card, el(doc, 'p', 'fw-small', f.history_note));
    gaps(doc, card, f.gaps);
    links(doc, card, f.links);
  }
  function inflCell(doc, row, v, scale, signed) {
    var td = add(row, el(doc, 'td'));
    var line = add(td, el(doc, 'div', 'fw-cell'));
    var track = add(line, el(doc, 'span', 'fw-track'));
    track.setAttribute('aria-hidden', 'true');
    var t = valueText(v, 'pct', signed);
    if (t.missing) track.className = 'fw-track fw-hatch';
    else if (v.value > 0) { var fill = add(track, el(doc, 'span', 'fw-fill')); fill.style.width = Math.min(100, Math.round(100 * v.value / scale)) + '%'; }
    add(line, el(doc, 'span', t.missing ? 'fw-num fw-missing' : 'fw-num', t.text));
  }

  function renderTimeline(doc, parent, c) {
    var card = section(doc, parent, 'fw-card fw-timeline', 'fw-h-tl');
    var head = add(card, el(doc, 'div', 'fw-cardhead'));
    heading(doc, head, 2, 'Release timeline', 'fw-h-tl');
    add(head, el(doc, 'span', 'fw-dim fw-small', 'Official releases only · times PT · one row per official document'));
    var ol = add(card, el(doc, 'ol', 'fw-tl'));
    c.timeline.forEach(function (t) {
      if (t.marker) { add(ol, el(doc, 'li', 'fw-marker fw-marker-' + t.marker, t.label)); return; }
      var li = add(ol, el(doc, 'li', 'fw-tlrow fw-t-' + t.topic + (t.state === 'scheduled' || t.state === 'pending' ? ' fw-future' : '')));
      add(li, el(doc, 'span', 'fw-mono fw-when', t.when));
      var main = add(li, el(doc, 'span', 'fw-tlmain'));
      add(main, link(doc, t.title, t.url, 'fw-tltitle'));
      if (t.sub) add(main, el(doc, 'span', 'fw-dim fw-small fw-block', t.sub));
      add(li, el(doc, 'span', 'fw-topic fw-small', '● ' + TOPICS[t.topic]));
      var st = add(li, el(doc, 'span', 'fw-tlstate'));
      add(st, chip(doc, t.state, t.detail));
    });
    if (c.timeline_note) add(card, el(doc, 'p', 'fw-dim fw-small', c.timeline_note));
  }

  function renderFed(doc, parent, fed) {
    var card = section(doc, parent, 'fw-card fw-fed', 'fw-h-fed');
    heading(doc, card, 2, 'Official Fed context', 'fw-h-fed');
    var r = fed.range;
    add(card, el(doc, 'div', 'fw-label', 'Last official target range'));
    add(card, el(doc, 'div', 'fw-big fw-mono', r.low.toFixed(2) + '–' + r.high.toFixed(2) + '%'));
    add(card, el(doc, 'p', 'fw-small', 'Set ' + r.set + ' · ' + r.source + (r.vote ? ' · vote ' + r.vote : '')));
    if (r.effective) add(card, el(doc, 'p', 'fw-dim fw-small', r.effective));
    add(add(card, el(doc, 'p')), chip(doc, r.state, r.detail));
    var nm = add(card, el(doc, 'div', 'fw-pending'));
    add(nm, el(doc, 'strong', null, fed.next_meeting.title));
    add(nm, chip(doc, fed.next_meeting.state));
    if (fed.next_meeting.note) add(nm, el(doc, 'p', 'fw-dim fw-small', fed.next_meeting.note));
    add(card, el(doc, 'div', 'fw-label', 'Documents · official links'));
    var dl = add(card, el(doc, 'dl', 'fw-docs'));
    fed.documents.forEach(function (d) {
      add(dl, el(doc, 'dt', 'fw-dim', d.kind));
      var dd = add(dl, el(doc, 'dd'));
      add(dd, link(doc, d.label, d.url));
      if (d.alternate) {
        add(dd, el(doc, 'span', 'fw-dim fw-small', ' · '));
        add(dd, link(doc, d.alternate.label, d.alternate.url));
      }
      if (d.note) add(dd, el(doc, 'span', 'fw-dim fw-small', ' · ' + d.note));
      if (d.next) add(dd, el(doc, 'span', 'fw-small fw-block fw-nextdoc', '◷ ' + d.next));
    });
    if (fed.note) add(card, el(doc, 'p', 'fw-dim fw-small', fed.note));
  }

  function renderGroups(doc, parent, groups) {
    var sec = section(doc, parent, 'fw-groups-wrap', 'fw-h-groups');
    var head = add(sec, el(doc, 'div', 'fw-cardhead'));
    heading(doc, head, 2, 'Coverage by topic', 'fw-h-groups');
    add(head, el(doc, 'span', 'fw-dim fw-small', 'Discovery and context. Nothing here fills a number above.'));
    var grid = add(sec, el(doc, 'div', 'fw-groups'));
    groups.forEach(function (g) {
      var card = add(grid, el(doc, 'div', 'fw-card fw-group fw-g-' + (g.id || 'other')));
      var gh = add(card, el(doc, 'div', 'fw-rowhead'));
      add(gh, el(doc, 'h3', null, g.name));
      add(gh, el(doc, 'span', 'fw-dim fw-small', g.items.length ? g.items.length + (g.items.length === 1 ? ' item' : ' items') : '—'));
      if (g.role) add(card, el(doc, 'p', 'fw-dim fw-small', g.role));
      if (!g.items.length) {
        var p = add(card, el(doc, 'p', 'fw-small'));
        add(p, chip(doc, g.empty.state));
        if (g.empty.reason) add(p, el(doc, 'span', 'fw-dim', ' ' + g.empty.reason));
        return;
      }
      var ul = add(card, el(doc, 'ul', 'fw-items'));
      g.items.forEach(function (it) {
        var li = add(ul, el(doc, 'li'));
        add(li, link(doc, it.title, it.url));
        var m = add(li, el(doc, 'div', 'fw-small fw-itemmeta'));
        if (it.meta) add(m, el(doc, 'span', 'fw-dim', it.meta));
        add(m, chip(doc, it.state, it.detail));
      });
    });
  }

  function renderSources(doc, parent, sources) {
    var counts = {};
    sources.forEach(function (s) { counts[s.state] = (counts[s.state] || 0) + 1; });
    var det = add(parent, el(doc, 'details', 'fw-card fw-sources'));
    var sum = add(det, el(doc, 'summary'));
    add(sum, el(doc, 'strong', null, 'Sources and coverage'));
    var parts = [sources.length + ' sources'];
    ['verified', 'sample', 'prototype', 'reusable', 'stale', 'not_connected'].forEach(function (k) {
      if (counts[k]) parts.push(counts[k] + ' ' + STATES[k].replace(/^\S+ /, '').toLowerCase());
    });
    add(sum, el(doc, 'span', 'fw-dim fw-small', ' · ' + parts.join(' · ')));
    var wrap = add(det, el(doc, 'div', 'fw-table-wrap'));
    var table = add(wrap, el(doc, 'table', 'fw-table'));
    var tr = add(add(table, el(doc, 'thead')), el(doc, 'tr'));
    ['Source', 'Feeds', 'Last check / note', 'State'].forEach(function (h) { add(tr, el(doc, 'th', null, h)).setAttribute('scope', 'col'); });
    var tb = add(table, el(doc, 'tbody'));
    sources.forEach(function (s) {
      var row = add(tb, el(doc, 'tr'));
      add(row, el(doc, 'td', null, s.name));
      add(row, el(doc, 'td', 'fw-dim', s.feeds || ''));
      add(row, el(doc, 'td', 'fw-mono fw-small', s.note || ''));
      add(add(row, el(doc, 'td')), chip(doc, s.state, s.detail));
    });
  }

  function renderLegend(doc, parent) {
    var f = add(parent, el(doc, 'div', 'fw-legend fw-small'));
    f.setAttribute('aria-label', 'Data states');
    add(f, el(doc, 'span', 'fw-dim', 'States:'));
    ['verified', 'scheduled', 'not_published', 'not_connected'].forEach(function (s) { add(f, chip(doc, s)); });
    add(f, el(doc, 'span', 'fw-dim', 'Colour marks the topic; the word marks the state.'));
  }

  // Renders the whole screen into `container`. Returns 'ready' or 'invalid'.
  function render(doc, container, content, onBack) {
    clear(container);
    var shell = add(container, el(doc, 'div', 'fw-shell'));
    var top = add(shell, el(doc, 'div', 'fw-top'));
    var back = add(top, el(doc, 'button', 'fw-back', '← Back to News headlines'));
    back.setAttribute('type', 'button');
    if (onBack) back.addEventListener('click', onBack);
    var c;
    try { c = validate(content); } catch (e) {
      heading(doc, shell, 1, 'Fed Watch', 'fw-title').setAttribute('tabindex', '-1');
      add(shell, el(doc, 'p', 'fw-error', 'Fed Watch content is not available: ' + (e && e.message ? e.message : 'invalid content') + '. News headlines are unaffected.'));
      container.setAttribute('data-state', 'invalid');
      return 'invalid';
    }
    var head = add(shell, el(doc, 'header', 'fw-header'));
    var hl = add(head, el(doc, 'div'));
    heading(doc, hl, 1, 'Fed Watch', 'fw-title').setAttribute('tabindex', '-1');
    add(hl, el(doc, 'p', 'fw-dim', 'Jobs and inflation first, then the release timeline, official Fed documents and related coverage.'));
    var hr = add(head, el(doc, 'div', 'fw-asof'));
    add(hr, el(doc, 'span', 'fw-mono fw-asofbox', 'As of ' + c.as_of));
    if (c.timezone_note) add(hr, el(doc, 'span', 'fw-dim fw-small', c.timezone_note));
    {
      var b = add(shell, el(doc, 'p', 'fw-banner'));
      b.setAttribute('role', 'note');
      add(b, el(doc, 'strong', null, c.mode === 'sample' ? 'Sample · ' : 'Manually updated · '));
      add(b, el(doc, 'span', null, c.banner));
    }
    if (root.FedWatchHistory) root.FedWatchHistory.mount(doc, shell);
    if (root.FedBoard) root.FedBoard.mount(doc, shell);
    var next = add(shell, el(doc, 'div', 'fw-next'));
    next.setAttribute('aria-label', 'Next up');
    c.next.forEach(function (n) {
      var box = add(next, el(doc, 'div', 'fw-card fw-nextbox'));
      add(box, el(doc, 'div', 'fw-label', n.kind));
      var t = add(box, el(doc, 'div', 'fw-nexttitle', n.title));
      if (n.source) add(t, el(doc, 'span', 'fw-dim', ' · ' + n.source));
      add(box, chip(doc, n.state));
    });
    var lead = add(shell, el(doc, 'div', 'fw-lead'));
    renderJobs(doc, lead, c.jobs);
    renderInflation(doc, lead, c.inflation);
    var mid = add(shell, el(doc, 'div', 'fw-mid'));
    renderTimeline(doc, mid, c);
    renderFed(doc, mid, c.fed);
    renderGroups(doc, shell, c.groups);
    renderSources(doc, shell, c.sources);
    renderLegend(doc, shell);
    container.setAttribute('data-state', 'ready');
    return 'ready';
  }

  // --- wiring: button in News, open / back, tab visibility --------------------------------------
  function attach(doc, opts) {
    opts = opts || {};
    var entry = doc.getElementById('fed-watch-entry');
    var screen = doc.getElementById('fed-watch');
    var news = doc.getElementById('news-panel');
    if (!entry || !screen || !news) return null;
    var content = opts.content !== undefined ? opts.content : root.FED_WATCH_CONTENT;
    var win = opts.window || (typeof window !== 'undefined' ? window : null);
    var ok = true;
    try { validate(content); } catch (e) { ok = false; }
    var api = { open: false, newsActive: false, rendered: false, savedScroll: 0 };

    clear(entry);
    var btn = add(entry, el(doc, 'button', 'fw-entry-btn'));
    btn.setAttribute('type', 'button');
    btn.setAttribute('aria-controls', 'fed-watch');
    add(btn, el(doc, 'strong', null, 'Fed Watch'));
    add(btn, el(doc, 'span', 'fw-entry-hint', ok ? content.entry_hint : 'not available'));
    if (!ok) entry.setAttribute('data-state', 'unavailable');

    function apply() {
      entry.hidden = !api.newsActive || api.open;
      screen.hidden = !api.newsActive || !api.open;
      if (api.open) news.setAttribute('data-fw-away', ''); else news.removeAttribute('data-fw-away');
      btn.setAttribute('aria-expanded', api.open ? 'true' : 'false');
    }
    api.openScreen = function () {
      if (win) api.savedScroll = win.scrollY || 0;
      if (!api.rendered) { render(doc, screen, content, api.closeScreen); api.rendered = true; }
      api.open = true; apply();
      var h = doc.getElementById('fw-title');
      if (h && h.focus) h.focus();
      if (win && win.scrollTo) win.scrollTo(0, 0);
    };
    api.closeScreen = function () {
      var historyPanel = doc.getElementById('fw-history');
      if (historyPanel) historyPanel.open = false;
      api.open = false; apply();
      if (win && win.scrollTo) win.scrollTo(0, api.savedScroll);
      if (btn.focus) btn.focus({ preventScroll: true });
    };
    api.sync = function (newsActive) { api.newsActive = !!newsActive; apply(); };
    btn.addEventListener('click', api.openScreen);
    apply();
    return api;
  }

  var FedWatch = { SCHEMA: SCHEMA, STATES: STATES, validate: validate, render: render, attach: attach,
    safeUrl: safeUrl, fmtJobs: fmtJobs, fmtPct: fmtPct, ValidationError: ValidationError, instance: null };
  root.FedWatch = FedWatch;
  if (typeof module !== 'undefined' && module.exports) module.exports = FedWatch;
  if (typeof document !== 'undefined' && document.getElementById && document.getElementById('fed-watch')) {
    FedWatch.instance = attach(document);
  }
})(typeof window !== 'undefined' ? window : globalThis);
