---
disable-model-invocation: true
name: entry-flows
description: >
  Engine (building block): for a target — a concept (entity + DAO/repository), an island of concepts, or their
  database tables — computes every application entry point that reaches it and by which path: HTTP,
  SOAP/protocol (OCPP, OCHP, OCPI), UI, job, queue, event, CLI, plus database-side entries (triggers,
  procedures, DB jobs, migrations). Graph-first on the CodeGraph index (or the same schema built per
  technology); greps only patch what the graph cannot see (SQL, XML wiring, DI). Leaves graph.db and
  overlay.json (added/dropped edges, entries, targets, witness paths, completeness), per class with the top-N
  most-reached classes. Strategies: Java, C#, TypeScript, Python, PHP, PL/SQL, PL/pgSQL, T-SQL, Clipper/Harbour (xBase,
  fallback graph with per-executable resolution). Use when someone
  asks "which entry points reach X", "how do flows get to this table", "where do most job/endpoint/protocol
  flows end up". Output is the enriched graph only — no questions. Not for a retained, versioned graph queried
  by scope with provenance — use code-evidence-graph, which runs this engine.
argument-hint: "<repo> --target <concept|island|tables> [--workdir <dir>]"
---

# entry-flows — entry points → flows → target

## Why graph-first (CodeGraph)

A call graph from CodeGraph gives, in one indexing pass, every symbol, call edge, inheritance edge and framework route
of the whole repository. Computing entry points and flows on that graph is **drastically faster and cheaper** than
discovering them file by file: one SQL read of the index replaces thousands of grep/Read round-trips, and paths are a
graph search, not reading. Therefore:

1. **Entry points are found on the graph.** An entry is a graph node with no production caller whose kind, name,
   signature/return type, owning class header or declaration-line annotations match a strategy rule (`route` nodes,
   `@Scheduled`, `execute()` in a Quartz `Job`, `ActionBean` methods returning `Resolution`, …). No repository-wide
   grep is needed for entries. (CodeGraph stores TS/Python decorators in `nodes.decorators`; Java annotations are not
   stored there, so rules read only the declaration lines of the node itself.)
2. **Greps only patch the graph** — targeted, after the graph exists: SQL strings naming the target tables, SQL
   resources (`.properties`/`.xml` query maps), database scripts, XML wiring (`web.xml`, Quartz triggers, bean files),
   DI registrations the graph cannot resolve. Each patch becomes an overlay edge or target with its rule id.
3. **Fixes to the graph are rules, not ad hoc reading.** Missing edges (dispatch to overrides, overloads, method
   references, inherited Spring Data methods, service locators…) are added by rule modules in `rules/`, each with an
   id, a stage and a `check` used for verification.

## Inputs

- `repo` — repository root.
- Target, in `config.json` (see `config.example.json`):
  - `entities`: `[{name, file, dao_files: [...]}]` — concept(s) of the island;
  - `tables`: `["TBL_X", ...]` — optional; otherwise read from ORM mappings of the entities (`@Table`, `@JoinTable`,
    `*.hbm.xml`, `orm.xml`, …);
  - `extensions`, `test_markers`, `src_prefix`, `project_rules` (optional per-repo rule files in `rules/projects/`).
- `workdir` — where outputs go (default: next to the config). Never write into the audited repository except
  CodeGraph's own `.codegraph/` index.

Run every script with the Python that has `networkx` and `pyyaml` (e.g. `~/.venvs/graphs/bin/python`).

## Step 0 — Detect: can CodeGraph be used? Which strategy?

```
python scripts/detect.py <repo> --workdir <workdir> --apply
```

Reads `strategies/*.md` front matter (languages, detection files and phrases, `codegraph: start | no`, rule modules),
scans the repository's file types and checks the CodeGraph CLI and index (`.codegraph/codegraph.db`, `index_state`,
indexed commit vs `git HEAD`, dirty paths). Writes `detect.json` with `graph_source`:

- **`codegraph`** — at least one matched strategy says `codegraph: start` and the CLI is available. With `--apply` the
  skill **creates** the index when missing (`codegraph init -y <repo>`) or refreshes it when stale (`codegraph sync`).
  Invoking this skill is the decision to index; say in one line that the index was created/refreshed.
- **`fallback`** — no CLI, or no matched strategy starts from CodeGraph (language not supported by CodeGraph, or no
  strategy matches). Then follow the matched strategy's "Fallback" section; if none matches, write a new strategy from
  `strategies/_template.md` first.

## Step 0b — Unit of the result (class by default)

Results are reported per **unit** — `class` by default: which entries reach which target class, flows as a chain of
classes, and observations grouped by class. Reachability itself is computed on the method graph and only then projected onto
units: a class-level graph would glue independent methods of one class into paths that do not exist in the code
(E → `A.m1` → `B.x`, plus an unrelated `B.y` → `C`, would wrongly make C reachable from E).

`detect.json` carries `unit` from the leading strategy. When it is `ask` (a technology without classes, e.g. database
code, or no strategy matched): look at the repository (packages? one routine per file? directories per schema?),
pick the best option from the strategy's `unit_options` (or `class | file | package | module`), and call
**`AskUserQuestion`** with the recommendation first and one line of reasoning per option. Write the answer into the
config as `"unit"`. Never guess silently.

## Step 1 — Graph

- **codegraph:** `python scripts/build_graph.py <config.json>` — reads the index, applies the rule modules (stages
  `nodes → hierarchy → edge_filter → edges → post_edges`), writes `graph.pkl` and `graph-stats.json` (counts per rule).
- **fallback:** produce JSONL nodes/edges exactly as the strategy describes (for database code deterministically:
  `python scripts/extract_sql.py <repo> <workdir>/db.jsonl`) (parsers, declaration regexes, targeted
  greps), load them with `python scripts/fallback_db.py <workdir>/graph.db <strategy-id> items.jsonl`, set
  `"graph_db": "<workdir>/graph.db"` in the config, then run `build_graph.py` as above. Every later step reads it as if
  CodeGraph had built it.

## Step 2 — Entries and flows

```
python scripts/flows.py <config.json>
```

- Entries: production methods with no production caller, classified by `classify_entry` of the loaded rule modules
  (project rules first, then technologies, then CodeGraph routes/dispatchers). Channel examples: `HTTP`, `HTTP (JAX-RS)`,
  `HTTP (servlet)`, `UI (Stripes)`, `SOAP`, `protokół (OCPP 1.6)`, `job (Quartz)`, `job (@Scheduled)`, `kolejka (JMS)`,
  `zdarzenie`, `ręczne (main)`, `dyspozytor (...)`.
- Targets: methods of the entities, their DAO files, and — from `sql_reach.py` — methods executing SQL on the target
  tables (`high`: a SQL literal in the method names the table; `low`: a constant or resource key whose value names the
  table, i.e. dynamically built queries and query maps). Database scripts touching the tables are listed as
  `db_entries` (trigger, procedure/package, view, DB job, migration).
- A flow = an entry from which a target is reachable, with the shortest witness path (`file:line` per hop, rule per
  edge) and the touched targets split into read / write / other.

## Step 3 — Verify and complete

```
python scripts/verify.py <config.json> --sample 100      # witness paths + sampled edges checked in source
python scripts/completeness.py <config.json>             # target users unreachable from any entry
```

Every unreachable user of the target must be explained (test-only, no callers, reflection, framework callback) or
fixed by a new rule — a hole in the graph is a rule to write, not a footnote. Fill `cls` in `unreach.json`.

## Step 4 — Export (always)

```
python scripts/export.py <config.json>
```

Contract of the outputs in `<workdir>/`:

| File | Content |
|---|---|
| `graph.db` | The graph the flows were computed on, in CodeGraph's schema (`nodes`, `edges`, `files`, `unresolved_refs`, `project_metadata`). `graph_source=codegraph`: a consistent snapshot of the CodeGraph index taken at analysis time. `graph_source=fallback`: the graph built by the strategy. Query it with `sqlite3` or point CodeGraph tools at it. |
| `overlay.json` | **Only what is not in `graph.db`**: `unit`, `most_reachable_units` (top N units reachable from the most entries across the whole code, `top_n` default 5, `exclude_units_regex` to drop technical layers), `target_units` (target classes and how many entries reach them, per channel), `units` (classes on entry → target paths), flows with `unit_path`; `added_edges` (rule, `file:line`, note), `dropped_edges` (rule, reason), `synthetic_nodes`, `entries` (node id, channel, routes), `targets` (entity / DAO / SQL with confidence), `db_entries`, `sql_resources`, `flows` (witness path as node ids; steps marked `overlay: true` when the hop is an added edge), `completeness`. Graph nodes appear only as ids — their content is in `graph.db`. |
| `verify-overlay.json`, `overlay-review.json` | Source check of every overlay item and the independent reviewer's verdicts (Step 5). |
| `detect.json`, `graph-stats.json`, `verify.json`, `unreach.json` | Run evidence. |

## Step 4b — Konstrukcja / rola and the HTML report

`export.py` writes `node_labels` into `overlay.json`: for every method node `konstrukcja` (what it IS in the technology:
FUNCTION, pozycja menu, kontroler, serwis, repozytorium, trigger, …), `rola` (what it DOES as a building block:
dyspozytor-menu, dyspozytor, formularz, przeglądanie, walidator, reader, dostawca-danych, handler-błędów, mapowanie,
dostęp-do-celu (zapis/odczyt); several joined with ` + `), `pozycja` (wejście / po drodze / cel) and optional `program`.
Generic defaults live in `scripts/labels.py`; a rule module adds `classify_node(c, mid, m) -> {konstrukcja?, rola?, program?}`
(project rules first). Every strategy file has a "Konstrukcja / rola" table with its evidence. Without evidence: `—`, never a guess.

```
python scripts/html_report.py <config.json> [--out file.html] [--top 15]
```
One self-contained offline page (inline JS/CSS, light and dark): counts (entries per channel, flows, programs, target
units, unreached targets, gaps from `unresolved_refs`), filters (program, channel, target field, write/read, confidence,
search; kept in the URL `#`), a layered diagram of witness paths (boxes „Nazwa — konstrukcja / rola”, columns
wejście → po drodze → cel → pole), a table of rows (program → entry → path → field → write/read → confidence) and a
legend of the values present. A row = shortest call path from one entry to one function touching one target field.
(The script is not called `html.py`: that name would shadow Python's `html` package for every script in `scripts/`.)

## Step 5 — Check the overlay (always)

```
python scripts/verify_overlay.py <config.json> --review-sample 30
```

Everything in `overlay.json` was produced by rules, greps or an LLM — not by the indexer — so every item is checked
again **in the source, without trusting the graph**: added edges (the called name in the whole statement at the
recorded line), entries (channel evidence in the declaration and its annotation block), SQL targets (the table and a
SQL keyword in the method), DB scripts and SQL resources (the table at the line), and — when `graph_source=fallback` —
every edge of `graph.db`, because there the whole graph is a strategy/LLM result. Output `verify-overlay.json`:
`ok` / `fail` / `review`, with `fails`, `review_queue` (items without textual evidence: dispatch by hierarchy,
dispatcher implementations, low-confidence SQL) and a random `review_sample_of_ok`.

Then spawn **one fresh `general-purpose` agent** (never a fork) as the reviewer. Give it only the paths of
`verify-overlay.json`, `overlay.json`, `graph.db` and the repository, and ask it to judge `review_queue` and the `ok`
sample against the code and write `verdict: confirmed | refuted | unclear` with `file:line` per item into
`overlay-review.json`. A `fail` or `refuted` item is fixed at its source — the rule (narrow it), the strategy, or the
fallback JSONL — and Steps 1–5 are re-run; do not hand-edit `overlay.json`.

## Lifecycle and optional discovery

[`code-evidence-graph`](../code-evidence-graph/SKILL.md) owns retained graph runs, frozen
configuration/rules, explicit freshness and saved scoped queries. It reuses this engine;
it does not require `legacy-init`. `legacy-init` is lightweight goal/evidence calibration
and does not build or rank a graph. Use a supplied/refined scope for domain exploration.

With `"discovery": true`, export optionally retains method-level discovery observations
for all production units. Counts and detector signals are navigation hints, not a ranking
of exploration value. A zero signal means not recognised, not absent behaviour. Empty
entities/tables provide no target-specific SQL or completeness evidence. Witnesses are
bounded representatives, not all paths. Do not infer island boundaries from reach.

New overlay version 1.1 includes `method_graph`: an explicit `replace-nodes-and-edges`
projection of the exact effective method multigraph. Use `graph_contract.reconstruct` with
its matching `graph.db`. Replacement preserves all rule removals and transformations;
`dropped_edges` alone is a human-readable partial audit, not a replay algorithm. Do not
union base index calls with this projection. Old overlays require a rebuild for this API.
Textual verification does not establish call semantics: consult run-bound semantic reviews
and unresolved coverage. Never describe a no-path result as proof that no path exists.

## Adding a technology (procedure)

Project-local strategies may live outside this collection. Pass
`--strategies-dir <workspace>/strategies` to `detect.py`; their IDs must be distinct from
built-in strategy IDs (duplicates are rejected). The result records each `strategy_file`.
Local strategy `rules` lists built-in module names; additional executable rules are passed
as absolute paths in the config's `project_rules`. Keep source evidence, checks and review
outcomes with the workspace rules. A user explanation nominates a rule; it does not replace
source verification or the independent overlay review. Do not silently generalise a
project-specific convention into a rule for every repository using that language.

1. Copy `strategies/_template.md` to `strategies/<id>.md`: languages, detection, `codegraph: start | no`, entry kinds
   and how to recognise them on graph nodes, known graph gaps, entity → table mapping, SQL reach, targeted greps,
   fallback.
2. If rules are needed, add `rules/<id>.py` with `DETECT`, `ORDER`, `RULES` (each `{id, title, stage, fn, check?}`),
   `classify_entry(c, mid, m, type_annotations)` and optionally `explain_unreachable`. List it in the strategy's `rules`.
3. Repository-specific wiring goes to `rules/projects/<repo>.py` and the config's `project_rules`.

## Rule extension points and regression tests

- A project rule module may define `CHANNEL_EVIDENCE = [(channel_regex, evidence_regex, 'declaration' | 'file')]`;
  `verify_overlay.py` uses it for project channel names (e.g. an outbox `Sender.send` channel).
- Edges added by a rule with its own source `check` are judged by that check in `verify_overlay.py`
  (publishEvent, scheduler, callbacks). Hierarchy edges (`dispatch`, `cg-interface-impl`) stay in the
  review queue because their check reads the graph, not the source.
- Dispatch keeps only real overrides (`cg_lib.dispatch_ok`): same erased parameter types, non-static,
  target class constructed in production. Drops are recorded as `CG-6b <reason>` in `dropped_edges`.
- A rule module may define `table_access(c, cfg, methods, tables, out)` (called by `sql_reach.scan`, edits the SQL-reach hits
  in place) and `check_target(ctx, table, hit)` (called by `verify_overlay.py`, returns `(status, why)` or None) for table
  access the literal scan cannot see — e.g. xBase `ALIAS->FIELD` in `rules/clipper.py`. Fallback JSONL may carry
  `{"type":"unresolved", …}` rows (dynamic calls) loaded into `unresolved_refs`. A strategy with `dominant_fallback: true`
  wins over CodeGraph strategies when it leads and has >10× their source files.
- Run `python -m unittest discover -s entry-flows/tests -v` after changing rules; each test there
  reproduces a defect found by an independent overlay review.

## Anti-patterns

- Grepping the repository for entry points when a graph exists — find entry nodes on the graph.
- Copying graph content into `overlay.json` — reference node ids; overlay holds only additions and results.
- Leaving an unreachable target user unexplained, or explaining a graph hole instead of writing a rule.
- Treating a `low` SQL reach (constant / query map) as certain; it is a candidate until its use is read.
- Re-indexing silently: state when Step 0 created or refreshed the CodeGraph index.
