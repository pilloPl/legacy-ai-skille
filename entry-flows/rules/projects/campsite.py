"""Reguły projektowe campsite-power. Włączane przez config: "project_rules": ["projects/campsite.py"].

P-CS-1: usługi webowe `X extends AbstractWebService<B, F>` dostają beana B w konstruktorze (`super(b)`) i wołają go
przez `getBean().m(..)` (zwykle w lambdzie `invoke("m", () -> getBean().m(..))`) — codegraph nie zna typu wyniku
generycznego `getBean()`, więc endpoint nie łączy się z B.m.
"""
import re
import cg_lib as L

GETBEAN = re.compile(r'getBean\(\)\s*\.\s*(\w+)\s*\(')
BASE = re.compile(r'extends\s+(?:\w+\.)*AbstractWebService\s*<\s*(\w+)\s*,')


def declaration(c, t):
    """Nagłówek klasy z linii deklaracji: wspólny `header` z cg_lib kończy się na pierwszym `{`, a na usługach łącza
    słupków ten `{` stoi w adnotacji nad klasą (`@RequestMapping(... + "/{pedestalCode}")`)."""
    lines = c.src(t['file'])
    decl = re.compile(r'\b(class|interface|enum|record)\s+' + re.escape(t['name']) + r'\b')
    for i in range(t['sl'] - 1, min(t['sl'] + 15, len(lines))):
        if decl.search(lines[i]):
            out = []
            for l in lines[i:i + 5]:
                out.append(l)
                if '{' in l: break
            return ' '.join(out)
    return t.get('header', '')


def bean_lookup(c):
    k = 0
    for t in c.types:
        m = BASE.search(declaration(c, t))
        if not m: continue
        bt = L.resolve_type(c, m.group(1), t['file'])
        if not bt: continue
        for meth in c.methods_by_owner.get(t['id'], []):
            if meth['kind'] == 'init': continue
            lines = c.src(meth['file'])
            for i in range(meth['sl'] - 1, min(meth['el'], len(lines))):
                for g in GETBEAN.finditer(lines[i]):
                    for tgt in L.find_in_type(c, bt['id'], g.group(1)):
                        L.add(c, meth['id'], tgt['id'], 'projekt-getBean', i + 1, f"getBean().{g.group(1)} → {bt['name']} (AbstractWebService<{bt['name']}, …>)"); k += 1
    return dict(krawedzie=k)


def check_bean_lookup(c, u, v, d):
    line = c.src(c.METHODS[u]['file'])[d['line'] - 1] if d.get('line') else ''
    return None if ('getBean()' in line and c.METHODS[v]['name'] in line) else 'brak getBean().<metoda> w linii'


RULES = [dict(id='P-CS-1', title='AbstractWebService<B, F>: getBean().m() → B.m()', stage='post_edges', fn=bean_lookup,
              check=check_bean_lookup, edge_src=['projekt-getBean'])]
