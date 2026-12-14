"""Reguły dla Spring (Web, Data, zdarzenia, scheduler). Opis: spring.md."""
import re
import cg_lib as L

ORDER = 20
def DETECT(c): return any('org.springframework' in c.finfo(f)['text'] for f in list(c.all_files)[:4000] if f.endswith('.java') and c.is_prod(f))

MAPPINGS = {'GetMapping', 'PostMapping', 'PutMapping', 'DeleteMapping', 'PatchMapping', 'RequestMapping'}
# metoda z taką adnotacją jest wejściem, nawet jeśli prowadzi do niej krawędź dispatch z klasy bazowej
ENTRY_ANNOTATIONS = MAPPINGS | {'Scheduled', 'EventListener', 'TransactionalEventListener', 'KafkaListener', 'JmsListener', 'RabbitListener', 'SqsListener'}


# S-1 ---------------------------------------------------------------- metody odziedziczone z JpaRepository / CrudRepository
def jpa_inherited(c):
    repos = {t['id'] for t in c.types if t['kind'] == 'interface' and re.search(r'extends\s+[\w.]*(Jpa|Crud|PagingAndSorting|ListCrud|ListPagingAndSorting|Mongo|Reactive\w*)Repository', t.get('header', ''))}
    n = 0
    for caller in list(c.METHODS.values()):
        if caller['kind'] == 'init' or caller.get('synthetic'): continue
        lines_ = c.src(caller['file'])
        for li in range(caller['sl'] - 1, min(caller['el'], len(lines_))):
            for mm in re.finditer(r'\b([a-z]\w*)\s*\.\s*(\w+)\s*\(', lines_[li]):
                var, nm = mm.group(1), mm.group(2)
                tn = L.var_type(c, caller, var, li)
                t_ = L.resolve_type(c, tn, caller['file']) if tn else None
                if not t_ or t_['id'] not in repos: continue
                if L.find_in_type(c, t_['id'], nm, real_only=True): continue   # zadeklarowana w repozytorium – krawędź z codegraph
                sid = L.synthetic_method(c, t_['id'], nm, 'JpaRepository')
                L.add(c, caller['id'], sid, 'spring-jpa', li + 1, f'{var}.{nm}(..) odziedziczone ze Spring Data'); n += 1
    return dict(repozytoria=len(repos), krawedzie=n, metody=sorted({m['qn'] for m in c.METHODS.values() if m.get('synthetic') == 'JpaRepository'})[:60])

def check_jpa(c, u, v, d):
    ok = re.search(r'\.\s*' + re.escape(c.METHODS[v]['name']) + r'\s*\(', c.src(c.METHODS[u]['file'])[d['line'] - 1]) is not None
    return None if ok else 'BRAK wywołania metody repozytorium w linii'


# S-2 ---------------------------------------------------------------- publishEvent → @EventListener
def _type_of_var(lines, upto, var):
    for k in range(upto, max(-1, upto - 80), -1):
        mm = re.search(r'(?:for\s*\(\s*)?(?:final\s+)?([A-Z]\w*)(?:<[^>]*>)?\s+' + re.escape(var) + r'\s*[:=;,)]', lines[k])
        if mm: return mm.group(1)
    return None

def publish_event(c):
    listeners = []
    for n in c.METHODS.values():
        if n['anns'] & {'EventListener', 'TransactionalEventListener'}:
            mm = re.search(r'\(\s*(?:@\w+\s+)*(?:final\s+)?([A-Z]\w*)', n['sig'])
            if mm: listeners.append((n, L.resolve_type(c, mm.group(1), n['file'])))
    k = 0
    for n in list(c.METHODS.values()):
        if n['kind'] == 'init': continue
        lines = c.src(n['file'])
        for ln in range(n['sl'] - 1, min(n['el'], len(lines))):
            for mm in re.finditer(r'publishEvent\(\s*(new\s+([A-Z]\w*)|(\w+))', lines[ln]):
                tname = mm.group(2) or _type_of_var(lines, ln, mm.group(3))
                t = L.resolve_type(c, tname, n['file']) if tname else None
                if not t: continue
                fam = {t['id']} | L.all_subs(c, t['id']) | L.all_supers(c, t['id'])
                for l, lt in listeners:
                    if lt and lt['id'] in fam:
                        L.add(c, n['id'], l['id'], 'spring-publishEvent', ln + 1, f"publishEvent({tname}) -> listener({lt['name']})"); k += 1
    return dict(krawedzie=k, listenery=len(listeners))

def check_publish(c, u, v, d):
    return None if 'publishEvent' in c.src(c.METHODS[u]['file'])[d['line'] - 1] else 'BRAK publishEvent w linii'


# S-3 ---------------------------------------------------------------- TaskScheduler.schedule(new Runnable) → run()
def task_scheduler(c):
    k = 0
    for n in list(c.METHODS.values()):
        if n['kind'] == 'init': continue
        body = c.src(n['file'])[n['sl'] - 1: n['el']]
        if not any(re.search(r'\.schedule\(|\.scheduleAtFixedRate\(|\.scheduleWithFixedDelay\(', l) for l in body): continue
        for off, l in enumerate(body):
            for mm in re.finditer(r'new\s+([A-Z]\w*)\s*\(', l):
                t = L.resolve_type(c, mm.group(1), n['file'])
                if t and (any(c.N[s]['name'] == 'Runnable' for s in L.all_supers(c, t['id']) if s in c.N) or 'Runnable' in t.get('header', '')):
                    for m in c.methods_by_owner.get(t['id'], []):
                        if m['name'] == 'run':
                            L.add(c, n['id'], m['id'], 'spring-TaskScheduler', n['sl'] + off, f"schedule(new {t['name']}) -> run()"); k += 1
    return dict(krawedzie=k)


def classify_entry(c, mid, m, ta):
    a = m['anns']
    if a & MAPPINGS and ta & {'RestController', 'Controller'}: return 'HTTP'
    if 'Scheduled' in a: return 'job (@Scheduled)'
    if a & {'EventListener', 'TransactionalEventListener'}:
        return 'job (start aplikacji)' if 'ApplicationReadyEvent' in m['sig'] else 'zdarzenie (nadawca spoza grafu)'
    if a & {'KafkaListener', 'JmsListener', 'RabbitListener', 'SqsListener'}: return 'kolejka'
    return None


def explain_unreachable(c, m, owner_name):
    """Klasyfikacja metod używających encji, nieosiągalnych z wejść (krok pełności)."""
    if owner_name.endswith(('DTO', 'Dto')) and re.match(r'(get|set|is)[A-Z]', m['name']):
        return 'akcesor DTO – wołany przez Jacksona (refleksja, poza grafem)'
    return None


def check_scheduler(c, u, v, d):
    body = '\n'.join(c.src(c.METHODS[u]['file'])[c.METHODS[u]['sl'] - 1: c.METHODS[u]['el']])
    owner = c.N[c.METHODS[v]['owner']]['name']
    return None if re.search(r'new\s+' + re.escape(owner) + r'\s*\(', body) and re.search(r'\.schedule\w*\(', body) else 'BRAK schedule(new X) w metodzie'


RULES = [
    dict(id='S-1', title='Metody odziedziczone ze Spring Data (save, getOne, findById, …)', stage='edges', fn=jpa_inherited, check=check_jpa, edge_src=['spring-jpa']),
    dict(id='S-2', title='publishEvent → @EventListener', stage='post_edges', fn=publish_event, check=check_publish, edge_src=['spring-publishEvent']),
    dict(id='S-3', title='TaskScheduler.schedule(new X) → X.run()', stage='post_edges', fn=task_scheduler, check=check_scheduler, edge_src=['spring-TaskScheduler']),
]
