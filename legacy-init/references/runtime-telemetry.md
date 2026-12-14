# Runtime telemetry — what actually fires

Static evidence and people say "changing X probably touches A, B, C". This step does the
business action on the running app and records what fires. It is one more kind of evidence,
next to code, history, tickets, docs and statements: it can confirm a candidate, **question**
it (nothing fired there) or point somewhere no static source pointed.

Our "clicking" is calling the app's HTTP API. No browser automation, no tracing agents, no
code changes. Only the local machine: the app and database you started or found running
locally. Helper: `scripts/runtime_telemetry.mjs` (Node 22, standard library).

Limitation sentence (the script writes it into the Evidence Plan and the calibration block;
keep it verbatim): only HTTP API calls and typical telemetry (application log, database
statement log); only the exercised paths; background jobs and integrations only if they fired
inside an action window; statements inside database functions/triggers are not logged; the user
can extend it (own scenarios, other log sources).

## 1. Get the app running (always try, unless `--no-runtime`)

- Already running locally (probe the documented port, e.g. `curl -s -o /dev/null -w '%{http_code}' localhost:8080/`)? Use it.
- Otherwise start it **the way README/docs say** (docker compose for the database, build and
  run command, demo/dev profile). Override ports or paths only through documented env vars or
  flags. Run the app in the background with its stdout/stderr in
  `<workspace>/telemetry/app.log` (`nohup <cmd> > <workspace>/telemetry/app.log 2>&1 &`, keep the PID). Wait for the
  port or a readiness line; give a slow build a few minutes.
- Fix only the environment (free port, missing local tool you can name to the user). Never
  edit application code or config files in the repo. Never point the app at a non-local database.
- Cannot start after one environment fix, or no local database → skip (see 8).

## 2. Find dev/seed admin credentials in the repo

Look in README/docs, seed and demo data (migrations, `seed`, `demo`, fixtures), docker-compose
env, application config of the dev/demo profile, e2e tests. Prefer the highest-privilege
**seed/demo** account (admin) so every concept is reachable; add a scoped user only when the
goal is about scope/visibility. Record where you found them (file:line), never their value, in
`scenario.json` `notes`. Never ask the user for, or use, credentials of a shared or production
system. None found → skip (see 8).

## 3. Turn on the database statement log (local dev database only)

PostgreSQL in a container:

```bash
docker exec <db-container> psql -U <user> -d <db> -c "ALTER SYSTEM SET log_statement='all'" -c "SELECT pg_reload_conf()"
# at the end: ... -c "ALTER SYSTEM RESET log_statement" -c "SELECT pg_reload_conf()"
```

Source in the scenario: `{"docker": "<db-container>", "format": "postgres"}` (log goes to the
container output) or `{"file": "<server log path>"}`. Other databases: MySQL `SET GLOBAL
general_log=1` with the log file as source; or ORM SQL logging enabled with a documented flag at
start (e.g. Spring `--logging.level.org.hibernate.SQL=debug`), then `"format": "raw"` on the app log.
No statement log possible → still run (HTTP + app log) and say so in `unknowns`.

## 4. Choose actions from the goal and pains

Find endpoints in controllers/routes, the OpenAPI document if served (`/v3/api-docs`,
`/openapi.json`), or the frontend API client. For each business concept or pain of the goal:

- a **read** of it (list, detail), then the **change** the pain talks about (grant/revoke who can
  see/do what, add an entity, move it to another parent, rename, set up a new parent), then a
  **read of the consequence elsewhere** (rights, report, billing, visibility of another user);
- one action = one business step, named in business words (`"Move campsite to another region"`),
  with `concept` = the pain or concept it exercises. Keep 5–15 actions.

Data the scenario needs (an extra entity, a free parent) may be inserted into the **local dev
database** before the run (`psql`), outside any action window; note the SQL in `notes`. Prefer
the API for the changes being observed. Look up IDs with GET + `capture` instead of hardcoding.

## 5. Scenario and run

`<workspace>/telemetry/scenario.json`:

```json
{
  "base_url": "http://localhost:8080",
  "notes": "admin from README.md:96 (demo profile); app started with docker compose + java -jar",
  "settle_ms": 1500,
  "session": {"csrf": {"cookie": "XSRF-TOKEN", "header": "X-XSRF-TOKEN"}},
  "sources": {"app": {"file": "/abs/workspace/telemetry/app.log"},
              "db": {"docker": "myapp-postgres-1", "format": "postgres"}},
  "setup": [
    {"method": "GET", "path": "/api/auth/me"},
    {"method": "POST", "path": "/api/auth/login", "json": {"username": "admin", "password": "{{env:APP_PASSWORD}}"}}
  ],
  "actions": [
    {"id": "list-parents", "name": "List regions", "concept": "regions", "kind": "read",
     "requests": [{"path": "/api/groups?type=REGION", "capture": {"region": "content.[name=North].id"}}]},
    {"id": "move", "name": "Move site to another region", "concept": "moving sites between regions", "kind": "change",
     "requests": [{"method": "PUT", "path": "/api/sites/{{site}}/parent", "json": {"parentId": "{{region}}"}}]}
  ]
}
```

Pass the password as `APP_PASSWORD=… node …run` and reference it as `{{env:APP_PASSWORD}}`, so no
scenario file holds it (stored copies are redacted anyway). Request fields: `method`, `path` (or absolute local `url`), `json` | `form` | `body`, `headers`,
`basic` (`"user:pass"`), `capture` (`{var: "dotted.path"}`, `[key=value]` picks from an array),
`expect` (status list). Cookies are kept; the CSRF cookie is echoed as a header. Non-local URLs
are refused.

```bash
node <skills>/legacy-init/scripts/runtime_telemetry.mjs run --workspace <workspace> --scenario <workspace>/telemetry/scenario.json
```

It writes `telemetry/<run>/` (redacted scenario, `setup-http.json`, per action `http.json`,
`app.log`, `db.log`, `db-statements.json`; `summary.json`; `calibration-runtime.json`) and
registers `art-runtime-<run>` in the Evidence Plan. A failed request stops that action (its
window is still recorded). Fix the scenario and rerun with a new `--run` rather than editing results.

## 6. Compare with the static candidates — confirmations and negative evidence

Write `telemetry/expect.json` from your static candidates: the tables, database functions and
log patterns (class or logger names) each candidate implies, and which actions should reach it:

```json
{"candidates": [{"name": "Rights recalculation", "tables": ["user_rights"], "functions": ["recalc_rights"],
                 "log_patterns": ["RightsService"], "actions": ["move"]}]}
```

```bash
node <skills>/legacy-init/scripts/runtime_telemetry.mjs compare --run-dir <workspace>/telemetry/<run> --expect <workspace>/telemetry/expect.json
```

It writes `comparison.json` and adds `comparison` to `calibration-runtime.json`:

- `reached` / `partly-reached`: what fired, per action and operation;
- `not-reached` and `never_fired`: expected tables/functions/patterns silent during the actions
  that should reach them. This **questions** the candidate: an unused path, a coupling that does
  not bite in practice, or a scenario that missed it. Check the scenario first; never call it dead;
- `baseline-only`: the candidate's only hits are tables read by **every** action (login, session,
  rights lookups on each request; listed in `baseline`). That is background, not confirmation;
  exercise an action that changes the candidate's data before rating it above 1;
- `unclaimed`: tables written / functions called that no candidate expected — the problem may be
  elsewhere. Grep the table/function name in the code to give it a location.

## 7. Into the calibration

- Evidence entry: `{"artifact_id": "art-runtime-<run>", "freshness": "<run> on revision …", "limitations": "<limitation sentence>"}`; the same sentence in `unknowns`.
- `runtime`: the content of `calibration-runtime.json` (the HTML shows actions, tables written/read,
  and the candidate-vs-fired comparison).
- Heuristic `runtime-confirmed` ("what fires when the pain is exercised"). Per candidate:
  `3` its tables were written by the pain's change action; `2` read or partly reached; `1` reached
  only through baseline tables or only by a side action; `0` exercised but nothing fired — say which action and what stayed
  silent, and lower or qualify the candidate's reason ("questioned by runtime: …"); `unknown`
  when no action exercised it. Always cite `art-runtime-<run>` and name the action and tables.
- An unclaimed write with a business meaning becomes a new candidate (code location + telemetry
  evidence) or an unknown.

## 8. Skip and clean up

Skip (`--no-runtime`, app cannot start, no local database, no seed credentials) → one line in
`unknowns`: "Runtime telemetry not collected: <reason>. Would show which tables/functions really
fire for <pains>." and continue.

At the end: reset the statement log setting; stop the app process and containers **you** started
(leave alone anything that was running before). Changes made through the API stay in the local
dev database; say so in the report.
