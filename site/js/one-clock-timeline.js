import {parseScope,ROUTE,VERSION} from '../shared/one-clock-observation-query.js';
import {sessionInstant} from '../shared/one-clock-session.js';

const $ = id=>document.getElementById(id);
const time = new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hourCycle:'h23',
  hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3});
const clock = ms=>ms==null?'Unknown':time.format(ms);
const seconds = ms=>(ms/1000).toFixed(3)+' s';
const comma = n=>n==null?'Unknown':n.toLocaleString('en-US');
const names = {price:'Underlying spot',skew:'Reference OI','regime-flow':'Flow',shortlist:'Shortlist'};
const noon = {session:'2026-12-22',instrument:'QQQ',from:1797958800000,through:1797958881171};
const xrx = {session:'2026-12-24',instrument:'XRX',from:1798131600000,through:1798131671942};
let page, selected = 0, pending, download, requestQuery;
function node(tag,text,style='') {
  const el = document.createElement(tag);
  el.className = style;
  el.textContent = text;
  return el;
}
function etDate(day,raw) {
  const match = /^(\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,3}))?)?$/.exec(raw);
  if (!match) throw new Error('time');
  const [,h,m,s='00',ms=''] = match;
  const expected = h+':'+m+':'+s+'.'+ms.padEnd(3,'0');
  const at = sessionInstant(day,+h,+m,+s,+ms.padEnd(3,'0'));
  if (clock(at)!==expected || clock(at+3600000)===expected || clock(at-3600000)===expected) throw new Error('ambiguous time');
  return at;
}
function label(row) {
  const v = row.value;
  if (v===null) return row.state==='withdrawn'?'Withdrawn':'Unavailable';
  switch (row.source) {
    case 'price': return v.spot==null?'Price unknown':v.spot.toFixed(2)+' USD/share';
    case 'skew': return v.imbalance==null?'Skew unknown':v.imbalance.toFixed(3)+' ratio · '+comma(v.strikes)+' strikes';
    case 'regime-flow': return comma(v.bullish)+' bullish · '+comma(v.bearish)+' bearish';
    case 'shortlist': return v.listed?'Rank '+v.rank+' · score '+(v.combined?.toFixed(4)??'unknown'):'Absent from this top ten';
  }
}
function describe(row) {
  if (row.value===null) return 'No replacement value';
  switch (row.source) {
    case 'skew': return comma(row.value.callOI)+' calls · '+comma(row.value.putOI)+' puts · settled OI';
    case 'regime-flow': return comma(row.value.unclassified)+' unclassified · cumulative contracts';
    case 'shortlist': return 'Scan finished '+clock(row.publication.finishedAt)+' ET';
    case 'price': return 'Chain '+row.publication.sequence+' · price basis '+row.priceBasis;
  }
}
function renderRow(row,i) {
  const {from,through} = page.query;
  const position = at=>100*Math.max(0,at-from)/Math.max(1,through-from);
  const item = node('li',''),button = node('button','','row');
  const delta = i ? row.availableAt-page.rows[i-1].availableAt : null;
  const stamp = node('span',clock(row.availableAt),'stamp');
  stamp.append(node('small',delta==null?'Available ET':delta?'+'+seconds(delta):'Same instant'));
  const body = node('span','');
  const head = node('span','','headline');
  head.append(node('strong',row.measure),node('span',label(row)));
  const track = node('span','','track'), range = node('span','','range');
  if (row.eventAt<from) range.classList.add('clipped');
  range.style.left = position(row.eventAt)+'%';
  range.style.width = (position(row.availableAt)-position(row.eventAt))+'%';
  track.setAttribute('aria-hidden','true');
  track.append(range);
  const status = [row.eventAt<from?'Event before window':'Event '+clock(row.eventAt),
    row.revision>1?'Revision '+row.revision:'',row.state==='published'?'':row.state,
    row.freshness.state==='stale'?'Stale at cutoff':''].filter(Boolean).join(' · ');
  const warn = row.state!=='published' || row.freshness.state==='stale';
  if (warn) track.classList.add('warning');
  body.append(head,node('span',describe(row),'reading'),track,node('span',status,'metadata'+(warn?' warning':'')));
  button.append(stamp,body);
  button.setAttribute('aria-controls','inspect');
  button.addEventListener('click',()=>select(i,true));
  item.append(button);
  return item;
}
function showJSON(view) {
  const single = view==='record';
  $('record').setAttribute('aria-pressed',String(single));
  $('response').setAttribute('aria-pressed',String(!single));
  $('what').textContent = single?'Exact MCP record · rows['+selected+']':'one_clock_observations · structuredContent';
  const json = JSON.stringify(single?page.rows[selected]:page,null,2);
  $('json').textContent = json;
  $('json').scrollTop = 0;
  $('copy').textContent = 'Copy JSON';
  if (download) URL.revokeObjectURL(download);
  download = URL.createObjectURL(new Blob([json],{type:'application/json'}));
  $('save').href = download;
}
function select(i,focus=false) {
  selected = i;
  const row = page.rows[i];
  document.querySelectorAll('.row').forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
  $('times').replaceChildren();
  $('record').disabled = $('back').disabled = !row;
  $('index').textContent = row?'EVIDENCE  /  '+(page.pagination.offset+i+1)+' OF '+page.pagination.total:'WINDOW EVIDENCE';
  $('name').textContent = row ? row.measure : 'Source coverage';
  $('context').textContent = row ? row.origin+' · '+row.kind+' · revision '+row.revision+' · '+row.state : 'No eligible observations.';
  const pair = (name,value)=>$('times').append(node('dt',name),node('dd',value));
  if (row) {
    if (row.source==='price') pair('Price basis',row.priceBasis);
    if (row.source==='shortlist') pair('Scan finish',clock(row.publication.finishedAt));
    if (row.valueAt!=null) pair('Last print',clock(row.valueAt));
    pair('Event · ET',clock(row.eventAt));
    pair('Available · ET',clock(row.availableAt));
    if (row.eventAt!==row.availableAt) pair('Publication delay',seconds(row.availableAt-row.eventAt));
    pair('Observer receipt',row.receivedAt==null?'Unknown':new Date(row.receivedAt).toISOString());
    if (row.receiptState==='after-cutoff') pair('Observer','After cutoff');
    pair('Age at cutoff',seconds(row.freshness.ageMs)+' / '+row.freshness.maxAgeMs/1000+' s');
    $('publication').textContent = row.producer+' · '+row.window+' · '+row.freshness.basis+' age '+row.freshness.state.replaceAll('-',' ');
  } else $('publication').textContent = 'Inspect gap reasons and timing limits in the MCP page.';
  showJSON(row?'record':'page');
  const params = new URLSearchParams(requestQuery);
  params.set('row',String(i));
  params.set('pin',page.pagination.snapshot);
  if (location.protocol!=='file:') history.replaceState(null,'','?'+params);
  if (focus && matchMedia('(max-width:940px)').matches) $('name').focus();
}
function render(i) {
  const {session,instrument,from,through,limit} = page.query;
  const {offset,total,next} = page.pagination;
  $('results').hidden = false;
  $('history').href = '/?'+new URLSearchParams({one_clock_session:session,one_clock_instrument:instrument,one_clock_at:through})+'#clock-regime';
  $('title').textContent = instrument+'  ·  '+session+'  /  '+clock(from)+' – '+clock(through)+' ET';
  $('count').textContent = total+' observation'+(total===1?'':'s')+' · '+(page.sessionBounds==='closed'?'Exchange closed':
    page.sessionBounds==='unknown'?'Hours unknown':through<page.sessionBounds.open || from>=page.sessionBounds.close?'Outside regular hours':
    from<page.sessionBounds.open || through>=page.sessionBounds.close?'Includes extended hours':'Regular hours');
  $('sources').replaceChildren();
  const flags = [], unsupported = [];
  for (const c of page.coverage) {
    const title = names[c.source]+' · '+c.state;
    const p = node('p','');
    const missing = c.probes?.filter(probe=>probe.state!=='sample') ?? [];
    if (c.state==='unsupported') unsupported.push(names[c.source]);
    else if (c.reason || missing.length) flags.push(c.reason==='unresolved-publication-attempt'?'Shortlist receipt unresolved':
      c.state==='unverifiable'?title:missing.length?names[c.source]+' · '+missing.length+' sample gap'+(missing.length===1?'':'s'):title);
    if (c.quietIntervals.length) flags.push(names[c.source]+' · long gap');
    const reason = c.reason?.replaceAll('-',' ');
    const cause = c.cause.state==='known'?'Read limitation confirmed by '+c.cause.evidence:
      c.cause.state==='unknown' && (c.reason || missing.length || c.quietIntervals.length)?'Cause unknown':'';
    const details = c.state==='unsupported'?[reason]:[
      c.count+(c.count===1?' record':' records'),c.cadence,
      'age limit '+(c.maxAgeMs===86400000?'24 h':c.maxAgeMs/1000+' s'),c.basis,reason,
      ...missing.map(probe=>clock(probe.cutoff)+' '+probe.state),
      ...c.quietIntervals.map(gap=>'No update between '+clock(gap.from)+' and '+clock(gap.through)),cause].filter(Boolean);
    p.append(node('b',title+'  /  '),document.createTextNode(details.join(' · ')));
    $('sources').append(p);
  }
  if (unsupported.length) flags.push('Out of scope for '+instrument+' — '+unsupported.join(', '));
  $('summary').textContent = ['Partial coverage',...flags,'Inspect sources'].join('   ·   ');
  $('coverage').open = !total;
  $('start').textContent = clock(from);
  $('end').textContent = clock(through);
  $('tape').replaceChildren(...page.rows.map(renderRow));
  $('empty').hidden = !!total;
  $('empty').textContent = page.coverage.some(c=>c.reason==='unresolved-publication-attempt')
    ? 'No eligible publication. The shortlist receipt is unresolved, so membership is unknown.'
    : 'No eligible publication in this window. Check source coverage before interpreting a gap.';
  $('paging').hidden = total<=limit;
  $('prev').disabled = !offset;
  $('next').disabled = !next;
  $('position').textContent = (offset+1)+'–'+(offset+page.rows.length)+' of '+total;
  select(Number.isInteger(i) && i>=0 && i<page.rows.length?i:0);
}
async function load(query,index=0,pin=null) {
  pending?.abort();
  const controller = pending = new AbortController();
  $('results').hidden = true;
  $('message').textContent = 'Reading the archive…';
  const params = new URLSearchParams(query);
  if (!parseScope(params)) {
    $('message').textContent = 'Choose a past window up to 10 minutes on one New York date.';
    return;
  }
  $('instrument').value = query.instrument;
  $('session').value = query.session;
  $('from').value = clock(+query.from);
  $('through').value = clock(+query.through);
  try {
    const res = await fetch(ROUTE+'?'+params,{cache:'no-store',credentials:'omit',signal:controller.signal});
    if (res.status===409) throw new Error('changed');
    if (!res.ok) throw new Error('unavailable');
    const payload = await res.json();
    if (controller!==pending) return;
    if (payload.schema!==VERSION || !Array.isArray(payload.rows)) throw new Error('unavailable');
    if (pin && pin!==payload.pagination.snapshot) throw new Error('changed');
    requestQuery = query;
    page = payload;
    $('message').textContent = '';
    render(index);
  } catch (error) {
    if (controller!==pending) return;
    $('results').hidden = true;
    $('message').textContent = error.message==='changed'?'Evidence changed. Use Read window to restart from the first page.':
      'Observation service unavailable. Retry with Read window. No values were substituted.';
  }
}
$('window').onsubmit = event=>{
  event.preventDefault();
  const session = $('session').value;
  try {
    load({session,instrument:$('instrument').value.trim().toUpperCase(),
      from:etDate(session,$('from').value),through:etDate(session,$('through').value)});
  } catch {
    pending?.abort(); pending = null;
    $('results').hidden = true;
    $('message').textContent = 'Use unambiguous New York times, for example 12:01:21.171.';
  }
};
$('record').onclick = ()=>showJSON('record');
$('response').onclick = ()=>showJSON('page');
$('back').onclick = ()=>document.querySelector('.row[aria-pressed=true]')?.focus();
$('copy').onclick = async()=>{
  const json = $('json').textContent;
  try {
    await navigator.clipboard.writeText(json);
    if ($('json').textContent===json) $('copy').textContent = 'Copied';
  } catch {
    const range = document.createRange();
    range.selectNodeContents($('json'));
    getSelection().removeAllRanges(); getSelection().addRange(range);
    $('copy').textContent = 'Selected · copy manually';
  }
};
$('noon').onclick = ()=>load(noon);
$('before').onclick = ()=>load({...xrx,through:xrx.through-1});
$('after').onclick = ()=>load(xrx);
$('next').onclick = ()=>load({...page.query,cursor:page.pagination.next},0,page.pagination.snapshot);
$('prev').onclick = ()=>{
  const {snapshot,offset} = page.pagination;
  const prev = offset-page.query.limit;
  load({...page.query,...(prev?{cursor:snapshot+'.'+prev}:{})},0,snapshot);
};
const initial = new URLSearchParams(location.search);
const index = Number(initial.get('row')),pin = initial.get('pin');
initial.delete('row');initial.delete('pin');
load(initial.size ? Object.fromEntries(initial) : noon,index,pin);
