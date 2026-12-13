#!/usr/bin/env python3
"""Build a self-contained static News Reel page from a Discord channel fetch.

Usage: python3 build_news_reel.py [messages.json] [out.html]
messages.json: raw client.py `messages` output (list of Discord message dicts).
Default input: reel_msgs.json in the repo root (a client.py `messages` dump, raw or ingest-schema).
Run from the repo root: python3 scripts/build_news_reel.py [messages.json] [out.html].
The page embeds parsed posts as JSON and filters client-side: free-text search,
category chips (All / Critical Alert / Fed / Dispatch / Conversation), and date
range (Today / Yesterday / Last 7 days / custom). Newest first. No external deps.
"""
import json, re, sys, html, datetime

SRC = sys.argv[1] if len(sys.argv) > 1 else 'reel_msgs.json'
OUT = sys.argv[2] if len(sys.argv) > 2 else 'site/news-reel.html'

raw = json.load(open(SRC))
# Accept either raw Discord messages or the ingest-schema transform.
msgs = []
for m in raw:
    if 'author' in m:
        a = m['author']
        msgs.append({'id': m['id'], 'content': m.get('content') or '',
                     'timestamp': m.get('timestamp', ''),
                     'authorName': a.get('global_name') or a.get('username') or 'unknown',
                     'authorIsBot': bool(a.get('bot')),
                     'mentions': [{'id': u['id'], 'username': u.get('username', '')}
                                  for u in m.get('mentions', [])]})
    else:
        msgs.append(m)

def parse(m):
    content = m['content']
    body = content
    for u in m.get('mentions', []):
        body = body.replace('<@%s>' % u['id'], '@' + u['username'])
        body = body.replace('<@!%s>' % u['id'], '@' + u['username'])
    lines = [l for l in body.split('\n')]
    cat, headline, source, link, detail = 'conversation', None, None, None, ''
    if m['authorIsBot'] and content.startswith('**Critical Alert**'):
        cat = 'critical'
    elif m['authorIsBot'] and content.startswith('**Fed**'):
        cat = 'fed'
    elif m['authorIsBot']:
        cat = 'dispatch'
    if cat in ('critical', 'fed'):
        # headline: first non-empty line after the header, skipping blank lines
        rest = lines[1:]
        while rest and not rest[0].strip():
            rest = rest[1:]
        if rest:
            headline = rest[0].strip()
        sm = re.search(r'^Source:\s*(.+?)(?:\s*[—–-]\s*.*)?$', content, re.M)
        if sm:
            source = sm.group(1).strip()
        lm = re.search(r'\[Read the article\]\((https?://[^)]+)\)', content)
        if lm:
            link = lm.group(1)
        else:
            lm = re.search(r'(?:^Link:\s*|^\s*)(https?://\S+)', content, re.M)
            if lm:
                link = lm.group(1).rstrip(')')
        # detail: Context / Historical direction / Why it matters lines
        det = []
        grab = False
        for l in lines:
            if l.startswith(('Context:', 'Historical direction:', 'Why it matters:')):
                grab = True
                det.append(l)
            elif grab and l.strip() and not l.startswith(('Source:', 'Link:', 'Links:', 'Time:')):
                det.append(l)
            elif grab and not l.strip():
                pass
        detail = '\n'.join(det).strip()
        # published time text inside the message, e.g. "2026-12-07 08:46:22 CST"
        pm = re.search(r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(:\d{2})?\s*CST)', content)
        published = pm.group(1) if pm else None
    else:
        headline = body.strip().split('\n')[0][:200]
        published = None
    return {'discordId': m['id'], 'postedAt': m['timestamp'], 'authorName': m['authorName'],
            'authorIsBot': m['authorIsBot'], 'category': cat, 'headline': headline or '(no headline)',
            'sourceName': source, 'articleUrl': link, 'detail': detail,
            'publishedText': published, 'body': body}

posts = sorted((parse(m) for m in msgs), key=lambda p: p['postedAt'], reverse=True)
data = json.dumps(posts)
generated = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
counts = {c: sum(1 for p in posts if p['category'] == c) for c in ('critical', 'fed', 'dispatch', 'conversation')}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>News Reel — #cthulhu-news-reel</title>
<style>
:root{--bg:#0b0f14;--panel:#12181f;--line:#22303d;--text:#dbe4ec;--muted:#8fa1b0;--accent:#7fd4c1;--crit:#ff6b6b;--fed:#6cb6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:14px 18px;z-index:5}
h1{margin:0;font-size:20px}h1 small{color:var(--muted);font-weight:400;font-size:13px}
.controls{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px;align-items:center}
.controls input[type=search]{flex:1;min-width:200px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--text)}
.controls input[type=date]{padding:7px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--text)}
.chip{padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:var(--panel);color:var(--text);cursor:pointer}
.chip.on{background:var(--accent);color:#06251f;border-color:var(--accent);font-weight:600}
main{max-width:860px;margin:0 auto;padding:16px 18px 60px}
.day{color:var(--muted);font-size:12px;letter-spacing:.08em;text-transform:uppercase;margin:22px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
.post{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:10px}
.post .cat{font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase}
.post .cat.critical{color:var(--crit)}.post .cat.fed{color:var(--fed)}.post .cat.dispatch{color:var(--accent)}.post .cat.conversation{color:var(--muted)}
.post h2{margin:4px 0;font-size:16px;line-height:1.35}
.post h2 a{color:var(--text);text-decoration:none}.post h2 a:hover{text-decoration:underline}
.meta{color:var(--muted);font-size:12.5px;margin:2px 0 6px}
.detail{white-space:pre-wrap;color:var(--muted);font-size:13.5px;border-left:2px solid var(--line);padding-left:10px;margin:8px 0 0}
.body{white-space:pre-wrap;font-size:14px}
.empty{color:var(--muted);text-align:center;padding:40px 0}
footer{color:var(--muted);font-size:12px;text-align:center;padding:20px}
a{color:var(--accent)}
</style>
</head>
<body>
<header>
<h1>News Reel <small>mirror of Discord #cthulhu-news-reel — critical alerts, Fed news, dispatches and conversation</small></h1>
<div class="controls">
<input id="q" type="search" placeholder="Search headlines, sources, patterns…" aria-label="Search">
<button class="chip on" data-cat="all">All (__ALL__)</button>
<button class="chip" data-cat="critical">Critical Alerts (__CRIT__)</button>
<button class="chip" data-cat="fed">Fed (__FED__)</button>
<button class="chip" data-cat="dispatch">Dispatches (__DISP__)</button>
<button class="chip" data-cat="conversation">Conversation (__CONV__)</button>
<select id="range" aria-label="Date range">
<option value="all">All dates</option><option value="today">Today</option>
<option value="yesterday">Yesterday</option><option value="7d">Last 7 days</option>
<option value="custom">Custom range…</option></select>
<input id="from" type="date" hidden> <input id="to" type="date" hidden>
</div>
<div class="controls"><span id="count" style="color:var(--muted);font-size:13px"></span></div>
</header>
<main id="feed"></main>
<footer>Snapshot generated __GENERATED__ UTC from the live channel. Association, not causation; never a trading signal.</footer>
<script>
const POSTS = __DATA__;
const feed=document.getElementById('feed'), q=document.getElementById('q'),
rangeEl=document.getElementById('range'), fromEl=document.getElementById('from'),
toEl=document.getElementById('to'), countEl=document.getElementById('count');
let cat='all';
document.querySelectorAll('.chip').forEach(b=>b.onclick=()=>{document.querySelectorAll('.chip').forEach(x=>x.classList.remove('on'));b.classList.add('on');cat=b.dataset.cat;render();});
[q,rangeEl,fromEl,toEl].forEach(el=>el.addEventListener('input',render));
rangeEl.addEventListener('change',()=>{const c=rangeEl.value==='custom';fromEl.hidden=toEl.hidden=!c;render();});
function dayKey(iso){return iso.slice(0,10)}
function inRange(p){
 const d=dayKey(p.postedAt), now=new Date(), today=now.toISOString().slice(0,10);
 const y=new Date(now-864e5).toISOString().slice(0,10);
 const w=new Date(now-7*864e5).toISOString().slice(0,10);
 if(rangeEl.value==='today')return d===today;
 if(rangeEl.value==='yesterday')return d===y;
 if(rangeEl.value==='7d')return d>=w;
 if(rangeEl.value==='custom'){if(fromEl.value&&d<fromEl.value)return false;if(toEl.value&&d>toEl.value)return false;}
 return true;
}
function esc(s){return s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function render(){
 const needle=q.value.trim().toLowerCase();
 const list=POSTS.filter(p=>(cat==='all'||p.category===cat)&&inRange(p)&&(!needle||(p.headline+' '+(p.sourceName||'')+' '+(p.detail||'')+' '+p.body).toLowerCase().includes(needle)));
 countEl.textContent=list.length+' of '+POSTS.length+' posts';
 if(!list.length){feed.innerHTML='<p class="empty">Nothing in the deep answers that. <a href="#" onclick="document.getElementById(\'q\').value=\'\';render();return false">Clear search</a></p>';return;}
 let out='', lastDay='';
 for(const p of list){
  const d=dayKey(p.postedAt);
  if(d!==lastDay){out+='<div class="day">'+d+'</div>';lastDay=d;}
  const label={critical:'Critical Alert',fed:'Fed',dispatch:'Dispatch',conversation:'Conversation'}[p.category];
  const time=p.publishedText||new Date(p.postedAt).toLocaleString('en-US',{timeZone:'America/Chicago'});
  const head=p.articleUrl?'<a href="'+esc(p.articleUrl)+'" target="_blank" rel="noopener">'+esc(p.headline)+'</a>':esc(p.headline);
  out+='<article class="post"><div class="cat '+p.category+'">'+label+'</div><h2>'+head+'</h2>'
   +'<div class="meta">'+esc(p.sourceName||p.authorName)+' · '+esc(time)+'</div>'
   +(p.detail?'<div class="detail">'+esc(p.detail)+'</div>':'')
   +(p.category==='conversation'||p.category==='dispatch'?'<div class="body">'+esc(p.body)+'</div>':'')
   +'</article>';
 }
 feed.innerHTML=out;
}
render();
</script>
</body>
</html>"""
PAGE = (PAGE.replace('__DATA__', data)
            .replace('__ALL__', str(len(posts)))
            .replace('__CRIT__', str(counts['critical']))
            .replace('__FED__', str(counts['fed']))
            .replace('__DISP__', str(counts['dispatch']))
            .replace('__CONV__', str(counts['conversation']))
            .replace('__GENERATED__', generated))
open(OUT, 'w').write(PAGE)
print('wrote', OUT, 'posts:', len(posts), 'counts:', counts, 'bytes:', len(PAGE))
