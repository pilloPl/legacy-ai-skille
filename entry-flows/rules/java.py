"""Reguły dla konstrukcji języka Java, których codegraph nie rozwiązuje. Opis: java.md."""
import re, os, collections
import cg_lib as L

ORDER = 10
def DETECT(c): return any(f.endswith('.java') for f in c.all_files)


# J-1 ---------------------------------------------------------------- rekordy jako typy
def _literal_end(text, k):
    """Indeks za literałem zaczynającym się w k (\" \"\"\"\"\" lub ')."""
    q = '"""' if text.startswith('"""', k) else text[k]
    k += len(q)
    while k < len(text):
        if text[k] == '\\': k += 2; continue
        if text.startswith(q, k): return k + len(q)
        k += 1
    return k


def _find_outside_literals(text, ch, k):
    while k < len(text):
        if text[k] in '"\'': k = _literal_end(text, k); continue
        if text.startswith('//', k): k = text.find('\n', k); k = len(text) if k < 0 else k; continue
        if text.startswith('/*', k): k = text.find('*/', k); k = len(text) if k < 0 else k + 2; continue
        if text[k] == ch: return k
        k += 1
    return -1


def _skip_balanced(text, i, op, cl):
    """Dla text[i] == op zwraca indeks pasującego cl (pomijając literały i komentarze); -1 gdy brak."""
    depth, k = 0, i
    while 0 <= k < len(text):
        if text[k] in '"\'': k = _literal_end(text, k); continue
        if text.startswith('//', k): k = text.find('\n', k); k = len(text) if k < 0 else k; continue
        if text.startswith('/*', k): k = text.find('*/', k); k = len(text) if k < 0 else k + 2; continue
        if text[k] == op: depth += 1
        elif text[k] == cl:
            depth -= 1
            if depth == 0: return k
        k += 1
    return -1

def records(c):
    n = 0
    c.record_components = set(); c.record_accessor_type = {}
    for fp in {x['file'] for x in c.N.values() if x['file'].endswith('.java') and c.is_prod(x['file'])}:
        text = '\n'.join(c.src(fp))
        for mm in re.finditer(r'^[ \t]*(?:@\w+(?:\([^)]*\))?\s*)*(?:(?:public|private|protected|static|final|sealed)\s+)*record\s+(\w+)\s*(?:<[^>]*>)?\s*\(', text, re.M):
            sl = text[:mm.start(1)].count('\n') + 1
            # komponenty rekordu i ciało: nawiasy liczone poza literałami (np. @Pattern(regexp = "\\d{3,4}"))
            j = _skip_balanced(text, mm.end() - 1, '(', ')')
            i = _find_outside_literals(text, '{', j + 1) if j >= 0 else -1
            j = _skip_balanced(text, i, '{', '}') if i >= 0 else -1
            if j < 0: continue
            el = text[:j].count('\n') + 1
            rid = f'record:{fp}:{sl}'
            c.N[rid] = dict(id=rid, kind='record', name=mm.group(1), qn=fp + '::' + mm.group(1), file=fp, sl=sl, el=el, sig='')
            comps = text[mm.end(): _skip_balanced(text, mm.end() - 1, '(', ')')]
            for comp in L.split_top(re.sub(r'@\w+(\([^)]*\))?', '', comps)):   # niejawne akcesory komponentów
                toks = comp.split()
                if toks:
                    c.record_components.add(toks[-1])
                    if len(toks) >= 2: c.record_accessor_type[(mm.group(1), toks[-1])] = re.sub(r'<.*', '', toks[-2]).split('.')[-1]
            n += 1
    c.stats['J-1 rekordy odzyskane jako typy'] = n

def record_implements(c):
    n = 0
    for t in c.types:
        if t['kind'] != 'record': continue
        hdr = re.sub(r'\([^{]*?\)\s*(?=implements|\{)', ' ', t['header'], count=1)
        mm = re.search(r'implements\s+([^{]+)', hdr)
        if not mm: continue
        for nm in L.split_top(mm.group(1), '<', '>'):
            tt = L.resolve_type(c, nm, t['file'])
            if tt and tt['id'] not in c.supers[t['id']]:
                c.supers[t['id']].add(tt['id']); n += 1
    c.stats['J-1 implements rekordów'] = n


# J-2 ---------------------------------------------------------------- przeciążenia
def _arg_type(c, expr, caller, li):
    e = expr.strip()
    if not e: return None
    if e.startswith('new '):
        mm = re.match(r'new\s+([\w.]+)', e); return mm.group(1).split('.')[-1] if mm else None
    if e.startswith('"'): return 'String'
    if re.fullmatch(r'-?\d+[lL]?', e): return 'int'
    if e == 'null': return None
    if re.fullmatch(r'(this\.)?\w+', e): return L.var_type(c, caller, e.replace('this.', ''), li)
    mm = re.fullmatch(r'(?:this\.)?([a-z_]\w*)\s*\.\s*(\w+)\s*\((.*)\)', e, re.S)
    if mm and '.' not in mm.group(3).replace('...', ''):
        vt = L.var_type(c, caller, mm.group(1), li)
        t_ = L.resolve_type(c, vt, caller['file']) if vt else None
        rts = {L.ret_type(x) for x in L.find_in_type(c, t_['id'], mm.group(2))} if t_ else set()
        if not rts and t_ and mm.group(3).strip() == '':   # niejawny akcesor rekordu
            rt_ = getattr(c, 'record_accessor_type', {}).get((t_['name'], mm.group(2)))
            if rt_: return rt_
        if len(rts) == 1: return rts.pop()
    mm = re.search(r'(\w+)\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*$', e)
    if mm:
        cands = c.methods_by_name.get(mm.group(1), [])
        same = [x for x in cands if x['file'] == caller['file']] or cands
        rts = {L.ret_type(x) for x in same if L.ret_type(x)}
        if len(rts) == 1: return rts.pop()
    return None

def _compatible(c, at, pt):
    if at is None or pt in ('Object', 'T', 'E', 'R', 'S') or at == pt: return True
    for t_ in c.by_simple.get(at, []):
        if any(c.N[x]['name'] == pt for x in L.all_supers(c, t_['id']) if x in c.N): return True
    return at in ('int', 'long') and pt in ('int', 'long', 'Integer', 'Long')

def overloads(c):
    ovl = collections.defaultdict(list)
    for m in c.METHODS.values():
        if m['owner'] and m['kind'] != 'init' and m['name'] != c.N[m['owner']]['name']:
            ovl[(m['owner'], m['name'])].append(m)
    ovl = {k: v for k, v in ovl.items() if len(v) > 1}
    fixed = amb = kept = 0
    for u, v, k, dd in list(c.G.edges(keys=True, data=True)):
        if dd['src'] != 'codegraph' or not dd.get('line'): continue
        tv = c.METHODS.get(v)
        if not tv or tv['kind'] == 'init' or (tv['owner'], tv['name']) not in ovl: continue
        caller = c.METHODS[u]
        if caller['kind'] == 'init': continue
        lines_ = c.src(caller['file']); li = dd['line'] - 1
        text = ' '.join(lines_[li: li + 8])
        cands = ovl[(tv['owner'], tv['name'])]; chosen = None
        for mm in re.finditer(r'\b' + re.escape(tv['name']) + r'\s*\(', text):
            i0 = mm.end(); depth = 1; j = i0
            while j < len(text) and depth:
                if text[j] == '(': depth += 1
                elif text[j] == ')': depth -= 1
                j += 1
            args = L.split_top(text[i0: j - 1])
            c1 = [x for x in cands if x['nparams'] == len(args)]
            if not c1: continue
            if len(c1) > 1:
                ats = [_arg_type(c, a, caller, li) for a in args]
                c2 = [x for x in c1 if all(_compatible(c, a, p) for a, p in zip(ats, L.param_types(x)))]
                exact = [x for x in c2 if all(a is not None and a == p for a, p in zip(ats, L.param_types(x)))]
                c1 = exact or c2 or c1
            chosen = c1; break
        if not chosen: kept += 1; continue
        if len(chosen) > 1: amb += 1; continue   # typy argumentów nie wskazują jednego przeciążenia: zostaje krawędź indeksu (recenzja: rozgałęzienie było w większości błędne)
        ids = {x['id'] for x in chosen}
        if ids == {v}: continue
        c.G.remove_edge(u, v, k)
        for x in chosen:
            L.add(c, u, x['id'], 'java-przeciazenia', dd['line'], 'codegraph: ' + tv['sig'][:60] + ' -> ' + x['sig'][:60])
        fixed += 1
    return dict(poprawione=fixed, niejednoznaczne_pozostawione=amb, nierozpoznane=kept)


def _visible_unique(c, caller, m, line, name):
    """Jedyna metoda projektu o tej nazwie może być celem `x.name(..)` tylko, gdy liczba argumentów pasuje, metoda nie jest
    prywatna w innym pliku, a jej klasa jest widoczna z pliku wołającego (ten sam pakiet albo import). Inaczej to zwykle metoda
    JDK/biblioteki o tej samej nazwie (Map.Entry.getKey, Enum.name, FieldError.getField)."""
    calls = L.call_args(c, caller, line, name)
    if calls and not any(L.arity_fits(m, len(a)) for a in calls): return False
    decl = ' '.join(c.src(m['file'])[m['sl'] - 1: m['sl'] + 3])
    if m['file'] != caller['file'] and re.search(r'\bprivate\b', decl.split(name)[0]): return False
    if m['file'] == caller['file'] or not m.get('owner') or m['owner'] not in c.N: return True
    o = c.N[m['owner']]; fi = c.finfo(caller['file']); pkg = c.finfo(o['file'])['pkg']
    outer = {pkg + '.' + x['name'] for x in c.types_by_file.get(o['file'], [])} if hasattr(c, 'types_by_file') else {pkg + '.' + o['name']}
    return fi['pkg'] == pkg or bool(fi['imports'] & outer) or pkg in fi['wild']


# J-3 ---------------------------------------------------------------- referencje do metod
def method_refs(c):
    n = amb = 0
    for caller in list(c.METHODS.values()):
        if caller['kind'] == 'init': continue
        lines_ = c.src(caller['file'])
        for li in range(caller['sl'] - 1, min(caller['el'], len(lines_))):
            for mm in re.finditer(r'\b(this|super|[A-Za-z_]\w*)::(new|\w+)', re.sub(r'"[^"]*"', '', lines_[li])):
                q, name = mm.group(1), mm.group(2)
                if q in ('this', 'super'): cls = caller['owner']
                elif q[0].isupper():
                    t_ = L.resolve_type(c, q, caller['file']); cls = t_['id'] if t_ else None
                else:
                    tn = L.var_type(c, caller, q, li); t_ = L.resolve_type(c, tn, caller['file']) if tn else None; cls = t_['id'] if t_ else None
                if not cls: continue
                if name == 'new': tg = L.init_targets(c, cls)
                else:
                    tg = []
                    for c_ in [cls] + sorted(L.all_supers(c, cls)) + sorted(L.all_subs(c, cls)):
                        tg += [m['id'] for m in c.methods_by_owner.get(c_, []) if m['name'] == name]
                        if tg: break
                if len(tg) > 1 and name != 'new':
                    ctx_ = caller['sig'] + ' ' + lines_[li]
                    sel = [t for t in tg if c.METHODS[t]['nparams'] >= 1 and any(re.search(r'\b' + re.escape(pt) + r'\b', ctx_)
                           for pt in L.param_types(c.METHODS[t]) if pt[:1].isupper() and pt not in ('String', 'Object'))]
                    if len(sel) != 1: amb += 1; continue
                    tg = sel
                for t in tg:
                    if t != caller['id']: L.add(c, caller['id'], t, 'java-referencja-metody', li + 1, f'{q}::{name}'); n += 1
    return dict(krawedzie=n, pominiete_niejednoznaczne=amb)


# J-4 ---------------------------------------------------------------- łańcuchy z unresolved_refs (+ parametr lambdy, unikalna nazwa)
COLL = ('List', 'Set', 'Collection', 'Iterable', 'Stream', 'ArrayList', 'HashSet', 'LinkedList', 'Queue', 'Deque', 'Optional', 'Option')
def _split_chain(s_):
    out, depth, cur = [], 0, ''
    for ch in s_:
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        if ch == '.' and depth == 0: out.append(cur); cur = ''
        else: cur += ch
    out.append(cur); return out

def _lambda_param_type(c, caller, ident, li):
    lines_ = c.src(caller['file'])
    ctx_ = ' '.join(lines_[max(caller['sl'] - 1, li - 6): li + 1])
    mm = re.search(r'(\w+)\s*\.\s*(?:stream\(\)\s*\.\s*)?(?:(?:filter|map|sorted|distinct|peek)\([^;]*?\)\s*\.\s*)*(?:map|forEach|filter|flatMap|anyMatch|allMatch|noneMatch|peek|mapToObj|collect)\(\s*\(?\s*(?:[A-Z]\w*\s+)?' + re.escape(ident) + r'\s*\)?\s*->', ctx_)
    if not mm: return None
    t_, gen = L.decl_type_full(c, caller, mm.group(1), li)
    if t_ in COLL and gen:
        inner = gen.strip()[1:-1].strip()
        if ',' not in inner: return inner.split('<')[0].split('.')[-1].replace('?', '').replace('extends', '').strip()
    return None

def unresolved_chains(c):
    rows = list(c.db.execute("select from_node_id, reference_name, line from unresolved_refs where reference_kind='calls'"))
    rows += [(d['frm'], d['ref'], d['line']) for d in c.dropped.get('CG-2', []) if d.get('ref') and '.' in d['ref'] and d.get('line')]
    by_simple_name = collections.defaultdict(list)
    for m in c.METHODS.values():
        if m['kind'] != 'init' and m['name'] not in L.GENERIC and not m.get('synthetic'): by_simple_name[m['name']].append(m)
    fixed = seen = uniq = 0
    for frm, rname, line in rows:
        if frm not in c.METHODS: continue
        caller = c.METHODS[frm]
        if caller['kind'] == 'init' or not c.is_prod(caller['file']): continue
        parts = _split_chain(re.sub(r'\s+', '', rname))
        if len(parts) < 2: continue
        seen += 1; head = parts[0]; li = line - 1; cur = None
        if head == 'this': cur = caller['owner']
        elif re.fullmatch(r'[A-Z]\w*', head):
            t_ = L.resolve_type(c, head, caller['file'])
            if t_: cur = t_['id']
            else:
                tn, _ = L.decl_type_full(c, caller, head, li); t_ = L.resolve_type(c, tn, caller['file']) if tn else None; cur = t_['id'] if t_ else None
        elif re.fullmatch(r'[a-z_]\w*', head):
            tn, _ = L.decl_type_full(c, caller, head, li)
            if not tn: tn = _lambda_param_type(c, caller, head, li)
            t_ = L.resolve_type(c, tn, caller['file']) if tn else None
            cur = t_['id'] if t_ else None
            if not cur and not tn and len(parts) == 2:
                nm0 = parts[1].split('(')[0]
                cands = by_simple_name.get(nm0, [])
                ctx_ = ' '.join(c.src(caller['file'])[max(0, li - 6): li + 1])
                if len(cands) == 1 and nm0 not in getattr(c, 'record_components', ()) and _visible_unique(c, caller, cands[0], line, nm0) and re.search(r'\b' + re.escape(head) + r'\s*\)?\s*->', ctx_):
                    L.add(c, frm, cands[0]['id'], 'java-unikalna-nazwa', line, rname.replace('\n', ' ')[:80]); uniq += 1
                continue
        elif re.fullmatch(r'[a-z_]\w*\(.*\)', head):
            ms = L.find_in_type(c, caller['owner'], head.split('(')[0]) if caller['owner'] else []
            rts = {L.ret_type(m) for m in ms}
            t_ = L.resolve_type(c, rts.pop(), caller['file']) if len(rts) == 1 else None
            cur = t_['id'] if t_ else None
        elif re.fullmatch(r'new[A-Z]\w*\(.*\)', head):
            t_ = L.resolve_type(c, re.match(r'new([A-Z]\w*)', head).group(1), caller['file']); cur = t_['id'] if t_ else None
        if not cur: continue
        for idx, tok in enumerate(parts[1:]):
            nm = tok.split('(')[0]
            if not re.fullmatch(r'\w+', nm): break
            calls = L.call_args(c, caller, line, nm)   # źródło ma pierwszeństwo: nazwa z indeksu bywa "m()" z wyciętymi argumentami
            nargs = {len(a) for a in calls} or ({len(L.split_top(tok[tok.find('(') + 1: tok.rfind(')')]))} if '(' in tok else set())
            ms = L.find_in_type(c, cur, nm)
            if not ms: break
            sel = [m for m in ms if not nargs or any(L.arity_fits(m, n) for n in nargs)]
            if not sel: break
            if len(sel) > 1 and len(calls) == 1:   # te same arności: wybór po typach argumentów jak w J-2
                ats = [_arg_type(c, a, caller, line - 1) for a in calls[0]]
                c2 = [m for m in sel if all(_compatible(c, a, p) for a, p in zip(ats, L.param_types(m)))]
                sel = c2 or sel
            for m in sel:
                if not any(d['src'] in ('codegraph', 'java-przeciazenia', 'java-lancuch') for d in c.G.get_edge_data(frm, m['id'], default={}).values()):
                    L.add(c, frm, m['id'], 'java-lancuch', line, rname.replace('\n', ' ')[:80]); fixed += 1
            if idx == len(parts) - 2: break
            rts = {L.ret_type(m) for m in sel}
            t_ = L.resolve_type(c, rts.pop(), c.METHODS[ms[0]['id']]['file']) if len(rts) == 1 else None
            if not t_: break
            cur = t_['id']
    return dict(analizowane=seen, dodane=fixed, unikalna_nazwa_lambda=uniq)


# J-5 ---------------------------------------------------------------- new X(..).m(..) i f(..).m(..) ze static importu
def _by_arity(ms, text, i):
    """Kandydaci zgodni z liczbą argumentów wywołania, którego nawias otwiera się w text[i]."""
    j = _skip_balanced(text, i, '(', ')')
    if j < 0: return ms
    n = len(L.split_top(text[i + 1: j]))
    return [m for m in ms if L.arity_fits(m, n)]

def new_and_static(c):
    n = 0
    for caller in list(c.METHODS.values()):
        if caller['kind'] == 'init': continue
        fi = c.finfo(caller['file'])
        body = '\n'.join(c.src(caller['file'])[caller['sl'] - 1: caller['el']])
        at = lambda mm: caller['sl'] + body[:mm.start(3)].count('\n')   # linia wywołania .m(, nie początek metody
        for mm in re.finditer(r'\bnew\s+([A-Z]\w*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*\.\s*(\w+)\s*\(', body):
            t_ = L.resolve_type(c, mm.group(1), caller['file'])
            if not t_: continue
            for m in _by_arity(L.find_in_type(c, t_['id'], mm.group(3)), body, mm.end() - 1):
                L.add(c, caller['id'], m['id'], 'java-new-wywolanie', at(mm), f"new {mm.group(1)}(..).{mm.group(3)}"); n += 1
        for mm in re.finditer(r'(?<![\w.])([a-z]\w*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*\.\s*(\w+)\s*\(', body):
            fn = mm.group(1)
            mimp = re.search(r'import\s+static\s+([\w.]+)\.' + re.escape(fn) + r'\s*;', fi['text'])
            if not mimp: continue
            tt = c.by_fqn.get(mimp.group(1)) or [x for x in c.by_simple.get(mimp.group(1).split('.')[-1], []) if mimp.group(1).startswith(x['pkg'] + '.')]
            if not tt: continue
            rts = {L.ret_type(m) for m in L.find_in_type(c, tt[0]['id'], fn)}
            rt = L.resolve_type(c, rts.pop(), tt[0]['file']) if len(rts) == 1 else None
            if not rt: continue
            for m in _by_arity(L.find_in_type(c, rt['id'], mm.group(3)), body, mm.end() - 1):
                L.add(c, caller['id'], m['id'], 'java-new-wywolanie', at(mm), f"{fn}(..).{mm.group(3)} (import static)"); n += 1
    return dict(krawedzie=n)


def classify_entry(c, mid, m, ta):
    if m['name'] == 'main' and 'static' in ' '.join(c.src(m['file'])[m['sl'] - 1:m['sl'] + 2]): return 'ręczne (main)'
    return None


RULES = [
    dict(id='J-1', title='Rekordy Javy jako typy', stage='nodes', fn=records),
    dict(id='J-1b', title='implements rekordów', stage='hierarchy', fn=record_implements),
    dict(id='J-2', title='Przeciążenia: wybór po liczbie i typach argumentów', stage='edges', fn=overloads),
    dict(id='J-3', title='Referencje do metod (::)', stage='edges', fn=method_refs),
    dict(id='J-4', title='Łańcuchy wywołań z unresolved_refs (inferencja typu, parametr lambdy, unikalna nazwa)', stage='edges', fn=unresolved_chains),
    dict(id='J-5', title='new X(..).m(..) i wynik metody ze static importu', stage='edges', fn=new_and_static),
]
