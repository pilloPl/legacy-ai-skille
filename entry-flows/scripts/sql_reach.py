"""Dojścia do celu przez SQL i tabele — to, czego graf wywołań nie widzi.

Cel w tabelach: config["tables"] albo tabele wyczytane z encji (@Table, @JoinTable, hbm.xml <class table=…>).
Zwraca:
  methods  – metody produkcyjne wykonujące SQL na tabelach celu (stają się celami przebiegów w flows.py)
             confidence 'high'  : literał SQL w ciele metody zawiera nazwę tabeli
             confidence 'low'   : metoda używa stałej / klucza zasobu, którego wartość zawiera nazwę tabeli
                                  (dynamicznie składane zapytania, mapy `sqls`, pliki .properties/.xml)
  db_entries – skrypty bazodanowe poza kodem aplikacji dotykające tabel celu (procedury, triggery, widoki,
               joby, migracje) – osobne „wejścia bazodanowe”, nie ścieżki w grafie
  tables   – rozpoznane tabele z miejscem, skąd pochodzi mapowanie
"""
import os, re, collections

SQL_KW = re.compile(r'\b(select|insert|update|delete|merge|from|join|into|connect\s+by|truncate)\b', re.I)
WRITE_KW = re.compile(r'\b(insert|update|delete|merge|truncate)\b', re.I)
STR_LIT = re.compile(r'"((?:[^"\\]|\\.)*)"')
DB_SCRIPT_EXT = ('.sql', '.pls', '.plsql', '.pkb', '.pks', '.prc', '.fnc', '.trg', '.vw', '.ddl', '.psql', '.tsql')
RESOURCE_EXT = ('.xml', '.properties', '.yml', '.yaml')
SKIP_DIRS = {'.git', '.codegraph', 'node_modules', 'target', 'build', 'dist', 'out', '.idea', '.gradle'}


def tables_from_entities(c, cfg):
    found = {}
    for t in cfg.get('tables', []):
        found[t.upper()] = 'config'
    for ent in cfg.get('entities', []):
        txt = '\n'.join(c.src(ent['file']))
        for m in re.finditer(r'@(?:\w+\.)*(Table|JoinTable|SecondaryTable|CollectionTable)\s*\(\s*(?:[^)]*?\bname\s*=\s*)?"([\w$.]+)"', txt):
            found.setdefault(m.group(2).split('.')[-1].upper(), f"{ent['file']} (@{m.group(1)})")
    if cfg.get('entities') and not any(v != 'config' for v in found.values()):
        # brak adnotacji: szukamy mapowań hbm.xml / orm.xml wskazujących klasę encji
        names = {e['name'] for e in cfg['entities']}
        for root, dirs, files in os.walk(c.REPO):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if not (f.endswith('.hbm.xml') or f == 'orm.xml'): continue
                p = os.path.join(root, f); txt = open(p, encoding='utf-8', errors='ignore').read()
                for m in re.finditer(r'<(?:class|entity)\b[^>]*?\bname\s*=\s*"[\w.]*?(\w+)"[^>]*?\btable\s*=\s*"([\w$.]+)"', txt):
                    if m.group(1) in names: found.setdefault(m.group(2).split('.')[-1].upper(), os.path.relpath(p, c.REPO))
    return found


def _word(table):
    return re.compile(r'(?<![\w$])' + re.escape(table) + r'(?![\w$])', re.I)


def scan(c, cfg, methods):
    tables = tables_from_entities(c, cfg)
    if not tables: return dict(tables={}, methods={}, db_entries=[], resources=[])
    pats = {t: _word(t) for t in tables}
    # 1) stałe i klucze zasobów, których wartość zawiera tabelę (dla dojść o niskiej pewności)
    const_names, resource_keys, resources = collections.defaultdict(set), collections.defaultdict(set), []
    for fp in {m['file'] for m in methods.values()}:
        for i, l in enumerate(c.src(fp), 1):
            cm = re.search(r'\b(?:static\s+)?(?:final\s+)?String\s+(\w+)\s*=\s*(.*)', l)
            if cm:
                for t, p in pats.items():
                    if p.search(cm.group(2)): const_names[cm.group(1)].add(t)
    for root, dirs, files in os.walk(c.REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if not f.endswith(RESOURCE_EXT) or f.endswith(('.hbm.xml', 'pom.xml')): continue
            p = os.path.join(root, f); rel = os.path.relpath(p, c.REPO)
            try: lines = open(p, encoding='utf-8', errors='ignore').read().split('\n')
            except Exception: continue
            key = None
            for i, l in enumerate(lines, 1):
                km = re.search(r'(?:<entry\s+key|<sql\s+id|<select\s+id|<insert\s+id|<update\s+id|<delete\s+id|<query\s+name|<named-native-query\s+name|<named-query\s+name|<prop\s+key)\s*=\s*"([^"]+)"', l)
                if km: key = km.group(1)
                pm = re.match(r'\s*([\w.\-]+)\s*[=:]\s*(.+)', l) if f.endswith(('.properties', '.yml', '.yaml')) else None
                for t, pt in pats.items():
                    if pt.search(l) and SQL_KW.search(l + ' ' + (lines[i] if i < len(lines) else '')):
                        k = pm.group(1) if pm else key
                        resources.append(dict(table=t, at=f'{rel}:{i}', key=k, write=bool(WRITE_KW.search(l))))
                        if k: resource_keys[k].add(t)
    # 2) metody
    out = {}
    for mid, m in methods.items():
        if m.get('synthetic') or m['kind'] == 'init': continue
        body = c.src(m['file'])[m['sl'] - 1:m['el']]
        text = '\n'.join(body)
        native = m['file'].lower().endswith(DB_SCRIPT_EXT)
        # w kodzie aplikacji SQL siedzi w literałach; w kodzie bazy instrukcje stoją wprost w ciele (bez komentarzy)
        if native:
            # bez komentarzy i bez nagłówka triggera (`AFTER INSERT ON tbl` to zdarzenie, które go uruchamia, nie dostęp)
            body = [re.sub(r'--.*', '', l) for l in body]
            body = [('' if re.search(r'\b(before|after|instead\s+of)\b[\w\s,]*\bon\b', l, re.I) else l) for l in body]
            text = '\n'.join(body)
        joined = text if native else ' '.join(STR_LIT.findall(text))
        hit = {}
        for t, p in pats.items():
            if p.search(joined) and SQL_KW.search(joined):
                ln = next((m['sl'] + i for i, l in enumerate(body) if p.search(l)), m['sl'])
                stmt = '\n'.join(l for l in body if p.search(l)) if native else joined
                hit[t] = dict(confidence='high', via=('SQL w ciele' if native else 'literał SQL'), at=f"{m['file']}:{ln}", write=bool(WRITE_KW.search(stmt)))
        for cn, ts in const_names.items():
            if re.search(r'\b' + re.escape(cn) + r'\b', text) and not re.search(r'String\s+' + re.escape(cn) + r'\s*=', text):
                for t in ts:
                    hit.setdefault(t, dict(confidence='low', via=f'stała {cn}', at=f"{m['file']}:{m['sl']}", write=None))
        for k, ts in resource_keys.items():
            if f'"{k}"' in text:
                for t in ts:
                    hit.setdefault(t, dict(confidence='low', via=f'klucz zasobu "{k}"', at=f"{m['file']}:{m['sl']}", write=None))
        if hit: out[mid] = hit
    # 2b) rule modules may contribute table access the literal scan cannot see (e.g. xBase ALIAS->FIELD, rules/clipper.py):
    #     table_access(c, cfg, methods, tables, out) edits `out` in place (method id -> {table: hit})
    for _, mod in getattr(c, 'rule_modules', []):
        hook = getattr(mod, 'table_access', None)
        if hook: hook(c, cfg, methods, tables, out)
    # 3) skrypty bazodanowe (pomijane, gdy kod bazy jest już w grafie — wtedy są węzłami i celami)
    db_entries = []
    in_graph = {m['file'] for m in methods.values()}
    for root, dirs, files in os.walk(c.REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if not f.lower().endswith(DB_SCRIPT_EXT): continue
            p = os.path.join(root, f); rel = os.path.relpath(p, c.REPO)
            if rel in in_graph: continue
            try: txt = open(p, encoding='utf-8', errors='ignore').read()
            except Exception: continue
            low = txt.lower()
            for t, pt in pats.items():
                ms = list(pt.finditer(txt))
                if not ms: continue
                if re.search(r'create\s+(or\s+replace\s+)?trigger', low): kind = 'trigger'
                elif re.search(r'dbms_scheduler|dbms_job|create\s+event\b|cron', low): kind = 'job bazodanowy'
                elif re.search(r'create\s+(or\s+replace\s+)?(package|procedure|function)', low): kind = 'procedura/pakiet'
                elif re.search(r'create\s+(or\s+replace\s+)?(materialized\s+)?view', low): kind = 'widok'
                elif re.search(r'migrat|flyway|liquibase|/v\d+[_.]|changelog', rel.lower()): kind = 'migracja'
                else: kind = 'skrypt'
                line = txt[:ms[0].start()].count('\n') + 1
                ctx = txt[max(0, ms[0].start() - 300):ms[0].end() + 300]
                db_entries.append(dict(table=t, at=f'{rel}:{line}', kind=kind, occurrences=len(ms), write=bool(WRITE_KW.search(ctx))))
    return dict(tables=tables, methods=out, db_entries=db_entries, resources=resources)
