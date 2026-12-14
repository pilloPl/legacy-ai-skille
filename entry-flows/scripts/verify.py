"""Krok 4.1 i 4.3 – ścieżki świadków i próbka krawędzi sprawdzane w źródle.

Użycie: python verify.py <config.json> [--sample 100]
Dla krawędzi z regułą: jej `check` z pliku reguł (dopasowanie po `edge_src`). Dla wszystkich krawędzi z linią: nazwa celu
w linii wywołania ORAZ reguły z `check_all` (np. CG-4: typ odbiorcy należy do rodziny właściciela celu).
Wynik: workdir/verify.json.
"""
import sys, os, re, json, pickle, random, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

cfg = L.load_config(sys.argv[1]); W = cfg['workdir']
NS = int(sys.argv[sys.argv.index('--sample') + 1]) if '--sample' in sys.argv else 100
g = pickle.load(open(os.path.join(W, 'graph.pkl'), 'rb')); f = pickle.load(open(os.path.join(W, 'flows.pkl'), 'rb'))
c = L.light_ctx(cfg, g); G, M, T = c.G, c.METHODS, c.TYPES
by_src, check_all = {}, []
for tech, mod in c.rule_modules:
    for r in getattr(mod, 'RULES', []):
        for s in r.get('edge_src', []): by_src[s] = (r['id'], r['check'])
        if r.get('check_all'): check_all.append((r['id'], r['check']))

def check(u, v, d):
    s = d['src']
    if s == 'route':
        r = c.N[u]; mv = M[v]
        ok = mv['file'] == r['file'] and mv['sl'] <= r['sl'] <= mv['el']
        return ok, 'mapowanie route w zakresie handlera' if ok else 'route poza handlerem'
    if s in by_src:   # krawędź dodana regułą: rozstrzyga `check` tej reguły
        rid, fn = by_src[s]; err = fn(c, u, v, d)
        return (False, f'{rid}: {err}') if err else (True, f'{rid}: ok')
    mu, mv = M[u], M[v]
    name = T[mv['owner']]['name'] if mv['kind'] == 'init' and mv['owner'] in T else mv['name']
    if not d.get('line'):
        body = '\n'.join(c.src(mu['file'])[mu['sl'] - 1: mu['el']])
        ok = re.search(r'\b' + re.escape(name) + r'\b', body) is not None
        return ok, 'nazwa celu w ciele metody' if ok else 'BRAK nazwy celu w ciele metody'
    src_ = c.src(mu['file']); end = d['line'] + 7   # co najmniej 8 linii; długie łańcuchy do końca instrukcji (≤ 60)
    for k in range(d['line'] - 1, min(len(src_), d['line'] + 59)):
        if re.search(r';\s*(//.*)?$|\{\s*$', src_[k]): end = max(end, k + 1); break
    window = ' '.join(src_[d['line'] - 1: end])
    ok = re.search(r'\b' + re.escape(name) + r'\b', window) is not None
    if not ok and mv['owner'] in T and mv['name'] == T[mv['owner']]['name']:
        ok = re.search(r'new\s+' + re.escape(name), window) is not None
    in_range = mu['sl'] <= d['line'] <= mu['el'] or mu['kind'] == 'init'
    if not in_range and mu.get('owner') in c.N and mu['name'] == c.N[mu['owner']]['name']:
        o = c.N[mu['owner']]   # build_graph przypisuje wywołania z inicjalizatorów pól konstruktorom klasy
        in_range = o['file'] == mu['file'] and o['sl'] <= d['line'] <= o['el']
    if ok and in_range and u in M and v in M:
        for rid, fn in check_all:
            err = fn(c, u, v, d)
            if err: return False, f'{rid}: {err}'
    return ok and in_range, ('wywołanie w linii' if ok else 'BRAK nazwy celu przy linii') + ('' if in_range else ' / linia poza metodą źródłową')

bad, total = [], 0
for fl in f['flows']:
    p = fl['path_ids']
    for a, b in zip(p, p[1:]):
        d = sorted(G.get_edge_data(a, b).values(), key=lambda x: x.get('line') is None)[0]
        ok, why = check(a, b, d); total += 1
        if not ok: bad.append((fl['entry_name'], L.short(c, a) if a in M else a, L.short(c, b), d['src'], d.get('line'), why))
print('4.1 kroki ścieżek świadków:', total, 'błędne:', len(bad))
for b in bad[:30]: print('  ', b)

random.seed(7)
by = collections.defaultdict(list)
for u, v, k, d in G.edges(keys=True, data=True): by[d['src']].append((u, v, d))
E = G.number_of_edges()
sample = []
for s, l in by.items(): sample += random.sample(l, min(max(3, round(NS * len(l) / E)), len(l)))
res = collections.Counter(); bads = []; noise = collections.Counter()
for u, v, d in sample:
    ok, why = check(u, v, d); res[(d['src'], ok)] += 1
    fu = M[u]['file'] if u in M else c.N[u]['file']
    if not c.cfg.get('_skip_noise') and any(t in ('/' + fu) for t in cfg['test_markers']): noise['test'] += 1
    if not ok: bads.append((d['src'], L.short(c, u) if u in M else u, L.short(c, v), d.get('line'), why))
print('4.3 próbka:', len(sample), {f'{k[0]}|{"ok" if k[1] else "BŁĄD"}': v for k, v in sorted(res.items())})
print('   szum (test):', dict(noise))
for b in bads: print('  ', b)
json.dump(dict(witness_total=total, witness_bad=bad, sample=len(sample), sample_res={f'{k[0]}|{k[1]}': v for k, v in res.items()}, sample_bad=bads),
          open(os.path.join(W, 'verify.json'), 'w'), ensure_ascii=False, indent=1)
