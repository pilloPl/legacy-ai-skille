"""Krok 7 (opcjonalny): jeden samodzielny plik HTML (offline, bez sieci, jasny i ciemny motyw) z wynikiem entry-flows.

Użycie: python html_report.py <config.json> [--out plik.html] [--top N]
Wejście: workdir/overlay.json (node_labels z export.py, method_graph, entries, targets, flows), workdir/graph.db (luki).
Wiersz raportu = (wejście, funkcja-cel, pole/tabela celu, zapis|odczyt): najkrótsza ścieżka wywołań od wejścia do funkcji,
która dotyka pola, z pewnością dostępu. Węzły podpisane „Nazwa — konstrukcja / rola” (labels.py), kolumny = pozycja
(wejście → po drodze → cel). Domyślnie rysuje N (--top, 15) pierwszych wierszy po filtrach; „pokaż więcej” dokłada kolejne.
"""
import sys, os, json, sqlite3, collections, re
from collections import deque
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

CONF = {'high': 0, 'medium': 1, 'low': 2}


def build(cfg, top):
    W = cfg['workdir']
    with open(os.path.join(W, 'overlay.json'), encoding='utf-8') as f:
        ov = json.load(f)
    labels = ov.get('node_labels') or {}
    if not labels: sys.exit('overlay.json bez node_labels — uruchom ponownie export.py')
    mg = ov['method_graph']
    nodes = {n['id']: n for n in mg['nodes']}
    idx = {nid: i for i, nid in enumerate(nodes)}
    ids = list(nodes)
    adj = [[] for _ in ids]; line = {}
    for e in mg['edges']:
        u, v = idx.get(e['source']), idx.get(e['target'])
        if u is None or v is None or u == v: continue
        if (u, v) not in line: adj[u].append(v); line[(u, v)] = e.get('line')
        elif e.get('line') and (line[(u, v)] is None or e['line'] < line[(u, v)]): line[(u, v)] = e['line']
    # targets: method -> [(target key, mode, confidence, uncertain, at, basis)]
    tg = collections.defaultdict(list)
    for t in ov['targets']:
        if t['id'] not in idx: continue
        if t.get('sql'):
            for table, h in t['sql'].items():
                tg[idx[t['id']]].append((table, 'zapis' if h.get('write') else 'odczyt', h.get('confidence', '?'), bool(h.get('uncertain')),
                                        h.get('at'), h.get('basis') or h.get('via') or ''))
        else:
            rola = labels.get(t['id'], {}).get('rola', '')
            mode = 'zapis' if 'zapis' in rola else 'odczyt' if 'odczyt' in rola else 'inne'
            tg[idx[t['id']]].append((t['concept'], mode, t['kind'], False, t.get('at'), t['kind']))
    entries = {e['id']: e for e in ov['entries']}
    rows, used = [], set()
    for fl in ov['flows']:
        e = fl['entry']
        if e not in idx: continue
        s = idx[e]; par = {s: None}; q = deque([s])
        while q:
            u = q.popleft()
            for v in adj[u]:
                if v not in par: par[v] = u; q.append(v)
        for t in par:
            if t not in tg: continue
            path = [t]
            while par[path[-1]] is not None: path.append(par[path[-1]])
            path.reverse()
            for key, mode, conf, unc, at, basis in tg[t]:
                rows.append((s, path, key, mode, conf, unc, at, basis))
            used.update(path)
    rows.sort(key=lambda r: (r[3] != 'zapis', CONF.get(r[4], 3), r[5], len(r[1]), ids[r[0]], ids[r[1][-1]], r[2]))
    # nodes table for the page
    nix = {}
    out_nodes = []
    for i in sorted(used, key=lambda i: ids[i]):
        n, lb = nodes[ids[i]], labels.get(ids[i], {})
        nix[i] = len(out_nodes)
        out_nodes.append([n.get('name') or ids[i], lb.get('konstrukcja', '—'), lb.get('rola', '—'), lb.get('pozycja', '—'),
                          f"{n.get('file')}:{n.get('sl')}", n.get('qn') or '', lb.get('program') or [n.get('file') or '?']])
    chan = {}
    def ch(e):
        c = entries.get(ids[e], {}).get('channel', '?')
        c = re.sub(r'^program \(.*\)$', 'program', c)
        return chan.setdefault(c, len(chan))
    out_rows = [[nix[s], [nix[x] for x in p], [line.get((a, b)) for a, b in zip(p, p[1:])], k, m, c, int(u), at, b, ch(s)]
                for s, p, k, m, c, u, at, b in rows]
    # header
    summ = ov['summary']
    by_ch = collections.Counter()
    for c, n in summ.get('entries_by_channel', {}).items():
        by_ch['program (EXE)' if c.startswith('program (') else c] += n
    gaps = {}
    try:
        db = sqlite3.connect(ov['graph_db'])
        gaps = dict(db.execute('select reference_kind, count(*) from unresolved_refs group by 1 order by 2 desc').fetchall())
        db.close()
    except Exception:
        pass
    tables = list((ov.get('target_definition') or {}).get('tables') or {}) or sorted({r[3] for r in out_rows})
    programs = sorted({p for r in out_rows for p in out_nodes[r[0]][6]})
    return dict(target=tables, repo=ov.get('repo'), source=ov.get('graph_source'), unit=ov.get('unit'),
                counts=dict(entries=summ.get('entries'), entries_by_channel=dict(by_ch.most_common()), flows=len(ov['flows']),
                            programs=len(programs), target_units=len(ov.get('target_units', [])), unreached=summ.get('unreached_targets'),
                            rows=len(out_rows), gaps=gaps),
                channels=[c for c, _ in sorted(chan.items(), key=lambda kv: kv[1])], programs=programs,
                nodes=out_nodes, rows=out_rows, top=top)


PAGE = r"""<!doctype html><html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Przebiegy do celu</title><style>
:root{--bg:#fbfaf7;--fg:#1d1d1b;--mut:#6b6a66;--card:#fff;--line:#d9d6cf;--acc:#2f5d8a;--w:#b3412f;--r:#2f6f8a;--hi:#fff3c4;--ent:#e8f0e3;--tgt:#f6e6e1;--mid:#eef1f6}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe7;--mut:#a4a29c;--card:#22221f;--line:#3a3934;--acc:#8db4dc;--w:#e2836f;--r:#7fbfd8;--hi:#4a4220;--ent:#263325;--tgt:#3a2723;--mid:#252a33}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header,section{padding:12px 20px}h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:18px 0 8px}
.mut{color:var(--mut)}.what{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px;margin-top:8px}
.kpi{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}.kpi div{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 10px}
.kpi b{font-size:16px;display:block}.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:end;position:sticky;top:0;background:var(--bg);z-index:3;border-bottom:1px solid var(--line)}
label{font-size:12px;color:var(--mut);display:flex;flex-direction:column;gap:2px}select,input,button{font:inherit;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:6px;padding:4px 8px}
button{cursor:pointer}#diag{overflow:auto;border:1px solid var(--line);border-radius:8px;background:var(--card);max-height:75vh}
svg text{fill:var(--fg);font-size:12px}.box{fill:var(--mid);stroke:var(--line)}.box.e{fill:var(--ent)}.box.t{fill:var(--tgt)}.box.f{fill:var(--tgt);stroke:var(--w)}
.nd{cursor:pointer}.nd:hover .box,.nd.sel .box{stroke:var(--acc);stroke-width:2}.ed{fill:none;stroke:var(--mut);stroke-width:1.2;opacity:.7}.ed.w{stroke:var(--w);opacity:1}.ed.r{stroke:var(--r);opacity:1}
.colh{font-weight:600;fill:var(--mut)}table{border-collapse:collapse;width:100%;background:var(--card)}th,td{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top;font-size:13px}
th{position:sticky;top:52px;background:var(--card)}tr.pin td{background:var(--hi)}tbody tr{cursor:pointer}.w{color:var(--w);font-weight:600}.r{color:var(--r)}
#info{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px;margin-top:8px;min-height:2em}.leg span{display:inline-block;margin:2px 8px 2px 0}
.leg i{font-style:normal;color:var(--mut)}code{font-size:12px}
</style></head><body>
<header><h1>Przebiegy wejście → cel</h1><div class="mut" id="sub"></div><div class="kpi" id="kpi"></div>
<div class="what"><b>Co tu jest narysowane:</b> prostokąty = węzły grafu podpisane „Nazwa — <b>konstrukcja</b> / <b>rola</b>”;
kolumny = pozycja na ścieżce: <b>wejście</b> → <b>po drodze</b> → <b>cel</b> (funkcja z dostępem, a za nią pole/tabela celu);
strzałka = wywołanie (w podpowiedzi numer linii); strzałka do pola celu = <span class="w">zapis</span> / <span class="r">odczyt</span> z pewnością.
Każdy wiersz to najkrótsza ścieżka od wejścia do jednej funkcji dotykającej celu.</div></header>
<section class="filters"><label>program / EXE<select id="fp"><option value="">wszystkie</option></select></label>
<label>kanał wejścia<select id="fc"><option value="">wszystkie</option></select></label><label>pole celu<select id="ft"><option value="">wszystkie</option></select></label>
<label>dostęp<select id="fm"><option value="">zapis i odczyt</option><option>zapis</option><option>odczyt</option></select></label>
<label>pewność<select id="fq"><option value="">każda</option><option value="high">high</option><option value="medium">high + medium</option></select></label>
<label>szukaj (nazwa, plik; filtry trafiają do adresu #)<input id="fs" size="22" placeholder="np. KsDzien, Zaksięguj"></label><span class="mut" id="cnt"></span></section>
<section><h2>Diagram</h2><div id="diag"></div><div style="margin-top:6px"><button id="more">pokaż więcej</button> <button id="unpin">pokaż wszystkie wybrane</button>
<span class="mut" id="dcnt"></span></div><div id="info" class="mut">Kliknij węzeł, aby zobaczyć plik:linię.</div>
<h2>Legenda</h2><div class="leg" id="leg"></div>
<h2>Przebiegi</h2><table><thead><tr><th>program</th><th>wejście</th><th>ścieżka (skrót)</th><th>pole celu</th><th>dostęp</th><th>pewność</th><th>miejsce dostępu</th></tr></thead><tbody id="tb"></tbody></table>
<div style="margin:8px 0"><button id="tmore">pokaż więcej wierszy</button></div></section>
<script id="data" type="application/json">__DATA__</script>
<script>(function(){'use strict';
const D=JSON.parse(document.getElementById('data').textContent),N=D.nodes,R=D.rows;let topN=D.top,tlim=200,pin=null,sel=[];
const $=id=>document.getElementById(id),esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
$('sub').textContent='Cel: '+D.target.join(', ')+' · repozytorium: '+D.repo+' · graf: '+D.source+' · jednostka: '+D.unit;
const C=D.counts,k=[['wejścia',C.entries],['przebiegi (wejścia z dojściem)',C.flows],['programy / EXE z dojściem',C.programs],['jednostki celu',C.target_units],
['nieosiągnięte cele',C.unreached],['wiersze (wejście × funkcja × pole)',C.rows]];
$('kpi').innerHTML=k.map(x=>`<div><b>${x[1]??'—'}</b>${x[0]}</div>`).join('')+`<div><b>kanały</b>${Object.entries(C.entries_by_channel).map(x=>esc(x[0])+': '+x[1]).join(' · ')}</div>`+
`<div><b>luki</b>${Object.entries(C.gaps).map(x=>esc(x[0])+': '+x[1]).join(' · ')||'—'}</div>`;
const opt=(id,vals)=>vals.forEach(v=>{const o=document.createElement('option');o.value=o.textContent=v;$(id).appendChild(o)});
opt('fp',D.programs);opt('fc',D.channels);opt('ft',[...new Set(D.target.concat(R.map(r=>r[3])))]);
const nm=i=>N[i][0],lab=i=>N[i][0]+' — '+N[i][1]+' / '+N[i][2];
const prg=i=>{const p=N[i][6];return p.length?p[0]+(p.length>1?' +'+(p.length-1):''):''};
function filt(){const p=$('fp').value,c=$('fc').value,t=$('ft').value,m=$('fm').value,q=$('fq').value,s=$('fs').value.trim().toLowerCase();
 return R.filter(r=>(!p||N[r[0]][6].includes(p))&&(!c||D.channels[r[9]]===c)&&(!t||r[3]===t)&&(!m||r[4]===m)&&
  (!q||(q==='high'?r[5]==='high':r[5]!=='low'))&&(!s||r[1].some(i=>(N[i][0]+' '+N[i][4]).toLowerCase().includes(s))))}
function short(r){const p=r[1].map(nm);return p.length>6?p.slice(0,2).join(' → ')+' → … → '+p.slice(-3).join(' → '):p.join(' → ')}
function table(){const tb=$('tb');tb.innerHTML=sel.slice(0,tlim).map((r,i)=>`<tr data-i="${i}" class="${pin===r?'pin':''}"><td>${esc(N[r[0]][6].join(', '))}</td>
<td>${esc(D.channels[r[9]])}<br><b>${esc(nm(r[0]))}</b></td><td>${esc(short(r))}</td><td>${esc(r[3])}</td><td class="${r[4]==='zapis'?'w':'r'}">${r[4]}</td>
<td>${r[5]}${r[6]?' · niepewne':''}</td><td><code>${esc(r[7]||'')}</code><br><span class="mut">${esc(r[8])}</span></td></tr>`).join('');
 $('tmore').style.display=sel.length>tlim?'':'none';
 tb.querySelectorAll('tr').forEach(tr=>tr.onclick=()=>{const r=sel[+tr.dataset.i];pin=pin===r?null:r;draw();table();window.scrollTo({top:$('diag').offsetTop-70,behavior:'smooth'})})}
function legend(rows){const kc={},rc={};rows.forEach(r=>r[1].forEach(i=>{kc[N[i][1]]=(kc[N[i][1]]||0)+1;N[i][2].split(' + ').forEach(x=>rc[x]=(rc[x]||0)+1)}));
 const f=o=>Object.entries(o).sort((a,b)=>b[1]-a[1]).map(x=>`<span>${esc(x[0])} <i>(${x[1]})</i></span>`).join('');
 $('leg').innerHTML=`<div><b>konstrukcja</b> (czym węzeł jest w technologii): ${f(kc)}</div><div><b>rola</b> (co robi jako cegiełka; — = nie rozpoznano): ${f(rc)}</div>`}
function draw(){const rows=pin?[pin]:sel.slice(0,topN);$('dcnt').textContent=pin?'jeden przebieg (kliknij go w tabeli, aby odpiąć)':`narysowano ${rows.length} z ${sel.length}`;
 $('more').style.display=!pin&&sel.length>topN?'':'none';$('unpin').style.display=pin?'':'none';
 const col=new Map(),fld=new Map(),es=new Map();let maxc=1;
 rows.forEach(r=>{const p=r[1];p.forEach((n,i)=>{const c=i===0?0:i===p.length-1?-1:i;if(c>=0)col.set(n,Math.max(col.get(n)??0,c));maxc=Math.max(maxc,p.length-1)})});
 rows.forEach(r=>{const t=r[1][r[1].length-1];if(r[1].length>1||!col.has(t))col.set(t,maxc);col.set(t,maxc)});
 rows.forEach(r=>{const p=r[1];if(p.length===1)col.set(p[0],0)});
 rows.forEach(r=>{const p=r[1];for(let i=1;i<p.length;i++)es.set(p[i-1]+'>'+p[i],[p[i-1],p[i],r[2][i-1]]);const fk=r[3];
  if(!fld.has(fk))fld.set(fk,{});const t=p[p.length-1],key=t+'>'+fk;const o=fld.get(fk);o[key]=o[key]||[t,r[4],r[5],r[6]];if(r[4]==='zapis')o[key]=[t,'zapis',r[5],r[6]]});
 const W=270,G=70,BH=34,VG=10,cols=[];col.forEach((c,n)=>{(cols[c]=cols[c]||[]).push(n)});const fc=maxc+1;cols[fc]=[...fld.keys()];
 const pos=new Map();let H=0;cols.forEach((ns,c)=>{(ns||[]).forEach((n,j)=>{pos.set(c===fc?'F:'+n:n,[20+c*(W+G),40+j*(BH+VG)]);H=Math.max(H,40+(j+1)*(BH+VG))})});
 const heads=cols.map((_,c)=>c===0?'wejście':c===fc?'cel: pole / tabela':c===maxc?'cel: funkcja z dostępem':'po drodze');
 let s=`<svg xmlns="http://www.w3.org/2000/svg" width="${20+(fc+1)*(W+G)}" height="${H+20}"><defs>
<marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="currentColor"/></marker></defs>`;
 heads.forEach((h,c)=>s+=`<text class="colh" x="${20+c*(W+G)}" y="22">${h}</text>`);
 const curve=(a,b)=>{const x1=a[0]+W,y1=a[1]+BH/2,x2=b[0],y2=b[1]+BH/2,dx=Math.max(30,(x2-x1)/2);return `M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}`};
 es.forEach(([u,v,l])=>{const a=pos.get(u),b=pos.get(v);if(a&&b)s+=`<path class="ed" d="${curve(a,b)}" marker-end="url(#a)" style="color:var(--mut)"><title>${esc(nm(u))} → ${esc(nm(v))}: wywołanie${l?', linia '+l:''}</title></path>`});
 fld.forEach((o,fk)=>Object.values(o).forEach(([t,m,c,u])=>{const a=pos.get(t),b=pos.get('F:'+fk);if(a&&b)s+=`<path class="ed ${m==='zapis'?'w':'r'}" d="${curve(a,b)}" marker-end="url(#a)" style="color:var(--${m==='zapis'?'w':'r'})"><title>${esc(nm(t))}: ${m} ${esc(fk)} · ${c}${u?' · niepewne (obszar)':''}</title></path>`}));
 const tx=(t,n)=>t.length>n?t.slice(0,n-1)+'…':t,cnt={};pos.forEach((_,n)=>{if(typeof n==='number')cnt[nm(n)]=(cnt[nm(n)]||0)+1});
 const nt=n=>cnt[nm(n)]>1?nm(n)+' · '+prg(n):nm(n);   // the same function in several EXE contexts: tell them apart
 pos.forEach(([x,y],n)=>{if(typeof n==='string'&&n.startsWith('F:')){const f=n.slice(2);s+=`<g class="nd"><rect class="box f" x="${x}" y="${y}" width="${W}" height="${BH}" rx="6"/><text x="${x+8}" y="${y+14}"><tspan font-weight="600">${esc(f)}</tspan></text><text x="${x+8}" y="${y+28}" class="mut" style="fill:var(--mut)">${f.includes('.')?'pole tabeli':'tabela'} / —</text></g>`;return}
  const c=N[n][3]==='wejście'||col.get(n)===0?'e':N[n][3]==='cel'&&col.get(n)===maxc?'t':'';
  s+=`<g class="nd" data-n="${n}"><title>${esc(lab(n))}\n${esc(N[n][4])}</title><rect class="box ${c}" x="${x}" y="${y}" width="${W}" height="${BH}" rx="6"/><text x="${x+8}" y="${y+14}"><tspan font-weight="600">${esc(tx(nt(n),40))}</tspan></text><text x="${x+8}" y="${y+28}" style="fill:var(--mut)">${esc(tx(N[n][1]+' / '+N[n][2],44))}</text></g>`});
 $('diag').innerHTML=s+'</svg>';
 $('diag').querySelectorAll('g.nd[data-n]').forEach(g=>g.onclick=()=>{const n=+g.dataset.n,x=N[n];$('diag').querySelectorAll('.sel').forEach(e=>e.classList.remove('sel'));g.classList.add('sel');
  $('info').innerHTML=`<b>${esc(x[0])}</b> — ${esc(x[1])} / ${esc(x[2])} · pozycja: ${esc(x[3])}<br><code>${esc(x[4])}</code> · ${esc(x[5])} · program: ${esc(x[6].join(', '))}`});
 legend(rows)}
function upd(){try{const h=new URLSearchParams({p:$('fp').value,c:$('fc').value,t:$('ft').value,m:$('fm').value,q:$('fq').value,s:$('fs').value});
 [...h.keys()].forEach(k=>{if(!h.get(k))h.delete(k)});history.replaceState(null,'','#'+h.toString())}catch(e){}
 sel=filt();pin=null;topN=D.top;tlim=200;$('cnt').textContent=`${sel.length} wierszy`;draw();table()}
try{const h=new URLSearchParams(location.hash.slice(1));[['p','fp'],['c','fc'],['t','ft'],['m','fm'],['q','fq'],['s','fs']].forEach(([k,i])=>{if(h.get(k))$(i).value=h.get(k)})}catch(e){}
['fp','fc','ft','fm','fq'].forEach(i=>$(i).onchange=upd);$('fs').oninput=()=>{clearTimeout(window.__efT);window.__efT=setTimeout(upd,250)};
$('more').onclick=()=>{topN+=D.top;draw()};$('unpin').onclick=()=>{pin=null;draw();table()};$('tmore').onclick=()=>{tlim+=200;table()};upd();
})();</script></body></html>"""


def main():
    a = sys.argv[1:]
    if not a: sys.exit(__doc__)
    cfg = L.load_config(a[0])
    out = a[a.index('--out') + 1] if '--out' in a else os.path.join(cfg['workdir'], 'entry-flows.html')
    top = int(a[a.index('--top') + 1]) if '--top' in a else 15
    data = build(cfg, top)
    js = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(PAGE.replace('__DATA__', js))
    print(out, f"({os.path.getsize(out) // 1024} KB, {data['counts']['rows']} wierszy, {len(data['nodes'])} węzłów)")


if __name__ == '__main__':
    main()
