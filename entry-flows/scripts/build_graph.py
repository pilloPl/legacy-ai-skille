"""Krok 1: graf metod z codegraph + reguły poprawek z ../rules/<tech>.py.

Użycie: python build_graph.py <config.json>
Wynik w workdir: graph.pkl, graph-stats.json (liczby per reguła).
"""
import sys, os, json, pickle, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

cfg = L.load_config(sys.argv[1])
c = L.build_ctx(cfg)
G, N, M = c.G, c.N, c.METHODS
cnt = collections.Counter()
c.dropped = collections.defaultdict(list)   # reguła → odrzucone krawędzie codegraph (do raportu i do reguł odzyskujących)
filters = list(L.rules_for(c, 'edge_filter'))

for eid, s, t, kind, meta, line, prov in c.db.execute(
        "select id,source,target,kind,metadata,line,provenance from edges where kind in ('calls','instantiates','references')"):
    if s not in N or t not in N: continue
    ns, nt = N[s], N[t]
    if not (c.is_prod(ns['file']) and c.is_prod(nt['file'])):
        cnt['odrzucone_test_lub_inny_jezyk'] += 1; continue
    md = json.loads(meta) if meta else {}
    if kind == 'references':
        if ns['kind'] == 'route' and nt['kind'] in ('method', 'function'):
            if not (nt['file'] == ns['file'] and nt['sl'] <= ns['sl'] <= nt['el']):
                # codegraph bywa przesunięty o metodę (mapowanie nad handlerem → następna metoda); handler daje CG-5 po zakresie
                c.dropped['CG-5b route poza handlerem'].append(dict(src=ns['qn'], tgt=nt['qn'], file=ns['file'], line=ns['sl'], by='route-ref', frm=s, ref=ns.get('name', '')))
                cnt['odrzucone_route_poza_handlerem'] += 1; continue
            L.add(c, s, t, 'route', line); cnt['route_ref'] += 1
        continue
    if md.get('synthesizedBy') == 'test-request':
        cnt['odrzucone_test_request'] += 1; continue
    if md.get('synthesizedBy') == 'interface-impl':
        if nt['name'] in L.GENERIC:
            cnt['odrzucone_interface_impl_ogolne'] += 1; continue
        if s in M and t in M:
            why = L.dispatch_ok(c, M[s], M[t])
            if why:
                c.dropped['CG-6b ' + why].append(dict(src=ns['qn'], tgt=nt['qn'], file=ns['file'], line=ns['sl'], by='interface-impl', frm=s, to=t, ref=ns['name']))
                cnt['odrzucone_interface_impl_' + why] += 1; continue
            L.add(c, s, t, 'cg-interface-impl', None); cnt['cg_interface_impl'] += 1
        continue
    # cel
    if kind == 'instantiates' and nt['kind'] in ('method', 'function'):
        targets = [t]
    elif kind == 'instantiates' or nt['kind'] in ('class', 'interface', 'enum', 'record'):
        if nt['kind'] in ('class', 'enum', 'record'): targets = L.init_targets(c, t)
        else: continue
    elif nt['kind'] in ('method', 'function'):
        targets = [t]
    else:
        cnt['pominiete_cel_pole'] += 1; continue
    # źródło: metoda; pole/stała/klasa → inicjalizacja klasy właściciela
    if ns['kind'] in ('method', 'function'):
        sources = [s]
    elif ns['kind'] in ('field', 'constant', 'class', 'record'):
        o = L.owner(c, ns) if ns['kind'] not in ('class', 'record') else ns
        if not o: continue
        sources = L.init_targets(c, o['id']); cnt['z_inicjalizatora_pola'] += 1
    else:
        continue
    drop = None
    for tech, r in filters:
        if r['fn'](c, ns, nt, md, line):
            drop = r['id']; break
    if drop:
        c.dropped[drop].append(dict(src=ns['qn'], tgt=nt['qn'], file=ns['file'], line=line, by=md.get('resolvedBy'), frm=s, ref=md.get('refName', '')))
        cnt['odrzucone_' + drop] += 1; continue
    for a in sources:
        for b in targets:
            L.add(c, a, b, 'codegraph', line)
    cnt['codegraph_' + kind] += 1
c.stats['krawedzie_codegraph'] = dict(cnt)

for stage in ('edges', 'post_edges'):
    for tech, r in L.rules_for(c, stage):
        res = r['fn'](c)
        c.stats[f"{r['id']} ({tech})"] = res

c.ROUTE_HANDLER = getattr(c, 'ROUTE_HANDLER', {})
c.DISPATCHERS = getattr(c, 'DISPATCHERS', {})
c.DISPATCHER_IMPL = getattr(c, 'DISPATCHER_IMPL', {})
W = cfg['workdir']; os.makedirs(W, exist_ok=True)
rules_meta = [dict(tech=t, id=r['id'], title=r.get('title', ''), stage=r['stage'], verify=bool(r.get('check'))) for t, m in c.rule_modules for r in getattr(m, 'RULES', [])]
pickle.dump(dict(G=G, METHODS=M, N={k: v for k, v in N.items() if k in M or v['kind'] in ('class', 'interface', 'enum', 'route', 'record')},
                 TYPES={t['id']: t for t in c.types}, ROUTE_HANDLER=c.ROUTE_HANDLER, DISPATCHERS=c.DISPATCHERS, DISPATCHER_IMPL=c.DISPATCHER_IMPL,
                 supers=dict(c.supers), dropped=dict(c.dropped), stats=c.stats, rules=rules_meta,
                 extra_entries=getattr(c, 'extra_entries', {})),
            open(os.path.join(W, 'graph.pkl'), 'wb'))
json.dump(c.stats, open(os.path.join(W, 'graph-stats.json'), 'w'), indent=1, ensure_ascii=False, default=list)
print(json.dumps(c.stats, indent=1, ensure_ascii=False, default=list)[:6000])
print('metody', G.number_of_nodes(), 'krawędzie', G.number_of_edges())
