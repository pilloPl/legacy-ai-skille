"""Krok 4.2 – pełność: metody produkcyjne używające encji/DAO (grep po treści z kontrolą importu) vs osiągalność z wejść.

Użycie: python completeness.py <config.json>   Wynik: workdir/unreach.json + liczby na stdout.
Każdą nieosiągalną metodę trzeba wyjaśnić w kodzie; klasyfikację podpowiadają explain_unreachable z plików reguł.
"""
import sys, os, re, json, pickle, collections
import networkx as nx
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

cfg = L.load_config(sys.argv[1]); W = cfg['workdir']
g = pickle.load(open(os.path.join(W, 'graph.pkl'), 'rb')); f = pickle.load(open(os.path.join(W, 'flows.pkl'), 'rb'))
c = L.light_ctx(cfg, g); G, M, T = c.G, c.METHODS, c.TYPES; P = cfg['src_prefix']
TYPES = {}
for ent in cfg['entities']:
    for fp in [ent['file']] + ent.get('dao_files', []):
        name = os.path.basename(fp)[:-5]
        TYPES[name] = c.finfo(fp)['pkg']
def imports_type(fp, tname, tpkg):
    t = c.finfo(fp)['text']
    return c.finfo(fp)['pkg'] == tpkg or re.search(r'import\s+' + re.escape(tpkg) + r'\.(' + re.escape(tname) + r'|\*)\s*;', t) or (tpkg + '.' + tname) in t
reach = set().union(*f['reach_all'].values()) if f['reach_all'] else set()
TARGET = f['TARGET']
users = []
for mid, m in M.items():
    if m['kind'] == 'init' or m.get('synthetic') or mid in TARGET: continue
    body = '\n'.join(c.src(m['file'])[m['sl'] - 1:m['el']])
    hits = [tn for tn, tp in TYPES.items() if re.search(r'\b' + tn + r'\b', body) and imports_type(m['file'], tn, tp)]
    if hits: users.append((mid, hits))
unreach = [(mid, h) for mid, h in users if mid not in reach]
print('metody produkcyjne używające encji/DAO (poza nimi samymi):', len(users))
print('osiągalne z wejść:', len(users) - len(unreach), ' nieosiągalne:', len(unreach))
pred = collections.defaultdict(set)
for u, v in G.edges():
    if u != v: pred[v].add(u)
explainers = [getattr(mod, 'explain_unreachable') for _, mod in c.rule_modules if hasattr(mod, 'explain_unreachable')]
rows = []
for mid, h in unreach:
    m = M[mid]; o = T[m['owner']]['name'] if m['owner'] in T else '?'
    a = nx.ancestors(G, mid) if mid in G else set()
    kind = 'konstruktor' if m['name'] == o else ('brak wołających' if not pred[mid] else 'wołający też nieosiągalni')
    hint = next((r for r in (e(c, m, o) for e in explainers) if r), None)
    roots = [x for x in a | {mid} if not pred[x] and x in M]
    rows.append(dict(m=f"{o}.{m['name']}", at=f"{m['file'].replace(P, '')}:{m['sl']}", uses=h, kind=kind, hint=hint, cls=None,
                     roots=sorted({L.short(c, x) for x in roots})[:6]))
json.dump(dict(users=len(users), reachable=len(users) - len(unreach), rows=rows), open(os.path.join(W, 'unreach.json'), 'w'), indent=1, ensure_ascii=False)
print(dict(collections.Counter(r['kind'] for r in rows)))
for r in rows: print(' ', r['kind'][:14].ljust(14), r['m'], r['at'], r['uses'], '| podpowiedź:', r['hint'], '| korzenie:', r['roots'])
print('Uzupełnij pole "cls" w unreach.json po sprawdzeniu w kodzie (test-only / brak wołających / refleksja / DZIURA → nowa reguła).')
