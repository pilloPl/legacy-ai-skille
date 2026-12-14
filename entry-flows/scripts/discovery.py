"""Optional repository discovery, computed on the enriched METHOD graph.

Rows reference node IDs in graph.db/overlay.json. They nominate exploration locations,
not domain concepts. Neither a unit projection nor raw class edges are traversed.
"""
from collections import Counter, defaultdict
import re

import networkx as nx

# Method-body signals (Java/C#/TS-like defaults; override with config discovery_state_patterns / discovery_decision_patterns).
# A unit read by many entries but changed by few is typically reference data; reach alone over-ranks it.
STATE_PATTERNS = [
    r'\bthis\.\w+\s*(?:[-+*/]?=)(?!=)',                                   # own field assignment
    r'\.\s*(?:save|saveAll|saveAndFlush|persist|merge|delete\w*|remove|insert\w*|update\w*)\s*\(',  # persistence write
    r'(?i)"[^"]*\b(?:insert\s+into|update\s+\w+\s+set|delete\s+from|merge\s+into)\b',  # SQL write literal
]
DECISION_PATTERNS = [r'\bthrow\s+new\b', r'\bEither\.left\s*\(', r'(?<![\w.])left\s*\(', r'\.invalid\s*\(', r'\bValidation\.invalid\b']
FIELD_DECL = re.compile(r'^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:(?:private|protected|public|transient|volatile)\s+)*(?!return\b)'
                        r'[A-Z][\w.]*(?:<[^;=()]*>)?(?:\[\])?\s+([a-z_]\w*)\s*(?:=[^=].*)?;\s*(?://.*)?$')


def _own_fields(c, owner, cache):
    """Non-final, non-static fields declared directly in the owner type (approximate, line based)."""
    if owner in cache: return cache[owner]
    t = (getattr(c, 'TYPES', None) or {}).get(owner) or c.N.get(owner) or {}
    names = set()
    if t.get('file') and hasattr(c, 'src'):
        for line in c.src(t['file'])[t.get('sl', 1) - 1: t.get('el', 0)]:
            if re.search(r'\b(final|static)\b', line) or '(' in line.split('=')[0]: continue
            m = FIELD_DECL.match(line)
            if m: names.add(m.group(1))
    cache[owner] = names
    return names


def method_signals(c, state_patterns=None, decision_patterns=None):
    """{method_id: {'state', 'decision'}} from the method's own source lines (graph positions, no repository scan)."""
    sp = [re.compile(x) for x in (state_patterns or STATE_PATTERNS)]
    dp = [re.compile(x) for x in (decision_patterns or DECISION_PATTERNS)]
    out, fields = {}, {}
    if not hasattr(c, 'src'): return out
    for mid, m in c.METHODS.items():
        if m.get('synthetic') or m.get('kind') == 'init' or not m.get('file') or not m.get('sl'): continue
        ctor = m.get('owner') in c.N and m['name'] == c.N[m['owner']].get('name')   # construction is not a state change
        body = c.src(m['file'])[m['sl'] - 1: m.get('el') or m['sl']]
        text = '\n'.join(re.sub(r'//.*', '', l) for l in body[1:] or body)   # skip the declaration line
        kinds = set()
        stmts = [l.strip() for l in text.split('\n') if l.strip() not in ('', '{', '}', '};')]
        trivial = len(stmts) <= 2 and all(re.match(r'(this\.)?\w+\s*=[^=]|return\s+this\s*;|return\s+\w+\s*;', x) for x in stmts)
        own = _own_fields(c, m.get('owner'), fields) if m.get('owner') and not trivial else set()
        if not ctor and (not trivial and any(p.search(text) for p in sp) or (own and re.search(r'(?m)^\s*(?:' + '|'.join(map(re.escape, own)) + r')\s*[-+*/]?=(?!=)', text))):
            kinds.add('state')
        if any(p.search(text) for p in dp): kinds.add('decision')
        if kinds: out[mid] = kinds
    return out


def collect(c, reach_all, entries, unit_of, witness_limit=1, exclude_pattern=None, state_patterns=None, decision_patterns=None):
    members, reached, local_entries = defaultdict(set), defaultdict(set), defaultdict(set)
    signals = method_signals(c, state_patterns, decision_patterns)
    state_reach, decision_reach = defaultdict(set), defaultdict(set)
    incoming, outgoing = defaultdict(set), defaultdict(set)
    for mid in c.METHODS:
        members[unit_of(c, mid)].add(mid)
    for entry, nodes in reach_all.items():
        local = unit_of(c, entry)
        local_entries[local].add(entry)
        for unit in {unit_of(c, mid) for mid in nodes if mid in c.METHODS}:
            if unit != local:
                reached[unit].add(entry)
        for mid in nodes:
            ks = signals.get(mid)
            if not ks: continue
            unit = unit_of(c, mid)
            if unit == local: continue
            if 'state' in ks: state_reach[unit].add(entry)
            if 'decision' in ks: decision_reach[unit].add(entry)
    for src, dst in c.G.edges():
        if src not in c.METHODS or dst not in c.METHODS:
            continue
        a, b = unit_of(c, src), unit_of(c, dst)
        if a != b:
            outgoing[a].add(b)
            incoming[b].add(a)

    # Keep bounded witnesses, not every possible path. All entry IDs/counts survive.
    witnesses = defaultdict(list)
    graph = nx.DiGraph(c.G)
    if witness_limit > 0:
        for entry in sorted(entries):
            wanted = {u for u in members if entry in reached[u] and len(witnesses[u]) < witness_limit}
            if not wanted or entry not in graph:
                continue
            paths = nx.single_source_shortest_path(graph, entry)
            for mid, path in paths.items():
                unit = unit_of(c, mid)
                if unit not in wanted:
                    continue
                steps = []
                for a, b in zip(path, path[1:]):
                    edge = next(iter(c.G.get_edge_data(a, b).values()))
                    steps.append(dict(source=a, target=b, rule=edge['src'], line=edge.get('line')))
                witnesses[unit].append(dict(entry_id=entry, method_path=path, steps=steps))
                wanted.remove(unit)
                if not wanted:
                    break

    rows = []
    for unit, ids in members.items():
        es = sorted(reached[unit])
        rows.append(dict(
            unit=unit, method_ids=sorted(ids), entry_ids=es, entries=len(es),
            local_entry_ids=sorted(local_entries[unit]),
            by_channel=dict(Counter(entries[e]['channel'] for e in es)),
            direct_caller_units=sorted(incoming[unit]), outgoing_units=sorted(outgoing[unit]),
            witnesses=witnesses[unit],
            # entries reaching a method of this unit that changes state / decides with an error outcome
            state_change_method_ids=sorted(m for m in ids if 'state' in signals.get(m, ())),
            state_change_entry_ids=sorted(state_reach[unit]), state_change_entries=len(state_reach[unit]),
            decision_method_ids=sorted(m for m in ids if 'decision' in signals.get(m, ())),
            decision_entry_ids=sorted(decision_reach[unit]), decision_entries=len(decision_reach[unit]),
            behaviour_entries=len(state_reach[unit] | decision_reach[unit]),
            technical_name_match=bool(exclude_pattern and exclude_pattern.search(unit)),
        ))
    return sorted(rows, key=lambda row: (-row['entries'], row['unit']))
