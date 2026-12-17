#!/usr/bin/env node
// State of one tests-workflow run: analiza/tests-workflow/state.json + its mirror state.js (window.STATE = {...})
// that dashboard.html reloads every 2 s (file:// pages cannot fetch JSON in Chrome, a <script> they can).
//
// node state.mjs <command> [--dir analiza/tests-workflow] [options]
//   init     --target "<method or operation>" [--mode auto|interactive]   fresh state (old one kept as state.prev.json)
//   step     <clients|advisor|pick|tests|gates> <pending|running|done|failed> [--note "..."]
//   codegraph --count N [--note "..."]                                    deterministic client count
//   client   --name "<Class.method>" --where <file:line> --source codegraph|reading [--how "..."] [--kind production|test]
//   ask      --id q1 --q "<question>"
//   answer   --id q1 --a "<answer>" --source code|assumption [--where file:line]
//   effect   --id e1 --text "<what people observe>" --where "<endpoint/screen/report>" --who "<role>" [--recommended]
//   pick     --ids e1,e2 --by auto|human [--note "..."]
//   test     --file <path> --layer scenario|dsl|port|driver|other
//   gate     --id vocab|tests|break-once --status pending|running|pass|fail|skipped [--evidence "..."]
//   attempt  [--note "..."]                                                one more round of step 4 after a red gate
//   finish   [--status done|stopped] [--note "..."]
//   log      "<message>"
//   report   writes <dir>/report.md from the state
//   show     prints a one-screen summary
// Every write is atomic (temp file + rename) under a lock directory, so a subagent and the main agent may write
// at the same time.
import fs from 'node:fs';
import { project } from './project.mjs';
import path from 'node:path';

export const STEPS = [
  { id: 'clients', title: 'Clients of the method', by: 'deterministic + LLM' },
  { id: 'advisor', title: 'Advisor: questions, answers, effects', by: 'LLM (fresh context)' },
  { id: 'pick', title: 'Pick effects to test', by: 'you' },
  { id: 'tests', title: 'Characterization tests', by: 'LLM (fresh context)' },
  { id: 'gates', title: 'Gates', by: 'deterministic' },
];
export const GATES = [
  { id: 'vocab', title: 'Vocabulary: no old-model words' },
  { id: 'tests', title: 'Tests green, count > 0' },
  { id: 'break-once', title: 'Break once: red from assertion, green after restore' },
];
export const MAX_RETRIES = 2;

const now = () => new Date().toISOString();

export function freshState(target, mode = 'auto') {
  return {
    target, mode, started_at: now(), finished_at: null, status: 'running', updated_at: now(),
    steps: STEPS.map((s) => ({ ...s, status: 'pending', started_at: null, finished_at: null, note: null })),
    codegraph: null, clients: [], questions: [], effects: [], pick: null, tests: [],
    gates: GATES.map((g) => ({ ...g, status: 'pending', evidence: null, at: null })),
    attempts: 1, max_retries: MAX_RETRIES, log: [],
  };
}

function need(v, name) {
  if (v === undefined || v === null || v === true || v === '') throw new Error(`missing --${name}`);
  return v;
}

export const PACE_MS = 2000;
const PACE_MSG = 'one finding per tool call: write it when you find it (after reading the code for it), not in a batch';

/** Batches defeat the live dashboard: a finding written < PACE_MS after the previous one of its kind is refused. */
export function pace(st, cmd, a, nowMs = Date.now()) {
  if (process.env.TW_NO_PACE) return;
  const recent = (iso) => iso && nowMs - Date.parse(iso) < PACE_MS;
  const lastAt = (xs, f) => xs.reduce((m, x) => (f(x) && (!m || x.at > m) ? x.at : m), null);
  if (cmd === 'ask') {
    const open = st.questions.find((q) => !q.a && q.id !== a.id);
    if (open) throw new Error(`answer ${open.id} before asking the next question`);
    if (recent(st.questions.at(-1)?.answered_at)) throw new Error(PACE_MSG);
  }
  if (cmd === 'answer' && recent(st.questions.find((q) => q.id === a.id)?.asked_at)) {
    throw new Error(`look the answer to ${a.id} up in the code first, then answer in a separate call`);
  }
  if (cmd === 'effect' && !st.effects.some((e) => e.id === a.id) && recent(lastAt(st.effects, () => true))) throw new Error(PACE_MSG);
  if (cmd === 'test' && !st.tests.some((x) => x.file === a.file) && recent(lastAt(st.tests, () => true))) throw new Error(PACE_MSG);
  if (cmd === 'client' && a.source === 'reading' && recent(lastAt(st.clients, (c) => c.source === 'reading'))) throw new Error(PACE_MSG);
}

/** Pure state transitions: apply(state, command, args) -> state. */
export function apply(st, cmd, a) {
  const t = now();
  pace(st, cmd, a);
  switch (cmd) {
    case 'step': {
      const s = st.steps.find((x) => x.id === a._[0]);
      if (!s) throw new Error(`unknown step ${a._[0]} (${STEPS.map((x) => x.id).join(', ')})`);
      const status = need(a._[1], 'status');
      if (!['pending', 'running', 'done', 'failed'].includes(status)) throw new Error(`bad status ${status}`);
      if (status === 'running') { s.started_at = s.started_at && s.status !== 'pending' ? s.started_at : t; s.finished_at = null; }
      if (status === 'done' || status === 'failed') { s.started_at ||= t; s.finished_at = t; }
      if (status === 'pending') { s.started_at = null; s.finished_at = null; }
      s.status = status;
      if (a.note !== undefined) s.note = a.note;
      break;
    }
    case 'codegraph':
      st.codegraph = { count: Number(need(a.count, 'count')), note: a.note || null, at: t };
      break;
    case 'client': {
      const source = need(a.source, 'source');
      if (!['codegraph', 'reading'].includes(source)) throw new Error('--source must be codegraph or reading');
      const c = { name: need(a.name, 'name'), where: a.where || null, source, how: a.how || null, kind: a.kind || 'production', at: t };
      const same = st.clients.findIndex((x) => x.name === c.name && x.where === c.where);
      if (same >= 0) st.clients[same] = { ...st.clients[same], ...c, at: st.clients[same].at };
      else st.clients.push(c);
      break;
    }
    case 'ask': {
      const id = need(a.id, 'id');
      const q = st.questions.find((x) => x.id === id);
      if (q) q.q = need(a.q, 'q');
      else st.questions.push({ id, q: need(a.q, 'q'), a: null, source: null, where: null, asked_at: t, answered_at: null });
      break;
    }
    case 'answer': {
      const q = st.questions.find((x) => x.id === need(a.id, 'id'));
      if (!q) throw new Error(`no question ${a.id}; ask it first`);
      const source = need(a.source, 'source');
      if (!['code', 'assumption'].includes(source)) throw new Error('--source must be code or assumption');
      Object.assign(q, { a: need(a.a, 'a'), source, where: a.where || null, answered_at: t });
      break;
    }
    case 'effect': {
      const e = { id: need(a.id, 'id'), text: need(a.text, 'text'), where: a.where || null, who: a.who || null,
        recommended: !!a.recommended, picked: false, at: t };
      const i = st.effects.findIndex((x) => x.id === e.id);
      if (i >= 0) st.effects[i] = { ...st.effects[i], ...e, at: st.effects[i].at }; else st.effects.push(e);
      break;
    }
    case 'pick': {
      const ids = String(need(a.ids, 'ids')).split(',').map((s) => s.trim()).filter(Boolean);
      for (const id of ids) if (!st.effects.some((e) => e.id === id)) throw new Error(`no effect ${id}`);
      for (const e of st.effects) e.picked = ids.includes(e.id);
      st.pick = { ids, by: a.by === 'human' ? 'human' : 'auto', note: a.note || null, at: t };
      break;
    }
    case 'test': {
      const f = { file: need(a.file, 'file'), layer: a.layer || 'other', at: t };
      if (!st.tests.some((x) => x.file === f.file)) st.tests.push(f);
      break;
    }
    case 'gate': {
      const g = st.gates.find((x) => x.id === need(a.id, 'id'));
      if (!g) throw new Error(`unknown gate ${a.id}`);
      const status = need(a.status, 'status');
      if (!['pending', 'running', 'pass', 'fail', 'skipped'].includes(status)) throw new Error(`bad gate status ${status}`);
      Object.assign(g, { status, evidence: a.evidence ?? (status === 'running' ? null : g.evidence), at: t });
      break;
    }
    case 'attempt':
      st.attempts += 1;
      for (const g of st.gates) Object.assign(g, { status: 'pending', evidence: g.evidence, at: t });
      st.log.push({ at: t, msg: `attempt ${st.attempts}${a.note ? `: ${a.note}` : ''}` });
      break;
    case 'finish':
      st.status = a.status || 'done';
      st.finished_at = t;
      if (a.note) st.log.push({ at: t, msg: a.note });
      break;
    case 'log':
      st.log.push({ at: t, msg: need(a._[0], 'message') });
      break;
    default:
      throw new Error(`unknown command ${cmd}`);
  }
  st.updated_at = t;
  return st;
}

export function parseArgs(argv) {
  const a = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const v = argv[i];
    if (v.startsWith('--')) {
      const k = v.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith('--')) a[k] = true; else { a[k] = next; i++; }
    } else a._.push(v);
  }
  return a;
}

function sleep(ms) { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); }

function withLock(dir, fn) {
  const lock = path.join(dir, '.state.lock');
  for (let i = 0; ; i++) {
    try { fs.mkdirSync(lock); break; } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      const age = Date.now() - fs.statSync(lock, { throwIfNoEntry: false })?.mtimeMs;
      if (age > 10000) fs.rmSync(lock, { recursive: true, force: true });
      if (i > 400) throw new Error(`state locked: ${lock}`);
      sleep(25);
    }
  }
  try { return fn(); } finally { fs.rmSync(lock, { recursive: true, force: true }); }
}

function atomicWrite(file, text) {
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, text);
  fs.renameSync(tmp, file);
}

export function save(dir, st) {
  fs.mkdirSync(dir, { recursive: true });
  const json = JSON.stringify(st, null, 2);
  atomicWrite(path.join(dir, 'state.json'), json + '\n');
  atomicWrite(path.join(dir, 'state.js'), `window.STATE = ${json};\n`);
  atomicWrite(path.join(dir, 'dashboard-data.js'), `window.MAISTER_DATA = ${JSON.stringify(project(st), null, 1)};\n`);
}

export function load(dir) {
  const f = path.join(dir, 'state.json');
  if (!fs.existsSync(f)) throw new Error(`no ${f}; run: node state.mjs init --target "<method>"`);
  return JSON.parse(fs.readFileSync(f, 'utf8'));
}

const secs = (a, b) => (a && b ? Math.round((Date.parse(b) - Date.parse(a)) / 1000) : null);
export const mmss = (s) => (s == null ? '—' : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`);

export function report(st) {
  const L = [];
  const cg = st.clients.filter((c) => c.source === 'codegraph');
  const rd = st.clients.filter((c) => c.source === 'reading');
  const code = st.questions.filter((q) => q.source === 'code').length;
  const ass = st.questions.filter((q) => q.source === 'assumption').length;
  L.push(`# tests-workflow: ${st.target}`, '');
  L.push(`Run ${st.started_at} → ${st.finished_at || '(not finished)'}, total ${mmss(secs(st.started_at, st.finished_at || st.updated_at))}, `
    + `status ${st.status}, attempts at step 4: ${st.attempts} (max ${1 + st.max_retries}).`, '');
  L.push('## Steps', '| # | step | by | status | time | note |', '|---|---|---|---|---|---|');
  st.steps.forEach((s, i) => L.push(`| ${i + 1} | ${s.title} | ${s.by} | ${s.status} | ${mmss(secs(s.started_at, s.finished_at))} | ${s.note || ''} |`));
  L.push('', `## Clients — CodeGraph ${cg.length}, found by reading ${rd.length}`);
  for (const c of st.clients) L.push(`- [${c.source}${c.kind === 'test' ? ', test' : ''}] ${c.name} — ${c.where || '?'}${c.how ? ` — ${c.how}` : ''}`);
  L.push('', `## Questions — ${st.questions.length} (from code ${code}, assumptions ${ass})`);
  for (const q of st.questions) L.push(`- **${q.q}** → ${q.a || '(no answer)'} _(${q.source || '?'}${q.where ? `, ${q.where}` : ''})_`);
  L.push('', '## Effects');
  for (const e of st.effects) L.push(`- ${e.picked ? '**[picked]** ' : ''}${e.recommended ? '(recommended) ' : ''}${e.text} — where: ${e.where || '?'}; who: ${e.who || '?'}`);
  if (st.pick) L.push('', `Picked ${st.pick.by === 'auto' ? 'automatically (advisor recommendation, no human)' : 'by a human'}: ${st.pick.ids.join(', ')}${st.pick.note ? ` — ${st.pick.note}` : ''}`);
  L.push('', '## Tests');
  for (const f of st.tests) L.push(`- ${f.layer}: ${f.file}`);
  L.push('', '## Gates');
  for (const g of st.gates) L.push(`- ${g.title}: **${g.status}** — ${g.evidence || ''}`);
  if (st.log.length) { L.push('', '## Log'); for (const l of st.log) L.push(`- ${l.at.slice(11, 19)} ${l.msg}`); }
  return L.join('\n') + '\n';
}

function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  const a = parseArgs(rest);
  const dir = a.dir || path.join('analiza', 'tests-workflow');
  try {
    if (cmd === 'init') {
      fs.mkdirSync(dir, { recursive: true });
      withLock(dir, () => {
        const f = path.join(dir, 'state.json');
        if (fs.existsSync(f)) fs.copyFileSync(f, path.join(dir, 'state.prev.json'));
        save(dir, freshState(need(a.target, 'target'), a.mode || 'auto'));
      });
      console.log(`state: ${path.resolve(dir, 'state.json')}`);
    } else if (cmd === 'report') {
      const out = path.join(dir, 'report.md');
      fs.writeFileSync(out, report(load(dir)));
      console.log(`report: ${path.resolve(out)}`);
    } else if (cmd === 'show') {
      const st = load(dir);
      for (const s of st.steps) console.log(`${s.status.padEnd(8)} ${s.title} ${mmss(secs(s.started_at, s.finished_at))}`);
      console.log(`clients ${st.clients.length}, questions ${st.questions.length}, effects ${st.effects.length}, `
        + `gates ${st.gates.map((g) => `${g.id}=${g.status}`).join(' ')}, attempt ${st.attempts}`);
    } else if (cmd) {
      withLock(dir, () => save(dir, apply(load(dir), cmd, a)));
    } else {
      console.error('usage: node state.mjs <init|step|codegraph|client|ask|answer|effect|pick|test|gate|attempt|finish|log|report|show> ...');
      process.exit(2);
    }
  } catch (e) {
    console.error(`state.mjs: ${e.message}`);
    process.exit(2);
  }
}

if (process.argv[1]?.endsWith('state.mjs')) main();
