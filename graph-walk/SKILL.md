---
name: graph-walk
description: >
  The second pass of an impact analysis. Call it last: first read the code and work out your answer (what the
  change touches, which files, which tests), and only then load this skill, before you write the final answer.
  It checks your draft against the dependency graph of this repository and adds what reading does not show.
  The graph is one SQLite file: a CodeGraph index plus the edges a parser cannot resolve (events sent on the
  in-process event bus, beans fetched with getBean(), dispatch chosen at runtime). Every edge carries its
  source: static, rule or llm, and a file:line as evidence. Use it for: "what do I have to test before I change
  X", "blast radius of X", "who calls X", "what happens after X", "how does A reach B", "how do I get to X",
  "how do I trigger X", "which edges did the parser miss". Deterministic: the same file gives the same answer.
  It does not replace reading what a method does, and it does not build the graph from scratch.
allowed-tools: Bash(node *) Read Grep Glob
---

# graph-walk

One script over one SQLite file. The file is `data/graph.db` in this skill's directory; the script is
`scripts/graph.mjs`. Node 22.13+, nothing to install.

```bash
node <this skill's directory>/scripts/graph.mjs <command> [arguments]
```

Run one command per Bash call, written out in full as above: no `;`, no `&&`, no shell variables. A single
`node …` call is approved by this skill; a chained one stops and asks the user for permission.

## Commands

| Command | What you get |
|---|---|
| `blast <symbol>` | What to test before changing the symbol: entries that reach it, outbound calls it reaches, events on the way, tests that exist. Each line says whether a parser alone sees it. Start here. |
| `upstream <symbol>` | Entries (http endpoints, scheduled jobs) that reach the symbol, with a shortest path each |
| `downstream <symbol>` | Outbound calls, events with no listener and classes the symbol reaches |
| `path <from> <to>` | The shortest path between two symbols, hop by hop, with the evidence of every hop |
| `route <symbol>` / `route <from> <to>` | How to get there, as a drawing: the way from every entry hop by hop, the part all entries share drawn once. Each hop names its mechanism (call, `getBean()`, event on the bus, own thread, runtime dispatch) and its condition: `when: … [llm]` where the graph has one, `when: ?` where it has none |
| `tests <symbol>` | Tests around the symbol: those that call it, those that call the methods it uses in its own class, those that call the far side, and the far-side methods no test calls |
| `callers <symbol>` / `callees <symbol>` | Direct neighbours |
| `edges --source rule\|llm\|static [--rule <name>]` | Edges by source. `rule` and `llm` are what a parser does not have |
| `gaps` | Where the graph stops: events nobody listens to, dynamic sites no rule resolves |
| `tags [entry\|outbound\|no-listener]` | Nodes carrying a tag |
| `find <text>` | Nodes whose name contains the text |
| `schema` | Tables, columns, sources, rules, tags, counts |
| `sql "<select ...>"` | Any read-only query |
| `help` | This list with the options |

`<symbol>` is `Class`, `Class.method` or `method`. When a name is not unique the script lists the candidates;
repeat with the package, for example `card::Authorization`.

Options: `--static-only` walks as a parser would (compare it with the default to see what the rules add),
`--tests` includes test code, `--all` prints long lists in full, `--depth <n>`.

## Where an edge comes from

- `static`: the parser found the call in the source. A few are the parser's own guesses and say so
  (`codegraph:interface-impl`: a call through an interface goes to every implementation).
- `rule`: a project rule added it. `event-bus`: a method that sends an event reaches the listener of the same
  event type. `event-task`: a listener runs its task on its own thread. `webservice-bean`: a web service calls
  its service through `getBean()`. `getter-chain`: `a.getX().m()` goes to the class every `getX()` returns.
- `llm`: an LLM read the code and proposed the edge. It was kept only if both ends exist and the quoted line is
  in the file.

## Conditions on edges

The graph also keeps, for the edges on the routes from the entries, the condition under which the call is made.
An LLM read each one in the calling method. A condition was kept only if the text it quotes stands on the given
line inside that method; `always` has nothing to quote and is the LLM's word. `route` prints them as
`when: <condition>   [llm, line N]`. A condition belongs to one call site: another branch of the same method may
make the same call under a different condition. The table is `cond (edge, text, evidence, quote, source)`.

## How to answer with it

1. Come here with a draft: the files, the tests and the risks you found by reading the code, as you would
   without the graph. If you have no draft yet, stop and read first: the symbol being changed, its class, its
   direct callers and the tests next to it. Note what the code does and in what order: transactions,
   conditions, exceptions, what is sent before what is saved. The graph knows who calls whom. It does not know
   any of that.
2. Run `blast` on what is being changed, and `callers` on every other method of the same class the change may
   touch. Read the lines marked `not in a parser's graph` first: those are the places a reader of the changed
   method does not see.
3. Compare with the draft and add what the draft lacks: entries, far effects, the tests of the far side. Remove
   nothing from the draft because the graph does not show it. What a method reads, and in what order things
   happen, is not in the graph.
4. Open the `file:line` of each hop you add and confirm it in the code. The graph says where to look; the code
   says what happens there.
5. Before you write that something has no test, look for the test in the code. `tests` lists only the tests
   that call the symbol, the methods of its class or the far side directly. A test that reaches the symbol
   through one of its callers, for example a test of the method that sends the event, is not on that list.
6. In the answer, a list of files is the draft's list plus the files the graph added. Put `(graph)` after
   every file that is there only because of the graph, so the reader sees what the second pass changed.
7. Say what the graph does not know: run `gaps`. The file was built from the commit `schema` prints; code
   changed after that commit is not in it.
8. End the answer with the commands you ran on the graph, so the reader sees the graph was used and can run
   them again. Write the line `graph-walk: commands run`, then one command per line, in full, each with a few
   words on what it gave:

   ```
   graph-walk: commands run
   - blast WelcomeCardAdoptionService.checkAndAdopt: 4 entries, 2 outbound calls, 7 test classes
   - gaps: 2 dynamic sites no rule resolves
   ```

## How to answer "how do I get there"

For questions like "how do I get to X", "how do I trigger X", "which request ends in X":

1. Run `route <symbol>` (or `route <from> <to>`). Put the drawing in the answer as the script printed it. Don't
   redraw it and don't drop hops: the drawing is the graph's part and is the same every time.
2. Go through the conditions. Open the line of every `when:` marked `[llm]` you rely on and confirm it. Fill in
   every `when: ?` yourself: the condition that makes the call go this way and the parameter values that satisfy
   it (a status, a setting, an argument); `always` when the call is unconditional. When the code doesn't tell,
   leave the `?` and say what is missing. Mark what you filled in with `[read]`.
3. Put the conditions of one entry together and say whether the route can be taken at all. A route can be in
   the graph and still never be taken: one hop needs a value that an earlier hop never produces.
4. Under the drawing give one concrete way in: the entry, the parameters of the request and the state the
   system has to be in.

## How the file was built

`scripts/build.mjs` copies the nodes and edges of a CodeGraph index, runs the project rules, adds the edges from
`data/llm-edges.json` that pass its check and the conditions from `data/llm-conditions.json` that pass theirs. Nothing else writes to the file, so a rebuild from the same commit
and the same JSON gives the same graph:

```bash
node <this skill's directory>/scripts/build.mjs --repo . --out graph.db --llm <this skill's directory>/data/llm-edges.json --conditions <this skill's directory>/data/llm-conditions.json
```
