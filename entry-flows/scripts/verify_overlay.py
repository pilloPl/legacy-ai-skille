"""Krok 6: sprawdzacz nakładek — czy każde wykrycie w overlay.json (i w grafie z fallbacku) ma pokrycie w kodzie.

Użycie: python verify_overlay.py <config.json> [--review-sample 30]
Wejście: workdir/overlay.json, graph.db, źródła repo. Graf NIE jest tu dowodem — każde wykrycie sprawdzane jest
w źródle niezależnie (plik:linia, treść deklaracji). Wynik: workdir/verify-overlay.json:
  status ok          — dowód tekstowy jest w kodzie w podanym miejscu
  status fail        — w podanym miejscu nie ma dowodu (wykrycie do usunięcia albo reguła do poprawy)
  status review      — nie da się sprawdzić tekstowo (dispatch po hierarchii, dyspozytor, refleksja, LLM bez linii);
                       idzie do niezależnego agenta-recenzenta (SKILL.md, Krok 6) razem z próbką `ok`
Sprawdzane: added_edges, entries, targets (encja/DAO/SQL), db_entries, sql_resources, a przy graph_source=fallback
także krawędzie graph.db (bo tam cały graf jest wynikiem strategii/LLM).
"""
import sys, os, re, json, random, sqlite3, collections, pickle
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

CHANNEL_EVIDENCE = [
    (r'^trigger', r'(?i)create\s+(or\s+replace\s+)?trigger'),
    (r'^job bazodanowy', r'(?i)dbms_scheduler|dbms_job|create\s+event|job_action'),
    (r'^migracja', r'(?i)\b(insert|update|delete|alter|create|merge|drop)\b'),
    (r'^skrypt', r'\S'),
    (r'^procedura publiczna', r'(?i)\b(procedure|function)\b'),
    (r'^HTTP \(JAX-RS\)', r'@(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|Path)\b'),
    (r'^HTTP \(servlet\)', r'\b(doGet|doPost|doPut|doDelete|service|doHead)\s*\('),
    (r'^HTTP \(filtr', r'\bdoFilter\s*\('),
    (r'^(HTTP|UI \(REST\))', r'@(\w*Mapping|Get|Post|Put|Delete|Patch|Http\w+|Route)\b|\broute\b|Route::|\.(get|post|put|delete|patch)\s*\('),
    (r'^(SOAP|protokół)', r'@(WebMethod|WebService|PayloadRoot|Endpoint)\b'),
    (r'^UI \(Stripes\)', r'\bResolution\b|@DefaultHandler|@HandlesEvent'),
    (r'^job \(Quartz\)', r'\b(execute|executeInternal)\s*\([^)]*JobExecutionContext'),
    (r'^job \(@Scheduled\)', r'@Scheduled\b'),
    (r'^job \(EJB timer\)', r'@(Schedule|Schedules|Timeout)\b'),
    (r'^job \(start aplikacji\)', r'contextInitialized|ApplicationReadyEvent|@PostConstruct|StartAsync|ExecuteAsync'),
    (r'^kolejka', r'onMessage|@\w*Listener\b|Consume|@MessagePattern|@EventPattern|@Process'),
    (r'^zdarzenie', r'@\w*EventListener\b|@OnEvent|receiver|Handle'),
    (r'^ręczne', r'\bmain\s*\('),
]


def main():
    cfg = L.load_config(sys.argv[1]); W = cfg['workdir']; R = cfg['repo']; P = cfg['src_prefix']
    NS = int(sys.argv[sys.argv.index('--review-sample') + 1]) if '--review-sample' in sys.argv else 30
    ov = json.load(open(os.path.join(W, 'overlay.json')))
    cache = {}

    def lines(rel):
        rel = rel if os.path.exists(os.path.join(R, rel)) else P + rel
        if rel not in cache:
            try: cache[rel] = open(os.path.join(R, rel), encoding='utf-8', errors='replace').read().split('\n')
            except Exception: cache[rel] = None
        return cache[rel]

    def at(s):
        if not s or ':' not in s: return None, None
        f, n = s.rsplit(':', 1)
        return f, int(re.match(r'\d+', n).group()) if re.match(r'\d+', n) else None

    def window(s, before=0, after=0):
        f, n = at(s); ls = lines(f) if f else None
        if not ls or not n: return None
        return '\n'.join(ls[max(0, n - 1 - before): n + after])

    def statement(s, limit=60):
        """Cała instrukcja od wskazanej linii do średnika / klamry (wywołania łańcuchowe rozbite na linie)."""
        f, n = at(s); ls = lines(f) if f else None
        if not ls or not n: return None
        out = []
        for l in ls[n - 1:n - 1 + limit]:
            out.append(l)
            if re.search(r';\s*(//.*)?$|\{\s*$', l): break
        return '\n'.join(out)

    def declaration(s, limit=40, name=None):
        """Blok adnotacji i komentarzy nad deklaracją + linia deklaracji.
        Indeks może wskazywać pierwszą adnotację metody: wtedy okno sięga w dół do linii z nazwą (najwyżej `limit`)."""
        f, n = at(s); ls = lines(f) if f else None
        if not ls or not n: return None
        i = n - 2; top = n - 1
        while i >= 0 and n - 1 - i <= limit:
            t = ls[i].strip()
            if t == '' or t.startswith(('@', '*', '/*', '//', '*/')) or t.endswith(',') or t.endswith('(') or t.startswith(')'): top = i; i -= 1; continue
            break
        end = n + 3
        if name:
            pat = re.compile(r'\b' + re.escape(name) + r'\s*[(<]')
            for k in range(n - 1, min(len(ls), n - 1 + limit)):
                if pat.search(ls[k]): end = max(end, k + 4); break
        return '\n'.join(ls[top:end])

    res = collections.defaultdict(list)

    # Reguły z własnym `check` (krawędzie pośrednie: publishEvent → listener, schedule(new X) → run, callbacki):
    # przy nich nazwa celu nie stoi w linii wywołania, więc rozstrzyga sprawdzenie reguły w źródle.
    # Projekt może też dodać wzorce dowodu kanału: CHANNEL_EVIDENCE = [(regex_kanału, regex_dowodu, 'declaration' | 'file')].
    rule_checks, extra_evidence, ctx, gedges = {}, [], None, {}
    gp = os.path.join(W, 'graph.pkl')
    if os.path.exists(gp):
        g = pickle.load(open(gp, 'rb'))
        ctx = L.light_ctx(cfg, g)
        for _, mod in ctx.rule_modules:
            for r in getattr(mod, 'RULES', []):
                if r.get('check'):
                    for s_ in r.get('edge_src', []): rule_checks[s_] = (r['id'], r['check'])
            extra_evidence += getattr(mod, 'CHANNEL_EVIDENCE', [])
        for u, v, d in ctx.G.edges(data=True):
            if d.get('src') in rule_checks: gedges.setdefault((u, v, d['src']), d)

    # krawędzie dodane regułami
    for e in ov['added_edges']:
        tname = (e.get('target_qn') or '').split('::')[-1].split('.')[-1].split(' ')[0]
        hierarchy = e['rule'] in ('dispatch', 'cg-interface-impl') or e['rule'].startswith('dyspozytor')
        d = None if hierarchy else gedges.get((e['source'], e['target'], e['rule']))   # check po hierarchii czyta graf, nie źródło
        if d is not None and e['source'] in ctx.METHODS and e['target'] in ctx.METHODS:
            rid, fn = rule_checks[e['rule']]; err = fn(ctx, e['source'], e['target'], d)
            res['added_edges'].append(dict(e, status='fail' if err else 'ok', why=f'{rid}: {err}' if err else f'{rid}: sprawdzenie reguły w źródle')); continue
        if e['rule'] in ('dispatch', 'cg-interface-impl') or e['rule'].startswith('dyspozytor') or tname in ('<init>', ''):
            res['added_edges'].append(dict(e, status='review', why='krawędź po hierarchii/inicjalizacji — brak tekstu wywołania w linii')); continue
        w = statement(e.get('at'))
        if w is None: res['added_edges'].append(dict(e, status='review', why='brak linii')); continue
        ok = re.search(r'\b' + re.escape(tname) + r'\b', w) or ('::' + tname) in w
        res['added_edges'].append(dict(e, status='ok' if ok else 'fail', why=None if ok else f'brak "{tname}" w {e.get("at")} (cała instrukcja)'))

    # wejścia
    for en in ov['entries']:
        ch = en['channel']; name = (en.get('qn') or '').split('::')[-1].split('.')[-1]
        if ch.startswith('dyspozytor'):
            res['entries'].append(dict(en, status='review', why='implementacja dyspozytora — sprawdź rejestrację')); continue
        w = declaration(en.get('at'), name=name or None)
        if w is None: res['entries'].append(dict(en, status='review', why='brak pliku/linii')); continue
        f, _ = at(en['at']); head = '\n'.join((lines(f) or [])[:200])
        extra = next(((p, sc) for c_, p, sc in extra_evidence if re.match(c_, ch)), None)
        pat = extra[0] if extra else next((p for c_, p in CHANNEL_EVIDENCE if re.match(c_, ch)), None)
        if en.get('routes'):
            ok = True
        elif pat is None:
            res['entries'].append(dict(en, status='review', why=f'brak wzorca dowodu dla kanału {ch}')); continue
        else:
            ok = bool(re.search(pat, w) or ((ch.startswith(('SOAP', 'protokół')) or (extra and extra[1] == 'file')) and re.search(pat, head)))
        if ok and name and name not in w and not ch.startswith(('migracja', 'skrypt', 'job bazodanowy')): ok = False
        res['entries'].append(dict(en, status='ok' if ok else 'fail', why=None if ok else f'brak dowodu kanału {ch} przy deklaracji'))

    # cele
    target_checks = [getattr(mod, 'check_target') for _, mod in (ctx.rule_modules if ctx else []) if hasattr(mod, 'check_target')]
    for t in ov['targets']:
        if t['kind'] == 'sql':
            for table, h in (t.get('sql') or {}).items():
                r = next((x for x in (fn(ctx, table, h) for fn in target_checks) if x), None)   # dowód z reguły technologii
                if r:
                    res['targets'].append(dict(id=t['id'], qn=t['qn'], table=table, at=h['at'], via=h['via'], status=r[0], why=r[1])); continue
                f, n = at(h['at']); ls = lines(f) or []
                body = '\n'.join(ls[n - 1:n + 60]) if n else ''
                if h['confidence'] == 'high':
                    ok = re.search(r'(?<![\w$])' + re.escape(table) + r'(?![\w$])', body, re.I) and re.search(r'\b(select|insert|update|delete|merge|from|into)\b', body, re.I)
                    res['targets'].append(dict(id=t['id'], qn=t['qn'], table=table, at=h['at'], via=h['via'], status='ok' if ok else 'fail',
                                               why=None if ok else 'brak literału SQL z tabelą w ciele metody'))
                else:
                    key = re.search(r'"([^"]+)"|stała (\w+)', h['via'])
                    k = (key.group(1) or key.group(2)) if key else None
                    ok = bool(k and k in body)
                    res['targets'].append(dict(id=t['id'], qn=t['qn'], table=table, at=h['at'], via=h['via'], status='review' if ok else 'fail',
                                               why='niska pewność: użycie stałej/klucza potwierdzone, wykonanie zapytania do sprawdzenia' if ok else 'brak użycia stałej/klucza'))
        else:
            w = window(t.get('at'), 0, 1); name = (t.get('qn') or '').split('::')[-1].split('.')[-1].split(' ')[0]
            ok = w is not None and (name in w or name in ('<init>',))
            res['targets'].append(dict(id=t['id'], qn=t['qn'], kind=t['kind'], at=t.get('at'), status='ok' if ok else 'review',
                                       why=None if ok else 'metoda syntetyczna/odziedziczona — brak deklaracji w pliku'))

    # skrypty bazodanowe i zasoby SQL
    for key in ('db_entries', 'sql_resources'):
        for d in ov.get(key, []):
            w = window(d['at'], 0, 0)
            ok = w is not None and re.search(r'(?<![\w$])' + re.escape(d['table']) + r'(?![\w$])', w, re.I)
            res[key].append(dict(d, status='ok' if ok else 'fail', why=None if ok else 'brak nazwy tabeli w linii'))

    # graf z fallbacku: wszystkie krawędzie z linią
    if ov.get('graph_source') == 'fallback':
        db = sqlite3.connect(ov['graph_db'])
        for s, t_, kind, line, fp, tname in db.execute(
                "select e.source,e.target,e.kind,e.line,ns.file_path,nt.name from edges e join nodes ns on ns.id=e.source join nodes nt on nt.id=e.target where e.kind in ('calls','instantiates')"):
            ls = lines(fp) or []
            w = '\n'.join(ls[line - 1:line + 1]) if line else None
            st = 'review' if w is None else ('ok' if re.search(r'\b' + re.escape(tname) + r'\b', w, re.I) else 'fail')
            res['fallback_edges'].append(dict(source=s, target=t_, kind=kind, at=f'{fp}:{line}' if line else fp, status=st))

    summary = {k: dict(collections.Counter(x['status'] for x in v)) for k, v in res.items()}
    review = [dict(section=k, **x) for k, v in res.items() for x in v if x['status'] == 'review']
    oks = [dict(section=k, **x) for k, v in res.items() for x in v if x['status'] == 'ok']
    random.seed(7)
    out = dict(summary=summary, fails=[dict(section=k, **x) for k, v in res.items() for x in v if x['status'] == 'fail'],
               review_queue=review, review_sample_of_ok=random.sample(oks, min(NS, len(oks))), items=res)
    json.dump(out, open(os.path.join(W, 'verify-overlay.json'), 'w'), indent=1, ensure_ascii=False, default=list)
    print(json.dumps(summary, ensure_ascii=False))
    print('fail:', len(out['fails']), '| do przeglądu:', len(review), '| próbka ok do przeglądu:', len(out['review_sample_of_ok']))
    for x in out['fails'][:15]: print('  FAIL', x['section'], x.get('at'), x.get('why'))


if __name__ == '__main__':
    main()
