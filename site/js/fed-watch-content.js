// Manually curated from dated official releases and the December Board calendar.
(function (root) {
  'use strict';
  var FED_WATCH_CONTENT = {
    schema: 'fed-watch-content/v1',
    mode: 'verified',
    as_of: 'Dec 6, 2026 · Pacific',
    timezone_note: 'Times shown in Pacific time.',
    banner: 'Figures reflect the dated releases below. This briefing stays fixed when you move the One Clock cursor.',
    entry_hint: 'Jobs, inflation & Fed releases · next: FOMC Wed Dec 9',

    next: [
      { kind: 'Next release · before the decision', title: 'Tue Dec 8 · 5:30 a.m. PT — Q3 productivity & unit labor costs (revised)', source: 'BLS', state: 'scheduled' },
      { kind: 'Next FOMC decision', title: 'Wed Dec 9 · 11:00 a.m. PT statement · 11:30 a.m. PT press conference', source: 'Federal Reserve Board', state: 'pending' }
    ],

    jobs: {
      state: 'verified',
      reference_period: 'November 2026',
      released: 'Fri Dec 4 · 5:30 a.m. PT',
      first_received: 'Dec 6 · 4:56 p.m. PT',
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
      history_note: 'Unemployment was 4.2% in September and 4.1% in October.',
      links: [ { label: 'BLS Employment Situation, Dec 4', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' } ]
    },

    inflation: {
      state: 'verified',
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
        { label: 'CPI', text: 'ref. Oct 2026 · released Tue Nov 10 · 5:30 a.m. PT · first received Dec 6 · 4:56 p.m. PT' },
        { label: 'PCE', text: 'ref. Oct 2026 · released Wed Nov 25 · 5:30 a.m. PT · first received Dec 6 · 4:56 p.m. PT' }
      ],
      history_note: 'September comparison: headline CPI +0.6% monthly and core PCE +3.1% annually.',
      links: [
        { label: 'BLS CPI, Nov 10', url: 'https://www.bls.gov/news.release/archives/cpi_11102026.htm' },
        { label: 'BEA PCE, Nov 25', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' }
      ]
    },

    // Official releases only, oldest first. A marker row splits before/after.
    timeline: [
      { when: 'Tue Nov 10 · 5:30a', title: 'Consumer Price Index', sub: 'Ref. Oct 2026 · BLS · 12-month not published', topic: 'inflation', state: 'verified', detail: 'released', url: 'https://www.bls.gov/news.release/archives/cpi_11102026.htm' },
      { when: 'Wed Nov 18 · 11:00a', title: 'FOMC minutes, Oct 27–28 meeting', sub: 'Board · publication notice + calendar = one document', topic: 'fed', state: 'link_only', url: 'https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm' },
      { when: 'Wed Nov 25 · 5:30a', title: 'Personal Income and Outlays (PCE)', sub: 'Ref. Oct 2026 · BEA', topic: 'inflation', state: 'verified', detail: 'released', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' },
      { when: 'Fri Dec 4 · 5:30a', title: 'Employment Situation', sub: 'Ref. Nov 2026 · BLS · revises Sep and Oct', topic: 'jobs', state: 'verified', detail: 'revised prior', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' },
      { marker: 'now', label: 'Briefing cutoff · Dec 6, Pacific' },
      { when: 'Tue Dec 8 · 5:30a', title: 'Productivity and Costs, Q3 revised', sub: 'Unit labor costs · BLS · before the decision', topic: 'jobs', state: 'scheduled', url: 'https://www.bls.gov/schedule/2026/12_sched_list.htm' },
      { marker: 'decision', label: 'FOMC decision · Wed Dec 9 · 11:00 a.m. PT · press conference 11:30' },
      { when: 'Wed Dec 9 · 11:00a', title: 'FOMC decision and statement', sub: 'Board · Dec 8–9 meeting', topic: 'fed', state: 'pending', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' },
      { when: 'Wed Dec 9', title: 'Implementation note', sub: 'Board · document pending', topic: 'fed', state: 'scheduled', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' },
      { when: 'Wed Dec 9', title: 'Summary of Economic Projections', sub: 'Expected for the December meeting', topic: 'fed', state: 'scheduled', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' },
      { when: 'Wed Dec 9 · 11:30a', title: 'FOMC press conference', sub: 'Event scheduled · transcript posting time unconfirmed', topic: 'fed', state: 'scheduled', url: 'https://www.federalreserve.gov/newsevents/2026-December.htm' },
      { when: 'Thu Dec 10 · 5:30a', title: 'Consumer Price Index', sub: 'Ref. Nov 2026 · BLS · after the decision', topic: 'inflation', state: 'scheduled', url: 'https://www.bls.gov/schedule/2026/12_sched_list.htm' },
      { when: 'Wed Dec 23 · 5:30a', title: 'Personal Income and Outlays (PCE)', sub: 'Ref. Nov 2026 · scheduled in BEA’s October release', topic: 'inflation', state: 'scheduled', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' },
      { when: 'Wed Dec 30 · 11:00a', title: 'FOMC minutes, Dec 8–9 meeting', sub: 'Board', topic: 'fed', state: 'scheduled', url: 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm' }
    ],
    timeline_note: 'Upcoming entries link to agency calendars until the dated releases are available.',

    fed: {
      range: { low: 3.75, high: 4.0, set: 'Wed Oct 28', source: 'Board implementation directive', effective: 'Effective Oct 29 per the implementation note', state: 'verified', detail: 'Oct 28 directive' },
      next_meeting: { title: 'Dec 8–9 meeting · decision pending', note: 'Projections (SEP) meeting. The December statement, implementation note, projections and transcript were not yet published at this briefing’s cutoff.', state: 'pending' },
      documents: [
        { kind: 'Statement', label: 'Oct 28 statement', note: 'October decision', url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm', next: 'Dec 9 · 11:00 a.m. PT · pending' },
        { kind: 'Implementation note', label: 'Oct 28 note', note: 'effective Oct 29', url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a1.htm', next: 'Dec 9 · pending' },
        { kind: 'Projections (SEP)', label: 'Sep 16 table', note: 'conditional projections, not a forecast', url: 'https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20260916.htm', next: 'Dec 9 · pending' },
        { kind: 'Minutes', label: 'Oct minutes (Nov 18, PDF)', note: 'Sep minutes revised Nov 3, same URL', url: 'https://www.federalreserve.gov/monetarypolicy/files/fomcminutes20261028.pdf', alternate: { label: 'HTML', url: 'https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm' }, next: 'Dec 30 · Dec meeting minutes' },
        { kind: 'Press conference', label: 'Oct 28 press conference', url: 'https://www.federalreserve.gov/monetarypolicy/fomcpresconf20261028.htm', next: 'Dec 9 · 11:30 a.m. PT · pending' },
        { kind: 'Transcript', label: 'Oct 28 press conference (PDF)', url: 'https://www.federalreserve.gov/mediacenter/files/FOMCpresconf20261028.pdf', note: 'Posting date unverified' },
        { kind: 'Standing strategy', label: 'Longer-run goals and policy strategy (PDF)', url: 'https://www.federalreserve.gov/monetarypolicy/files/fomc_longerrungoals.pdf', alternate: { label: 'Announcement', url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260128b.htm' }, note: 'Reaffirmed Jan 27; announced Jan 28, 2026' }
      ],
      note: 'The Board publishes each document separately. The September table remains the latest projections in this briefing.'
    },

    groups: [
      { id: 'official', name: 'Official releases & data', role: 'Same records as the timeline. Source of every number above.', items: [
        { title: 'BLS · Employment Situation, November', meta: 'Dec 4', state: 'verified', url: 'https://www.bls.gov/news.release/archives/empsit_12042026.htm' },
        { title: 'BEA · Personal Income and Outlays, October', meta: 'Nov 25', state: 'verified', url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026' } ] },
      { id: 'speakers', name: 'Fed speakers & testimony', role: 'Dated Board remarks. Individual views are attributed to the speaker.', items: [
        { title: 'Jefferson · speech on oil, prices and real income', meta: 'Nov 19 · Board', state: 'link_only', url: 'https://www.federalreserve.gov/newsevents/speech/jefferson20261119a.htm' },
        { title: 'Waller · speech leaning toward +25 bp', meta: 'Nov 10 · Board', state: 'link_only', url: 'https://www.federalreserve.gov/newsevents/speech/waller20261110a.htm' } ] },
      { id: 'balance', name: 'Balance sheet & liquidity', role: 'QT, reserves, repo/RRP, funding.', items: [],
        empty: { state: 'not_connected', reason: 'No source mapped yet.' } },
      { id: 'leadership', name: 'Fed leadership', role: 'Nominations, confirmation, independence.', items: [],
        empty: { state: 'not_connected', reason: 'Topic defined, no source observed.' } },
      { id: 'treasury', name: 'Treasury & market context', role: 'Market context, not Fed policy.', items: [
        { title: 'Treasury 2-year constant-maturity yield', meta: 'Official daily series', state: 'reusable', url: 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates' },
        { title: 'Treasury press releases', meta: 'Official Treasury archive', state: 'link_only', url: 'https://home.treasury.gov/news/press-releases' },
        { title: 'OFAC recent actions', meta: 'Sanctions · not a Fed input', state: 'secondary', url: 'https://ofac.treasury.gov/recent-actions' } ] },
      { id: 'reporting', name: 'Related reporting', role: 'Attributed. Never fills an official value.', items: [
        { title: 'Reuters poll: 93 of 93 expect 4.00–4.25% (via Investing.com)', meta: 'Dec 2 · survey closed before Dec 4 jobs data', state: 'reported', url: 'https://www.investing.com/news/economy-news/fed-to-raise-interest-rates-this-month-and-again-early-next-year-5061281' },
        { title: 'Reuters: hike bets hold, half-point bets fade (via Investing.com)', meta: 'Dec 4 · after jobs data', state: 'reported', url: 'https://www.investing.com/news/economy-news/fed-seen-sticking-to-rate-hike-next-week-5067579' },
        { title: 'FHLBNY market desk note', meta: 'Dec 4 · desk commentary', state: 'commentary', url: 'https://www.fhlbny.com/w/fi/msd/2026/261204' } ] }
    ],

    sources: [
      { name: 'BLS Employment Situation and CPI-U', feeds: 'Jobs and inflation', note: 'Dated releases and acquisition receipts', state: 'verified' },
      { name: 'BEA Personal Income and Outlays', feeds: 'PCE inflation', note: 'September and October releases', state: 'verified' },
      { name: 'Federal Reserve Board', feeds: 'Decisions and documents', note: 'Official calendar, statements and directives', state: 'verified' },
      { name: 'FRED and FRASER', feeds: 'Historical supplements', note: 'Unavailable during backfill (HTTP 503)', state: 'not_connected' }
    ]
  };
  root.FED_WATCH_CONTENT = FED_WATCH_CONTENT;
  if (typeof module !== 'undefined' && module.exports) module.exports = FED_WATCH_CONTENT;
})(typeof window !== 'undefined' ? window : globalThis);
