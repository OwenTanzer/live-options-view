// Fed Watch hand-curated content (OA-253 Subtask I5). Classic script, loaded just before
// js/fed-watch.js. This is the only file a curator edits for the week: plain data, no code.
// Every figure is a dated public example (BLS / BEA / Federal Reserve releases) and is labelled
// "sample" on screen. Nothing here is fetched, collected or live. Rules the renderer enforces
// (js/fed-watch.js validate()): a value is a number or null; a null value needs a status
// (not_published, scheduled, not_connected ...) and is never drawn as 0; links must be https.
// States: verified, sample, scheduled, pending, not_published, stale, not_connected,
// link_only, prototype, reusable, reported, commentary, secondary.
(function (root) {
  'use strict';
  var FED_WATCH_CONTENT = {
    schema: 'fed-watch-content/v1',
    mode: 'sample',
    as_of: 'Sun Dec 7, 2026 · 9:00 a.m. PT',
    timezone_note: 'Times shown in PT. Release times are 8:30 a.m. ET (5:30 a.m. PT) unless stated.',
    banner: 'Hand-curated sample. Every number is a dated public release (BLS Dec 4, BEA Nov 25, BLS Nov 10), not a live feed. This screen does not follow the One Clock cursor yet.',
    entry_hint: 'Jobs, inflation & Fed releases · next: FOMC Wed Dec 9',

    next: [
      { kind: 'Next release · before the decision', title: 'Tue Dec 8 · 5:30 a.m. PT — Q3 productivity & unit labor costs (revised)', source: 'BLS', state: 'scheduled' },
      { kind: 'Next FOMC decision', title: 'Wed Dec 9 · 11:00 a.m. PT statement · 11:30 a.m. PT press conference', source: 'Federal Reserve Board', state: 'pending' }
    ],

    jobs: {
      state: 'sample',
      reference_period: 'November 2026',
      released: 'Fri Dec 4 · 5:30 a.m. PT',
      first_received: 'Dec 6 · 4:56 p.m. PT (dry run)',
      payrolls: { label: 'Nonfarm payroll change', value: -6000, unit: 'jobs', note: 'Establishment survey (CES)', status: 'published' },
      unemployment: { label: 'Unemployment rate', value: 4.0, unit: 'percent', note: 'Household survey (CPS)', status: 'published' },
      revisions: [
        { period: 'Sep 2026', previous: 60000, revised: 3000 },
        { period: 'Oct 2026', previous: 165000, revised: 144000 }
      ],
      revision_note: 'Revisions appear only from the release that published them (Dec 4).',
      trend: [
        { period: 'Sep', label: 'Sep · revised', value: 3000, previous: 60000 },
        { period: 'Oct', label: 'Oct · revised', value: 144000, previous: 165000 },
        { period: 'Nov', label: 'Nov · first estimate', value: -6000, previous: null }
      ],
      gaps: [ { label: 'Unemployment history', state: 'not_connected', reason: 'only the latest value is extracted' } ],
      links: [ { label: 'BLS Employment Situation, Dec 4', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' } ]
    },

    inflation: {
      state: 'sample',
      headline: [
        { label: 'Core PCE · annual (y/y)', value: 3.3, signed: false, note: 'October · BEA · +0.3% monthly', status: 'published' },
        { label: 'CPI · monthly (m/m)', value: 0.4, signed: true, note: 'October · BLS · 12-month not published', status: 'published' }
      ],
      scales: { month_over_month: 0.5, year_over_year: 4.0 },
      rows: [
        { name: 'CPI-U headline', ref: 'Oct 2026 · BLS', mm: { value: 0.4, status: 'published' }, yy: { value: null, status: 'not_published' } },
        { name: 'CPI-U core', ref: 'Oct 2026 · BLS', mm: { value: 0.3, status: 'published' }, yy: { value: null, status: 'not_published' } },
        { name: 'PCE headline', ref: 'Oct 2026 · BEA', mm: { value: 0.3, status: 'published' }, yy: { value: 3.8, status: 'published' } },
        { name: 'PCE core', ref: 'Oct 2026 · BEA', mm: { value: 0.3, status: 'published' }, yy: { value: 3.3, status: 'published' } }
      ],
      releases: [
        { label: 'CPI', text: 'ref. Oct 2026 · released Tue Nov 10 · 5:30 a.m. PT · first received Dec 6 · 4:56 p.m. PT (dry run)' },
        { label: 'PCE', text: 'ref. Oct 2026 · released Wed Nov 25 · 5:30 a.m. PT · first received Dec 6 · 4:56 p.m. PT (dry run)' }
      ],
      gaps: [ { label: 'Trend history', state: 'not_connected', reason: 'September fixtures exist, values not extracted' } ],
      links: [
        { label: 'BLS CPI, Nov 10', url: 'https://www.bls.gov/news.release/archives/cpi_11102026.htm' },
        { label: 'BEA PCE, Nov 25', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' }
      ]
    },

    // Official releases only, oldest first. A marker row splits before/after.
    timeline: [
      { when: 'Tue Nov 10 · 5:30a', title: 'Consumer Price Index', sub: 'Ref. Oct 2026 · BLS · 12-month not published', topic: 'inflation', state: 'sample', detail: 'released', url: 'https://www.bls.gov/news.release/archives/cpi_11102026.htm' },
      { when: 'Wed Nov 18 · 11:00a', title: 'FOMC minutes, Oct 27–28 meeting', sub: 'Board · publication notice + calendar = one document', topic: 'fed', state: 'link_only', url: 'https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm' },
      { when: 'Wed Nov 25 · 5:30a', title: 'Personal Income and Outlays (PCE)', sub: 'Ref. Oct 2026 · BEA', topic: 'inflation', state: 'sample', detail: 'released', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' },
      { when: 'Fri Dec 4 · 5:30a', title: 'Employment Situation', sub: 'Ref. Nov 2026 · BLS · revises Sep and Oct', topic: 'jobs', state: 'sample', detail: 'revised prior', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' },
      { marker: 'now', label: 'Now · Sun Dec 7 (sample as-of)' },
      { when: 'Tue Dec 8 · 5:30a', title: 'Productivity and Costs, Q3 revised', sub: 'Unit labor costs · BLS · before the decision', topic: 'jobs', state: 'scheduled', url: 'https://www.bls.gov/schedule/2026/12_sched_list.htm' },
      { marker: 'decision', label: 'FOMC decision · Wed Dec 9 · 11:00 a.m. PT · press conference 11:30' },
      { when: 'Wed Dec 9 · 11:00a', title: 'FOMC statement, implementation note, projections', sub: 'Board · Dec 8–9 meeting', topic: 'fed', state: 'pending', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' },
      { when: 'Thu Dec 10 · 5:30a', title: 'Consumer Price Index', sub: 'Ref. Nov 2026 · BLS · after the decision', topic: 'inflation', state: 'scheduled', url: 'https://www.bls.gov/schedule/2026/12_sched_list.htm' },
      { when: 'Wed Dec 23 · date only', title: 'Personal Income and Outlays (PCE)', sub: 'Ref. Nov 2026 · BEA · time not stated by source', topic: 'inflation', state: 'scheduled', url: 'https://www.bea.gov/news/schedule' },
      { when: 'Wed Dec 30 · 11:00a', title: 'FOMC minutes, Dec 8–9 meeting', sub: 'Board', topic: 'fed', state: 'scheduled', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' }
    ],
    timeline_note: 'Above the decision line: can inform the Dec 9 decision. Below: published after it. Topic labels use the same records as the topic groups; no release appears twice.',

    fed: {
      range: { low: 3.75, high: 4.0, set: 'Wed Oct 28', source: 'FOMC statement', vote: '10–2 (Cook, Hammack preferred +25 bp)', effective: 'Effective Oct 29 per the implementation note', state: 'sample', detail: 'dated Oct 28 statement' },
      next_meeting: { title: 'Dec 8–9 meeting · decision pending', note: 'Projections (SEP) meeting. No December statement, note, projections or transcript exist at this as-of time.', state: 'pending' },
      documents: [
        { kind: 'Statement', label: 'Oct 28 statement', note: 'text unavailable', url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm', next: 'Dec 9 · 11:00 a.m. PT · pending' },
        { kind: 'Implementation note', label: 'Oct 28 note', note: 'effective Oct 29', url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a1.htm', next: 'Dec 9 · pending' },
        { kind: 'Projections (SEP)', label: 'Sep 16 table', note: 'conditional projections, not a forecast', url: 'https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20260916.htm', next: 'Dec 9 · pending' },
        { kind: 'Minutes', label: 'Oct minutes (Nov 18)', note: 'Sep minutes revised Nov 3, same URL', url: 'https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm', next: 'Dec 30 · Dec meeting minutes' },
        { kind: 'Press conference', label: 'Board December calendar', note: 'transcript link not yet mapped', url: 'https://www.federalreserve.gov/newsevents/2026-December.htm', next: 'Dec 9 · 11:30 a.m. PT · pending' }
      ],
      note: 'Links go to federalreserve.gov. Full text is not ingested (automated retrieval returned 403), so it is labelled text unavailable.'
    },

    groups: [
      { id: 'official', name: 'Official releases & data', role: 'Same records as the timeline. Source of every number above.', items: [
        { title: 'BLS · Employment Situation, November', meta: 'Dec 4', state: 'sample', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' },
        { title: 'BEA · Personal Income and Outlays, October', meta: 'Nov 25', state: 'sample', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' } ] },
      { id: 'speakers', name: 'Fed speakers & testimony', role: 'Board speeches and testimony RSS (prototype feed).', items: [
        { title: 'Jefferson · speech on oil, prices and real income', meta: 'Nov 19 · Board', state: 'prototype', url: 'https://www.federalreserve.gov/newsevents/speech/jefferson20261119a.htm' },
        { title: 'Waller · speech leaning toward +25 bp', meta: 'Nov 10 · Board', state: 'prototype', url: 'https://www.federalreserve.gov/newsevents/speech/waller20261110a.htm' } ] },
      { id: 'balance', name: 'Balance sheet & liquidity', role: 'QT, reserves, repo/RRP, funding.', items: [],
        empty: { state: 'not_connected', reason: 'No source mapped yet.' } },
      { id: 'leadership', name: 'Fed leadership', role: 'Nominations, confirmation, independence.', items: [],
        empty: { state: 'not_connected', reason: 'Topic defined, no source observed.' } },
      { id: 'treasury', name: 'Treasury & market context', role: 'Market context, not Fed policy.', items: [
        { title: 'Treasury 2-year constant-maturity yield', meta: 'Official daily series · overview source on master', state: 'reusable', url: 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates' },
        { title: 'Treasury press releases', meta: 'Page scraper prototype', state: 'prototype', url: 'https://home.treasury.gov/news/press-releases' },
        { title: 'OFAC recent actions', meta: 'Sanctions · not a Fed input', state: 'secondary', url: 'https://ofac.treasury.gov/recent-actions' } ] },
      { id: 'reporting', name: 'Related reporting', role: 'Attributed. Never fills an official value.', items: [
        { title: 'Reuters poll: 93 of 93 expect 4.00–4.25% (via Investing.com)', meta: 'Dec 2 · survey closed before Dec 4 jobs data', state: 'reported', url: 'https://www.investing.com/news/economy-news/fed-to-raise-interest-rates-this-month-and-again-early-next-year-5061281' },
        { title: 'Reuters: hike bets hold, half-point bets fade (via Investing.com)', meta: 'Dec 4 · after jobs data', state: 'reported', url: 'https://www.investing.com/news/economy-news/fed-seen-sticking-to-rate-hike-next-week-5067579' },
        { title: 'FHLBNY market desk note', meta: 'Dec 4 · desk commentary', state: 'commentary', url: 'https://www.fhlbny.com/w/fi/msd/2026/261204' } ] }
    ],

    sources: [
      { name: 'BLS Employment Situation archive', feeds: 'Jobs', note: 'Adapter dry run Dec 6 · 8/8 tests (PR #470)', state: 'sample', detail: 'verified offline' },
      { name: 'BLS CPI archive', feeds: 'Inflation', note: 'Adapter dry run Dec 6 (PR #470)', state: 'sample', detail: 'verified offline' },
      { name: 'BEA releases RSS + PCE page', feeds: 'Inflation, timeline', note: 'RSS 200, 51 items (Dec 6 check)', state: 'sample', detail: 'verified offline' },
      { name: 'Board FOMC calendar', feeds: 'Timeline, Fed context', note: 'Offline discovery proof; production unverified', state: 'sample', detail: 'dated snapshot' },
      { name: 'Board monetary-policy RSS', feeds: 'Fed context', note: 'Headline + link only; no full text', state: 'prototype' },
      { name: 'Board press (all) RSS', feeds: 'Discovery', note: '200, 20 items (Dec 6 check)', state: 'prototype' },
      { name: 'Board speeches + testimony RSS', feeds: 'Speakers', note: 'Example state: last good check Dec 4 · 3 d', state: 'stale', detail: 'example' },
      { name: 'Treasury 2-year CMT yield', feeds: 'Market context', note: 'Live overview feed on master', state: 'reusable' },
      { name: 'Treasury press + OFAC scrapers', feeds: 'Market / secondary', note: 'Unpushed prototype', state: 'prototype' },
      { name: 'News archive + Fed/Treasury tags', feeds: 'Related reporting', note: 'Live pilot: 4 sources, oil + AI only', state: 'reusable' },
      { name: 'BLS Latest RSS', feeds: 'Discovery', note: '403 to automated requests (Dec 6)', state: 'not_connected' },
      { name: 'BLS release schedule (ICS)', feeds: 'Timeline', note: 'Official file exists; not wired', state: 'not_connected' },
      { name: 'Balance sheet / leadership sources', feeds: 'Topic groups', note: 'None mapped', state: 'not_connected' }
    ]
  };
  root.FED_WATCH_CONTENT = FED_WATCH_CONTENT;
  if (typeof module !== 'undefined' && module.exports) module.exports = FED_WATCH_CONTENT;
})(typeof window !== 'undefined' ? window : globalThis);
