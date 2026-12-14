"""Konstrukcja / rola / pozycja of every graph node (SKILL.md, "Konstrukcja i rola").

konstrukcja  what the node IS in its technology (FUNCTION, pozycja menu, kontroler, serwis, trigger, ...)
rola         what it DOES as a building block (dyspozytor-menu, formularz, walidator, dostęp-do-celu (zapis), ...)
pozycja      where it sits on entry -> target paths: wejście / po drodze / cel (drawn by layout, kept separate)
program      optional: the executable(s)/deployables the node belongs to (strategies that know it, e.g. clipper)

Rule modules may define `classify_node(c, mid, m) -> {konstrukcja?, rola?, program?}` (project rules first, then
technologies, then the generic defaults below). Only evidence from the node (kind, annotations/decorators, owning type,
declaration line) is used; anything unclassified is '—', never guessed.
"""
import re

NONE = '—'
# generic vocabulary, shared by all strategies (strategy files may add their own values; keep them short and Polish)
ROLES = ['dyspozytor-menu', 'dyspozytor', 'formularz', 'przeglądanie', 'walidator', 'reader', 'dostawca-danych', 'handler-błędów',
         'mapowanie', 'dostęp-do-celu (zapis)', 'dostęp-do-celu (odczyt)', 'dostęp-do-celu (inne)']

_M_ANN = [   # method annotation / decorator -> konstrukcja
    (r'^(Get|Post|Put|Delete|Patch|Request)Mapping$|^(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|Path)$|^Http(Get|Post|Put|Delete|Patch)$|'
     r'^(app|router|bp|blueprint)\.(get|post|put|delete|patch|route)$|^(Get|Post|Put|Delete|Patch)$', 'endpoint HTTP'),
    (r'^(WebMethod|PayloadRoot)$', 'operacja SOAP'),
    (r'^(Scheduled|Schedule|Schedules|Timeout|Cron|shared_task|task|periodic_task)$', 'job'),
    (r'^(KafkaListener|JmsListener|RabbitListener|SqsListener|MessagePattern|EventPattern|Process)$', 'odbiorca kolejki'),
    (r'^(EventListener|TransactionalEventListener|OnEvent)$', 'odbiorca zdarzenia'),
    (r'^(DefaultHandler|HandlesEvent)$', 'akcja UI'),
]
_T_ANN = [   # owning type annotation -> konstrukcja
    (r'^(RestController|Controller|ApiController|Path)$', 'kontroler'),
    (r'^(WebService|Endpoint)$', 'endpoint SOAP'),
    (r'^(Service|Injectable|Stateless|Stateful|Singleton)$', 'serwis'),
    (r'^(Repository|EntityRepository)$', 'repozytorium'),
    (r'^(Entity|Embeddable|MappedSuperclass|Table|Document)$', 'encja'),
    (r'^MessageDriven$', 'odbiorca kolejki'),
    (r'^(Configuration|SpringBootApplication)$', 'konfiguracja'),
    (r'^(ControllerAdvice|RestControllerAdvice)$', 'obsługa błędów'),
    (r'^Component$', 'komponent'),
]
_T_NAME = [  # owning type name suffix -> konstrukcja (only when no annotation decided)
    (r'(Controller|Resource|Endpoint|ViewSet|View|Handler)$', 'kontroler'),
    (r'(Service|ServiceImpl|Facade|UseCase)$', 'serwis'),
    (r'(Repository|RepositoryImpl|Dao|DAO|DaoImpl|Repo|Mapper)$', 'repozytorium'),
    (r'(Job|Task|Scheduler)$', 'job'),
    (r'(Listener|Consumer|Subscriber)$', 'odbiorca kolejki'),
]
_ROLE_T_NAME = [(r'(Validator|Validation|Validators)$', 'walidator'), (r'(Mapper|Converter|Assembler|Translator)$', 'mapowanie')]


def default(c, mid, m):
    """Generic konstrukcja / rola from node kind, annotations and owning type (Java, C#, TS, Python, PHP)."""
    anns = {a.split('.')[-1] if '.' in a and not re.match(r'^(app|router|bp|blueprint)\.', a) else a for a in (m.get('anns') or ())}
    t = c.TYPES.get(m.get('owner')) if getattr(c, 'TYPES', None) else None
    tanns, tname = (t.get('anns') or set(), t.get('name', '')) if t else (set(), '')
    k, r = None, None
    if m.get('kind') == 'init': k = 'konstruktor'
    if not k and mid in getattr(c, 'route_of', {}): k = 'endpoint HTTP'
    if not k:
        k = next((v for p, v in _M_ANN if any(re.search(p, a) for a in anns)), None)
    if not k and t:
        k = next((v for p, v in _T_ANN if any(re.search(p, a) for a in tanns)), None)
        if not k and t.get('kind') == 'interface' and re.search(r'Repository$', tname): k = 'repozytorium'
        if not k: k = next((v for p, v in _T_NAME if re.search(p, tname)), None)
        if not k: k = 'metoda'
    if not k: k = 'funkcja' if m.get('kind') == 'function' else (m.get('kind') or NONE)
    if 'ExceptionHandler' in anns or any(re.search(r'^(ControllerAdvice|RestControllerAdvice)$', a) for a in tanns): r = 'handler-błędów'
    elif mid in getattr(c, 'DISPATCHERS', {}) or mid in getattr(c, 'DISPATCHER_IMPL', {}): r = 'dyspozytor'
    elif tname: r = next((v for p, v in _ROLE_T_NAME if re.search(p, tname)), None)
    return dict(konstrukcja=k, rola=r)


def classify(c, mid, m, target_rw=None, position=None):
    out = {}
    for _, mod in reversed(getattr(c, 'rule_modules', [])):
        f = getattr(mod, 'classify_node', None)
        if not f: continue
        for key, val in (f(c, mid, m) or {}).items():
            if val and key not in out: out[key] = val
    for key, val in default(c, mid, m).items():
        if val and key not in out: out[key] = val
    roles = [x for x in (out.get('rola') or '').split(' + ') if x]
    if target_rw: roles.append(f'dostęp-do-celu ({target_rw})')
    res = dict(konstrukcja=out.get('konstrukcja') or NONE, rola=' + '.join(roles) or NONE, pozycja=position or 'po drodze')
    if out.get('program'): res['program'] = out['program']
    return res


def label(lb):
    return f"{lb.get('konstrukcja', NONE)} / {lb.get('rola', NONE)}"
