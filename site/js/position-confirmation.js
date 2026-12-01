const $ = id => document.getElementById(id);
const rehearsal=new URLSearchParams(location.search).get('mode')==='rehearsal';
const endpoint='/api/trade-journal/confirmation'+(rehearsal?'?mode=rehearsal':'');
if(rehearsal) $('mode').textContent='Practice only · Nothing posts to Discord';

let review, generation=0, expiration, refreshTimer;
const fields=[
  ['symbol','Ticker or OCC symbol','e.g. XYZ'],['qty','Quantity (− for short)','e.g. 2'],
  ['cost','Entry price (USD)','Optional'],['entry_time','Entry time (UTC)','YYYY-MM-DDThh:mm:ssZ'],
  ['mark','Mark (USD)','Optional'],['pnl','Unrealized P&L (USD)','Optional'],
  ['valuation_time','Valuation time (UTC)','YYYY-MM-DDThh:mm:ssZ']
];

function actionLabel() {
  const count=$('rows').children.length;
  $('save').textContent=count===1?'Confirm my position':count?'Confirm all '+count+' positions':'Confirm no open positions';
}

function edited() {
  actionLabel();
  $('status').textContent='Changes awaiting confirmation';
}

function contractName(symbol) {
  const match=/^(.+?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(symbol);
  if(!match)return symbol;
  const [,root,y,m,d,kind,strike]=match;
  const expiry=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'})
    .format(new Date(Date.UTC(2000+Number(y),Number(m)-1,Number(d))));
  return root+' $'+Number(strike)/1000+' '+(kind==='C'?'call':'put')+' · '+expiry;
}

function addRow(data={}, focus=false) {
  const box=document.createElement('fieldset');
  box.setAttribute('aria-label',data.symbol?contractName(data.symbol):'Manual position');
  const head=document.createElement('div'), title=document.createElement('strong'), remove=document.createElement('button');
  head.className='rowhead';
  title.textContent=data.symbol?contractName(data.symbol):'New position';
  remove.className='remove';
  remove.textContent='Remove position';
  remove.onclick=()=>{box.remove();edited();$('add').focus();};
  head.append(title,remove);
  const core=document.createElement('div'), extra=document.createElement('div'), detail=document.createElement('details');
  core.className=extra.className='fields';
  const summary=document.createElement('summary');
  summary.textContent='Entry time and valuation';
  detail.append(summary,extra);
  for (const [key,caption,hint] of fields) {
    const label=document.createElement('label'), input=document.createElement('input');
    label.textContent=caption;input.name=key;input.placeholder=hint;input.value=data[key]??'';
    if(key==='symbol') {label.className='symbol';input.required=true;input.oninput=()=>{title.textContent=input.value.toUpperCase()||'New position';};}
    if(['qty','cost','mark','pnl'].includes(key)){input.type='number';input.step='any';input.required=key==='qty';}
    label.append(input);
    (['symbol','qty','cost'].includes(key)?core:extra).append(label);
    if(input.value && extra.contains(label))detail.open=true;
  }
  box.append(head,core,detail);
  $('rows').append(box);
  actionLabel();
  if(focus){edited();box.querySelector('input').focus();}
}

function reset() {
  clearTimeout(expiration);clearTimeout(refreshTimer);
  review=null;
  $('editor').inert=false;
  $('editor').hidden=true;$('save').hidden=true;$('reload').hidden=false;
  $('suggestions').replaceChildren();$('rows').replaceChildren();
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
      $('status').textContent='Journal changed. Review again.';
      return;
    }
    refreshTimer=setTimeout(()=>watch(current),15000);
  } catch {
    if(current!==generation)return;
    reset();
    $('status').textContent='Confirmation unavailable.';
  }
}

async function load() {
  const current=++generation;
  reset();
  $('reload').hidden=true;
  $('status').textContent='Loading…';
  try {
    const response=await fetch(endpoint,{cache:'no-store'});
    const data=await response.json();
    if(current!==generation)return;
    if(!response.ok)throw Error(data.error??'Review unavailable.');
    review=data;
    for(const {row,recorded_at} of data.candidates) {
      const item=document.createElement('div'), text=document.createElement('div'), name=document.createElement('strong');
      const source=document.createElement('small'), button=document.createElement('button');
      item.className='suggestion';name.textContent=contractName(row.symbol);
      const unit=/[CP]\d{8}$/.test(row.symbol)?'contract':'share';
      source.textContent=(row.qty<0?'Short ':'Long ')+Math.abs(row.qty)+' '+unit+(Math.abs(row.qty)===1?'':'s')+
        ' · Journal: '+recorded_at.replace('T',' ').replace(/\.000Z$/,' UTC').replace(/Z$/,' UTC');
      button.textContent='Add to my positions';
      button.onclick=()=>addRow(row,true);
      text.append(name,source);item.append(text,button);$('suggestions').append(item);
    }
    if(!data.candidates.length){const empty=document.createElement('small');empty.textContent='No journal suggestions';$('suggestions').append(empty);}
    if(data.report) {
      for(const row of data.report.positions)addRow(row);
      const time=new Date(data.expiresAt).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});
      $('status').textContent=(data.report.positions.length?'Positions confirmed':'No open positions confirmed')+' until '+time;
      expiration=setTimeout(()=>{$('status').textContent='Confirmation expired';},Math.max(0,data.expiresAt-Date.now()));
    } else $('status').textContent='Unconfirmed';
    actionLabel();
    $('editor').hidden=false;$('reload').hidden=true;$('save').hidden=false;$('save').disabled=false;
    refreshTimer=setTimeout(()=>watch(current),15000);
  } catch(error) {
    if(current===generation){$('status').textContent=error.message;$('reload').hidden=false;}
  }
}

$('rows').oninput=edited;
$('add').onclick=()=>addRow({},true);
$('reload').onclick=load;
$('save').onclick=async()=>{
  if(!review || $('save').disabled)return;
  for(const input of $('rows').querySelectorAll('input')) {
    if(!input.checkValidity()){
      const detail=input.closest('details');if(detail)detail.open=true;
      input.reportValidity();return;
    }
  }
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
  $('editor').inert=true;
  try {
    const res=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(current!==generation)return;
    if(res.ok){await load();return;}
    if(res.status===409 || res.status===401 || res.status===403)reset();
    else {edited();$('editor').inert=false;$('save').disabled=false;refreshTimer=setTimeout(()=>watch(current),15000);}
    $('status').textContent=(await res.json()).error;
  } catch {
    reset();
    $('status').textContent='Save outcome unknown. Reload to check.';
  }
};
window.addEventListener('pagehide',()=>{generation++;reset();});
window.addEventListener('pageshow',load);
