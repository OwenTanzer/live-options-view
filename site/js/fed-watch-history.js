// A dated, local snapshot. The briefing makes no archive request until History opens.
(function (root) {
  'use strict';
  const asset = 'data/fed-watch-history-20261206.json';
  const pageSize = 20;
  const sourcedDate = row => row.official_published_on || row.effective_date || row.observation_period;
  const readable = key => key.replaceAll('_', ' ');
  const value = v => v == null ? 'Unavailable' : String(v);

  function summary(row) {
    if (row.document_kind) return readable(row.document_kind);
    if (row.source === 'New York Fed') return 'Effective federal funds rate · ' + row.rate_percent + '%';
    if (row.source === 'Board policy') return 'Target range · ' + row.target_lower_percent + '–' + row.target_upper_percent + '%';
    if (row.establishment) {
      const jobs = row.establishment.payroll_change_jobs;
      return 'Payroll change · ' + (jobs == null ? 'unavailable' : jobs.toLocaleString('en-US') + ' jobs');
    }
    const m = row.metrics.headline.month_over_month;
    return (row.family || row.source) + ' · headline monthly ' + (m.value == null ? readable(m.status) : m.value + '%');
  }

  function append(parent, tag, text) {
    const node = parent.ownerDocument.createElement(tag);
    if (text != null) node.textContent = text;
    parent.appendChild(node);
    return node;
  }

  function sourceLink(parent, label, url) {
    const href = root.FedWatch.safeUrl(url);
    if (!href) return;
    const a = append(parent, 'a', label);
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  }

  function fields(parent, data) {
    const dl = append(parent, 'dl');
    for (const [key, val] of Object.entries(data)) {
      if (['notice', 'affiliation_disclaimer', 'terms_url'].includes(key)) continue;
      append(dl, 'dt', readable(key));
      const dd = append(dl, 'dd');
      if (val && typeof val === 'object') fields(dd, val);
      else if (key.endsWith('_url')) sourceLink(dd, 'Official source', val);
      else dd.textContent = value(val);
    }
  }

  function mount(doc, shell) {
    const panel = append(shell, 'details');
    panel.id = 'fw-history';
    panel.className = 'fw-history fw-card';
    const trigger = append(panel, 'summary', 'History · Browse official records');
    append(panel, 'p', 'Dec 7, 2024 – Dec 6, 2026 · 679 records. Jobs, CPI and PCE cover 24 observation months. The Board archive includes 16 decisions and 90 document links. New York Fed rates cover 498 business dates through Dec 3. FRED and optional FRASER records were unavailable.');
    append(panel, 'p', 'Dates below use official publication where known, the rate effective date for EFFR, and the meeting date for documents with an unknown posting date.');
    const controls = append(panel, 'div');
    controls.className = 'fw-history-controls';
    function control(tag, label) {
      const id = 'fw-history-' + label.toLowerCase();
      const group = append(controls, 'div');
      append(group, 'label', label).htmlFor = id;
      const input = append(group, tag);
      input.id = id;
      return input;
    }
    const source = control('select', 'Source');
    append(source, 'option', 'All sources').value = '';
    const from = control('input', 'From');
    const to = control('input', 'Through');
    from.type = to.type = 'date';
    const status = append(panel, 'p');
    status.setAttribute('role', 'status');
    const notice = append(panel, 'div');
    notice.className = 'fw-small';
    const list = append(panel, 'ol');
    const nav = append(panel, 'div');
    nav.className = 'fw-history-controls';
    const newer = append(nav, 'button', 'Newer');
    const older = append(nav, 'button', 'Older');
    const close = append(nav, 'button', 'Return to briefing');
    const retry = append(panel, 'button', 'Retry loading history');
    retry.hidden = true;
    let rows, loading = false, page = 0;
    function draw() {
      if (!rows) return;
      const result = rows.filter(r => (!source.value || source.value === r.source) &&
        (!from.value || sourcedDate(r) >= from.value) && (!to.value || sourcedDate(r) <= to.value));
      const start = page * pageSize;
      const slice = result.slice(start, start + pageSize);
      status.textContent = result.length ? (start + 1) + '–' + (start + slice.length) + ' of ' + result.length + ' records · newest first' : 'No matching records.';
      list.replaceChildren();
      list.start = start + 1;
      notice.replaceChildren();
      const rate = slice.find(r => r.source === 'New York Fed');
      if (rate) {
        append(notice, 'p', rate.notice + ' ' + rate.affiliation_disclaimer);
        sourceLink(notice, 'New York Fed terms of use', rate.terms_url);
      }
      slice.forEach(r => {
        const li = append(list, 'li');
        const dateLabel = r.official_published_on ? 'Published' : r.effective_date ? 'Effective' : 'Meeting';
        append(li, 'span', dateLabel + ' ' + sourcedDate(r) + ' · ' + r.source);
        const item = append(li, 'details');
        append(item, 'summary', summary(r) + ' · ' + r.observation_period);
        sourceLink(item, r.document_url ? 'Open official document' : 'Open official source', r.document_url || r.source_url);
        fields(item, r);
      });
      newer.disabled = page === 0;
      older.disabled = start + pageSize >= result.length;
    }
    async function load() {
      if (loading || rows) return;
      loading = true;
      controls.hidden = newer.hidden = older.hidden = true;
      retry.hidden = true;
      status.textContent = 'Loading historical records…';
      try {
        const response = await root.fetch(asset, { mode: 'same-origin', redirect: 'error' });
        if (!response.ok) throw new Error('Archive unavailable');
        const data = await response.json();
        if (!Array.isArray(data) || data.length !== 679 || new Set(data.map(r => r.id)).size !== data.length) throw new Error('Incomplete archive');
        data.forEach(r => { if (!r.id || !r.source || !sourcedDate(r) || !root.FedWatch.safeUrl(r.source_url)) throw new Error('Invalid record'); summary(r); });
        rows = data.sort((a,b) => sourcedDate(b).localeCompare(sourcedDate(a)) || a.id.localeCompare(b.id));
        [...new Set(rows.map(r => r.source))].sort().forEach(s => append(source, 'option', s));
        controls.hidden = newer.hidden = older.hidden = false;
        draw();
      } catch {
        status.textContent = 'History could not load. The current briefing is available.';
        retry.hidden = false;
      } finally { loading = false; }
    }
    panel.addEventListener('toggle', () => { if (panel.open) load(); });
    retry.onclick = load;
    close.onclick = () => { panel.open = false; trigger.focus(); };
    newer.onclick = () => { page--; draw(); };
    older.onclick = () => { page++; draw(); };
    [source, from, to].forEach(node => node.onchange = () => { page = 0; draw(); });
  }
  root.FedWatchHistory = { mount };
})(window);
