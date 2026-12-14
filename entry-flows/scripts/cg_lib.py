"""Rdzeń: wczytanie grafu (graph.db w schemacie codegraph), model typów i metod, parsery (JVM/Java), rejestr reguł.

Reguły NIE są tutaj: ../rules/<tech>.py (lista RULES + DETECT + classify_entry). Opis technologii i strategii
jest w ../strategies/<tech>.md. Ten moduł daje regułom wspólny kontekst `ctx`.
"""
import sqlite3, re, json, os, collections, importlib.util
import networkx as nx

HERE = os.path.dirname(os.path.abspath(__file__))
RULES_DIR = os.path.join(os.path.dirname(HERE), 'rules')
STAGES = ['nodes', 'hierarchy', 'edge_filter', 'edges', 'post_edges']
GENERIC = {'getId', 'setId', 'toString', 'equals', 'hashCode', 'compareTo', 'clone', 'reset'}


class Ctx:
    """Wspólny stan grafu. Reguły czytają i zmieniają jego pola."""


def load_config(path):
    with open(path, encoding='utf-8') as stream:
        cfg = json.load(stream)
    cfg['repo'] = os.path.expanduser(cfg['repo'])
    cfg.setdefault('src_prefix', '')
    cfg.setdefault('test_markers', ['/test/'])
    cfg.setdefault('extensions', ['.java'])
    cfg.setdefault('technologies', 'auto')
    cfg.setdefault('project_rules', ['projects/campsite.py'])
    cfg.setdefault('entities', [])
    cfg.setdefault('tables', [])
    # jednostka wyniku: class (domyślnie) | file | package | module (katalog). Graf liczony na metodach, wynik rzutowany na jednostkę.
    cfg.setdefault('unit', 'class')
    # graph.db: codegraph's own index, or the fallback DB built in the same schema (see SKILL.md, Step 1)
    cfg['graph_db'] = os.path.expanduser(cfg.get('graph_db') or os.path.join(cfg['repo'], '.codegraph', 'codegraph.db'))
    cfg['workdir'] = os.path.expanduser(cfg.get('workdir') or os.path.dirname(os.path.abspath(path)))
    return cfg


# ---------------------------------------------------------------- reguły
def load_rule_modules(cfg, ctx):
    """Kolejność: codegraph → technologie (wg listy albo DETECT) → reguły projektowe."""
    avail = sorted(f[:-3] for f in os.listdir(RULES_DIR) if f.endswith('.py') and not f.startswith('_'))
    mods = {}
    for name in avail:
        spec = importlib.util.spec_from_file_location('rules_' + name, os.path.join(RULES_DIR, name + '.py'))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); mods[name] = m
    if cfg['technologies'] == 'auto':
        order = ['codegraph'] + [n for n in sorted(mods, key=lambda n: getattr(mods[n], 'ORDER', 50))
                                 if n != 'codegraph' and getattr(mods[n], 'DETECT', lambda c: False)(ctx)]
    else:
        order = ['codegraph'] + [t for t in cfg['technologies'] if t != 'codegraph']
    out = [(n, mods[n]) for n in order]
    for p in cfg['project_rules']:
        p = os.path.expanduser(p)
        if not os.path.isabs(p): p = os.path.join(RULES_DIR, p)
        spec = importlib.util.spec_from_file_location('rules_proj_' + os.path.basename(p)[:-3], p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        out.append(('projekt:' + os.path.basename(p)[:-3], m))
    return out


def load_named(cfg, names):
    """Ponowne wczytanie modułów reguł po nazwach zapisanych w graph.pkl (bez DETECT)."""
    out = []
    for n in names:
        if n.startswith('projekt:'):
            p = next((x for x in cfg['project_rules'] if os.path.basename(x)[:-3] == n[8:]), None)
            p = os.path.expanduser(p); p = p if os.path.isabs(p) else os.path.join(RULES_DIR, p)
        else:
            p = os.path.join(RULES_DIR, n + '.py')
        spec = importlib.util.spec_from_file_location('rules_' + n.replace(':', '_'), p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); out.append((n, m))
    return out


def light_ctx(cfg, g):
    """Kontekst dla kroków po zbudowaniu grafu (flows, verify, completeness) – z graph.pkl."""
    c = Ctx(); c.cfg = cfg; c.REPO = cfg['repo']; c.SRC = {}
    for k in ('G', 'METHODS', 'N', 'TYPES', 'ROUTE_HANDLER', 'DISPATCHER_IMPL', 'supers'):
        setattr(c, k, g[k])
    c.types = list(g['TYPES'].values())
    def src(fp):
        if fp not in c.SRC:
            try: c.SRC[fp] = open(os.path.join(c.REPO, fp), encoding='utf-8', errors='replace').read().split('\n')
            except Exception: c.SRC[fp] = []
        return c.SRC[fp]
    c.src = src
    c.FINFO = {}
    c.finfo = lambda fp: _finfo(c, fp)
    c.subs = collections.defaultdict(set)
    for s, ts in c.supers.items():
        for t in ts: c.subs[t].add(s)
    c.by_simple, c.by_fqn = collections.defaultdict(list), collections.defaultdict(list)
    for t in c.types:
        c.by_simple[t['name']].append(t); c.by_fqn[t['fqn']].append(t)
    c.methods_by_owner = collections.defaultdict(list)
    for m in c.METHODS.values():
        if m['owner']: c.methods_by_owner[m['owner']].append(m)
    c.rule_modules = load_named(cfg, g['stats']['reguly_zaladowane'])
    c.route_of = {}
    for rid, h in c.ROUTE_HANDLER.items(): c.route_of.setdefault(h, []).append(c.N[rid]['name'])
    return c


def _finfo(c, fp):
    if fp in c.FINFO: return c.FINFO[fp]
    text = '\n'.join(c.src(fp))
    m = re.search(r'^\s*package\s+([\w.]+)\s*;', text, re.M)
    imports, wild = set(), set()
    for im in re.finditer(r'^\s*import\s+(static\s+)?([\w.]+)(\.\*)?\s*;', text, re.M):
        if not im.group(1): (wild if im.group(3) else imports).add(im.group(2))
    c.FINFO[fp] = dict(pkg=m.group(1) if m else '', imports=imports, wild=wild, static=set(), imp_pkgs=set(), text=text)
    return c.FINFO[fp]


def rules_for(ctx, stage):
    for tech, mod in ctx.rule_modules:
        for r in getattr(mod, 'RULES', []):
            if r.get('stage') == stage:
                yield tech, r


def entry_classifiers(ctx):
    for tech, mod in ctx.rule_modules:
        f = getattr(mod, 'classify_entry', None)
        if f: yield tech, f


# ---------------------------------------------------------------- źródła
def build_ctx(cfg):
    c = Ctx()
    c.cfg = cfg
    c.REPO = cfg['repo']
    c.db = sqlite3.connect(cfg['graph_db'])
    c.stats = collections.OrderedDict()
    c.SRC, c.FINFO = {}, {}

    def is_prod(fp):
        return any(fp.endswith(e) for e in cfg['extensions']) and not any(t in ('/' + fp) for t in cfg['test_markers'])
    c.is_prod = is_prod

    def src(fp):
        if fp not in c.SRC:
            try:
                c.SRC[fp] = open(os.path.join(c.REPO, fp), encoding='utf-8', errors='replace').read().split('\n')
            except Exception:
                c.SRC[fp] = []
        return c.SRC[fp]
    c.src = src

    def finfo(fp):
        if fp in c.FINFO: return c.FINFO[fp]
        text = '\n'.join(src(fp))
        m = re.search(r'^\s*package\s+([\w.]+)\s*;', text, re.M)
        pkg = m.group(1) if m else ''
        imports, wild, static_cls = set(), set(), set()
        for im in re.finditer(r'^\s*import\s+(static\s+)?([\w.]+)(\.\*)?\s*;', text, re.M):
            st, name, star = im.group(1), im.group(2), im.group(3)
            if st: static_cls.add(name if star else name.rsplit('.', 1)[0])
            elif star: wild.add(name)
            else: imports.add(name)
        imp_pkgs = {i.rsplit('.', 1)[0] for i in imports} | wild | {s.rsplit('.', 1)[0] for s in static_cls}
        c.FINFO[fp] = dict(pkg=pkg, imports=imports, wild=wild, static=static_cls, imp_pkgs=imp_pkgs, text=text)
        return c.FINFO[fp]
    c.finfo = finfo

    c.N = {}
    for r in c.db.execute("select id,kind,name,qualified_name,file_path,start_line,end_line,signature,decorators from nodes "
                          "where kind in ('method','function','class','interface','enum','route','field','constant')"):
        try: dec = {d.lstrip('@').split('(')[0] for d in json.loads(r[8] or '[]') if isinstance(d, str)}
        except Exception: dec = set()
        c.N[r[0]] = dict(id=r[0], kind=r[1], name=r[2], qn=r[3], file=r[4], sl=r[5], el=r[6], sig=r[7] or '', dec=dec)
    c.all_files = {n['file'] for n in c.N.values()}
    c.stats['pliki_w_indeksie'] = len(c.all_files)
    c.stats['pliki_wykluczone_test_lub_inny_jezyk'] = len([f for f in c.all_files if not is_prod(f)])
    c.rule_modules = load_rule_modules(cfg, c)
    c.stats['reguly_zaladowane'] = [t for t, _ in c.rule_modules]

    for tech, r in rules_for(c, 'nodes'):
        r['fn'](c)

    c.types = [n for n in c.N.values() if n['kind'] in ('class', 'interface', 'enum', 'record') and is_prod(n['file'])]
    for t in c.types:
        t['pkg'] = finfo(t['file'])['pkg']; t['fqn'] = t['pkg'] + '.' + t['name']
    c.by_simple, c.by_fqn = collections.defaultdict(list), collections.defaultdict(list)
    for t in c.types:
        c.by_simple[t['name']].append(t); c.by_fqn[t['fqn']].append(t)
    c.types_by_file = collections.defaultdict(list)
    for t in c.types: c.types_by_file[t['file']].append(t)

    c.METHODS = {i: n for i, n in c.N.items() if n['kind'] in ('method', 'function') and is_prod(n['file'])}
    for n in c.METHODS.values():
        o = owner(c, n); n['owner'] = o['id'] if o else None
        n['pkg'] = finfo(n['file'])['pkg']; n['nparams'] = count_params(n['sig'])
    c.methods_by_owner = collections.defaultdict(list)
    for n in c.METHODS.values():
        if n['owner']: c.methods_by_owner[n['owner']].append(n)
    # adnotacje: kolumna decorators grafu (TS/Python, fallback) + linie deklaracji (Java nie zapisuje adnotacji w decorators)
    for n in c.METHODS.values(): n['anns'] = annotations_before(c, n['file'], n['sl'], n['name']) | n.get('dec', set())
    for t in c.types:
        t['anns'] = annotations_before(c, t['file'], t['sl'], t['name'])
        hdr = []
        for l in src(t['file'])[t['sl'] - 1: t['sl'] + 4]:
            hdr.append(l)
            if '{' in l: break
        t['header'] = ' '.join(hdr)
    c.methods_by_name = collections.defaultdict(list)
    for m in c.METHODS.values(): c.methods_by_name[m['name']].append(m)

    # hierarchia z codegraph; reguły etapu 'hierarchy' dokładają resztę
    c.supers = collections.defaultdict(set)
    for s, t, k in c.db.execute("select source,target,kind from edges where kind in ('extends','implements')"):
        if s in c.N and t in c.N and is_prod(c.N[s]['file']) and is_prod(c.N[t]['file']):
            c.supers[s].add(t)
    c.stats['dziedziczenie_z_codegraph'] = sum(len(v) for v in c.supers.values())
    for tech, r in rules_for(c, 'hierarchy'):
        r['fn'](c)
    c.subs = collections.defaultdict(set)
    for s, ts in c.supers.items():
        for t in ts: c.subs[t].add(s)

    c.G = nx.MultiDiGraph()
    for i in c.METHODS: c.G.add_node(i)
    c.ctors = collections.defaultdict(list)
    for n in c.METHODS.values():
        if n['owner'] and n['name'] == c.N[n['owner']]['name']: c.ctors[n['owner']].append(n['id'])
    return c


def add(c, s, t, src_, line=None, note=None):
    c.G.add_edge(s, t, src=src_, line=line, note=note)


def owner(c, n):
    best = None
    for t in c.types_by_file.get(n['file'], []):
        if t['sl'] <= n['sl'] and n['el'] <= t['el'] and t['id'] != n['id']:
            if best is None or (t['el'] - t['sl']) < (best['el'] - best['sl']): best = t
    return best


def count_params(s):
    inner = s[s.find('(') + 1: s.rfind(')')] if '(' in s else ''
    depth, cnt, has = 0, 0, False
    for ch in inner:
        if ch in '<([': depth += 1
        elif ch in '>)]': depth -= 1
        elif ch == ',' and depth == 0: cnt += 1
        if not ch.isspace(): has = True
    return (cnt + 1) if has else 0


def annotations_before(c, fp, sl, name=None, look=12):
    lines = c.src(fp); anns = []; i = sl - 1; j = i
    pat = re.compile(r'\b' + re.escape(name) + r'\s*[(<]') if name else None
    while j < len(lines) and j < i + 40:
        l = lines[j]
        if pat and pat.search(re.sub(r'"[^"]*"', '', l)) and not l.strip().startswith('@'):
            anns += re.findall(r'@(\w+)', l.split(name)[0]); break
        anns += re.findall(r'@(\w+)', l)
        if not pat and '{' in l: break
        j += 1
    k = i - 1
    while k >= 0 and k >= i - look:
        l = lines[k].strip()
        if l == '' or l.endswith(';') or l.endswith('}') or l.endswith('{'):
            if l.startswith('@') and not l.endswith(';'):
                anns += re.findall(r'@(\w+)', l); k -= 1; continue
            break
        anns += re.findall(r'@(\w+)', l); k -= 1
    return set(anns)


def init_targets(c, cls_id):
    if c.ctors.get(cls_id): return c.ctors[cls_id]
    syn = 'init:' + cls_id
    if syn not in c.METHODS:
        k = c.N[cls_id]
        c.METHODS[syn] = dict(id=syn, kind='init', name='<init>', qn=k['qn'] + '.<init>', file=k['file'], sl=k['sl'], el=k['sl'],
                              sig='', owner=cls_id, pkg=c.finfo(k['file'])['pkg'], nparams=0, anns=set())
        c.methods_by_owner[cls_id].append(c.METHODS[syn]); c.G.add_node(syn)
    return [syn]


def synthetic_method(c, owner_id, name, note):
    """Metoda, której nie ma w źródłach (np. odziedziczona z biblioteki). Id: syn:<owner>:<name>."""
    sid = f'syn:{owner_id}:{name}'
    if sid not in c.METHODS:
        t = c.N[owner_id]
        c.METHODS[sid] = dict(id=sid, kind='method', name=name, qn=t['qn'] + '.' + name + f' ({note})', file=t['file'], sl=t['sl'], el=t['sl'],
                              sig=name + '(...)', owner=owner_id, pkg=t.get('pkg', ''), nparams=1, anns=set(), synthetic=note)
        c.methods_by_owner[owner_id].append(c.METHODS[sid]); c.G.add_node(sid)
    return sid


def all_subs(c, t):
    seen, st = set(), [t]
    while st:
        x = st.pop()
        for y in c.subs.get(x, ()):
            if y not in seen: seen.add(y); st.append(y)
    return seen


def all_supers(c, t):
    seen, st = set(), [t]
    while st:
        x = st.pop()
        for y in c.supers.get(x, ()):
            if y not in seen: seen.add(y); st.append(y)
    return seen


# ---------------------------------------------------------------- parsery Java (używane przez reguły)
def split_top(s_, opens='<([{', closes='>)]}'):
    out, depth, cur = [], 0, ''
    for ch in s_:
        if ch in opens: depth += 1
        elif ch in closes: depth -= 1
        if ch == ',' and depth == 0: out.append(cur); cur = ''
        else: cur += ch
    if cur.strip(): out.append(cur)
    return [x.strip() for x in out]


def resolve_type(c, name, fp):
    """Prosta lub kwalifikowana nazwa typu → typ z indeksu, wg importów/pakietu. Bez zgadywania po samej nazwie."""
    if not name: return None
    name = re.sub(r'<.*', '', name).strip()
    fi = c.finfo(fp)
    if '.' in name:
        if name in c.by_fqn: return c.by_fqn[name][0]
        first, rest = name.split('.', 1)
        if first[:1].isupper():
            for imp in fi['imports']:
                if imp.endswith('.' + first):
                    cand = imp.rsplit('.', 1)[0] + '.' + rest.split('.')[-1]
                    if cand in c.by_fqn: return c.by_fqn[cand][0]
            cand = fi['pkg'] + '.' + rest.split('.')[-1]
            if cand in c.by_fqn and any(x['file'].endswith('/' + first + '.java') for x in c.by_fqn[cand]):
                return c.by_fqn[cand][0]
        return None
    for imp in fi['imports']:
        if imp.endswith('.' + name):
            return c.by_fqn[imp][0] if imp in c.by_fqn else None
    cand = fi['pkg'] + '.' + name
    if cand in c.by_fqn: return c.by_fqn[cand][0]
    for w in fi['wild']:
        if w + '.' + name in c.by_fqn: return c.by_fqn[w + '.' + name][0]
    return None


def param_types(m):
    s_ = m['sig']; inner = s_[s_.find('(') + 1: s_.rfind(')')] if '(' in s_ else ''
    res = []
    for p_ in split_top(inner):
        p_ = re.sub(r'@\w+(\([^)]*\))?', '', p_).replace('final ', '').strip()
        toks = p_.split()
        t_ = toks[-2] if len(toks) >= 2 else (toks[0] if toks else '?')
        res.append(re.sub(r'<.*', '', t_).replace('...', '').split('.')[-1])
    return res


def ret_type(m):
    s_ = m['sig']; head = s_[:s_.find('(')] if '(' in s_ else s_
    toks = re.sub(r'<[^()]*>', '', head).split()
    if len(toks) > 1 and toks[-1] == m.get('name'): toks = toks[:-1]   # sygnatura bywa "Typ nazwa(...)", bywa "Typ (...)"
    return toks[-1].split('.')[-1] if toks else None


def var_type(c, caller, ident, upto_idx):
    """Zadeklarowany typ zmiennej/pola/parametru (prosta nazwa) – najpierw w metodzie wstecz, potem w pliku."""
    lines_ = c.src(caller['file'])
    for k in range(min(upto_idx, len(lines_) - 1), caller['sl'] - 2, -1):
        mm_ = re.search(r'\b([A-Z]\w*)(?:<[^;=()]*>)?\s+' + re.escape(ident) + r'\b\s*(?:[=;,)]|:)', lines_[k])
        if mm_: return mm_.group(1)
    mm_ = re.search(r'\b([A-Z]\w*)(?:<[^;=()]*>)?\s+' + re.escape(ident) + r'\s*[;=]', '\n'.join(lines_))
    return mm_.group(1) if mm_ else None


def decl_type_full(c, caller, ident, upto_idx):
    lines_ = c.src(caller['file'])
    pat = re.compile(r'\b([A-Z][\w.]*)(<[^;=()]*>)?\s+' + re.escape(ident) + r'\b\s*(?:[=;,)]|:)')
    for k in range(min(upto_idx, len(lines_) - 1), caller['sl'] - 2, -1):
        mm_ = pat.search(lines_[k])
        if mm_: return mm_.group(1).split('.')[-1], (mm_.group(2) or '')
    mm_ = re.search(r'\b([A-Z][\w.]*)(<[^()]*>)?\s+' + re.escape(ident) + r'\b', caller['sig'])
    if mm_: return mm_.group(1).split('.')[-1], (mm_.group(2) or '')
    mm_ = re.search(r'\b([A-Z][\w.]*)(<[^;=()]*>)?\s+' + re.escape(ident) + r'\s*[;=]', '\n'.join(lines_))
    if mm_: return mm_.group(1).split('.')[-1], (mm_.group(2) or '')
    return None, ''


def find_in_type(c, cls_id, name, real_only=False):
    for c_ in [cls_id] + sorted(all_supers(c, cls_id)):
        r_ = [m_ for m_ in c.methods_by_owner.get(c_, []) if m_['name'] == name and not (real_only and m_.get('synthetic'))]
        if r_: return r_
    return []


def unit_of(c, mid):
    """Jednostka wyniku dla metody: klasa właściciela, plik, pakiet albo katalog (cfg['unit'])."""
    m = c.METHODS.get(mid) or c.N.get(mid)
    if not m: return None
    u = c.cfg.get('unit', 'class')
    if u == 'class' and m.get('owner') in c.N: return c.N[m['owner']]['qn'] if c.N[m['owner']]['qn'] else c.N[m['owner']]['name']
    if u in ('class', 'file'): return m['file']
    if u == 'package': return m.get('pkg') or os.path.dirname(m['file'])
    if u == 'module': return os.path.dirname(m['file'])
    return m['file']


def unit_label(c, unit):
    return unit.split('::')[-1] if '::' in unit else unit


def short(c, mid):
    m = c.METHODS[mid]; o = c.N[m['owner']]['name'] if m['owner'] in c.N else '?'
    return f"{o}.{m['name']}"


# ---------------------------------------------------------------- dispatch: zgodność nadpisań i klasy powstające w produkcji
# Adnotacje, przy których klasę tworzy kontener/ORM/serializator, a nie `new` w kodzie.
LIVE_ANNS = {'Component', 'Service', 'Repository', 'Controller', 'RestController', 'Configuration', 'Endpoint', 'WebService',
             'Entity', 'Embeddable', 'MappedSuperclass', 'JsonCreator', 'JsonTypeInfo', 'JsonSubTypes', 'ConfigurationProperties',
             'Named', 'Singleton', 'Stateless', 'Stateful', 'MessageDriven', 'ControllerAdvice', 'RestControllerAdvice', 'Aspect',
             'SpringBootApplication', 'Mapper', 'Converter'}


_LEX = re.compile(r'""".*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*', re.S)


def _no_comments(text):
    """Usuwa komentarze i treść literałów (w jednym przebiegu, żeby "application/*" nie otwierał komentarza)."""
    def rep(m_):
        t_ = m_.group(0)
        return '""' + '\n' * t_.count('\n') if t_[0] in '"\'' else '\n' * t_.count('\n')
    return _LEX.sub(rep, text)


def _type_params(c, tid):
    t = c.N.get(tid) or {}
    mm = re.search(r'\b' + re.escape(t.get('name', '?')) + r'\s*<([^{]*?)>\s*(extends|implements|\{|\()', t.get('header', ''))
    return {p.split()[0] for p in split_top(mm.group(1))} if mm else set()


def same_params(c, base, over):
    """Nadpisanie ma te same typy parametrów po wymazaniu; zmienna typu bazowego pasuje do dowolnego typu."""
    if base.get('synthetic') or over.get('synthetic') or not base.get('sig') or not over.get('sig'): return base['nparams'] == over['nparams']
    if base['nparams'] != over['nparams']: return False
    tps = _type_params(c, base.get('owner'))
    for pb, po in zip(param_types(base), param_types(over)):
        if pb == po or pb in tps or re.fullmatch(r'[A-Z]\d?', pb): continue
        return False
    return True


def is_static(c, m):
    lines_ = c.src(m['file']); out = []; found = False
    for l in lines_[m['sl'] - 1: m['sl'] + 12]:
        l = re.sub(r'//.*', '', l); out.append(l)
        if re.search(r'\b' + re.escape(m['name']) + r'\s*\(', l): found = True; break
    if not found and m['name'] == 'builder': return True   # Lombok @Builder/@SuperBuilder: wygenerowane builder() jest statyczne
    return found and re.search(r'\bstatic\b', ' '.join(out)) is not None


def never_constructed(c, tid):
    """Klasa konkretna, której produkcja nigdy nie tworzy: bez żywej adnotacji kontenera/ORM, nazwa nieużywana w innych
    plikach produkcyjnych i bez `new X(` / `X::new` we własnym pliku (komentarze pominięte). Np. implementacje in-memory
    budowane tylko w testach."""
    if not hasattr(c, '_never'):
        c._never, c._tok_files, c._clean = {}, collections.defaultdict(set), {}
        for fp in {t['file'] for t in c.types}:
            txt = _no_comments('\n'.join(c.src(fp))); c._clean[fp] = txt
            for tok in set(re.findall(r'\b[A-Z]\w*', txt)): c._tok_files[tok].add(fp)
    if tid in c._never: return c._never[tid]
    t = c.N.get(tid); res = False
    spring_fragment = t and t['name'].endswith('Impl') and t['name'][:-4] in c.by_simple   # Spring Data: fragment XImpl dla interfejsu X
    if t and t['kind'] in ('class', 'record') and not t['name'].startswith('<') and not spring_fragment \
            and not re.search(r'\babstract\b', t.get('header', '')):
        lines_ = _no_comments('\n'.join(c.src(t['file']))).split('\n')
        anns = set()
        for l in lines_[max(0, t['sl'] - 16): t['sl'] + 4]:
            anns |= set(re.findall(r'@(\w+)', l))
            if re.search(r'\b(class|record)\s+' + re.escape(t['name']) + r'\b', l): break
        own = c._clean.get(t['file'], '')
        pkg = t.get('pkg') or c.finfo(t['file'])['pkg']; fqn = pkg + '.' + t['name']
        outer = {pkg + '.' + x['name'] for x in c.types_by_file.get(t['file'], [])}   # import klasy zewnętrznej daje dostęp do zagnieżdżonej
        def sees(fp):   # plik może odwołać się do tej klasy: ten sam pakiet, import, import pakietu.*, albo nazwa kwalifikowana
            fi = c.finfo(fp)
            return fi['pkg'] == pkg or bool(fi['imports'] & outer) or pkg in fi['wild'] or fqn in c._clean.get(fp, '')
        used_elsewhere = any(sees(fp) for fp in c._tok_files.get(t['name'], set()) - {t['file']})
        built_here = re.search(r'new\s+' + re.escape(t['name']) + r'\s*[(<]|\b' + re.escape(t['name']) + r'::new\b', own)
        res = not (anns & LIVE_ANNS) and not used_elsewhere and not built_here
    c._never[tid] = res
    return res


def dispatch_ok(c, base, over):
    """None gdy base → over może być wywołaniem dynamicznym w produkcji; inaczej powód odrzucenia."""
    if not same_params(c, base, over): return 'inne typy parametrów (przeciążenie, nie nadpisanie)'
    if base.get('sig') and not base.get('synthetic') and is_static(c, base): return 'metoda statyczna – brak dispatchu'
    if over.get('owner') and never_constructed(c, over['owner']): return 'klasa nigdy nie tworzona w produkcji'
    return None


def call_args(c, caller, line, name, span=8):
    """Listy argumentów wywołań `.name(` / `name(` w instrukcji od linii `line` (pusta lista, gdy nie znaleziono)."""
    text = '\n'.join(c.src(caller['file'])[line - 1: line - 1 + span])
    out = []
    for mm in re.finditer(r'\b' + re.escape(name) + r'\s*\(', text):
        i0 = mm.end(); depth = 1; j = i0
        while j < len(text) and depth:
            if text[j] == '(': depth += 1
            elif text[j] == ')': depth -= 1
            j += 1
        if depth == 0: out.append(split_top(text[i0: j - 1]))
    return out


def call_arities(c, caller, line, name, span=8):
    return {len(a) for a in call_args(c, caller, line, name, span)}


def arity_fits(m, n):
    return m['nparams'] == n or ('...' in (m.get('sig') or '') and n >= m['nparams'] - 1)
