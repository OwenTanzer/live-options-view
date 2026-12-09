// Personality board data (OA-253 follow-up): all twelve FOMC voters — the seven governors
// of the Federal Reserve Board and the five regional Bank presidents who vote in 2026 —
// hand-curated from the political profiles in Notion (governors, frozen Dec 7, 2026, before the
// Dec 8-9 FOMC meeting) and from Fed and Reserve Bank sources (presidents). Positions are the
// profiles' words arranged on two axes, not a model: horizontal = relation to the administration,
// vertical = hawkish urgency, autumn 2026. Colour marks the nominating president only for
// governors (Trump rose, Biden blue, Obama gold); regional presidents are teal.
// Sources: Notion parent page 42f3c519-147b-8147-99be-c944cfa19d49 and its seven subpages
// (verified live Dec 7, 2026); research report
// ~/workspace/research_notes/fed-board-governors-profiles-20261207-1822/report.md.
// Presidents: federalreserve.gov, newyorkfed.org, clevelandfed.org, minneapolisfed.org,
// dallasfed.org, philadelphiafed.org — bios, speeches and dissent statements, verified
// Dec 8, 2026. Party labels are by nominating president, not Fed-published registration.
// Presidents are appointed by their Bank's board of directors and approved by the Board of
// Governors — never Senate-confirmed, and no confirmation vote is shown for them.
// Barr's earlier 2026 Board-vote dissents beyond the stress test are NOT cited here: the
// report flags their exact dates/vote counts as unverified. Kashkari's quote is from his
// Fed-published July dissent statement, not a press report.
(function (root) {
  'use strict';
  var FED_BOARD_CONTENT = {
    schema: "fed-board-content/v1",
    mode: "verified",
    as_of: "Dec 7, 2026",
    banner: "Profiles frozen before the Dec 8–9, 2026 FOMC meeting. The December vote, dissents and projections are not in this board.",
    frame: "All twelve FOMC voters — seven governors and five regional Bank presidents (New York permanent; Cleveland, Philadelphia, Dallas and Minneapolis rotating in 2026). Governors are nominated by the President and confirmed by the Senate; presidents are appointed by their Bank's board of directors and approved by the Board of Governors. Party balance among governors by nominating president, not Fed-published registration: Trump 3, Biden 3, Obama 1.",
    axes: {
      x: "Relation to the administration",
      x_left: "Trump-aligned",
      x_right: "Independence-defending",
      y: "Hawkish urgency, autumn 2026",
      y_top: "Most urgent",
      y_bottom: "Least urgent"
    },
    legend: "Tile border: governors by nominating president — rose Trump · blue Biden · gold Obama; teal for regional presidents. Colour marks the nominator only; positions are the profiles' words, not a score.",
    voters: [
      {
        id: "warsh", kind: "governor", name: "Kevin Warsh", initials: "KW",
        role: "Chair", board_term_end: "31 Jan 2040", chair_term_end: "21 May 2030",
        nominator: "Trump", confirmed: "Governor 12 May 2026, 51–45; Chair 13 May 2026, 54–45",
        lean: "Hawk by office; campaigned as a productivity dove",
        votes_2026: "Chair Jun–Oct: holds, unanimous Sep hike, Oct hold; no dissents",
        x: 48, y: 36,
        position_rationale: "The Chair — Trump's expected cutter who governed as a hawk, outflanked on the hawkish side in October.",
        contradictions: [
          { tension: "The expected cutter who governed as a hawk",
            pole_a: "Arrived as Trump's pick on an AI-productivity argument for lower rates, with Trump saying he would be disappointed without quick cuts",
            pole_b: "No cut under Warsh — one hike, and in September he said inflation was too high and had been for too long" },
          { tension: "Productivity dove, inflation hawk",
            pole_a: "Campaigned as a productivity dove: AI-driven productivity could allow lower rates without inflation",
            pole_b: "A historically inflation-hawkish figure — governor 2006–11, vocal QE critic — whose Jackson Hole keynote revived money matters and a quieter Fed" },
          { tension: "Outflanked on his own side",
            pole_a: "Secured a unanimous September hike and chairs a hawkish Board",
            pole_b: "In October, Cook and Hammack dissented for a hike — he was outflanked on the hawkish side, not the dovish side" }
        ],
        forces: [
          { force: "Trump's expectation of quick cuts", direction: "Pushing down on rates; whether Trump tolerates the hawkish turn is untested as of Dec 7" },
          { force: "Powell staying on the Board", direction: "Powell holds a voting seat through January 2028 and casts one vote on rate decisions." },
          { force: "Balance-sheet review", direction: "Reviewing about $6.7trn in assets; Treasuries-only shrinkage is a review, not voted policy" },
          { force: "Jackson Hole keynote, 28 Aug", direction: "Regime change, money matters, a quieter Fed — the framework he set for his chairmanship" }
        ],
        quote: { text: "We will deliver price stability, no ifs ands or buts", when: "28 Oct 2026", source: "FOMC press conference" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b81feb281e5f4c07349ef" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/warsh.htm" }
        ]
      },
      {
        id: "jefferson", kind: "governor", name: "Philip N. Jefferson", initials: "PJ",
        role: "Vice Chair", board_term_end: "31 Jan 2036", vice_chair_term_end: "7 Sep 2027",
        nominator: "Biden", confirmed: "Governor 11 May 2022, 91–7; Vice Chair 6 Sep 2023, 88–10",
        lean: "Centrist; data-dependent, inflation language hardening",
        votes_2026: "With the majority at every 2026 meeting: holds Jan–Jul, Sep hike, Oct hold; never dissented",
        x: 48, y: 88,
        position_rationale: "The centrist, data-dependent No. 2 under two chairs; never dissented.",
        contradictions: [
          { tension: "Least entangled, second in rank",
            pole_a: "The Board's least politically entangled member: an academic career, no partisan work",
            pole_b: "The institutional No. 2 — Vice Chair under two chairs, chairing Economic and Monetary Affairs and Board Affairs" },
          { tension: "Centrist language, hardening frame",
            pole_a: "Centrist, data-dependent language; risks to activity roughly balanced",
            pole_b: "His Oct 1 speech aligned with Warsh's inflation-first framing: inflation too high, upside risks to inflation" }
        ],
        forces: [
          { force: "Consensus role", direction: "Procedural influence, not dissent — never dissented in 2026, or on record at all" },
          { force: "Bipartisan standing", direction: "Confirmed 91–7 and 88–10 — the widest margins of any current governor" },
          { force: "Waller's December urgency", direction: "Jefferson's October framing stopped short of Waller's push for a December hike" }
        ],
        quote: { text: "Inflation is too high and has exceeded the Federal Reserve's 2 percent target for more than five years… I see upside risks to inflation", when: "1 Oct 2026", source: "Speech, Darden School, University of Virginia" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b81b2a62cd07eaa3a91b4" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/jefferson.htm" }
        ]
      },
      {
        id: "bowman", kind: "governor", name: "Michelle W. Bowman", initials: "MB",
        role: "Vice Chair for Supervision", board_term_end: "31 Jan 2034", vice_chair_term_end: "9 Jun 2029",
        nominator: "Trump", confirmed: "Governor 15 Nov 2018, 64–34; reappointed 12 Sep 2019, 60–31; VCS 4 Jun 2025, 48–46",
        lean: "Dove turned hawk on inflation; cost-conscious about tightening",
        votes_2026: "With the majority at every 2026 meeting: holds Jan–Jul, Sep hike, Oct hold; no dissent in 2026 (dissented for cuts Sep 2024, Jul 2025)",
        x: 22, y: 36,
        position_rationale: "Trump's most durable ally on the Board; hawkish language by November, cost-conscious about further tightening.",
        contradictions: [
          { tension: "The dove who turned hawk without dissenting",
            pole_a: "The Board's leading dove in 2024–25: dissented for cuts in Sep 2024 and Jul 2025",
            pole_b: "By Nov 2026 her language had turned hawkish on inflation — progress on lowering inflation has stalled — while voting with Warsh's hawkish consensus" },
          { tension: "Cost-conscious hawk, deregulation vehicle",
            pole_a: "The most cost-conscious of the hawks about further tightening: its benefit has to be carefully weighed against its costs for interest-rate-sensitive sectors",
            pole_b: "Simultaneously the administration's vehicle for bank deregulation — her stress-test overhaul is the clearest Trump-era imprint outside monetary policy" }
        ],
        forces: [
          { force: "Trump's backing", direction: "In place since 2018, elevated twice by Trump; VCS confirmed 48–46, the narrowest VCS vote" },
          { force: "Barr as internal opponent", direction: "Lone 6–1 dissent against her stress-test overhaul (29–30 Sep)" },
          { force: "Warren and Better Markets", direction: "External critics of her deregulation agenda; she rejected the SVB charge via the Starling review" },
          { force: "Waller's December call", direction: "On 10 Nov, Waller leaned toward a December hike; Bowman did not call for one the same day" }
        ],
        quote: { text: "Progress on lowering inflation has stalled over the past two years or so", when: "10 Nov 2026", source: "Council on Foreign Relations" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b81299868d1d136472c65" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/bowman.htm" }
        ]
      },
      {
        id: "barr", kind: "governor", name: "Michael S. Barr", initials: "MS",
        role: "Governor (former Vice Chair for Supervision)", board_term_end: "31 Jan 2032",
        former_role: "Vice Chair for Supervision, 19 Jul 2022–28 Feb 2025 (resigned the role)",
        nominator: "Biden", confirmed: "Governor and VCS 13 Jul 2022, 66–28",
        lean: "Hawkish on rates; the Board's hawk on supervision",
        votes_2026: "With the majority at every 2026 FOMC meeting: holds Jan–Jul, Sep hike, Oct hold; no monetary-policy dissent in 2026",
        x: 68, y: 38,
        position_rationale: "Hawkish on rates, the lone supervision dissenter against Bowman's overhaul.",
        contradictions: [
          { tension: "Hawk on rates, dove on supervision",
            pole_a: "Hawkish on rates in 2026: further policy adjustments are likely to be needed; only two months of data consistent with 2% core PCE inflation over the past 20 months",
            pole_b: "The Board's most hawkish voice on supervision — against deregulation: the lone 6–1 dissenter against Bowman's stress-test overhaul" },
          { tension: "Predecessor turned critic",
            pole_a: "Held the supervision vice-chair role himself until Feb 2025",
            pole_b: "Now Bowman's most authoritative internal critic from inside the Board" }
        ],
        forces: [
          { force: "Bowman's deregulation agenda", direction: "His 30 Sep dissent: the rule will reduce the dynamism, rigor, conservatism, and credibility of the stress test and thus undermine financial stability" },
          { force: "Dodd-Frank legacy", direction: "A key architect of the Act, defending the post-crisis regime from inside" },
          { force: "VCS resignation, Feb 2025", direction: "Stepped down from the role to pre-empt a dispute; Trump then installed Bowman" },
          { force: "Michigan base", direction: "On leave from the University of Michigan; his Detroit speech made him the Board's voice on auto and manufacturing conditions" }
        ],
        quote: { text: "In my base case, further policy adjustments are likely to be needed to ensure inflation comes down to target in a timely fashion", when: "29 Sep 2026", source: "Detroit Economic Club" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b8158a4c2c73af25b5161" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/barr.htm" }
        ]
      },
      {
        id: "cook", kind: "governor", name: "Lisa D. Cook", initials: "LC",
        role: "Governor", board_term_end: "31 Jan 2038",
        nominator: "Biden", confirmed: "Governor 10 May 2022, 51–50; reappointed 6 Sep 2023, 51–47",
        lean: "Favored a quarter-point hike in October",
        votes_2026: "With the majority Jan–Sep; dissented 28 Oct for a 25bp hike (with Hammack) — the only governor to dissent at that meeting",
        x: 88, y: 36,
        position_rationale: "Cook favored a hike at the October meeting while a challenge to her Board seat was before the Supreme Court.",
        contradictions: [
          { tension: "Most embattled, most central",
            pole_a: "First president ever to attempt firing a governor (25 Aug 2025); she sued, and the Supreme Court denied the government's stay 5–4 on 29 Jun 2026",
            pole_b: "Her survival (for now) is the institutional precedent for the Board's independence under Trump — and the stay denial was not a final merits ruling" },
          { tension: "Biden dove who out-hawked the chair",
            pole_a: "Arrived with a mainstream, Biden-appointee dove reputation",
            pole_b: "On October 28 she joined Hammack in voting for a quarter-point increase. The other governors supported holding rates." }
        ],
        forces: [
          { force: "The firing attempt and litigation", direction: "Trump v. Cook continues in the lower courts; the 5–4 stay denial did not finally decide whether the firing was lawful" },
          { force: "October dissent", direction: "Aligned her with Hammack, the most hawkish regional president, against Warsh's hold" },
          { force: "Closest governor confirmations", direction: "Confirmed 51–50 with the Vice President breaking the tie, reappointed 51–47 — both party-line; first Black woman on the Board" },
          { force: "Rural mandate work", direction: "Her Sep 30 Asheville speech — The Dual Mandate in Rural America — while backing the September hike" }
        ],
        quote: { text: "Inflation has been too high for too long… it has exceeded the Fed's 2 percent target for more than five years", when: "30 Sep 2026", source: "Speech, Asheville — The Dual Mandate in Rural America" },
        links: [
          { label: "October vote — Federal Reserve", url: "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm" },
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b8101b66fcee6b6d4a281" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/cook.htm" }
        ]
      },
      {
        id: "powell", kind: "governor", name: "Jerome H. Powell", initials: "JP",
        role: "Governor (former Chair)", board_term_end: "31 Jan 2028",
        former_role: "Chair, 5 Feb 2018–22 May 2026",
        nominator: "Obama", confirmed: "Governor 17 May 2012, 74–21; Chair 23 Jan 2018, 84–13; Chair reappointed 12 May 2022, 80–19",
        lean: "Consensus-builder; hawk by circumstance in 2026",
        votes_2026: "With the majority at every 2026 meeting: chaired holds Jan–Apr, then voted for the Sep hike and Oct hold as governor; never dissented",
        x: 76, y: 88,
        position_rationale: "The former chair keeping a low profile; his staying denies Trump a fourth seat.",
        contradictions: [
          { tension: "Former chair, ordinary governor",
            pole_a: "A former chair now an ordinary governor who votes with every majority, never dissents, and says he will keep a low profile",
            pole_b: "His presence is factionally decisive: it denies Trump a fourth appointee, and any Warsh move to cut rates would have to carry the former chair's vote" },
          { tension: "Hawk by circumstance, not temperament",
            pole_a: "Consensus-builder and institutionalist by temperament",
            pole_b: "In 2026 a hawk by circumstance: chaired the holds of Jan–Apr, then voted for Warsh's Sep hike and Oct hold" }
        ],
        forces: [
          { force: "Trump's attacks and the DOJ probe", direction: "Repeated attacks, threatened firing, a $2.5bn renovation suit threat; criminal probe opened Jan 2026, dropped Apr 2026; Fed IG (Sep 2026): no reasonable grounds for a criminal violation" },
          { force: "Staying until Jan 2028", direction: "He will not step down until the probe was fully concluded — preventing Trump from appointing a replacement for that seat" },
          { force: "May 31 independence speech", direction: "If any administration finds a way to remove Fed officials over policy differences, then future administrations will do so as well — without naming Trump" },
          { force: "Correct relations with Warsh", direction: "Warsh praised him at his swearing-in; Powell voted for Warsh's policies through October" }
        ],
        quote: { text: "If any administration finds a way to remove Fed officials over policy differences, then future administrations will do so as well", when: "31 May 2026", source: "JFK Profile in Courage Award acceptance, Boston" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b81b7a641d193c8ccc6d1" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/powell.htm" }
        ]
      },
      {
        id: "waller", kind: "governor", name: "Christopher J. Waller", initials: "CW",
        role: "Governor", board_term_end: "31 Jan 2030",
        nominator: "Trump", confirmed: "Governor 3 Dec 2020, 48–47",
        lean: "Most volatile label: dove in January, most vocal hawk by November",
        votes_2026: "Dissented for a 25bp cut 28 Jan (with Miran); with the majority Mar–Oct, including the Sep hike",
        x: 18, y: 10,
        position_rationale: "The most vocal hawk by November — floated 50bp for December — and the Trump-nominated dove of January.",
        contradictions: [
          { tension: "Dove in January, hawk by November",
            pole_a: "Dissented for a 25bp cut on 28 Jan 2026 (with Miran) — widely read as chair-race auditioning; Bessent confirmed him on the five-person shortlist",
            pole_b: "By November the Board's most vocal hawk: September inflation was bad, with no silver lining" },
          { tension: "The 50bp trial balloon",
            pole_a: "A 50 basis point hike in the policy rate should be considered at the December meeting; hiking only 25 basis points would put our credibility at risk",
            pole_b: "It was conditional on October core CPI around 0.3% — which it met on paper — and he said considered, not will vote for" }
        ],
        forces: [
          { force: "The failed chair candidacy", direction: "Trump picked Warsh instead; Waller's subsequent hawkish turn complicates any simple audition narrative" },
          { force: "Swing vote by temperament", direction: "Not a Warsh loyalist or a Powell loyalist; his Jan dissent aligned him with Miran, his Nov speech with Logan and the hawkish regional presidents" },
          { force: "Term to 2030", direction: "Outlasts Powell's governorship and Warsh's chair term — a long-horizon player" }
        ],
        quote: { text: "Let's just say it. September's inflation data were bad. There was no silver lining", when: "10 Nov 2026", source: "Bank of England Watchers Conference, London" },
        links: [
          { label: "Research profile (workspace access may be required)", url: "https://app.notion.com/p/42f3c519147b81e58581d48444166ccb" },
          { label: "Fed bio", url: "https://www.federalreserve.gov/aboutthefed/bios/board/waller.htm" }
        ]
      },
      {
        id: "williams", kind: "president", name: "John C. Williams", initials: "JCW",
        bank: "Federal Reserve Bank of New York",
        role: "President, New York Fed",
        fomc: "Vice Chair of the FOMC · Permanent voter",
        appointed: "Took office 18 June 2018 as 11th president and CEO of the New York Fed, appointed by the Bank’s board of directors and approved by the Board of Governors (not Senate-confirmed). Previously president of the San Francisco Fed, 2011–2018.",
        lean: "Centrist / cautious hawk, autumn 2026: backed the September hike, then counselled “no need for urgency” and pencilled in only one further hike late in the year",
        votes_2026: "With the majority at all seven meetings (Jan 10–2, Mar 11–1, Apr 8–4, Jun 12–0, Jul 9–3, Sep 12–0 hike, Oct 10–2). No dissents in 2026.",
        x: 72, y: 62,
        position_rationale: "The consensus-builder; hawkish on direction (“job No. 1” is 2% inflation) but the least urgent of the five after Paulson — “no need for urgency”, one more hike at most.",
        contradictions: [
          { tension: "Permanent power, quiet vote",
            pole_a: "FOMC Vice Chair and the only permanent-voting regional president; leads the bank that runs the System Open Market Account",
            pole_b: "Voted with the majority at every 2026 meeting and publicly cooled hike expectations (“no need for urgency”) while Hammack, Kashkari and Logan dissented around him" },
          { tension: "Stimulus advocate turned inflation-first",
            pole_a: "Career advocate of stimulus after the financial crisis and COVID-19; seminal research on the zero lower bound and the neutral rate (r-star)",
            pole_b: "In September 2026 called returning inflation to 2% “job No. 1” and backed a hike with inflation at 3.7%" },
          { tension: "Data-dependent academic vs market mover",
            pole_a: "Insists on “the totality of the data” and that his forecast is only a forecast — “time—and the totality of the data—will tell”",
            pole_b: "A single remark on 29 September 2026 cut market odds of an October hike from about 60% to just over 50%" }
        ],
        forces: [
          { force: "Second District / New York Fed markets role", direction: "Institutional gravity toward consensus and financial-stability caution" },
          { force: "r-star research background", direction: "Frames policy through the neutral rate, favouring gradual calibration over sharp moves" },
          { force: "Relationship to Chair Warsh (Vice Chair)", direction: "Consensus-building; his September remarks tracked the Chair’s tightening path but at a slower pace" },
          { force: "K-shaped economy concern", direction: "Buffalo remarks stressed uneven gains (asset-holders vs struggling households), tempering hawkishness" }
        ],
        quote: { text: "With the policy action we took at our September meeting, there is no need for urgency, and we have time to gather more information.", when: "29 Sep 2026", source: "Speech, “Unwavering dedication”, University at Buffalo (New York Fed; BIS reprint)" },
        links: [
          { label: "Bio — New York Fed", url: "https://www.newyorkfed.org/aboutthefed/orgchart/williams" },
          { label: "Speech, 29 Sep 2026 — BIS reprint of NY Fed speech", url: "https://www.bis.org/speeches/20261005-unwavering-dedication" },
          { label: "FOMC roster / structure", url: "https://www.federalreserve.gov/monetarypolicy/fomc.htm" }
        ]
      },
      {
        id: "hammack", kind: "president", name: "Beth M. Hammack", initials: "BMH",
        bank: "Federal Reserve Bank of Cleveland",
        role: "President, Cleveland Fed",
        fomc: "2026 rotating FOMC voter",
        appointed: "Took office 21 August 2024 as 12th president and CEO of the Cleveland Fed, appointed by the Bank’s board of directors (search committee of Class B/C directors) and approved by the Board of Governors (not Senate-confirmed). Announced 29 May 2024; succeeded Loretta Mester.",
        lean: "Favored holding rates in April and raising them in July and October. She advocates smaller, more frequent moves toward a restrictive stance.",
        votes_2026: "Dissented 3×: 29 Apr (against the easing-bias language, while supporting the hold), 29 Jul (for a +25bp hike), 28 Oct (for a +25bp hike, with Gov. Cook). With the majority in Jan, Mar, Jun and Sep (12–0 hike).",
        x: 86, y: 10,
        position_rationale: "In April she opposed language pointing toward easing. In July and October she voted for a quarter-point increase.",
        contradictions: [
          { tension: "Goldman trader turned top hawk",
            pole_a: "30+ years at Goldman Sachs — co-head of global financing, global treasurer, head of short-term macro and repo trading; partner since 2010",
            pole_b: "Objected to the April statement’s easing bias and voted for hikes in July and October" },
          { tension: "Gradualist in method, maximalist in direction",
            pole_a: "Preaches “smaller adjustments, and to do so relatively quickly” rather than waiting and risking a larger correction",
            pole_b: "That incrementalism serves the most aggressive destination on the committee — a restrictive stance and repeated hikes" },
          { tension: "Market-plumbing insider vs inflation hawk",
            pole_a: "Deep Treasury-market expertise: former chair of the Treasury Borrowing Advisory Committee; November 2026 Brookings speech on principles for Treasury-market intervention",
            pole_b: "Votes to tighten financial conditions even as she warns about Treasury-market functioning" }
        ],
        forces: [
          { force: "Fourth District economy (Ohio, W. Pennsylvania, Kentucky, W. Virginia)", direction: "Manufacturing-heavy district; inflation persistence felt directly by households and firms" },
          { force: "Goldman Sachs / Treasury-markets background", direction: "Reads policy through market functioning and inflation expectations, not models alone" },
          { force: "TBAC chair experience", direction: "Sensitivity to debt-management and Treasury-market stress as a constraint on tightening" },
          { force: "Administration pressure for rate cuts", direction: "She preferred quarter-point increases in July and October." }
        ],
        quote: { text: "When feasible, I generally think it’s preferable to make smaller adjustments, and to do so relatively quickly, rather than to wait and risk needing a larger course correction.", when: "12 Oct 2026", source: "Speech, “Trimming the Sails: Communicating My Reaction Function”, NABE Annual Meeting, Cleveland (Cleveland Fed)" },
        links: [
          { label: "April vote — Federal Reserve", url: "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260429a.htm" },
          { label: "July vote — Federal Reserve", url: "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260729.htm" },
          { label: "October vote — Federal Reserve", url: "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm" },
          { label: "Bio / appointment announcement — Cleveland Fed", url: "https://www.clevelandfed.org/collections/press-releases/2024/pr-20240529-announcement" },
          { label: "Speech, 12 Oct 2026 — Cleveland Fed", url: "https://www.clevelandfed.org/collections/speeches/sp-20261012-trimming-the-sails-communicating-my-reaction-function" }
        ]
      },
      {
        id: "kashkari", kind: "president", name: "Neel Kashkari", initials: "NK",
        bank: "Federal Reserve Bank of Minneapolis",
        role: "President, Minneapolis Fed",
        fomc: "2026 rotating FOMC voter",
        appointed: "Took office 1 January 2016 as 13th president and CEO of the Minneapolis Fed, following a national search by the Bank’s board of directors (not Senate-confirmed). Previously PIMCO managing director; Treasury Assistant Secretary overseeing TARP, 2008–09; Goldman Sachs VP; aerospace engineer at TRW.",
        lean: "Hawkish-leaning in 2026 (two hawkish dissents), but the most two-sided of the hawks: still watches labour-market fragility and calls policy “pretty close to neutral”",
        votes_2026: "Dissented 2×: 29 Apr (against the easing-bias language, while supporting the hold), 29 Jul (for a +25bp hike). With the majority in Jan, Mar, Jun, Sep (12–0 hike) and Oct.",
        x: 44, y: 10,
        position_rationale: "Two hawkish dissents put him with the urgent hawks, but his political past (Republican nominee for California governor, 2014) keeps him centre on the administration axis.",
        contradictions: [
          { tension: "Dove turned hawk",
            pole_a: "Pre-pandemic biggest dove: lone dissenter against the March 2017 hike and against every 2017 increase; dissented in 2020 for stronger labour-market support",
            pole_b: "Flipped in 2022 to the most hawkish dot on the committee; in 2026 dissented twice on the hawkish side" },
          { tension: "Bailout manager turned too-big-to-fail critic",
            pole_a: "Ran TARP — the $700bn bank bailout — at Treasury in 2008–09",
            pole_b: "At Minneapolis he launched the “Ending Too Big to Fail” plan calling for roughly double the equity capital at the biggest banks" },
          { tension: "Politician turned technocrat",
            pole_a: "Ran for governor of California as the Republican nominee in 2014",
            pole_b: "As a policymaker insists votes follow each official’s own economic reading; in 2026 dismissed concerns about political interference in regional Fed presidencies" }
        ],
        forces: [
          { force: "Ninth District economy (Upper Midwest, agriculture, energy)", direction: "Exposure to tariffs, energy prices and farm conditions feeds his supply-shock inflation read" },
          { force: "TARP / crisis-management background", direction: "Bias toward acting before expectations unanchor; fear of falling behind the curve" },
          { force: "Labour-market fragility concern", direction: "The dovish undertow — watches hiring softness and “low hiring, low firing” dynamics" },
          { force: "Public communicator habit (essays, interviews, social media)", direction: "Explains dissents publicly, amplifying his vote beyond the meeting room" }
        ],
        quote: { text: "I would rather tighten policy incrementally as we gather more data on the path of inflation and employment.", when: "31 Jul 2026", source: "Statement on My FOMC Dissent, Minneapolis Fed" },
        links: [
          { label: "Bio — federalreserve.gov (Minneapolis district page)", url: "https://www.federalreserve.gov/aboutthefed/federal-reserve-system-minneapolis.htm" },
          { label: "Statement on My FOMC Dissent — Minneapolis Fed", url: "https://www.minneapolisfed.org/article/2026/statement-on-my-fomc-dissent" }
        ]
      },
      {
        id: "logan", kind: "president", name: "Lorie K. Logan", initials: "LKL",
        bank: "Federal Reserve Bank of Dallas",
        role: "President, Dallas Fed",
        fomc: "2026 rotating FOMC voter",
        appointed: "Took office 22 August 2022 as 14th president and CEO of the Dallas Fed, appointed by the Bank’s board of directors and approved by the Board of Governors (not Senate-confirmed). Announced 11 May 2022. Previously 20+ years at the New York Fed, latterly manager of the System Open Market Account (2020–22).",
        lean: "Hawk — the second-most urgent after Hammack: dissented twice in 2026 and by November was calling for at least two more hikes, possibly faster",
        votes_2026: "Dissented 2×: 29 Apr (against the easing-bias language, while supporting the hold), 29 Jul (for a +25bp hike). With the majority in Jan, Mar, Jun, Sep (12–0 hike) and Oct — she did not dissent in October despite market expectations that she would.",
        x: 64, y: 8,
        position_rationale: "Near-maximum urgency — two hawkish dissents, and by November calling for at least two more hikes; her public challenge to Warsh’s preferred inflation gauge shows independent judgment.",
        contradictions: [
          { tension: "Balance-sheet mechanic vs hawk",
            pole_a: "Ran the System Open Market Account and a ~$9tn securities portfolio; one of the nation’s leading balance-sheet experts, builder of crisis liquidity facilities",
            pole_b: "Now argues monetary policy “is not restraining the economy” and dissented for hikes" },
          { tension: "Her own gauge undercuts her own case",
            pole_a: "Champions the Dallas Fed trimmed-mean PCE as the cleanest signal of underlying inflation",
            pole_b: "Her own staff’s research shows the trimmed mean currently drops too many price increases and understates trend inflation — she publicly discounts her own bank’s flagship measure" },
          { tension: "Insider implementer vs dissenter",
            pole_a: "Spent 20+ years at the New York Fed executing FOMC decisions as SOMA manager",
            pole_b: "In 2026 dissented twice against the committee’s statement and decision" }
        ],
        forces: [
          { force: "Eleventh District economy (Texas energy, fast growth)", direction: "Energy prices and robust demand feed her inflation read; district strength argues against restraint being excessive" },
          { force: "SOMA / balance-sheet expertise", direction: "Judges restrictiveness through the real funds rate vs neutral-rate estimates, not headlines" },
          { force: "Dallas Fed trimmed-mean research apparatus", direction: "Her own staff’s finding that the gauge is biased low pushes her hawkish" },
          { force: "Relationship to Chair Warsh", direction: "Tension: Warsh prefers trimmed gauges, yet her critique says his preferred gauge is currently misleading" }
        ],
        quote: { text: "Inflation is taking too long to return to the FOMC’s 2 percent target.", when: "3 Jun 2026", source: "Speech, opening remarks, University of Texas at El Paso (Dallas Fed)" },
        links: [
          { label: "Bio — Dallas Fed", url: "https://www.dallasfed.org/fed/leadership/logan" },
          { label: "Speech, 3 Jun 2026 — Dallas Fed", url: "https://www.dallasfed.org/news/speeches/logan/2026/lkl260603" }
        ]
      },
      {
        id: "paulson", kind: "president", name: "Anna Paulson", initials: "ALP",
        bank: "Federal Reserve Bank of Philadelphia",
        role: "President, Philadelphia Fed",
        fomc: "2026 rotating FOMC voter",
        appointed: "Took office 1 July 2025 as 12th president and CEO of the Philadelphia Fed, following a national search and Board of Governors approval (not Senate-confirmed). Succeeded Patrick Harker. Previously executive vice president and director of research at the Chicago Fed (joined as an economist in 2001).",
        lean: "Hawkish-leaning gradualist: supports “somewhat restrictive” policy and further gradual tightening; inflation is her stated priority, but she defended skipping October as pace, not direction",
        votes_2026: "With the majority at all seven meetings (Jan 10–2, Mar 11–1, Apr 8–4, Jun 12–0, Jul 9–3 hold, Sep 12–0 hike, Oct 10–2). No dissents in 2026 — her first year as an FOMC voter.",
        x: 44, y: 62,
        position_rationale: "Hawkish direction (“more work to do”, underlying inflation stuck at 2.5–3%) but the most gradual pace of the five — tightening “gradually when conditions allow”, with faster action only if expectations or wages move up.",
        contradictions: [
          { tension: "Brand-new president, first-year voter",
            pole_a: "Took office 1 July 2025; first FOMC vote January 2026",
            pole_b: "Within months was staking out firm public positions — backing the September hike, then calling for further gradual hikes in September and November speeches" },
          { tension: "Household-fragility researcher vs inflation-first",
            pole_a: "Research career on how households and firms cope with incomplete financial markets and crises; expert on insurance and financial stability",
            pole_b: "In 2026 her stated priority is “getting inflation back to 2 percent”, supporting tighter policy while “carefully weighing risks to the labor market”" },
          { tension: "Gradualist hawk",
            pole_a: "Wants policy “somewhat restrictive”, says “there is likely more work to do” and would act faster if expectations, wages or underlying inflation rise",
            pole_b: "Insists on moving gradually and defended the October skip: “Skipping a meeting is a matter of pace, not direction”" }
        ],
        forces: [
          { force: "Third District economy (eastern/central Pennsylvania, Delaware, southern New Jersey)", direction: "Manufacturing, pharma and finance mix; district listening tours feed her read of underlying inflation" },
          { force: "Chicago Fed research background (2001–2025)", direction: "Financial-stability and insurance lens; evidence-first, model-sceptical habits" },
          { force: "New-president credibility building", direction: "First-year voter under a new Chair; public speeches used to establish her reaction function" },
          { force: "Relationship to Chair Warsh", direction: "Aligned on tightening direction, but her gradualism is slower than the Chair’s pace" }
        ],
        quote: { text: "Skipping a meeting is a matter of pace, not direction. There is likely more work to do.", when: "10 Nov 2026", source: "Speech, Economic Outlook, 81st Annual Field Meeting Capstone, Conshohocken, PA (Philadelphia Fed)" },
        links: [
          { label: "July vote — Federal Reserve", url: "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260729.htm" },
          { label: "Bio — Philadelphia Fed", url: "https://www.philadelphiafed.org/our-people/anna-paulson" },
          { label: "Speech, 10 Nov 2026 (PDF) — Philadelphia Fed", url: "https://www.philadelphiafed.org/-/media/FRBP/Assets/Institutional/speeches/paulson/2026/261110-81st-Annual-Field-Meeting-Capstone-Speech.pdf" }
        ]
      }
    ]
  };
  root.FED_BOARD_CONTENT = FED_BOARD_CONTENT;
  if (typeof module !== 'undefined' && module.exports) module.exports = FED_BOARD_CONTENT;
})(typeof window !== 'undefined' ? window : globalThis);
