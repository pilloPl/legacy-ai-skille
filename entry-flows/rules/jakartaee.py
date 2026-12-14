"""Wejścia Java EE / Jakarta EE i bibliotek z tej epoki (strategia: ../strategies/java.md).

Rozpoznanie na węzłach grafu: nazwa i sygnatura metody (return_type z codegraph), nagłówek klasy
(extends/implements) i adnotacje z linii deklaracji. Bez grepowania całego repo.
"""
import re
ORDER = 30


def DETECT(c):
    keys = ('javax.servlet', 'jakarta.servlet', 'javax.ws.rs', 'jakarta.ws.rs', 'javax.jms', 'jakarta.jms', 'javax.ejb', 'jakarta.ejb',
            'net.sourceforge.stripes', 'org.quartz')
    return any(any(k in c.finfo(f)['text'] for k in keys) for f in list(c.all_files)[:6000] if f.endswith('.java') and c.is_prod(f))


ENTRY_ANNOTATIONS = {'GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS', 'Schedule', 'Schedules', 'Timeout', 'DefaultHandler', 'HandlesEvent'}
HTTP_VERBS = {'GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'}


def _header(c, m):
    t = c.TYPES.get(m['owner']) if hasattr(c, 'TYPES') else None
    if t is None:
        t = next((x for x in c.types if x['id'] == m['owner']), None)
    return (t or {}).get('header', '')


def classify_entry(c, mid, m, ta):
    a, name, hdr = m['anns'], m['name'], _header(c, m)
    rt = m['sig'].split('(')[0].strip() if m['sig'] else ''
    is_public = 'public' in ' '.join(c.src(m['file'])[m['sl'] - 1:m['sl'] + 2])
    # JAX-RS
    if a & HTTP_VERBS or ('Path' in a and 'Path' in ta): return 'HTTP (JAX-RS)'
    # Stripes: publiczne metody ActionBean zwracające Resolution
    if (re.search(r'\bActionBean\b', hdr) or c.N.get(m['owner'], {}).get('name', '').endswith('ActionBean')) and (rt.endswith('Resolution') or a & {'DefaultHandler', 'HandlesEvent'}) and is_public:
        return 'UI (Stripes)'
    # Servlet
    if re.search(r'extends\s+(\w+\.)*(HttpServlet|GenericServlet)\b', hdr) and name in {'doGet', 'doPost', 'doPut', 'doDelete', 'service', 'doHead'}:
        return 'HTTP (servlet)'
    if re.search(r'implements\s+[^{]*\bFilter\b', hdr) and name == 'doFilter': return 'HTTP (filtr servletu)'
    if re.search(r'implements\s+[^{]*\bServletContextListener\b', hdr) and name == 'contextInitialized': return 'job (start aplikacji)'
    # Quartz
    if name == 'execute' and re.search(r'implements\s+[^{]*\b(Job|StatefulJob|InterruptableJob)\b', hdr): return 'job (Quartz)'
    if name == 'executeInternal' and re.search(r'extends\s+(\w+\.)*QuartzJobBean\b', hdr): return 'job (Quartz)'
    # JMS / MDB
    if name == 'onMessage' and (re.search(r'implements\s+[^{]*\bMessageListener\b', hdr) or 'MessageDriven' in ta): return 'kolejka (JMS)'
    # EJB timer
    if a & {'Schedule', 'Schedules', 'Timeout'}: return 'job (EJB timer)'
    return None


RULES = []
