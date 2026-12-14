"""Reguły dla zachowań samego indeksera codegraph (niezależne od frameworka). Opis: codegraph.md."""
import re, collections
import cg_lib as L

ORDER = 0
def DETECT(c): return True


# CG-2 ---------------------------------------------------------------- kolizje nazw między pakietami
def _inherited_visible(c, fp, nt):
    if not hasattr(c, '_VIS'): c._VIS = {}
    if fp not in c._VIS:
        fi = c.finfo(fp); vis = set()
        for t_ in c.types:
            if t_['pkg'] == fi['pkg'] or t_['fqn'] in fi['imports'] or t_['pkg'] in fi['wild']:
                vis |= L.all_supers(c, t_['id'])
        c._VIS[fp] = vis
    o = L.owner(c, nt)
    return o is not None and o['id'] in c._VIS[fp]

def package_collision(c, ns, nt, md, line):
    tpkg = c.finfo(nt['file'])['pkg']; sfi = c.finfo(ns['file'])
    return (tpkg != sfi['pkg'] and tpkg not in sfi['imp_pkgs'] and (tpkg + '.') not in sfi['text']
            and not _inherited_visible(c, ns['file'], nt))


# CG-3 ---------------------------------------------------------------- dziedziczenie z unresolved_refs
def hierarchy_from_unresolved(c):
    rec, skipped = 0, 0
    for frm, rname, rkind, line, fp in c.db.execute(
            "select from_node_id,reference_name,reference_kind,line,file_path from unresolved_refs where reference_kind in ('extends','implements')"):
        if frm not in c.N or not c.is_prod(c.N[frm]['file']): continue
        t = L.resolve_type(c, rname, c.N[frm]['file'])
        if t is None:
            if '.' in re.sub(r'<.*', '', rname): skipped += 1
            continue
        if t['id'] != frm and t['id'] not in c.supers[frm]:
            c.supers[frm].add(t['id']); rec += 1
    c.stats['CG-3 dziedziczenie z unresolved_refs'] = dict(odzyskane=rec, fqn_spoza_indeksu_nie_zgadywane=skipped)


# CG-4 ---------------------------------------------------------------- typ odbiorcy ≠ właściciel celu
def _same_family(c, rt, owner_id):
    """Rodzina typu odbiorcy (nadtypy i podtypy) – porównanie po id ORAZ po pełnej nazwie (codegraph potrafi mieć dwa węzły
    tej samej klasy, np. w wygenerowanych klasach JAXB z klasami zagnieżdżonymi)."""
    fam = {rt['id']} | L.all_supers(c, rt['id']) | L.all_subs(c, rt['id'])
    if owner_id in fam: return True
    fq = {c.N[x].get('fqn') or c.N[x]['qn'].replace('::', '.') for x in fam if x in c.N}
    o = c.N.get(owner_id, {})
    return (o.get('fqn') or o.get('qn', '').replace('::', '.')) in fq

def receiver_type(c):
    wrong = collections.Counter()
    for u, v, k, dd in list(c.G.edges(keys=True, data=True)):
        if dd['src'] != 'codegraph' or not dd.get('line') or u not in c.METHODS or v not in c.METHODS: continue
        cu, tv = c.METHODS[u], c.METHODS[v]
        if cu['kind'] == 'init' or tv['kind'] == 'init' or not tv['owner']: continue
        lines_ = c.src(cu['file'])
        line_ = lines_[dd['line'] - 1] if dd['line'] - 1 < len(lines_) else ''
        mm_ = re.search(r'\b([a-z]\w*)\s*\.\s*' + re.escape(tv['name']) + r'\s*\(', line_)
        if not mm_ or mm_.group(1) == 'this': continue
        tn = L.var_type(c, cu, mm_.group(1), dd['line'] - 1)
        rt = L.resolve_type(c, tn, cu['file']) if tn else None
        if not rt: continue
        if not _same_family(c, rt, tv['owner']):
            c.G.remove_edge(u, v, k)
            wrong[f"{rt['name']} -> {c.N[tv['owner']]['name']}.{tv['name']}"] += 1
    return dict(usuniete=sum(wrong.values()), wg_par=dict(wrong.most_common(30)))

def check_receiver(c, u, v, d):
    """Weryfikacja dowolnej krawędzi z linią: zadeklarowany typ odbiorcy musi należeć do rodziny właściciela celu."""
    mu, mv = c.METHODS[u], c.METHODS[v]
    if not d.get('line') or mv['kind'] == 'init' or not mv['owner']: return None
    lines_ = c.src(mu['file'])
    window = lines_[d['line'] - 1] if d['line'] - 1 < len(lines_) else ''   # tylko linia wywołania (jak w regule)
    mm_ = re.search(r'\b([a-z]\w*)\s*\.\s*' + re.escape(mv['name']) + r'\s*\(', window)
    if not mm_ or mm_.group(1) == 'this': return None
    tn = L.var_type(c, mu, mm_.group(1), d['line'] - 1)
    rt = L.resolve_type(c, tn, mu['file']) if tn else None
    if not rt: return None
    if _same_family(c, rt, mv['owner']): return None
    return f"typ odbiorcy {rt['name']} ≠ właściciel celu {c.N[mv['owner']]['name']}"


# CG-5 ---------------------------------------------------------------- route → handler
def route_handler(c):
    routes = [n for n in c.N.values() if n['kind'] == 'route' and c.is_prod(n['file'])]
    c.ROUTE_HANDLER = {}
    by_file = collections.defaultdict(list)
    for n in c.METHODS.values(): by_file[n['file']].append(n)
    for r in routes:
        cands = [m for m in by_file[r['file']] if m['kind'] != 'init' and m['sl'] <= r['sl'] <= m['el']]
        if not cands:
            cands = [m for m in by_file[r['file']] if m['kind'] != 'init' and r['sl'] - 1 <= m['sl'] <= r['sl'] + 4]
        if cands:
            c.ROUTE_HANDLER[r['id']] = min(cands, key=lambda m: m['el'] - m['sl'])['id']
    return dict(route=len(routes), z_handlerem=len(c.ROUTE_HANDLER))


# CG-6 ---------------------------------------------------------------- dispatch: metoda bazowa → nadpisania
def dispatch(c):
    disp = 0
    c.dispatch_targets = collections.defaultdict(set)
    for tid in list(c.subs.keys()):
        if tid not in c.N: continue
        subs_all = L.all_subs(c, tid)
        for m in c.methods_by_owner.get(tid, []):
            if m['name'] in L.GENERIC or m['kind'] == 'init' or m['name'] == c.N[tid]['name']: continue
            for sid in subs_all:
                for o in c.methods_by_owner.get(sid, []):
                    if o['name'] == m['name'] and o['nparams'] == m['nparams'] and o['id'] != m['id']:
                        why = L.dispatch_ok(c, m, o)
                        if why:
                            c.dropped['CG-6b ' + why].append(dict(src=m['qn'], tgt=o['qn'], file=m['file'], line=m['sl'], by='dispatch', frm=m['id'], to=o['id'], ref=m['name']))
                            continue
                        c.dispatch_targets[m['id']].add(o['id'])
    for m, ts in c.dispatch_targets.items():
        for o in ts:
            if not c.G.has_edge(m, o): L.add(c, m, o, 'dispatch'); disp += 1
    return dict(dodane=disp, odrzucone={k[6:]: len(v) for k, v in c.dropped.items() if k.startswith('CG-6b ')})

def check_dispatch(c, u, v, d):
    mu, mv = c.METHODS[u], c.METHODS[v]
    ok = mv['owner'] in c.N and mu['owner'] in L.all_supers(c, mv['owner'])
    return None if ok else f"{c.N.get(mv['owner'], {}).get('name')} NIE dziedziczy {c.N.get(mu['owner'], {}).get('name')}"


# CG-7 ---------------------------------------------------------------- dyspozytory
DISP_RE = re.compile(r'^(execute|handle\w*|handleEvent|doExecute|run|process\w*|onMessage|send)$')
def dispatchers(c):
    c.DISPATCHERS, c.DISPATCHER_IMPL = {}, {}
    minimpl = c.cfg.get('dispatcher_min_impl', 15)
    for m, ts in getattr(c, 'dispatch_targets', {}).items():
        impls = ts | {v for _, v, d in c.G.out_edges(m, data=True) if d['src'] == 'cg-interface-impl'}
        if DISP_RE.match(c.METHODS[m]['name']) and len(impls) >= minimpl:
            c.DISPATCHERS[m] = sorted(impls)
            for _, v, k in list(c.G.out_edges(m, keys=True)):
                if v in impls: c.G.remove_edge(m, v, k)
            for v in impls: c.DISPATCHER_IMPL[v] = m
    return {c.METHODS[m]['qn']: len(v) for m, v in c.DISPATCHERS.items()}


def classify_entry(c, mid, m, ta):
    if mid in c.route_of: return 'HTTP'
    if mid in c.DISPATCHER_IMPL: return 'dyspozytor (' + c.METHODS[c.DISPATCHER_IMPL[mid]]['name'] + ')'
    return None


RULES = [
    dict(id='CG-2', title='Kolizje nazw między pakietami (z wyjątkiem metod odziedziczonych)', stage='edge_filter', fn=package_collision),
    dict(id='CG-3', title='Dziedziczenie z unresolved_refs', stage='hierarchy', fn=hierarchy_from_unresolved),
    dict(id='CG-4', title='Dopasowanie po nazwie: typ odbiorcy ≠ właściciel celu', stage='edges', fn=receiver_type, check=check_receiver, check_all=True),
    dict(id='CG-5', title='route → handler', stage='post_edges', fn=route_handler),
    dict(id='CG-6', title='Dispatch: metoda bazowa → nadpisania', stage='post_edges', fn=dispatch, check=check_dispatch, edge_src=['dispatch', 'cg-interface-impl']),
    dict(id='CG-7', title='Dyspozytory: implementacje jako osobne wejścia', stage='post_edges', fn=dispatchers),
]
