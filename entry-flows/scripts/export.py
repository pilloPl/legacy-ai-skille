"""Krok 5: trwałe wyniki — graph.db (schemat codegraph) + overlay.json (tylko nakładki ponad graph.db).

Użycie: python export.py <config.json>
Wejście: workdir/graph.pkl, flows.pkl, (opcjonalnie) unreach.json, detect.json.

graph.db
  - graph_source=codegraph: migawka indeksu codegraph (.codegraph/codegraph.db) z chwili analizy — to, na czym
    liczyły się przebiegi; codegraph można potem odświeżyć bez utraty spójności z overlay.json
  - graph_source=fallback: graf zbudowany według strategii (fallback_db.py) — już leży w workdir/graph.db
overlay.json — WYŁĄCZNIE to, czego nie ma w graph.db, a dodał ten skill:
  added_edges      krawędzie dołożone regułami (dispatch, przeciążenia, DI, JPA, …) z id reguły i miejscem
  dropped_edges    krawędzie graph.db odrzucone regułami (kolizje nazw, typ odbiorcy …) z powodem
  synthetic_nodes  węzły dopisane (inicjalizatory klas, metody odziedziczone z bibliotek)
  entries          węzły-wejścia z kanałem (klasyfikacja regułami na węzłach grafu)
  targets          cele: metody encji, DAO, metody z SQL na tabelach celu (z pewnością)
  db_entries       skrypty bazodanowe dotykające tabel celu (poza grafem)
  flows            przebiegi wejście → cel: ścieżka świadka po id węzłów graph.db (+ krawędzie overlay)
  unit             jednostka wyniku (domyślnie class); graf liczony na metodach, wynik rzutowany na jednostki
  target_units     jednostki celu (klasy encji/DAO/z SQL) i ile różnych wejść do nich dochodzi, per kanał
  most_reachable_units  top N (cfg top_n, domyślnie 5) jednostek osiągalnych z największej liczby wejść, w całym kodzie
                   (cfg exclude_units_regex odfiltrowuje warstwy techniczne: utils, mapery, logowanie)
  units            ranking jednostek na drogach wejście → cel (ile różnych wejść przez nie przechodzi), rola: cel / po drodze
  completeness     użycia celu nieosiągalne z żadnego wejścia
  node_labels      konstrukcja / rola / pozycja (wejście, po drodze, cel) każdej metody grafu (labels.py)
Węzły i krawędzie z graph.db są w overlay tylko jako odwołania po id — nie powtarza się ich treści.
"""
import sys, os, json, pickle, sqlite3, collections, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_lib as L

FROM_DB = {'codegraph', 'route'}   # krawędzie przeniesione 1:1 z graph.db


def main():
    cfg = L.load_config(sys.argv[1]); W = cfg['workdir']; P = cfg['src_prefix']
    g = pickle.load(open(os.path.join(W, 'graph.pkl'), 'rb')); f = pickle.load(open(os.path.join(W, 'flows.pkl'), 'rb'))
    det = json.load(open(os.path.join(W, 'detect.json'))) if os.path.exists(os.path.join(W, 'detect.json')) else {}
    source = det.get('graph_source') or ('fallback' if os.path.abspath(cfg['graph_db']).startswith(os.path.abspath(W)) else 'codegraph')
    c = L.light_ctx(cfg, g); G, M, N = c.G, c.METHODS, c.N
    out_db = os.path.join(W, 'graph.db')
    if os.path.abspath(cfg['graph_db']) != os.path.abspath(out_db):
        src = sqlite3.connect(cfg['graph_db']); dst = sqlite3.connect(out_db); src.backup(dst)
        dst.execute('insert or replace into project_metadata values(?,?,?)', ('entry_flows_snapshot_of', cfg['graph_db'], int(time.time() * 1000)))
        dst.commit(); dst.close(); src.close()
    db = sqlite3.connect(out_db)
    meta = dict(db.execute('select key,value from project_metadata'))
    in_db = {r[0] for r in db.execute('select id from nodes')}

    def loc(mid):
        m = M.get(mid) or N.get(mid)
        return f"{m['file'].replace(P, '')}:{m['sl']}" if m else None

    def ref(mid):
        m = M.get(mid) or N.get(mid) or {}
        return dict(id=mid, qn=m.get('qn'), at=loc(mid), in_graph_db=mid in in_db)

    added = []
    for u, v, k, d in G.edges(keys=True, data=True):
        if d['src'] in FROM_DB: continue
        mu = M.get(u, {})
        added.append(dict(source=u, target=v, rule=d['src'], at=(f"{mu['file'].replace(P, '')}:{d['line']}" if d.get('line') and mu else loc(u)),
                          note=d.get('note'), source_qn=mu.get('qn'), target_qn=M.get(v, {}).get('qn')))
    dropped = [dict(rule=r, source=x.get('frm'), source_qn=x['src'], target_qn=x['tgt'], at=f"{x['file'].replace(P, '')}:{x['line']}", by=x.get('by'))
               for r, xs in g.get('dropped', {}).items() for x in xs]
    synthetic = [dict(id=i, qn=m['qn'], at=loc(i), kind=('inicjalizator klasy' if m['kind'] == 'init' else m.get('synthetic') or 'syntetyczny'))
                 for i, m in M.items() if i not in in_db]
    rules = {(r['tech'], r['id']): r for r in g.get('rules', [])}
    entries = [dict(**ref(e), channel=i['channel'], routes=i['routes']) for e, i in f['ENTRY'].items()]
    sqlh = f.get('SQL', {}).get('methods', {})
    # konstrukcja / rola / pozycja of every method (labels.py; strategies add classify_node)
    import labels as LB
    trw = f.get('TARGET_RW') or {t: ('zapis' if any(h.get('write') for h in sqlh.get(t, {}).values()) else 'odczyt' if t in sqlh else None)
                                 for t in f['TARGET']}
    on_path = {x for fl in f['flows'] for x in fl.get('on_path_nodes', ())}
    def position(mid):
        return 'wejście' if mid in f['ENTRY'] else 'cel' if mid in f['TARGET'] else 'po drodze' if mid in on_path else LB.NONE
    node_labels = {mid: LB.classify(c, mid, m, trw.get(mid), position(mid)) for mid, m in M.items()}
    targets = []
    for t, (concept, kind, name) in f['TARGET'].items():
        row = dict(**ref(t), concept=concept, kind=kind)
        if t in sqlh: row['sql'] = sqlh[t]
        targets.append(row)
    flows = []
    for fl in f['flows']:
        flows.append(dict(entry=fl['entry'], entry_qn=fl['entry_name'], entry_at=fl['entry_loc'], channel=fl['channel'], routes=fl['routes'],
                          via=fl.get('via'), touched=fl['touched'], unit_path=fl.get('unit_path'), target_units=fl.get('hit_units'),
                          witness_path=fl['path_ids'],
                          witness_steps=[dict(frm=s['frm'], to=s['to'], at=s['at'], rule=s['rule'], overlay=s['rule'] not in FROM_DB, note=s.get('note'))
                                         for s in fl['steps']]))
    # ranking jednostek (domyślnie klas): ile różnych wejść przechodzi przez jednostkę w drodze do celu
    chan = {e: i['channel'] for e, i in f['ENTRY'].items()}
    tu = f.get('TARGET_UNITS', {})
    entry_units = {L.unit_of(c, e) for e in f['ENTRY']}
    units = []
    for u, es in f.get('UNIT_ENTRIES', {}).items():
        units.append(dict(unit=u, label=L.unit_label(c, u), entries=len(es), by_channel=dict(collections.Counter(chan[e] for e in es)),
                          role=('cel' if u in tu else ('wejście' if u in entry_units else 'po drodze')),
                          target=(dict(concept=tu[u]['concept'], kinds=tu[u]['kinds'], methods=tu[u]['methods']) if u in tu else None)))
    units.sort(key=lambda x: (-x['entries'], x['unit']))
    # top N jednostek najczęściej osiągalnych z wejść — po CAŁYM osiągalnym kodzie, niezależnie od celu.
    # Osiągalność z grafu metod rzutowana na jednostki (graf klas sklejałby niezależne metody klasy w fałszywe drogi).
    import re as _re
    top_n = int(cfg.get('top_n', 5)); excl = _re.compile(cfg['exclude_units_regex']) if cfg.get('exclude_units_regex') else None
    reach_units = collections.defaultdict(set)
    for e, rs in f['reach_all'].items():
        for x in rs:
            u = L.unit_of(c, x)
            if u and u != L.unit_of(c, e): reach_units[u].add(e)
    most = [dict(unit=u, label=L.unit_label(c, u), entries=len(es), share=round(len(es) / max(1, len(f['ENTRY'])), 3),
                 by_channel=dict(collections.Counter(chan[e] for e in es)), is_target=u in tu)
            for u, es in reach_units.items() if not (excl and excl.search(u))]
    most.sort(key=lambda x: (-x['entries'], x['unit']))
    discovery = None
    if cfg.get('discovery', False):
        from discovery import collect
        discovery = collect(c, f['reach_all'], f['ENTRY'], L.unit_of,
                            witness_limit=int(cfg.get('discovery_witness_limit', 1)), exclude_pattern=excl,
                            state_patterns=cfg.get('discovery_state_patterns'), decision_patterns=cfg.get('discovery_decision_patterns'))
    target_units = [dict(unit=u, label=L.unit_label(c, u), **v, entries=len(f.get('UNIT_ENTRIES', {}).get(u, [])),
                         by_channel=dict(collections.Counter(chan[e] for e in f.get('UNIT_ENTRIES', {}).get(u, []))))
                    for u, v in sorted(tu.items(), key=lambda kv: -len(f.get('UNIT_ENTRIES', {}).get(kv[0], [])))]
    un = json.load(open(os.path.join(W, 'unreach.json'))) if os.path.exists(os.path.join(W, 'unreach.json')) else None
    unreached_targets = [ref(t) | dict(kind=f['TARGET'][t][1]) for t in f['TARGET'] if t not in set().union(*f['reach_all'].values())] if f['reach_all'] else []
    ov = {
        '$schema_version': 'entry-flows-overlay/1.1',
        'method_graph': __import__('graph_contract').projection(G, {**N, **M}),
        'graph_db': out_db, 'graph_source': source,
        'graph_db_metadata': {k: meta.get(k) for k in ('indexed_at_commit', 'indexed_with_version', 'index_state', 'indexed_by', 'strategy', 'entry_flows_snapshot_of')},
        'repo': cfg['repo'], 'strategies': det.get('strategies', []), 'rules_loaded': g['stats'].get('reguly_zaladowane'),
        'rules': list(rules.values()), 'graph_stats': g['stats'],
        'target_definition': dict(entities=cfg['entities'], tables=f.get('SQL', {}).get('tables', {})),
        'summary': dict(added_edges=len(added), dropped_edges=len(dropped), synthetic_nodes=len(synthetic), entries=len(entries),
                        entries_by_channel=dict(collections.Counter(e['channel'] for e in entries)), targets=len(targets),
                        targets_by_kind=dict(collections.Counter(t['kind'] for t in targets)), flows=len(flows), target_units=len(target_units), units_on_paths=len(units),
                        flows_by_channel=dict(collections.Counter(x['channel'] for x in flows)), db_entries=len(f.get('SQL', {}).get('db_entries', [])),
                        unreached_targets=len(unreached_targets)),
        'added_edges': added, 'dropped_edges': dropped, 'synthetic_nodes': synthetic,
        'entries': entries, 'targets': targets, 'db_entries': f.get('SQL', {}).get('db_entries', []), 'sql_resources': f.get('SQL', {}).get('resources', []),
        'unit': f.get('unit', 'class'), 'most_reachable_units': most[:top_n], 'target_units': target_units, 'units': units,
        'flows': flows,
        'node_labels': node_labels,
        'labels_vocabulary': {k: dict(collections.Counter(v[k] for v in node_labels.values() if v['pozycja'] != LB.NONE).most_common())
                              for k in ('konstrukcja', 'rola', 'pozycja')},
        'completeness': dict(unreached_targets=unreached_targets, users_of_target=un),
    }
    if discovery is not None:
        ov['discovery'] = dict(
            scope='all production method units in the analysed graph, including zero observed external entries',
            entry_count_definition='distinct detected entry node IDs outside the receiving unit; not business processes',
            signal_definition='state_change_entries / decision_entries: distinct entries reaching a method of the unit whose body changes state '
                              '(own field assignment, persistence or SQL write) / decides with an error outcome (throw, left, invalid); heuristic, source-line based',
            witness_limit_per_unit=int(cfg.get('discovery_witness_limit', 1)),
            units=discovery,
        )
    json.dump(ov, open(os.path.join(W, 'overlay.json'), 'w'), indent=1, ensure_ascii=False, default=list)
    print('graph.db:', out_db, f'({os.path.getsize(out_db) // 1024 // 1024} MB, źródło: {source})')
    print('overlay.json:', json.dumps(ov['summary'], ensure_ascii=False))


if __name__ == '__main__':
    main()
