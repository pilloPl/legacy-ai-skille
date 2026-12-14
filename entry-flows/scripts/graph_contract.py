"""Lossless JSON handoff of the effective method graph; never deserialize supplied pickle."""
import json
import sqlite3


def projection(graph, methods):
    # Replacement is deliberate: raw index edges are not identical to method edges
    # (initializer remapping, dropped dispatch, parallel rule edges, etc.).
    return dict(schema='entry-flows-projection/1.0', operation='replace-nodes-and-edges',
                nodes=[dict(id=n, **{k: v for k, v in methods.get(n, {}).items() if k != 'id'}) for n in graph],
                edges=[dict(source=u, target=v, key=k, **d) for u, v, k, d in graph.edges(keys=True, data=True)])


def reconstruct(database, overlay):
    import networkx as nx
    patch = overlay.get('method_graph')
    if not patch or patch.get('operation') != 'replace-nodes-and-edges':
        raise ValueError('Old bundle has no lossless method projection; rebuild it, preserving history.')
    # DB supplies original symbol evidence; projection is authoritative for analysed edges.
    with sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True) as db:
        base = {r[0] for r in db.execute('select id from nodes')}
    graph = nx.MultiDiGraph()
    for n in patch['nodes']:
        graph.add_node(n['id'], **n, in_base=n['id'] in base)
    for e in patch['edges']:
        if e['source'] not in graph or e['target'] not in graph:
            raise ValueError('Projection contains a dangling edge.')
        graph.add_edge(e['source'], e['target'], key=e['key'], **{k: v for k, v in e.items() if k not in ('source', 'target', 'key')})
    return graph
