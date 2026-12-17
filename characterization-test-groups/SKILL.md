---
disable-model-invocation: true
name: characterization-test-groups
description: Characterization tests that survive a change of the model. For 1–3 behaviours of an island (business words), finds the effects people can observe, proposes them as the first question, then writes tests in 4 layers — scenario → DSL → port → driver — where the old system's vocabulary is allowed only in the driver. Forbidden words come from the island's code and SQL (scripts/forbidden-words.mjs, scripts/vocab-check.mjs); every test is green on the old system and broken once (red from the assertion, scripts/break-once.mjs). Use for "write characterization tests for …", "tests that don't lock in the model", "safety net before we change the group/tree mechanism". Not for choosing what to assert in general code — use observable-behavior-test-advisor.
argument-hint: "<island: current-model.json | file list> Behaviours: 1. … 2. …"
---

# characterization-test-groups

Tests written "straight" by AI call the old classes, build trees of groups and assert on parents. They pour concrete
over the very model we want to change. A characterization test says what the business sees, in business words, and
keeps the old model's words in one replaceable place: the driver. When the model changes, you write a new driver; the
scenarios stay.

Input: the island (a concept-explorer `analiza/<area>/<area>-current-model.json`, a file list such as a ```pliki
block, or pasted paths) and 1–3 behaviours. Only a name ("the group island")? Look for
`analiza/*/*-current-model.json`; none → list the files yourself (the mechanism's package, its DAO and DAO
implementation, the SQL file it reads, the main classes that call it) and say so in the report. One run = at most 3 behaviours; the first test sets the shape of every
layer, the next ones copy it. `<skill-dir>` = the directory of this file. Scripts need Node 22, nothing else.

## The four layers

| layer | contains | old vocabulary |
|---|---|---|
| scenario | test methods: given / when / then in domain sentences, a counter-example for every "no" | forbidden |
| DSL | actors and steps in domain words; `given` steps in past tense check their own success; expected values computed from the domain rule | forbidden |
| port | interface of domain operations + value types in and out; a refusal is a result with a reason, not an exception | forbidden |
| driver | implementation of the port for the old system: endpoints, fixtures, users, codes, ids, the old classes | **allowed only here**; no assertions |

Which driver runs is chosen in one place (a factory or the test base class), never inside a test.

## Steps

**1. Conventions.** Find the existing tests closest to the surface you will drive (an endpoint test, a facade
test): base class, how users/data are set up, assertion library, naming, where files live, the exact command that
runs one test class and prints the test count. Follow them; put the four layers in one test package of your own
(e.g. `…/characterization/<topic>/`, the driver in a `legacy` sub-package). Write the run command down.

**2. Forbidden vocabulary from the island.**
```
node <skill-dir>/scripts/forbidden-words.mjs --area <area> --island analiza/<area>/<area>-current-model.json
node <skill-dir>/scripts/forbidden-words.mjs --area <area> --files <list.md> --sql <named-queries.xml or .sql the island reads>
```
It writes `analiza/<area>/forbidden-words.json`: class, method and field names of the island split into words, table
and column names from the island's SQL (only the named queries the island mentions), plus structural words of a
tree model (group, tree, parent, child, subtree, ancestor, root, node, prefix, inherit …). Then edit `allowed`:
a word goes there only when a business person uses it for the same thing without knowing the system (campsite,
card, socket, tariff), always with `"why"`. A word that names a construct of the model (a tree type such as SITE or
STAFF, "manageable", "associated", "attribute") stays forbidden; find a domain word instead. Re-running keeps
`allowed`. Tokenization (`scripts/tokens.mjs`): words split on `_`, digits and camelCase, lowercased, parts under
3 letters dropped, plural folded to singular; comments, strings and file names are checked too.

**3. Observable effects — the first question.** Behaviours arrive generic ("moving a campsite to another region").
Before writing code, find what the business would *notice*:
- Read only the island code on the path of the behaviour. For a change of where something sits in a structure,
  list every rule that reads the structure at run time: what the thing gets from above (settings taken from the
  nearest level that has them, agreements made for a whole region, who is responsible for it) and what is counted
  below. Each is a candidate effect.
- Check the demo/seed data: which candidates would show a *difference* in the example the user gave
  (a setting that exists in the old region but not in the new one, an agreement for one region only).
  A candidate the code supports but the data never exercises is still testable with the test's own data — say so.
- For each candidate: one business sentence, who notices, where (endpoint, screen, report, another role), and
  whether it holds in today's code (with `file:line`). If a behaviour does not hold, say so and offer the nearest
  true one.

Ask the user one question (AskUserQuestion, multi-select): the 3–6 candidates in business words, the 1–2 you
recommend first, marked. Without a user to ask (non-interactive run), take the recommended ones and write that in
the report. Then write 1–2 tests per behaviour, no more.

**4. Scenario, DSL, port first.** Write them for the first behaviour, then:
`node <skill-dir>/scripts/vocab-check.mjs --words analiza/<area>/forbidden-words.json <scenario> <dsl> <port dir>`
(exit 1 lists `file:line:col` of each forbidden word). Fix until clean. Until the driver exists the port has a stub
that throws: the scenario is red, never silently green.

**5. Driver, green on the old system.** Implement the port with the old system. Run the test class; check the
summary says tests ran (a build can report success with 0 tests).

**6. Break it once** (each behaviour): change one `then` — the expected value or the refusal reason — and the test
must go red **from the assertion**, not from an exception; restore; green again.
```
node <skill-dir>/scripts/break-once.mjs --behaviour "<name>" --file <scenario file> --from "<exact text>" --to "<broken>" \
  --cmd "<command running this test class, without -q>"
```
It restores the file byte for byte and appends the verdict to `analiza/break-once.json`
(`red-from-assertion` + `green-after-restore` = OK; `red-from-error`, `still-green` = the `then` is not doing its job).

**7. Report** `analiza/characterization-tests.md` (template below). Run vocab-check once more on the final files,
and once on the driver: the driver must have hits, which shows the vocabulary bites.

## Rules for `given`, `when`, `then`
- `then` = an effect observable through a public surface, preferably **somewhere else than the write**: another
  endpoint, a screen, a report, another role, a new session. Assert on the `when` reply only for a refusal, and then
  also check that nothing changed where it would be seen.
- `given` through the system's API where one exists (create, assign, agree), not SQL or repositories. No API for a
  step → the driver does it as close to the system as it can (fixture, entity, SQL) and the report says so.
- Expected values from the domain rule ("the price of the region"), set by the test in `given` — never read back
  from the system under test and asserted against itself.
- Own data per test: the test creates its campsites, people and cards with its own names and finds them by those
  names. Shared demo data only as an example of the world, never as the state the test depends on. Counts as deltas.
- Every "no" has a matching "yes" in the same world: refused after the move ⇔ accepted before it (or at the new
  place); the twin proves the refusal comes from the move, not from a broken setup.
- A state change the test makes outside the API (e.g. SQL) inside a test transaction: clear the persistence context
  afterwards so the next call reads like a new request.
- Port and DSL never return the old types; the driver maps them to domain values (a reason enum, a price, a yes/no).

## Conventions of the driver

- For every operation of the port, the driver goes the way a person or another system goes: an endpoint, a
  screen. `when` and `then` always; set-up whenever that way exists.
- People, roles and permissions are set-up like any other: look for the way the system gives them before you
  reach for a fixture.
- A step done around the system (a fixture, an entity, SQL) is a claim that this state exists. Write it down in
  the report, one row per operation: what the driver does, why there was no way through the system, and whether a
  person can reach that state through the system at all. "Cannot be reached" is a finding: the scenario stands on
  a world nobody can build.
- No assertions in the driver, and no decisions of the scenario: a default the surface fills in (a date, a
  quantity) is set by the driver to what the DSL sentence means, and noted.

## Report template (`analiza/characterization-tests.md`)
```
# Characterization tests: <area>
## Behaviours
<n>. <business sentence> — holds today: yes/no (<file:line>); observed at: <surface>; chosen because: <difference in data / rule>
## Candidate effects not tested (and why)
## Layers
| layer | path |  (scenario, DSL, port, driver, stub/factory)
## Run
<command> → tests run: N, green on the old system (date)
## Vocabulary check
<command> → clean | hits; allowed words with why
## Break once
| behaviour | then changed (from → to) | broken run | restored run |
## Set-up done around the system
| operation of the port | how (fixture / entity / SQL) | why not through the system | can a person reach this state? |
(write "none" when every operation goes through the system)
## What these tests don't cover
rights and validations outside the scenarios, branches without a test, steps done outside the API, data the tests do not create
```

## Pitfalls
- A refusal may come at opening (not found, no access) instead of at the action: the port returns a refusal either
  way; the driver knows where it happens.
- "Not found" for something outside the user's reach is a refusal reason, not an error; map it in the driver.
- Rules that read a structure through an object graph already loaded in memory may not see a change made by SQL in
  the same transaction: flush and clear in the driver, as a new request would.
- Do not read the whole island; follow the path of the behaviour. Context on a training laptop is small.
