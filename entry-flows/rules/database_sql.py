"""Wejścia kodu w bazie danych (strategia: ../strategies/database-sql.md). Graf z extract_sql.py → fallback_db.py.

Rozpoznanie wyłącznie po znacznikach węzła (kolumna decorators), bez czytania plików.
"""
ORDER = 20
DB_EXT = ('.sql', '.pls', '.plsql', '.pkb', '.pks', '.prc', '.fnc', '.trg', '.vw', '.ddl', '.psql', '.tsql')


def DETECT(c):
    return any(f.lower().endswith(DB_EXT) for f in c.all_files)


def classify_entry(c, mid, m, ta):
    a = m['anns']
    if 'trigger' in a:
        on = next((x[3:] for x in a if x.startswith('ON:')), '?')
        return f'trigger (ON {on})'
    if 'db-job' in a: return 'job bazodanowy'
    if 'migration' in a: return 'migracja'
    if 'script' in a: return 'skrypt (ręczne)'
    if 'view' in a: return False          # widok czyta tabele, ale nie jest wejściem
    if 'public' in a: return 'procedura publiczna (wołana spoza bazy?)'
    return None


def classify_node(c, mid, m):
    """konstrukcja of database code (labels.py) from the extractor's node markers; rola: none of its own."""
    a = m.get('anns') or set()
    for mark, k in (('trigger', 'trigger'), ('db-job', 'job bazodanowy'), ('migration', 'migracja'), ('script', 'skrypt'), ('view', 'widok')):
        if mark in a: return dict(konstrukcja=k)
    if m.get('owner') and getattr(c, 'TYPES', {}).get(m['owner']): return dict(konstrukcja='procedura pakietu')
    if m.get('file', '').lower().endswith(DB_EXT): return dict(konstrukcja='procedura')
    return None


RULES = []
