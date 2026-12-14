"""Krok 2: punkty wejścia i przebiegi wejście → cel (encja, DAO, SQL na tabelach celu).

Użycie: python flows.py <config.json>
Wejście: workdir/graph.pkl. Wynik: workdir/flows.pkl.
Kanał wejścia nadają funkcje classify_entry z plików reguł (kolejność: projekt → technologie → codegraph;
pierwsza odpowiedź wygrywa; False = „to nie jest wejście”).
"""
import sys, os, re, pickle, collections
import networkx as nx
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L
import sql_reach

cfg = L.load_config(sys.argv[1]); W = cfg['workdir']
g = pickle.load(open(os.path.join(W, 'graph.pkl'), 'rb'))
c = L.light_ctx(cfg, g)
G, M, T, N = c.G, c.METHODS, c.TYPES, c.N
P = cfg['src_prefix']

# ---------- cele: encje i ich DAO z configu
TARGET = {}
fields_of = {}
for ent in cfg['entities']:
    tops = [t for t in T.values() if t['file'] == ent['file'] and t['name'] == ent['name']]
    if not tops: sys.exit(f"Nie znaleziono typu {ent['name']} w {ent['file']}")
    tid = tops[0]['id']
    body = '\n'.join(c.src(ent['file'])[tops[0]['sl'] - 1:tops[0]['el']])
    fields_of[ent['name']] = set(re.findall(r'^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:private|protected|public)?\s*(?:final\s+)?[\w<>,.\s?]+\s+(\w+)\s*(?:=|;)', body, re.M))
    for mid, m in M.items():
        if m['owner'] == tid: TARGET[mid] = (ent['name'], 'encja', m['name'])
        elif m['file'] in ent.get('dao_files', []): TARGET[mid] = (ent['name'], 'dao', m['name'])

# ---------- cele przez SQL: metody wykonujące SQL na tabelach celu (graf ich nie łączy z encją)
SQLR = sql_reach.scan(c, cfg, M)
SQL_HIT = SQLR['methods']
ent_of_table = {}
for ent in cfg['entities']:
    for t, src_ in SQLR['tables'].items():
        if ent['file'] in src_: ent_of_table[t] = ent['name']
for mid, hits in SQL_HIT.items():
    if mid in TARGET: continue
    t = sorted(hits, key=lambda x: hits[x]['confidence'] != 'high')[0]
    TARGET[mid] = (ent_of_table.get(t, 'tabela ' + t), 'sql', M[mid]['name'])

DAO_W = re.compile(cfg.get('dao_write_regex', r'(save|delete|remove|update|insert|persist|flush|merge|zapisz|usun|zmien|dodaj|ustaw|oznacz|wyczysc|zwolnij|zablokuj)'), re.I)
DAO_R = re.compile(cfg.get('dao_read_regex', r'(find|get|exists|count|is|load|read|query|znajdz|pobierz|czy|policz|wez|lista|wszystkie|po|nastepny)'), re.I)
def rw(mid):
    """przybliżenie odczyt/zapis"""
    e, kind, name = TARGET[mid]; m = M[mid]
    if kind == 'sql':
        w = [h['write'] for h in SQL_HIT[mid].values()]
        return 'zapis' if any(w) else ('odczyt' if all(x is False for x in w) else 'inne')
    if m['kind'] == 'init' or name == T.get(m['owner'], {}).get('name'):
        return 'zapis' if kind == 'encja' else 'inne'
    if kind == 'dao':
        return 'zapis' if DAO_W.match(name) else ('odczyt' if DAO_R.match(name) else 'inne')
    if re.match(r'(set|add|remove)[A-Z]', name): return 'zapis'
    if re.match(r'(get|is|find)[A-Z]', name): return 'odczyt'
    body = '\n'.join(c.src(m['file'])[m['sl']:m['el']])
    for f in fields_of.get(e, ()):
        if re.search(r'(this\.)?\b' + re.escape(f) + r'\s*=[^=]', body): return 'zapis'
    return 'odczyt'

# ---------- punkty wejścia
ENTRY_ANNS = set()
for _, mod in c.rule_modules: ENTRY_ANNS |= getattr(mod, 'ENTRY_ANNOTATIONS', set())
prod_pred = collections.defaultdict(set)
for u, v, k, dd in G.edges(keys=True, data=True):
    if u == v or u not in M: continue
    # nadpisanie z własną adnotacją wejścia pozostaje wejściem (krawędź dispatch z klasy bazowej to nie wywołanie)
    if dd['src'] in ('dispatch', 'cg-interface-impl') and M[v]['anns'] & ENTRY_ANNS: continue
    prod_pred[v].add(u)
classifiers = [f for _, mod in reversed(c.rule_modules) for f in [getattr(mod, 'classify_entry', None)] if f]
ENTRY = {}
for mid, m in M.items():
    if m['kind'] == 'init' or m.get('synthetic') or prod_pred[mid]: continue
    if m['owner'] in T and T[m['owner']]['kind'] == 'interface': continue   # metoda abstrakcyjna interfejsu nie jest wejściem
    ta = T[m['owner']]['anns'] if m['owner'] in T else set()
    ch = None
    for f in classifiers:
        r = f(c, mid, m, ta)
        if r is False: break
        if r: ch = r; break
    if ch: ENTRY[mid] = dict(channel=ch, routes=c.route_of.get(mid, []))

# ---------- przebiegi
SG = nx.DiGraph(); SG.add_nodes_from(M); edge_info = {}   # węzły bez krawędzi też (wejście będące od razu celem)
for u, v, k, dd in G.edges(keys=True, data=True):
    if (u, v) not in edge_info or (edge_info[(u, v)]['line'] is None and dd.get('line')): edge_info[(u, v)] = dd
    SG.add_edge(u, v)
targets = set(TARGET) & set(SG.nodes)
def loc(mid): m = M[mid]; return f"{m['file'].replace(P, '')}:{m['sl']}"
def short(mid): return L.short(c, mid)

flows, reach_all = [], {}
for e, info in ENTRY.items():
    if e not in SG: reach_all[e] = {e}; continue
    lengths, paths = nx.single_source_dijkstra(SG, e, weight=None)
    reach_all[e] = set(lengths)
    hit = [t for t in targets if t in lengths]
    if not hit: continue
    best = min(hit, key=lambda t: lengths[t]); path = paths[best]
    steps = []
    for a, b in zip(path, path[1:]):
        ei = edge_info[(a, b)]
        steps.append(dict(frm=short(a), to=short(b), at=(f"{M[a]['file'].replace(P, '')}:{ei['line']}" if ei.get('line') else None),
                          rule=ei['src'], note=ei.get('note'), to_loc=loc(b)))
    touched = collections.defaultdict(lambda: {'odczyt': set(), 'zapis': set(), 'inne': set()})
    for t in hit:
        cn, kind, nm = TARGET[t]
        touched[cn][rw(t)].add(({'dao': 'dao:', 'sql': 'sql:'}.get(kind, '')) + short(t))
    flows.append(dict(entry=e, channel=info['channel'], routes=info['routes'], entry_name=short(e), entry_loc=loc(e),
                      path=[short(x) for x in path], path_ids=path, steps=steps, hit=hit,
                      via=sorted({TARGET[t][1] for t in hit}),
                      touched={cn: {k: sorted(v) for k, v in dd.items()} for cn, dd in touched.items()},
                      classes=sorted({T[M[x]['owner']]['name'] for x in path if M[x]['owner'] in T}),
                      unit_path=[u for i, u in enumerate([L.unit_of(c, x) for x in path]) if i == 0 or u != L.unit_of(c, path[i - 1])],
                      hit_units=sorted({L.unit_of(c, t) for t in hit})))
RSG = SG.reverse(copy=False)
for f in flows:
    back = set()
    for t in f['hit']: back |= nx.descendants(RSG, t) | {t}
    f['on_path_nodes'] = sorted(back & reach_all[f['entry']])

# ---------- rzut na jednostki (domyślnie klasy): które wejścia dochodzą do której jednostki celu
TARGET_UNITS = collections.defaultdict(lambda: dict(kinds=set(), methods=0, concept=None))
for t, (cn, kind, nm) in TARGET.items():
    u = L.unit_of(c, t); TARGET_UNITS[u]['kinds'].add(kind); TARGET_UNITS[u]['methods'] += 1; TARGET_UNITS[u]['concept'] = cn
UNIT_ENTRIES = collections.defaultdict(set)
for f in flows:
    for u in {L.unit_of(c, x) for x in f['on_path_nodes']}: UNIT_ENTRIES[u].add(f['entry'])
pickle.dump(dict(ENTRY=ENTRY, flows=flows, reach_all=reach_all, TARGET=TARGET, SQL=SQLR, unit=cfg['unit'],
                 TARGET_RW={t: rw(t) for t in TARGET if t in M},
                 TARGET_UNITS={u: dict(v, kinds=sorted(v['kinds'])) for u, v in TARGET_UNITS.items()},
                 UNIT_ENTRIES={u: sorted(v) for u, v in UNIT_ENTRIES.items()}), open(os.path.join(W, 'flows.pkl'), 'wb'))
print('wejścia', len(ENTRY), dict(collections.Counter(i['channel'] for i in ENTRY.values())))
print('przebiegi', len(flows), dict(collections.Counter(f['channel'] for f in flows)))
print('cele (metody encji+DAO+SQL w grafie)', len(targets), dict(collections.Counter(TARGET[t][1] for t in targets)))
print('tabele celu', SQLR['tables'])
print('dojścia SQL', len(SQL_HIT), dict(collections.Counter(h['confidence'] for hs in SQL_HIT.values() for h in hs.values())),
      '| skrypty bazodanowe', len(SQLR['db_entries']), dict(collections.Counter(d['kind'] for d in SQLR['db_entries'])))
print('jednostka wyniku:', cfg['unit'], '| jednostki celu:', len(TARGET_UNITS), '| jednostki na drogach:', len(UNIT_ENTRIES))
print('przebiegi per koncept', dict(collections.Counter(cn for f in flows for cn in f['touched'])))
