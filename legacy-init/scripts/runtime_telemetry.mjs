// Exercise a locally running app through its HTTP API and record what fires: per action a time window,
// the app log lines and the database statements from that window, plus the tables/functions they touch.
// Light correlation only (action -> window -> raw lines); no tracing. Node 22, standard library only.
// Usage: node runtime_telemetry.mjs run --workspace <workspace> --scenario <scenario.json> [--run <id>] [--artifact-id <id>]
//        node runtime_telemetry.mjs compare --run-dir <workspace>/telemetry/<run> --expect <expect.json>
//        node runtime_telemetry.mjs sql-tables "<sql>"       (debug: tables/functions found in one statement)
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { read, write, resolvePath } from '../../_shared/analysis_artifacts.mjs';

export const LIMITATION = 'Runtime telemetry covers only HTTP API calls made by the agent and typical telemetry '
  + '(application log, database statement log); it sees only the paths that were exercised; background jobs and '
  + 'integrations appear only if they fired inside an action window; statements run inside database functions and '
  + 'triggers are not in the statement log. The user can extend it (own scenarios, other log sources).';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const iso = ms => new Date(ms).toISOString();
const slug = s => String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 48) || 'action';
const SECRET = /pass(word)?|secret|token|authorization|api[-_]?key/i;

export function redact(value) {
  if (Array.isArray(value)) return value.map(redact);
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, SECRET.test(k) && typeof v !== 'object' ? '***' : redact(v)]));
  return value;
}

// ---------- HTTP session: cookie jar, CSRF echo, {{var}} templates, captures ----------

export function fill(value, vars) {
  if (typeof value === 'string') {
    const whole = value.match(/^\{\{(\w+)\}\}$/);
    if (whole && whole[1] in vars) return vars[whole[1]]; // keep the captured type (number, object)
    return value.replace(/\{\{env:(\w+)\}\}/g, (m, k) => process.env[k] ?? m) // secrets stay out of scenario files
      .replace(/\{\{(\w+)\}\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
  }
  if (Array.isArray(value)) return value.map(v => fill(v, vars));
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, fill(v, vars)]));
  return value;
}

// Dotted path into a JSON body: "id", "content.0.id", "items[2].name". A "[key=value]" step picks the first matching element.
export function pick(body, spec) {
  let cur = body;
  for (const raw of String(spec).replace(/\[(\d+)\]/g, '.$1').split('.').filter(Boolean)) {
    if (cur == null) return undefined;
    const m = raw.match(/^\[?(\w+)=([^\]]*)\]?$/);
    if (m && Array.isArray(cur)) { cur = cur.find(e => e && String(e[m[1]]) === m[2]); continue; }
    cur = cur[raw];
  }
  return cur;
}

class Session {
  constructor(config = {}) { this.base = config.base_url || ''; this.csrf = config.session?.csrf; this.jar = {}; this.vars = { ...(config.vars || {}) }; }
  absorb(res) {
    for (const c of res.headers.getSetCookie?.() || []) {
      const [pair] = c.split(';'); const i = pair.indexOf('=');
      if (i > 0) this.jar[pair.slice(0, i).trim()] = pair.slice(i + 1).trim();
    }
  }
  async send(request) {
    const r = fill(request, this.vars);
    const url = /^https?:/.test(r.path || r.url) ? (r.path || r.url) : this.base + (r.path || r.url || '/');
    const host = new URL(url).hostname;
    if (!['localhost', '127.0.0.1', '::1', '[::1]', 'host.docker.internal'].includes(host) && !request.allow_remote)
      throw new Error('Refusing a non-local URL (runtime telemetry exercises a local app only): ' + url);
    const headers = { ...(r.headers || {}) };
    if (Object.keys(this.jar).length) headers.Cookie = Object.entries(this.jar).map(([k, v]) => `${k}=${v}`).join('; ');
    if (this.csrf && this.jar[this.csrf.cookie]) headers[this.csrf.header] = decodeURIComponent(this.jar[this.csrf.cookie]);
    if (r.basic) headers.Authorization = 'Basic ' + Buffer.from(r.basic).toString('base64');
    let body;
    if (r.json !== undefined) { body = JSON.stringify(r.json); headers['Content-Type'] ||= 'application/json'; }
    else if (r.form) { body = new URLSearchParams(r.form).toString(); headers['Content-Type'] ||= 'application/x-www-form-urlencoded'; }
    else if (r.body !== undefined) body = String(r.body);
    const started = Date.now();
    let res, text = '', error;
    try {
      res = await fetch(url, { method: r.method || 'GET', headers, body, redirect: 'manual', signal: AbortSignal.timeout(r.timeout_ms || 60000) });
      this.absorb(res); text = await res.text();
    } catch (e) { error = e.message; }
    let json; try { json = JSON.parse(text); } catch { /* not JSON */ }
    for (const [name, spec] of Object.entries(r.capture || {})) {
      const v = pick(json, spec);
      if (v !== undefined) this.vars[name] = v;
    }
    const expected = r.expect || null;
    const status = res?.status ?? null;
    return { method: r.method || 'GET', url: url.replace(this.base, ''), status, ms: Date.now() - started, error,
      ok: !error && (expected ? expected.includes(status) : status < 400),
      request_body: redact(r.json ?? r.form ?? undefined),
      response_excerpt: text.slice(0, r.keep_response_chars ?? 2000) };
  }
}

// ---------- log sources: file (byte offsets), docker (timestamps), command ({since}/{until}) ----------

function size(file) { try { return fs.statSync(file).size; } catch { return 0; } }

export function markSource(source) { return source?.file ? { offset: size(source.file) } : {}; }

export function collect(source, mark, startMs, endMs) {
  if (!source) return null;
  if (source.file) {
    const end = size(source.file); if (end <= mark.offset) return '';
    const fd = fs.openSync(source.file, 'r'); const buf = Buffer.alloc(end - mark.offset);
    fs.readSync(fd, buf, 0, buf.length, mark.offset); fs.closeSync(fd);
    return buf.toString('utf8');
  }
  if (source.docker) {
    const p = spawnSync('docker', ['logs', '--timestamps', '--since', iso(startMs), '--until', iso(endMs), source.docker],
      { encoding: 'utf8', maxBuffer: 1 << 28 });
    if (p.status !== 0) return `# docker logs failed: ${p.stderr}`;
    // stdout and stderr are separate streams; merge by Docker's timestamp prefix.
    const ts = l => l.slice(0, l.indexOf(' '));                // stable sort keeps multi-line statements in order
    return (p.stdout + p.stderr).split('\n').filter(Boolean)
      .sort((a, b) => (ts(a) < ts(b) ? -1 : ts(a) > ts(b) ? 1 : 0)).join('\n') + '\n';
  }
  if (source.command) {
    const cmd = source.command.replaceAll('{since}', iso(startMs)).replaceAll('{until}', iso(endMs));
    const p = spawnSync(cmd, { shell: true, encoding: 'utf8', maxBuffer: 1 << 28 });
    return (p.stdout || '') + (p.status !== 0 ? `\n# command failed (${p.status}): ${p.stderr}` : '');
  }
  return null;
}

// ---------- SQL: statements from a log, tables and functions from a statement ----------

const DOCKER_TS = /^\d{4}-\d\d-\d\dT[\d:.]+Z\s/;
const PG_LINE = /^\S.*?\b(LOG|DETAIL|ERROR|STATEMENT|WARNING|FATAL|HINT|CONTEXT|NOTICE):\s\s?(.*)$/;

export function statements(logText, format = 'postgres') {
  const out = [];
  const lines = String(logText || '').split('\n').map(l => l.replace(DOCKER_TS, ''));
  if (format !== 'postgres') {
    for (const l of lines) {
      const m = l.match(/\b(select|insert|update|delete|merge|call|with)\b[\s\S]*/i);
      if (m && /\b(from|into|set|call|values)\b/i.test(m[0])) out.push({ sql: m[0].trim() });
    }
    return out;
  }
  let cur = null;
  for (const l of lines) {
    const m = l.match(PG_LINE);
    if (m) {
      cur = null;
      const body = m[2];
      const s = m[1] === 'LOG' && body.match(/^(?:statement|execute [^:]*):\s?([\s\S]*)$/);
      if (s) { cur = { sql: s[1] }; out.push(cur); }
      else if (m[1] === 'DETAIL' && /^parameters:/.test(body) && out.length) out[out.length - 1].parameters = body.replace(/^parameters:\s*/, '');
      else if (m[1] === 'ERROR') out.push({ error: body });
    } else if (cur && l.trim()) cur.sql += '\n' + l;
  }
  return out;
}

const NOT_TABLE = new Set(['select', 'set', 'lateral', 'only', 'unnest', 'values', 'jsonb_array_elements', 'json_array_elements',
  'generate_series', 'jsonb_each', 'json_each', 'regexp_split_to_table', 'string_to_array', 'dual']);
const BUILTIN = new Set(['count', 'sum', 'min', 'max', 'avg', 'coalesce', 'nullif', 'lower', 'upper', 'now', 'cast', 'exists', 'in',
  'any', 'all', 'array', 'row', 'date_trunc', 'extract', 'substring', 'trim', 'greatest', 'least', 'round', 'abs', 'floor', 'ceil',
  'concat', 'length', 'string_agg', 'array_agg', 'jsonb_build_object', 'json_build_object', 'to_char', 'to_date', 'to_timestamp',
  'date_part', 'replace', 'position', 'left', 'right', 'nextval', 'currval', 'setval', 'set_config', 'current_setting', 'pg_advisory_xact_lock',
  'over', 'filter', 'values', 'not', 'and', 'or', 'on', 'using', 'with', 'as', 'when', 'then', 'case', 'else', 'interval', 'unnest',
  'generate_series', 'lateral', 'jsonb_array_elements', 'json_array_elements', 'cardinality', 'array_length', 'bool_or', 'bool_and',
  'row_number', 'rank', 'dense_rank', 'lag', 'lead', 'first_value', 'last_value', 'ntile', 'percentile_cont', 'mod', 'power', 'sqrt',
  'split_part', 'regexp_replace', 'lpad', 'rpad', 'md5', 'random', 'gen_random_uuid', 'age', 'make_date', 'make_interval', 'timezone',
  'jsonb_agg', 'json_agg', 'array_to_string', 'format', 'encode', 'decode', 'char_length', 'octet_length', 'into', 'from', 'select',
  'update', 'insert', 'delete', 'returning', 'distinct', 'is', 'like', 'ilike', 'between', 'by', 'where', 'join', 'table', 'conflict']);

function clean(sql) {
  return sql.replace(/--[^\n]*/g, ' ').replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/'(?:[^']|'')*'/g, "''").replace(/\s+/g, ' ').trim();
}

const ident = '((?:"[^"]+"|[A-Za-z_][\\w$]*)(?:\\.(?:"[^"]+"|[A-Za-z_][\\w$]*))?)';
const norm = t => t.replace(/"/g, '').toLowerCase();

export function sqlTouches(sql) {
  const s = clean(sql);
  const lower = s.toLowerCase();
  const verb = (lower.match(/^\(?\s*(\w+)/) || [])[1] || '';
  const ctes = new Set([...s.matchAll(new RegExp(`(?:\\bwith(?:\\s+recursive)?|,)\\s*${ident}\\s*(?:\\([^)]*\\))?\\s+as\\s*(?:not\\s+)?(?:materialized\\s*)?\\(`, 'gi'))].map(m => norm(m[1])));
  const tables = {}; const functions = new Set();
  const add = (name, op) => {
    const t = norm(name);
    if (ctes.has(t) || NOT_TABLE.has(t) || BUILTIN.has(t)) return;
    (tables[t] ||= new Set()).add(op);
  };
  const scan = (re, op, guard, columnsFollow) => {
    for (const m of s.matchAll(re)) {
      const after = s.slice(m.index + m[0].length).trimStart();
      if (after.startsWith('(') && !columnsFollow) { if (!BUILTIN.has(norm(m[1]))) functions.add(norm(m[1])); continue; }
      if (after.startsWith(')')) continue;               // extract(x from col), substring(x from y)
      if (guard && guard(s.slice(Math.max(0, m.index - 24), m.index).toLowerCase())) continue;
      add(m[1], op);
    }
  };
  scan(new RegExp(`\\bfrom\\s+(?:only\\s+)?${ident}`, 'gi'), 'read', before => /distinct\s*$/.test(before) || /\bdelete\s*$/.test(before));
  scan(new RegExp(`\\bjoin\\s+(?:lateral\\s+)?${ident}`, 'gi'), 'read');
  scan(new RegExp(`\\binsert\\s+into\\s+${ident}`, 'gi'), 'insert', null, true);
  scan(new RegExp(`\\bmerge\\s+into\\s+${ident}`, 'gi'), 'merge');
  scan(new RegExp(`\\bupdate\\s+(?:only\\s+)?${ident}`, 'gi'), 'update', before => /\bdo\s*$/.test(before) || /\bfor\s*$/.test(before) || /\bon\s*$/.test(before));
  scan(new RegExp(`\\bdelete\\s+from\\s+(?:only\\s+)?${ident}`, 'gi'), 'delete');
  scan(new RegExp(`\\btruncate\\s+(?:table\\s+)?${ident}`, 'gi'), 'truncate');
  scan(new RegExp(`\\brefresh\\s+materialized\\s+view\\s+(?:concurrently\\s+)?${ident}`, 'gi'), 'refresh');
  for (const m of s.matchAll(new RegExp(`\\b(?:call|perform)\\s+${ident}\\s*\\(`, 'gi'))) functions.add(norm(m[1]));
  // Non-builtin function calls anywhere (select my_proc(...)): a database-side rule worth a look.
  for (const m of s.matchAll(new RegExp(`${ident}\\s*\\(`, 'g'))) {
    const f = norm(m[1]); const prev = s.slice(Math.max(0, m.index - 12), m.index).toLowerCase();
    if (!BUILTIN.has(f.split('.').pop()) && !/(into|table|join|from|update|exists|view|as|in|values|conflict)\s*$/.test(prev) && !/^pg_/.test(f) && !tables[f] && !ctes.has(f)) functions.add(f);
  }
  return { verb, tables: Object.fromEntries(Object.entries(tables).map(([k, v]) => [k, [...v].sort()])), functions: [...functions].sort() };
}

const NOISE = /^(set|show|begin|commit|rollback|start transaction|savepoint|release|discard|deallocate|select 1|select version\(\))\b/i;

export function aggregate(stmts) {
  const tables = {}; const functions = {}; let count = 0; const errors = [];
  for (const st of stmts) {
    if (st.error) { errors.push(st.error); continue; }
    if (NOISE.test(st.sql.trim())) continue;
    count++;
    const t = sqlTouches(st.sql);
    for (const [name, ops] of Object.entries(t.tables)) {
      tables[name] ||= {};
      for (const op of ops) tables[name][op] = (tables[name][op] || 0) + 1;
    }
    for (const f of t.functions) functions[f] = (functions[f] || 0) + 1;
  }
  return { statements: count, tables, functions, errors };
}

function appSignals(text) {
  const lines = String(text || '').split('\n').filter(Boolean);
  return { lines: lines.length, errors: lines.filter(l => /\b(ERROR|SEVERE|FATAL)\b|Exception\b/.test(l)).length,
    warnings: lines.filter(l => /\bWARN(ING)?\b/.test(l)).length };
}

// ---------- Evidence Plan registration ----------

export function register(workspace, entry, logChange) {
  const planPath = path.join(workspace, 'evidence-plan.json');
  const plan = fs.existsSync(planPath) ? read(planPath) : { $schema_version: 'evidence-plan/1.0', artifacts: [], log: [] };
  plan.artifacts ||= []; plan.log ||= [];
  const i = plan.artifacts.findIndex(a => a.id === entry.id);
  if (i >= 0) plan.artifacts[i] = { ...plan.artifacts[i], ...entry }; else plan.artifacts.push(entry);
  plan.log.push({ date: new Date().toISOString().slice(0, 10), by: 'legacy-init', change: logChange });
  write(planPath, plan);
}

// ---------- run ----------

export async function run(workspace, scenarioPath, { runId, artifactId } = {}) {
  workspace = resolvePath(workspace);
  const scenario = read(scenarioPath);
  if (!scenario.base_url || !scenario.actions?.length) throw new Error('Scenario needs base_url and at least one action.');
  const id = runId || new Date().toISOString().replace(/[-:]/g, '').replace(/\.\d+Z$/, 'Z');
  const dir = path.join(workspace, 'telemetry', id);
  if (fs.existsSync(dir)) throw new Error('Telemetry run already exists: ' + dir);
  fs.mkdirSync(path.join(dir, 'actions'), { recursive: true });
  if (!fs.existsSync(path.join(workspace, '.gitignore'))) fs.writeFileSync(path.join(workspace, '.gitignore'), '*\n');
  write(path.join(dir, 'scenario.json'), redact(scenario));
  const sources = scenario.sources || {};
  const format = sources.db?.format || 'postgres';
  const settle = scenario.settle_ms ?? 1500;
  const session = new Session(scenario);

  const setup = [];
  for (const req of scenario.setup || []) setup.push(await session.send(req));
  write(path.join(dir, 'setup-http.json'), setup);
  const failedSetup = setup.filter(r => !r.ok);

  const results = [];
  for (const [n, action] of scenario.actions.entries()) {
    const name = action.name || action.id || `action ${n + 1}`;
    const folder = path.join(dir, 'actions', `${String(n + 1).padStart(2, '0')}-${slug(action.id || name)}`);
    fs.mkdirSync(folder, { recursive: true });
    await sleep(Math.min(settle, 1000));                       // quiet gap so windows do not bleed into each other
    const marks = { app: markSource(sources.app), db: markSource(sources.db) };
    const start = Date.now();
    const http = [];
    for (const req of action.requests || []) {
      const r = await session.send(req); http.push(r);
      if (!r.ok && action.stop_on_error !== false) break;
    }
    await sleep(action.settle_ms ?? settle);                    // let async work and log flushes land in the window
    const end = Date.now();
    const appLog = collect(sources.app, marks.app, start, end);
    const dbLog = collect(sources.db, marks.db, start, end);
    write(path.join(folder, 'http.json'), http);
    if (appLog !== null) fs.writeFileSync(path.join(folder, 'app.log'), appLog);
    if (dbLog !== null) fs.writeFileSync(path.join(folder, 'db.log'), dbLog);
    const stmts = dbLog === null ? [] : statements(dbLog, format);
    write(path.join(folder, 'db-statements.json'), stmts.map(s => s.error ? s : { ...s, ...sqlTouches(s.sql) }));
    const agg = aggregate(stmts);
    results.push({ id: action.id || slug(name), name, concept: action.concept || null, kind: action.kind || null,
      folder: path.relative(workspace, folder), window: { start: iso(start), end: iso(end) },
      http: http.map(r => `${r.method} ${r.url} -> ${r.status ?? r.error}`), http_ok: http.every(r => r.ok),
      app_log: appLog === null ? 'no source' : appSignals(appLog),
      db: dbLog === null ? 'no source' : agg });
  }

  const written = new Set(); const read_ = new Set();
  for (const r of results) for (const [t, ops] of Object.entries(r.db?.tables || {}))
    (Object.keys(ops).some(o => o !== 'read') ? written : read_).add(t);
  const summary = { run: id, base_url: scenario.base_url, created: iso(Date.now()), limitation: LIMITATION,
    sources: { app: sources.app ? Object.keys(sources.app)[0] : 'none', db: sources.db ? `${Object.keys(sources.db)[0]} (${format})` : 'none' },
    setup_ok: failedSetup.length === 0, actions: results,
    tables_written: [...written].sort(), tables_only_read: [...read_].filter(t => !written.has(t)).sort() };
  write(path.join(dir, 'summary.json'), summary);

  const art = artifactId || 'art-runtime-' + slug(id);
  const rel = path.relative(workspace, dir);
  register(workspace, {
    id: art, kind: 'runtime-telemetry', status: 'found', location: dir,
    period: `${results[0]?.window.start} .. ${results.at(-1)?.window.end}`,
    size: `${results.length} actions, ${results.reduce((a, r) => a + (r.db?.statements || 0), 0)} database statements`,
    treatment: 'aggregate', closes_gaps: ['is-it-alive'],
    aggregates: [{ path: rel + '/summary.json', what: 'per action: window, HTTP results, app log counts, tables/functions touched',
      how: 'legacy-init/scripts/runtime_telemetry.mjs run' }],
    notes: 'partial for is-it-alive: proves "seen in the exercised paths", never "unused" elsewhere. ' + LIMITATION,
    added_by: 'legacy-init', added_on: new Date().toISOString().slice(0, 10) }, `runtime telemetry run ${id} registered as ${art}`);

  const calibrationRuntime = { artifact_id: art, run: id, limitations: LIMITATION,
    actions: results.map(r => ({ id: r.id, name: r.name, concept: r.concept, http_ok: r.http_ok,
      statements: r.db?.statements ?? null, tables: Object.keys(r.db?.tables || {}).sort(),
      written: Object.entries(r.db?.tables || {}).filter(([, o]) => Object.keys(o).some(k => k !== 'read')).map(([t]) => t).sort(),
      functions: Object.keys(r.db?.functions || {}).sort() })) };
  write(path.join(dir, 'calibration-runtime.json'), calibrationRuntime);
  return { dir, summary, artifact_id: art };
}

// ---------- compare: static expectations vs what fired (confirmations AND negative evidence) ----------
// expect.json: {"candidates":[{"name":"...", "tables":["t1"], "functions":["f"], "log_patterns":["ClassName"], "actions":["move"]}]}
// "actions" (optional) names the actions that should reach the candidate; without it every action counts.

const bare = t => String(t).toLowerCase().replace(/"/g, '').split('.').pop();

export function compare(runDir, expectPath) {
  runDir = resolvePath(runDir);
  const summary = read(path.join(runDir, 'summary.json'));
  const expect = read(expectPath);
  const actionLog = a => { try { return fs.readFileSync(path.join(runDir, '..', '..', a.folder, 'app.log'), 'utf8'); } catch { return ''; } };
  const claimedTables = new Set(); const claimedFunctions = new Set();
  // Baseline: tables only read in every action (login/session/rights lookups on each request). A hit there says
  // nothing about the business action, so it never counts as reaching a candidate.
  const acts = summary.actions.filter(a => a.db && typeof a.db === 'object');
  const readOnlyIn = a => new Set(Object.entries(a.db.tables || {}).filter(([, o]) => Object.keys(o).every(k => k === 'read')).map(([t]) => bare(t)));
  const baseline = acts.length >= 3 ? [...readOnlyIn(acts[0])].filter(t => acts.every(a => readOnlyIn(a).has(t))) : [];
  const candidates = (expect.candidates || []).map(c => {
    const scope = summary.actions.filter(a => !c.actions?.length || c.actions.includes(a.id));
    const missing = (c.actions || []).filter(id => !summary.actions.some(a => a.id === id));
    const fired = {}; const firedFns = {}; const logHits = {};
    for (const t of c.tables || []) { claimedTables.add(bare(t));
      for (const a of scope) for (const [name, ops] of Object.entries(a.db?.tables || {}))
        if (bare(name) === bare(t)) (fired[bare(t)] ||= []).push(`${a.id}:${Object.keys(ops).join('/')}`); }
    for (const f of c.functions || []) { claimedFunctions.add(bare(f));
      for (const a of scope) for (const name of Object.keys(a.db?.functions || {}))
        if (bare(name) === bare(f)) (firedFns[bare(f)] ||= []).push(a.id); }
    for (const p of c.log_patterns || []) for (const a of scope) if (actionLog(a).includes(p)) (logHits[p] ||= []).push(a.id);
    const silentTables = (c.tables || []).map(bare).filter(t => !fired[t]);
    const baselineHits = Object.keys(fired).filter(t => baseline.includes(t) && fired[t].every(h => h.endsWith(':read')));
    const silentFunctions = (c.functions || []).map(bare).filter(f => !firedFns[f]);
    const silentLog = (c.log_patterns || []).filter(p => !logHits[p]);
    const expected = (c.tables || []).length + (c.functions || []).length + (c.log_patterns || []).length;
    const reached = expected - silentTables.length - silentFunctions.length - silentLog.length - baselineHits.length;
    const status = !scope.length ? 'not-exercised' : !expected ? 'no-expectation'
      : reached === 0 ? (baselineHits.length ? 'baseline-only' : 'not-reached') : reached === expected ? 'reached' : 'partly-reached';
    return { name: c.name, status, actions: scope.map(a => a.id), missing_actions: missing,
      fired: { tables: fired, functions: firedFns, log: logHits }, fired_baseline_only: baselineHits,
      never_fired: { tables: silentTables, functions: silentFunctions, log_patterns: silentLog } };
  });
  const unclaimed = { written: {}, read: {}, functions: {} };
  for (const a of summary.actions) {
    for (const [t, ops] of Object.entries(a.db?.tables || {})) {
      if (claimedTables.has(bare(t))) continue;
      const kind = Object.keys(ops).some(o => o !== 'read') ? 'written' : 'read';
      (unclaimed[kind][t] ||= []).push(a.id);
    }
    for (const f of Object.keys(a.db?.functions || {})) if (!claimedFunctions.has(bare(f))) (unclaimed.functions[f] ||= []).push(a.id);
  }
  for (const t of Object.keys(unclaimed.read)) if (unclaimed.written[t] || baseline.includes(bare(t))) delete unclaimed.read[t];
  const result = { run: summary.run, note: 'never_fired = not reached by the exercised actions in their windows; it questions a '
    + 'candidate (unused path, coupling that does not bite in practice, or a scenario that missed it), it never proves dead code. '
    + 'unclaimed = fired but no static candidate pointed there; the problem may be elsewhere. baseline = tables only read in every '
    + 'action (login, session, rights lookups); a candidate reached only through them is "baseline-only", not confirmed.',
    baseline: baseline.sort(), candidates, unclaimed };
  write(path.join(runDir, 'comparison.json'), result);
  const blockPath = path.join(runDir, 'calibration-runtime.json');
  if (fs.existsSync(blockPath)) {
    const block = read(blockPath);
    block.comparison = { note: result.note,
      baseline: result.baseline,
      candidates: candidates.map(c => ({ name: c.name, status: c.status, fired: [...Object.keys(c.fired.tables), ...Object.keys(c.fired.functions), ...Object.keys(c.fired.log)],
        never_fired: [...c.never_fired.tables, ...c.never_fired.functions, ...c.never_fired.log_patterns] })),
      unclaimed_written: Object.keys(unclaimed.written).sort(), unclaimed_functions: Object.keys(unclaimed.functions).sort() };
    write(blockPath, block);
  }
  return result;
}

function briefCompare(r) {
  const out = r.candidates.map(c => `- ${c.name}: ${c.status}` +
    (Object.keys(c.fired.tables).length ? ` | fired: ${Object.entries(c.fired.tables).map(([t, a]) => `${t} [${a.join(', ')}]`).join('; ')}` : '') +
    (c.never_fired.tables.length + c.never_fired.functions.length + c.never_fired.log_patterns.length
      ? ` | never fired: ${[...c.never_fired.tables, ...c.never_fired.functions, ...c.never_fired.log_patterns].join(', ')}` : ''));
  out.push('Fired, no candidate pointed there (written): ' + (Object.entries(r.unclaimed.written).map(([t, a]) => `${t} [${a.join(', ')}]`).join('; ') || 'none'));
  out.push('Fired, no candidate pointed there (functions): ' + (Object.keys(r.unclaimed.functions).join(', ') || 'none'));
  return out.join('\n');
}

function brief({ dir, summary, artifact_id }) {
  const out = [`Telemetry: ${dir}`, `Evidence Plan artifact: ${artifact_id}`, `Setup ok: ${summary.setup_ok}`];
  for (const a of summary.actions) {
    const t = Object.entries(a.db?.tables || {}).map(([k, o]) => `${k}(${Object.keys(o).join('/')})`).join(', ');
    out.push(`- ${a.name}: ${a.http.join('; ')} | app log ${a.app_log.lines ?? a.app_log} lines` +
      ` | ${a.db?.statements ?? 0} statements | ${t || 'no tables'}` +
      (Object.keys(a.db?.functions || {}).length ? ` | functions: ${Object.keys(a.db.functions).join(', ')}` : ''));
  }
  out.push('Calibration block: ' + path.join(dir, 'calibration-runtime.json'));
  return out.join('\n');
}

if (process.argv[1] && resolvePath(process.argv[1]) === resolvePath(fileURLToPath(import.meta.url))) {
  const { values, positionals } = parseArgs({ allowPositionals: true,
    options: { workspace: { type: 'string' }, scenario: { type: 'string' }, 'run-dir': { type: 'string' }, expect: { type: 'string' }, run: { type: 'string' }, 'artifact-id': { type: 'string' } } });
  const [command, ...rest] = positionals;
  try {
    if (command === 'compare' && values['run-dir'] && values.expect) console.log(briefCompare(compare(values['run-dir'], values.expect)));
    else if (command === 'sql-tables') console.log(JSON.stringify(sqlTouches(rest.join(' ')), null, 2));
    else if (command === 'run' && values.workspace && values.scenario)
      console.log(brief(await run(values.workspace, values.scenario, { runId: values.run, artifactId: values['artifact-id'] })));
    else {
      console.error('Usage: node runtime_telemetry.mjs run --workspace <workspace> --scenario <scenario.json> [--run <id>] [--artifact-id <id>]\n'
        + '       node runtime_telemetry.mjs compare --run-dir <workspace>/telemetry/<run> --expect <expect.json>');
      process.exit(2);
    }
  } catch (e) { console.error('Error: ' + e.message); process.exit(1); }
}
