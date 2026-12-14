"""Strategia database-sql: kod w bazie (Oracle PL/SQL, PostgreSQL PL/pgSQL, SQL Server T-SQL, MySQL) → JSONL dla fallback_db.py.

Użycie: python extract_sql.py <repo> <out.jsonl> [--dir <podkatalog>] [--ext .sql,.pkb,...]

Węzły (schemat codegraph):
  class     PACKAGE / PACKAGE BODY (Oracle) — jednostka „klasa” dla wyniku na poziomie klas
  function  procedura, funkcja, trigger, job bazodanowy, skrypt bez procedur (ciało = cały plik), widok
            decorators: ["trigger","ON:<TABELA>","AFTER INSERT"] | ["db-job"] | ["migration"] | ["script"] | ["view"]
            | ["public"] (zadeklarowana w specyfikacji pakietu)
Krawędzie calls: pkg.proc( / proc( (w tym samym pakiecie lub samodzielna), EXEC[UTE] proc, CALL proc, PERFORM proc,
  job → procedura z job_action / DBMS_JOB.SUBMIT, skrypt → @plik / \\i plik; EXECUTE IMMEDIATE '<literał>' daje
  krawędź tylko do znanej nazwy z literału i metadata.confidence = low.
Tylko krawędzie do znanych węzłów — wbudowane funkcje SQL i nazwy tabel nie stają się węzłami.
"""
import sys, os, re, json, collections

DEFAULT_EXT = ('.sql', '.pls', '.plsql', '.pkb', '.pks', '.prc', '.fnc', '.trg', '.vw', '.ddl', '.psql', '.tsql')
SKIP_DIRS = {'.git', '.codegraph', 'node_modules', 'target', 'build', 'dist', 'out', '.idea'}
NAME = r'((?:"?[\w$#]+"?\.){0,2}"?[\w$#]+"?)'
CREATE = re.compile(r'^\s*create\s+(?:or\s+(?:replace|alter)\s+)?(?:editionable\s+|noneditionable\s+|definer\s*=\s*\S+\s+)?'
                    r'(package\s+body|package|procedure|proc|function|trigger|(?:materialized\s+)?view)\s+(?:if\s+not\s+exists\s+)?' + NAME, re.I)
INNER = re.compile(r'^\s*(procedure|function)\s+' + NAME + r'\b', re.I)
TRIG_ON = re.compile(r'\b(before|after|instead\s+of)\s+([\w\s,]+?)\s+on\s+' + NAME, re.I)
JOB = re.compile(r"(?:job_action\s*=>\s*'|dbms_job\.submit\s*\([^,]*,\s*')\s*(?:begin\s+)?" + NAME, re.I)
JOB_NAME = re.compile(r"job_name\s*=>\s*'([\w$.]+)'", re.I)
CALL = re.compile(r'(?<![\w$#."])' + NAME + r'\s*\(', re.I)
EXEC = re.compile(r'\b(?:exec(?:ute)?|call|perform)\s+' + NAME, re.I)
DYN = re.compile(r"execute\s+immediate\s+'([^']*)'", re.I)
INCLUDE = re.compile(r'^\s*(?:@@?|\\i\s+|:r\s+)([\w./\\-]+)', re.I)
MIGRATION = re.compile(r'migrat|flyway|liquibase|changelog|/v\d+[_.]|/r__', re.I)
SQL_WORDS = {'if', 'when', 'and', 'or', 'not', 'in', 'exists', 'values', 'into', 'from', 'select', 'where', 'return', 'cast', 'decode', 'nvl',
             'count', 'sum', 'max', 'min', 'avg', 'coalesce', 'substr', 'to_char', 'to_date', 'to_number', 'trim', 'upper', 'lower'}


def strip_comments(t):
    t = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group().count('\n'), t, flags=re.S)
    return '\n'.join(re.sub(r'--.*$', '', l) for l in t.split('\n'))


def norm(n):
    return n.replace('"', '').lower()


def main():
    a = sys.argv[1:]
    if len(a) < 2: sys.exit(__doc__)
    repo, out = os.path.abspath(os.path.expanduser(a[0])), a[1]
    sub = a[a.index('--dir') + 1] if '--dir' in a else ''
    exts = tuple(a[a.index('--ext') + 1].split(',')) if '--ext' in a else DEFAULT_EXT
    nodes, bodies, calls_raw = {}, {}, []
    by_name = collections.defaultdict(set)            # nazwa (pkg.proc, proc) → id
    # przebieg 1: specyfikacje pakietów (często w osobnych plikach .pks) → procedury publiczne
    PUBLIC = collections.defaultdict(set)
    for root, dirs, files in os.walk(os.path.join(repo, sub)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if not f.lower().endswith(exts): continue
            cur = None
            for l in strip_comments(open(os.path.join(root, f), encoding='utf-8', errors='ignore').read()).split('\n'):
                m = CREATE.match(l)
                if m:
                    k = re.sub(r'\s+', ' ', m.group(1).lower()); cur = norm(m.group(2)) if k == 'package' else None; continue
                m = INNER.match(l)
                if m and cur: PUBLIC[cur].add(norm(m.group(2)).split('.')[-1])
    for root, dirs, files in os.walk(os.path.join(repo, sub)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in sorted(files):
            if not f.lower().endswith(exts): continue
            p = os.path.join(root, f); rel = os.path.relpath(p, repo)
            raw = open(p, encoding='utf-8', errors='ignore').read(); src = strip_comments(raw).split('\n')
            units, pkg = [], None
            for i, l in enumerate(src, 1):
                m = CREATE.match(l)
                if m:
                    kind, name = re.sub(r'\s+', ' ', m.group(1).lower()), norm(m.group(2))
                    if kind.startswith('package'):
                        pkg = dict(kind='class', name=name.split('.')[-1], qn=name, sl=i, body=(kind == 'package body'))
                        units.append(pkg); continue
                    pkg = None
                    units.append(dict(kind='function', name=name.split('.')[-1], qn=name, sl=i, sub=kind)); continue
                m = INNER.match(l)
                if m and pkg is not None:
                    nm = norm(m.group(2)).split('.')[-1]
                    if pkg['body']: units.append(dict(kind='function', name=nm, qn=pkg['qn'] + '.' + nm, sl=i, sub=m.group(1).lower(), pkg=pkg['qn']))
                    else: pkg.setdefault('public', set()).add(nm)
            # granice: do następnej jednostki tego samego poziomu albo końca pliku
            for k, u in enumerate(units):
                nxt = [v['sl'] for v in units[k + 1:] if (u['kind'] == 'class' and v['kind'] == 'class') or (u['kind'] == 'function' and v['sl'] > u['sl'])]
                u['el'] = (min(nxt) - 1) if nxt else len(src)
            public = {u['qn']: u.get('public', set()) for u in units if u['kind'] == 'class' and not u.get('body')}
            seen_cls = set()
            for u in units:
                if u['kind'] == 'class':
                    nid = f"sql:pkg:{u['qn']}"
                    if nid in seen_cls or nid in nodes:   # spec + body: jeden węzeł klasy, rozpięty na body jeśli jest
                        if u.get('body'): nodes[nid].update(file_path=rel, start_line=u['sl'], end_line=u['el'])
                        continue
                    seen_cls.add(nid)
                    nodes[nid] = dict(type='node', id=nid, kind='class', name=u['name'], qualified_name=u['qn'], file_path=rel, language='sql',
                                      start_line=u['sl'], end_line=u['el'], decorators=['package'])
                    continue
                dec = []
                body = '\n'.join(src[u['sl'] - 1:u['el']])
                if u['sub'] == 'trigger':
                    t = TRIG_ON.search(body[:800])
                    dec = ['trigger'] + ([f"ON:{norm(t.group(3)).split('.')[-1].upper()}", re.sub(r'\s+', ' ', (t.group(1) + ' ' + t.group(2)).upper())] if t else [])
                elif 'view' in u['sub']: dec = ['view']
                if u.get('pkg') and u['name'] in (public.get(u['pkg'], set()) | PUBLIC.get(u['pkg'], set())): dec.append('public')
                if u.get('pkg') is None and u['sub'] in ('procedure', 'proc', 'function'): dec.append('public')
                nid = f"sql:{u['qn']}"
                nodes[nid] = dict(type='node', id=nid, kind='function', name=u['name'], qualified_name=u['qn'], file_path=rel, language='sql',
                                  start_line=u['sl'], end_line=u['el'], signature=src[u['sl'] - 1].strip()[:200], decorators=dec)
                bodies[nid] = (rel, u['sl'], src[u['sl'] - 1:u['el']], u.get('pkg'))
                by_name[u['qn']].add(nid); by_name[u['name']].add(nid)
                if u.get('pkg'): by_name[u['pkg'].split('.')[-1] + '.' + u['name']].add(nid)
            # joby i skrypty bez jednostek
            text = '\n'.join(src)
            for jm in JOB.finditer(text):
                line = text[:jm.start()].count('\n') + 1
                jn = JOB_NAME.search(text[max(0, jm.start() - 400):jm.end() + 400])
                nid = f"sql:job:{rel}:{line}"
                nodes[nid] = dict(type='node', id=nid, kind='function', name=(jn.group(1) if jn else f'job@{line}'), qualified_name=f'job {jn.group(1) if jn else line}',
                                  file_path=rel, language='sql', start_line=line, end_line=line, decorators=['db-job'])
                calls_raw.append((nid, norm(jm.group(1)), line, 'job_action', None))
            if not units:
                nid = f"sql:script:{rel}"
                nodes[nid] = dict(type='node', id=nid, kind='function', name=os.path.basename(rel), qualified_name=rel, file_path=rel, language='sql',
                                  start_line=1, end_line=len(src), decorators=['migration' if MIGRATION.search('/' + rel) else 'script'])
                bodies[nid] = (rel, 1, src, None)
            for i, l in enumerate(src, 1):
                im = INCLUDE.match(l)
                if im:
                    owner = next((n for n, (r_, sl, b, _) in bodies.items() if r_ == rel and sl <= i < sl + len(b)), None)
                    if owner: calls_raw.append((owner, 'file:' + os.path.normpath(os.path.join(os.path.dirname(rel), im.group(1))), i, 'include', None))
    # wywołania w ciałach
    for nid, (rel, sl, body, pkg) in bodies.items():
        for off, l in enumerate(body):
            ln = sl + off
            for m in list(CALL.finditer(l)) + list(EXEC.finditer(l)):
                calls_raw.append((nid, norm(m.group(1)), ln, 'call', pkg))
            for m in DYN.finditer(l):
                for cm in list(CALL.finditer(m.group(1))) + list(re.finditer(r'(?:begin|call)\s+' + NAME, m.group(1), re.I)):
                    calls_raw.append((nid, norm(cm.group(1)), ln, 'dynamic', pkg))
    scripts = {n['qualified_name']: i for i, n in nodes.items() if i.startswith('sql:script:')}
    edges = set()
    for src_id, name, line, how, pkg in calls_raw:
        if name.startswith('file:'):
            tgt = {scripts.get(name[5:])} - {None}
        else:
            if name.split('.')[-1] in SQL_WORDS: continue
            cand = by_name.get(name, set())
            if not cand and pkg: cand = by_name.get(pkg + '.' + name, set())
            if not cand and '.' in name: cand = by_name.get('.'.join(name.split('.')[-2:]), set())
            tgt = cand if len(cand) <= 3 else set()
        for t in tgt:
            if t != src_id: edges.add((src_id, t, line, how))
    with open(out, 'w', encoding='utf-8') as fo:
        for n in nodes.values(): fo.write(json.dumps(n, ensure_ascii=False) + '\n')
        for s, t, line, how in sorted(edges, key=str):
            md = dict(by='strategy:database-sql', how=how)
            if how == 'dynamic': md['confidence'] = 'low'
            fo.write(json.dumps(dict(type='edge', source=s, target=t, kind='calls', line=line, metadata=md), ensure_ascii=False) + '\n')
    kinds = collections.Counter(d for n in nodes.values() for d in (n.get('decorators') or ['plain']))
    print(f'{len(nodes)} węzłów ({dict(collections.Counter(n["kind"] for n in nodes.values()))}), {len(edges)} krawędzi; znaczniki: {dict(kinds)}')


if __name__ == '__main__':
    main()
