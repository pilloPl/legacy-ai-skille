"""Fallback: graph.db w schemacie codegraph, zbudowany według strategii technologii (gdy codegraph nie da się użyć).

Użycie: python fallback_db.py <graph.db> <strategy-id> <items.jsonl> [<items2.jsonl> ...]

Każdy wiersz JSONL to węzeł albo krawędź – te same pola co tabele nodes/edges codegraph:
  {"type":"node","id":"method:Foo.bar","kind":"method","name":"bar","qualified_name":"Foo::bar",
   "file_path":"src/foo.rb","language":"unknown","start_line":10,"end_line":40,"signature":"bar(a,b)",
   "decorators":["@entry"]}
  {"type":"edge","source":"method:Foo.bar","target":"method:Baz.qux","kind":"calls","line":12,
   "metadata":{"by":"strategy:<id>","evidence":"grep DO QUX"}}
  {"type":"unresolved","from":"method:Foo.bar","name":"&cFun","kind":"macro","line":12,"file_path":"src/foo.prg",
   "candidates":[]}    → tabela unresolved_refs (wywołania dynamiczne, nierozwiązane odwołania; jak w codegraph)
Dozwolone kind węzłów jak w codegraph: file, class, interface, enum, record, method, function, field, constant, route.
Krawędzie: calls, instantiates, references, extends, implements, contains.
Wpisy JSONL produkuje agent według strategii (grepy, parsery, czytanie kodu); ten skrypt tylko waliduje i ładuje.
Kolejne kroki (build_graph, flows, …) czytają graph.db tak, jakby był indeksem codegraph.
"""
import sys, os, json, sqlite3, time

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_KINDS = {'file', 'class', 'interface', 'enum', 'record', 'method', 'function', 'field', 'constant', 'route', 'namespace', 'struct', 'variable'}
EDGE_KINDS = {'calls', 'instantiates', 'references', 'extends', 'implements', 'contains', 'imports'}


def main():
    if len(sys.argv) < 4: sys.exit(__doc__)
    dbp, strategy, files = sys.argv[1], sys.argv[2], sys.argv[3:]
    if os.path.exists(dbp): os.remove(dbp)
    db = sqlite3.connect(dbp); db.executescript(open(os.path.join(HERE, 'codegraph_schema.sql')).read())
    now = int(time.time() * 1000); nodes, edges, bad, unres = {}, [], [], []
    for f in files:
        for i, line in enumerate(open(f, encoding='utf-8'), 1):
            line = line.strip()
            if not line: continue
            o = json.loads(line)
            if o.get('type') == 'node':
                if o.get('kind') not in NODE_KINDS or not o.get('id') or not o.get('file_path'): bad.append(f'{f}:{i} węzeł'); continue
                nodes[o['id']] = o
            elif o.get('type') == 'edge':
                if o.get('kind') not in EDGE_KINDS: bad.append(f'{f}:{i} krawędź kind'); continue
                edges.append(o)
            elif o.get('type') == 'unresolved':
                unres.append(o)
    for o in nodes.values():
        db.execute('insert into nodes(id,kind,name,qualified_name,file_path,language,start_line,end_line,start_column,end_column,signature,decorators,return_type,updated_at) '
                   'values(?,?,?,?,?,?,?,?,0,0,?,?,?,?)',
                   (o['id'], o['kind'], o.get('name', o['id']), o.get('qualified_name', o.get('name', o['id'])), o['file_path'], o.get('language', 'unknown'),
                    o.get('start_line', 1), o.get('end_line', o.get('start_line', 1)), o.get('signature'), json.dumps(o.get('decorators', [])), o.get('return_type'), now))
    files_seen = {}
    for o in nodes.values(): files_seen.setdefault(o['file_path'], o.get('language', 'unknown'))
    for p, lang in files_seen.items():
        db.execute('insert or ignore into files(path,content_hash,language,size,modified_at,indexed_at,node_count) values(?,?,?,?,?,?,?)', (p, '', lang, 0, now, now, 0))
    ne = 0
    for e in edges:
        if e['source'] not in nodes or e['target'] not in nodes: bad.append(f"krawędź do nieznanego węzła {e['source']} -> {e['target']}"); continue
        md = dict(e.get('metadata') or {}); md.setdefault('by', 'strategy:' + strategy)
        db.execute('insert or ignore into edges(source,target,kind,metadata,line,provenance) values(?,?,?,?,?,?)',
                   (e['source'], e['target'], e['kind'], json.dumps(md), e.get('line'), 'entry-flows:' + strategy)); ne += 1
    nu = 0
    for u in unres:
        if u.get('from') not in nodes: bad.append(f"unresolved z nieznanego węzła {u.get('from')}"); continue
        db.execute('insert into unresolved_refs(from_node_id,reference_name,reference_kind,line,col,candidates,file_path,language,status,name_tail) '
                   'values(?,?,?,?,0,?,?,?,?,?)',
                   (u['from'], u.get('name', '?'), u.get('kind', 'dynamic'), u.get('line') or 0, json.dumps(u.get('candidates', [])),
                    u.get('file_path', nodes[u['from']]['file_path']), nodes[u['from']].get('language', 'unknown'), 'unresolved',
                    str(u.get('name', '?'))[-40:])); nu += 1
    for k, v in (('index_state', 'complete'), ('indexed_by', 'entry-flows fallback'), ('strategy', strategy)):
        db.execute('insert or replace into project_metadata values(?,?,?)', (k, v, now))
    db.execute('insert into schema_versions values(11,?,?)', (now, 'entry-flows fallback in codegraph schema'))
    db.commit()
    print(f'graph.db: {len(nodes)} węzłów, {ne} krawędzi, {nu} nierozwiązanych odwołań, odrzucone {len(bad)}')
    for b in bad[:30]: print('  ', b)


if __name__ == '__main__':
    main()
