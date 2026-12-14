"""Reguły dla SOAP: JAX-WS (@WebService/@WebMethod) i Spring-WS (@Endpoint/@PayloadRoot); protokoły OCPP/OCHP/OCPI → kanał „protokół”.
Strategia: ../strategies/java.md."""
import re
ORDER = 30
def DETECT(c):
    return any(('javax.jws' in c.finfo(f)['text'] or 'jakarta.jws' in c.finfo(f)['text'] or 'springframework.ws' in c.finfo(f)['text'])
               for f in c.all_files if f.endswith('.java') and c.is_prod(f))

ENTRY_ANNOTATIONS = {'PayloadRoot', 'WebMethod'}

PROTOCOLS = [('ocpp', 'OCPP'), ('ochp', 'OCHP'), ('ocpi', 'OCPI'), ('oicp', 'OICP')]


def _label(c, m):
    """SOAP z kontraktem protokołu branżowego (namespace / pakiet / nazwa) → 'protokół (X)'."""
    t = c.finfo(m['file'])['text'][:6000].lower(); where = (m['file'] + ' ' + t).lower()
    for k, name in PROTOCOLS:
        if k in where:
            v = re.search(k + r'[/_\-]?(1[._]?\d|2[._]?\d)', where)
            ver = re.sub(r'^(\d)[._]?(\d)$', r'\1.\2', v.group(1)) if v else ''
            return f'protokół ({name}{" " + ver if ver else ""})'
    return 'SOAP'


def classify_entry(c, mid, m, ta):
    if m['anns'] & ENTRY_ANNOTATIONS: return _label(c, m)
    if ta & {'Endpoint', 'WebService'} and 'public' in ' '.join(c.src(m['file'])[m['sl'] - 1:m['sl'] + 8]): return _label(c, m)
    return None

RULES = []
