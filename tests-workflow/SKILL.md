---
disable-model-invocation: true
name: tests-workflow
description: Stateful workflow that writes characterization tests for one method or operation of a legacy system, with a live dashboard. Five steps — clients of the method (CodeGraph + reading), observable-behavior-test-advisor answering its own questions from the code in a fresh agent (each answer tagged code or assumption), pick 1–2 effects, characterization-test-groups in a fresh agent, deterministic gates (vocabulary, tests green with count > 0, break once) with up to 2 retries. Use for "/tests-workflow <method>", "write tests for this endpoint step by step", "show the test-writing workflow on a dashboard".
argument-hint: "<method or operation, e.g. setCampsiteDefaultTariff (POST /api/console/tariff/setCampsiteDefaultTariff)> [--auto]"
---

# tests-workflow

One run = one method. Every step writes to `analiza/tests-workflow/state.json` through a script; the dashboard
shows what is deterministic (blue), what an LLM did (violet) and what is the human's call (orange). Answers taken
from code are green, assumptions yellow.

`S=.claude/skills/tests-workflow/scripts`. Siblings (same `.claude/skills/`): `characterization-test-groups`,
`observable-behavior-test-advisor`. Scripts need Node 22, nothing else. All state writes go through
`node $S/state.mjs …` (see its header for every command); never edit state.json by hand.

## 0. Start
```
node $S/state.mjs init --target "$ARGUMENTS" --mode auto|interactive
node $S/dashboard.mjs --open
```
Mode `auto` when the arguments contain `--auto` or nobody can answer (non-interactive run such as `claude -p`,
AskUserQuestion missing or failing); otherwise `interactive`. Method name = the first identifier of the argument.

## 1. Clients of the method — deterministic, then reading
`node $S/state.mjs step clients running`, then
```
node $S/clients.mjs --symbol <methodName>
```
(builds the CodeGraph index with `codegraph init -y` when `.codegraph/` is missing, records every caller as
`source: codegraph` and "CodeGraph: N"). Then find by reading what static analysis misses, and record **each client (one Bash call per client)
as soon as you find it**:
`node $S/state.mjs client --name "<Class.method or screen>" --where <file:line> --source reading --how "<why the graph missed it>" [--kind test]`.
Look for: generic dispatch (`getBean()`, `invoke("<name>", …)` in a generic base class such as `AbstractWebService<T,…>`),
the URL or operation name as a string (frontend screens, generated API schema, scripts), events and listeners,
scheduled jobs, other services. Read only along the method's path. Close with
`step clients done --note "CodeGraph N, reading M"`.

## 2. Advisor in a fresh context — auto-answer
`step advisor running`. Spawn ONE subagent (Agent tool) with this brief, filled in:
> Read `.claude/skills/observable-behavior-test-advisor/SKILL.md` and apply it to `<method>` (`<file:line>` of each layer
> from step 1, clients: `<list>`). Nobody will answer your questions: you answer them yourself from the code.
> At every point where the advisor would ask the user, FIRST run
> `node $S/state.mjs ask --id q<N> --q "<question, one sentence>"`, THEN look for the answer, THEN run
> `node $S/state.mjs answer --id q<N> --a "<answer, one or two sentences>" --source code --where <file:line>` — or
> `--source assumption` when only the business could tell (intent, who cares, what is a bug). Each `ask`, each
> `answer` and each `effect` is its own Bash call with nothing else in it, and between `ask` and `answer` you read
> the code for that answer (the state script refuses batches). 6–10 questions. Then list 3–6 observable effects — what people can see after the operation, where
> (endpoint / screen / report / another role), by whom — each with
> `node $S/state.mjs effect --id e<N> --text "<business sentence>" --where "<surface>" --who "<role>" [--recommended]`,
> marking the 1–2 you recommend testing first (an effect seen somewhere else than the write, and one refusal with its
> unchanged twin if the operation refuses). No refactoring advice. Write your full analysis to
> `analiza/tests-workflow/advisor.md`. Return: effect ids with one line each, which are recommended and why.

`step advisor done --note "<n> questions: code X, assumption Y; <k> effects"`.

## 3. Pick effects
`step pick running`. Interactive: AskUserQuestion (multi-select) with the effects, recommended ones marked;
`pick --ids … --by human`. Auto: take the recommended ones, `pick --ids … --by auto --note "picked automatically: advisor recommendation"`.
`step pick done`.

## 4. Tests in a fresh context
`step tests running`. Spawn ONE subagent with:
> Read `.claude/skills/characterization-test-groups/SKILL.md` and follow its steps 1, 2, 4 and 5 for these effects
> (its step 3 is done: the effects are chosen): `<picked effects: text, where, who>`; advisor analysis:
> `analiza/tests-workflow/advisor.md`. Scripts: `.claude/skills/characterization-test-groups/scripts/`, area `tests-workflow`.
> Forbidden island: `<the mechanism under the method: its classes, DAO, SQL>`. Allowed words, with why:
> `<business words of the operation>`. Register each test file right after writing it, one Bash call per file:
> `node $S/state.mjs test --file <path> --layer scenario|dsl|port|driver|other`; and note each milestone
> (vocabulary built, scenario red on the stub, driver green, vocab-check clean) with `node $S/state.mjs log "<one line>"`.
> For every operation of the port the driver does around the system (a fixture, an entity, SQL; people and roles
> included), register it so it shows on the dashboard, two Bash calls:
> `node $S/state.mjs ask --id s<n> --q "Set-up around the system: <operation> is done by <fixture/entity/SQL>. Can a person reach this state through the system?"`
> then `node $S/state.mjs answer --id s<n> --a "<yes, through …: file:line | no way found: …>" --source assumption`.
> Get the test class green on the old system yourself (tests run > 0). Do not run break-once: write
> `analiza/tests-workflow/gates.json` — `{"words": "analiza/tests-workflow/forbidden-words.json", "check": [scenario, dsl, port…],
> "cmd": "<one test class, prints Surefire summary, no -q>", "break": [{"behaviour", "file", "from", "to"}]}`,
> one `break` per behaviour: an exact `then` text (expected value or refusal reason) and its broken version.
> Return the file list, the run command and its last summary line.

Example of the island/allowed split (campsite-power, pricing operations): forbidden = the group-attribute
mechanism (group, parent, tree, attribute, GroupAttributeHelper, DefaultTariffService internals, its DAO and SQL);
allowed = tariff, price, default, campsite, socket, pedestal, market — words a campsite manager uses for the same
thing without knowing the system.

`step tests done`.

## 5. Gates — deterministic
```
node $S/gates.mjs
```
vocab-check exit 0 → test command green with tests run > 0 → break-once red from the assertion, then green after
restore. Stops at the first red gate and prints its log tail (full log in `analiza/tests-workflow/gates/`).
Red → `node $S/state.mjs attempt --note "<gate>: <evidence>"`, `step tests running`, send the gate output to the
same step-4 agent (SendMessage) or a fresh one with the brief + output, `step tests done`, gates again.
At most 2 retries; still red → `finish --status stopped --note "<gate> red after 2 retries: needs a human"` and stop.

## End
```
node $S/state.mjs finish --status done
node $S/state.mjs report
```
`report.md` comes from the state (steps with times, clients, questions, effects, pick, tests, gates). Add at most
3 lines under `## Notes`: what a human should check first (assumptions that decide a test). Reply with the report
path and the gate results.

## Pitfalls
- Write every question to the state before answering it, and every client as soon as found: the dashboard is the
  point of the run, a batch at the end shows nothing. `state.mjs` refuses a finding written less than 2 s after the
  previous one of its kind, and an answer less than 2 s after its question.
- An assumption is not a weaker code answer: it marks a business decision someone must confirm.
- Maven multi-module: `-am` together with `-Dtest` can put two test applications on one classpath; install the
  modules once (`-DskipTests install`) and run the test with `-pl <module>` only.
- Tests run: 0 is red. A build can say SUCCESS with no tests.
