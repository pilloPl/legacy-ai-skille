"""Krok 0: czy można użyć codegraph i które strategie technologii pasują do repo.

Użycie: python detect.py <repo> [--workdir <dir>] [--apply] [--strategies-dir <dir>]
  --apply  wykonuje akcję na indeksie: `codegraph init -y` gdy brak indeksu, `codegraph sync` gdy nieaktualny.
Wynik: <workdir>/detect.json + podsumowanie na stdout. Nic nie zmienia w kodzie repo (indeks to katalog .codegraph/).

Decyzja `graph_source`:
  codegraph   – indeks jest i obejmuje języki pasujących strategii z `codegraph: start`
  fallback    – codegraph niedostępny albo żadna pasująca strategia nie startuje od codegraph;
                graf buduje się według strategii do graph.db w tym samym schemacie (fallback_db.py)
"""
import sys, os, json, re, glob, sqlite3, subprocess, collections, fnmatch
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
STRAT_DIR = os.path.join(os.path.dirname(HERE), 'strategies')
SKIP_DIRS = {'.git', '.codegraph', 'node_modules', 'target', 'build', 'dist', 'out', 'bin', 'obj', '.idea', '.gradle', 'vendor', '__pycache__', '.venv', 'venv'}
# rozszerzenia obsługiwane przez codegraph 1.6.2 (README → Supported Languages)
CODEGRAPH_EXT = {'.ts', '.tsx', '.js', '.jsx', '.mjs', '.ets', '.py', '.go', '.rs', '.java', '.cs', '.php', '.rb', '.c', '.h', '.cpp', '.hpp', '.cc',
                 '.m', '.mm', '.metal', '.cu', '.cuh', '.swift', '.kt', '.kts', '.scala', '.sc', '.dart', '.svelte', '.vue', '.astro', '.liquid',
                 '.pas', '.dpr', '.dpk', '.lpr', '.lua', '.R', '.r', '.luau', '.cfc', '.cfm', '.cfs', '.cbl', '.cob', '.cpy', '.vb', '.erl', '.hrl',
                 '.sol', '.tf', '.tfvars', '.tofu', '.nix'}


def load_strategies(extra_dir=None):
    out = []
    paths = sorted(glob.glob(os.path.join(STRAT_DIR, '*.md')))
    if extra_dir:
        paths += sorted(glob.glob(os.path.join(os.path.expanduser(extra_dir), '*.md')))
    seen = set()
    for p in paths:
        if os.path.basename(p).startswith('_'): continue
        with open(p, encoding='utf-8') as stream:
            txt = stream.read()
        m = re.match(r'^---\n(.*?)\n---\n', txt, re.S)
        if not m: continue
        meta = yaml.safe_load(m.group(1))
        if meta['id'] in seen:
            raise ValueError(f"Duplicate strategy id {meta['id']}: local strategies must have distinct IDs")
        seen.add(meta['id'])
        meta['file'] = os.path.abspath(p); out.append(meta)
    return out


def scan(repo, max_text_files=6000):
    ext = collections.Counter(); names = set(); text_files = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            e = os.path.splitext(f)[1].lower(); ext[e] += 1; names.add(f)   # .PRG == .prg (xBase repos mix case)
            rel = os.path.relpath(os.path.join(root, f), repo); names.add(rel)
            if e in CODEGRAPH_EXT or e in {'.xml', '.sql', '.prg', '.ch', '.properties', '.yml', '.yaml', '.json', '.gradle', '.csproj'}:
                text_files.append(rel)
    return ext, names, text_files[:max_text_files] if len(text_files) > max_text_files else text_files


def grep_any(repo, files, needles, limit=200000):
    if not needles: return {}
    hits = collections.Counter(); budget = limit
    for rel in files:
        try:
            t = open(os.path.join(repo, rel), encoding='utf-8', errors='ignore').read(budget if budget < 200000 else 200000)
        except Exception:
            continue
        for n in needles:
            if n in t: hits[n] += 1
    return dict(hits)


def codegraph_state(repo):
    st = dict(cli=None, index=False, state=None, indexed_commit=None, head=None, fresh=None, dirty_paths=0, db=os.path.join(repo, '.codegraph', 'codegraph.db'))
    try:
        st['cli'] = subprocess.run(['codegraph', '--version'], capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        st['cli'] = None
    if os.path.exists(st['db']):
        st['index'] = True
        try:
            db = sqlite3.connect(st['db']); md = dict(db.execute('select key,value from project_metadata'))
            st['state'] = md.get('index_state'); st['indexed_commit'] = md.get('indexed_at_commit')
            dp = md.get('indexed_dirty_paths')
            if dp: st['dirty_paths'] = len(json.loads(dp).get('paths', []))
            st['nodes'] = db.execute('select count(*) from nodes').fetchone()[0]
            st['languages'] = dict(db.execute('select language,count(*) from files group by language order by 2 desc limit 15'))
        except Exception as e:
            st['error'] = str(e)
    try:
        st['head'] = subprocess.run(['git', '-C', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        pass
    if st['index'] and st['head'] and st['indexed_commit']:
        st['fresh'] = st['head'] == st['indexed_commit']
    return st


def main():
    args = sys.argv[1:]
    if not args: sys.exit(__doc__)
    repo = os.path.abspath(os.path.expanduser(args[0]))
    W = os.path.expanduser(args[args.index('--workdir') + 1]) if '--workdir' in args else os.getcwd()
    apply = '--apply' in args
    os.makedirs(W, exist_ok=True)
    ext, names, text_files = scan(repo)
    extra_dir = args[args.index('--strategies-dir') + 1] if '--strategies-dir' in args else None
    strategies = load_strategies(extra_dir)
    needles = sorted({n for s in strategies for n in (s.get('detect', {}) or {}).get('text', [])})
    texthits = grep_any(repo, text_files, needles)
    matched = []
    for s in strategies:
        d = s.get('detect', {}) or {}
        lang_files = sum(ext[e] for e in s.get('languages', []))
        file_hit = [g for g in d.get('files', []) if any(fnmatch.fnmatch(os.path.basename(n), g) or fnmatch.fnmatch(n, g) for n in names)]
        text_hit = {n: texthits[n] for n in d.get('text', []) if n in texthits}
        score = (1 if lang_files else 0) + len(file_hit) + len(text_hit)
        need_lang = bool(s.get('languages'))
        if (lang_files or not need_lang) and (file_hit or text_hit):
            matched.append(dict(id=s['id'], codegraph=s.get('codegraph'), unit=s.get('unit', 'ask'), lang_files=lang_files, files=file_hit, text=text_hit, score=score,
                                dominant_fallback=bool(s.get('dominant_fallback')),
                                rules=s.get('rules', []), strategy=os.path.relpath(s['file'], os.path.dirname(HERE)),
                                strategy_file=s['file']))
    matched.sort(key=lambda m: -m['score'])
    cg = codegraph_state(repo)
    supported = sum(n for e, n in ext.items() if e in CODEGRAPH_EXT)
    starts = [m for m in matched if m['codegraph'] == 'start']
    # A strategy with `dominant_fallback: true` (e.g. clipper) that leads the match and has >10x the source files of all
    # CodeGraph strategies wins: a few incidental .js/.py files must not send an xBase repo to CodeGraph.
    lead_fb = matched[0] if matched and matched[0]['codegraph'] != 'start' and matched[0]['dominant_fallback'] else None
    dominated = bool(lead_fb and starts and lead_fb['lang_files'] > 10 * sum(m['lang_files'] for m in starts))
    if dominated: starts = []
    action = None
    if starts and cg['cli']:
        source = 'codegraph'
        if not cg['index']: action = ['codegraph', 'init', '-y', repo]
        elif cg['state'] != 'complete' or cg['fresh'] is False: action = ['codegraph', 'sync', repo]
    else:
        source = 'fallback'
    reasons = []
    if not cg['cli']: reasons.append('brak CLI codegraph na PATH')
    if dominated: reasons.append(f"strategia {lead_fb['id']} (dominant_fallback) przeważa nad strategiami codegraph — fallback")
    elif not starts: reasons.append('żadna pasująca strategia nie ma codegraph: start')
    if cg['index'] and cg['fresh'] is False: reasons.append(f"indeks z {cg['indexed_commit'][:8]}, HEAD {cg['head'][:8]}")
    if cg['dirty_paths']: reasons.append(f"indeks robiony przy {cg['dirty_paths']} niezacommitowanych plikach")
    applied = None
    if apply and action:
        r = subprocess.run(action, capture_output=True, text=True)
        applied = dict(cmd=' '.join(action), rc=r.returncode, tail=(r.stdout + r.stderr)[-1500:])
        cg = codegraph_state(repo)
    # jednostka wyniku: z najlepiej pasującej strategii; brak strategii albo technologia bez klas → ask (SKILL.md, Krok 0b)
    lead = (starts[0] if (source == 'codegraph' and starts) else (matched[0] if matched else None))
    unit = lead['unit'] if lead else 'ask'
    out = dict(repo=repo, graph_source=source, unit=unit, graph_db=(cg['db'] if source == 'codegraph' else os.path.join(W, 'graph.db')),
               codegraph=cg, index_action=(' '.join(action) if action else None), index_action_applied=applied,
               strategies=matched, rules=sorted({r for m in (starts if source == 'codegraph' else matched) for r in m['rules']}),
               files_by_ext=dict(ext.most_common(25)), codegraph_supported_files=supported, notes=reasons)
    json.dump(out, open(os.path.join(W, 'detect.json'), 'w'), indent=1, ensure_ascii=False)
    print('graph_source:', source, '| graph_db:', out['graph_db'], '| jednostka:', unit)
    print('strategie:', [(m['id'], m['codegraph']) for m in matched])
    print('reguły:', out['rules'])
    print('akcja na indeksie:', out['index_action'], '| wykonana:' if applied else '', applied['rc'] if applied else '')
    for r in reasons: print(' -', r)


if __name__ == '__main__':
    main()
