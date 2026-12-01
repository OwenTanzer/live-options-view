const $ = id => document.getElementById(id);
const rehearsal=new URLSearchParams(location.search).get('mode')==='rehearsal';
const endpoint='/api/trade-journal/confirmation'+(rehearsal?'?mode=rehearsal':'');
if(rehearsal) {
  document.querySelector('h1').textContent='Rehearse a private confirmation';
  document.querySelector('h1 + p').textContent='Synthetic test only. Use fictional positions. Your real journal and manual confirmation are separate. Discord delivery is off.';
}
let review, generation=0, expiration, refreshTimer;
const fields=[
  ['symbol','Ticker or OCC symbol'],['qty','Signed quantity'],['cost','Entry price'],
  ['entry_time','Verified entry time (UTC ISO)'],['mark','Current mark'],['pnl','Unrealized P&L'],
  ['valuation_time','Valuation time (UTC ISO)']
];

function changed() {
  $('attest').checked=false;
  $('save').disabled=true;
  $('attestText').textContent=$('rows').children.length
    ? 'I confirm this is my complete current manual position list.'
    : 'I checked my account and confirm I have no open manual positions.';
}

function addRow(data={}) {
  const box=document.createElement('fieldset');
  for (const [key,caption] of fields) {
    const label=document.createElement('label'), input=document.createElement('input');
    label.textContent=caption;
    input.name=key;
    input.value=data[key]??'';
    label.append(input);
    box.append(label);
  }
  const remove=document.createElement('button');
  remove.textContent='Remove position';
  remove.onclick=()=>{box.remove();changed();};
  box.append(remove);
  $('rows').append(box);
  changed();
}

function reset() {
  clearTimeout(expiration);
  clearTimeout(refreshTimer);
  review=null;
  $('editor').hidden=true;
  $('suggestions').replaceChildren();
  $('rows').replaceChildren();
  changed();
}

async function watch(current) {
  if(current!==generation || !review)return;
  try {
    const res=await fetch(endpoint,{cache:'no-store'});
    if(!res.ok)throw Error();
    const data=await res.json();
    if(current!==generation)return;
    if(data.revision!==review.revision || data.version!==review.version) {
      reset();
      $('status').textContent='The journal or confirmation changed. Reload and review again.';
      return;
    }
    refreshTimer=setTimeout(()=>watch(current),15000);
  } catch {
    if(current!==generation)return;
    reset();
    $('status').textContent='Confirmation unavailable. Reload to review.';
  }
}

async function load() {
  const current=++generation;
  reset();
  $('status').textContent='Loading…';
  try {
    const response=await fetch(endpoint,{cache:'no-store'});
    const data=await response.json();
    if(current!==generation)return;
    if(!response.ok)throw Error(data.error??'Review unavailable.');
    review=data;
    for(const {row,recorded_at} of data.candidates) {
      const button=document.createElement('button');
      button.textContent='Add '+row.symbol+' × '+row.qty+' · journal recorded '+recorded_at;
      button.onclick=()=>addRow(row);
      $('suggestions').append(button);
    }
    if(!data.candidates.length)$('suggestions').textContent='No eligible journal suggestions.';
    if(data.report) {
      for(const row of data.report.positions)addRow(row);
      $('status').textContent='Last confirmed '+data.report.as_of+' · '+(data.report.positions.length?'open positions':'flat')+'.';
      expiration=setTimeout(()=>{$('status').textContent='Confirmation expired. Review your positions again.';},Math.max(0,data.expiresAt-Date.now()));
    } else $('status').textContent='Unknown · current confirmation required.';
    $('editor').hidden=false;
    refreshTimer=setTimeout(()=>watch(current),15000);
  } catch(error) {
    if(current===generation)$('status').textContent=error.message;
  }
}

$('rows').oninput=changed;
$('attest').onchange=()=>{$('save').disabled=!$('attest').checked;};
$('add').onclick=()=>addRow();
$('reload').onclick=load;
$('save').onclick=async()=>{
  if(!review || !$('attest').checked)return;
  const positions=Array.from($('rows').children,box=>{
    const row={};
    for(const input of box.querySelectorAll('input')) {
      const value=input.value.trim();
      if(value)row[input.name]=['qty','cost','mark','pnl'].includes(input.name)?Number(value):value;
    }
    return row;
  });
  const body={positions,revision:review.revision,version:review.version,
    attest:positions.length?'confirm-all-open':'confirm-account-flat'};
  const current=++generation;
  $('save').disabled=true;
  try {
    const res=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(current!==generation)return;
    if(res.ok){await load();return;}
    if(res.status===409 || res.status===401 || res.status===403)reset();
    else {changed();refreshTimer=setTimeout(()=>watch(current),15000);}
    $('status').textContent=(await res.json()).error;
  } catch {
    reset();
    $('status').textContent='Save outcome unknown. Reload before confirming again.';
  }
};
window.addEventListener('pagehide',()=>{generation++;reset();});
window.addEventListener('pageshow',load);
