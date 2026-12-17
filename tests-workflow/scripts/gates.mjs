#!/usr/bin/env node
// Step 5: deterministic gates, in order, stopping at the first red one. Each gate goes to the state (dashboard).
//
// node gates.mjs [--config analiza/tests-workflow/gates.json] [--dir analiza/tests-workflow] [--ct-dir <characterization-test-groups dir>]
//
// gates.json (written at the end of step 4):
// { "words": "analiza/<area>/forbidden-words.json",
//   "check": ["<scenario file>", "<dsl file>", "<port dir>"],            // never the driver
//   "cmd":   "mvn -B -pl <module> test -Dtest=<TestClass>",               // prints the Surefire summary (no -q)
//   "break": [{ "behaviour": "...", "file": "<scenario file>", "from": "<exact text>", "to": "<broken text>" }] }
//
// 1 vocab       vocab-check.mjs exit 0
// 2 tests       cmd exit 0 and Surefire "Tests run: N" with N > 0, no failures, no errors
// 3 break-once  break-once.mjs exit 0 for every entry: red from the assertion, then green after restore
// Exit 0 = all green, 1 = a gate is red (its output is in <dir>/gates/<gate>.log), 2 = usage/config error.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from './state.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const STATE = path.join(HERE, 'state.mjs');

/** Last Surefire/Failsafe summary (after "Results:" when present). */
export function surefireSummary(output) {
  const all = [...output.matchAll(/Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)(?:,\s*Skipped:\s*(\d+))?/g)];
  if (!all.length) return null;
  const results = output.lastIndexOf('Results:');
  const after = results >= 0 ? all.filter((m) => m.index > results) : [];
  const m = (after.length ? after : all).at(-1);
  return { run: +m[1], failures: +m[2], errors: +m[3], skipped: +(m[4] || 0) };
}

export function testsVerdict(code, output) {
  const s = surefireSummary(output);
  if (!s) return { ok: false, evidence: `no Surefire summary (exit ${code})` };
  const line = `Tests run: ${s.run}, Failures: ${s.failures}, Errors: ${s.errors}`;
  if (s.run === 0) return { ok: false, evidence: `${line} — no tests ran` };
  return { ok: code === 0 && s.failures === 0 && s.errors === 0, evidence: `${line} (exit ${code})` };
}

export function vocabEvidence(code, output) {
  const lines = output.trim().split('\n');
  const summary = lines.findLast((l) => l.startsWith('vocab-check:')) || lines.at(-1) || '';
  if (code === 0) return summary.replace(/\s*\([^)]*\.json\)/, '');
  const hit = lines.find((l) => /'[^']+' \(/.test(l)) || '';
  return `${summary.replace(/\s*\([^)]*\.json\)/, '')} — first: ${hit.split('|')[0].trim()}`;
}

export function breakEvidence(behaviour, output) {
  const broken = (output.match(/broken run: (\S+)/) || [])[1] || '?';
  const restored = (output.match(/restored run: (\S+)/) || [])[1] || '?';
  const b = String(behaviour || '');
  const label = /^[^:]{1,12}:/.test(b) ? b.split(':')[0] : b.length > 28 ? `${b.slice(0, 27)}…` : b;
  return `${label ? `${label}: ` : ''}${broken} → ${restored}`;
}

export function findCtDir(explicit) {
  const c = [explicit, path.join(HERE, '..', '..', 'characterization-test-groups'),
    path.join('.claude', 'skills', 'characterization-test-groups')].filter(Boolean);
  return c.find((d) => fs.existsSync(path.join(d, 'scripts', 'vocab-check.mjs')));
}

function main() {
  const a = parseArgs(process.argv.slice(2));
  const dir = a.dir || path.join('analiza', 'tests-workflow');
  const cfgFile = a.config || path.join(dir, 'gates.json');
  const ct = findCtDir(a['ct-dir']);
  if (!fs.existsSync(cfgFile) || !ct) {
    console.error(!ct ? 'characterization-test-groups skill not found (use --ct-dir)' : `no ${cfgFile}`);
    process.exit(2);
  }
  const cfg = JSON.parse(fs.readFileSync(cfgFile, 'utf8'));
  const logs = path.join(dir, 'gates');
  fs.mkdirSync(logs, { recursive: true });
  const st = (...args) => spawnSync(process.execPath, [STATE, ...args, '--dir', dir], { stdio: 'inherit' });
  const gate = (id, status, evidence) => st('gate', '--id', id, '--status', status, ...(evidence ? ['--evidence', evidence] : []));
  const run = (cmd, args, opts = {}) => {
    const t0 = Date.now();
    const r = spawnSync(cmd, args, { encoding: 'utf8', maxBuffer: 256 * 1024 * 1024, ...opts });
    return { code: r.status ?? 1, out: (r.stdout || '') + (r.stderr || ''), s: Math.round((Date.now() - t0) / 1000) };
  };
  const fail = (id, out, evidence, rest) => {
    fs.writeFileSync(path.join(logs, `${id}.log`), out);
    gate(id, 'fail', evidence);
    for (const g of rest) gate(g, 'skipped', `not run: ${id} is red`);
    st('step', 'gates', 'failed', '--note', `${id} red`);
    console.log(`RED ${id}: ${evidence}\n--- tail of ${path.join(logs, `${id}.log`)} ---`);
    console.log(out.split('\n').filter((l) => !/^\[INFO\] Download/.test(l)).slice(-40).join('\n'));
    process.exit(1);
  };

  st('step', 'gates', 'running');
  for (const g of ['vocab', 'tests', 'break-once']) gate(g, 'pending');

  gate('vocab', 'running');
  const v = run(process.execPath, [path.join(ct, 'scripts', 'vocab-check.mjs'), '--words', cfg.words, ...cfg.check]);
  fs.writeFileSync(path.join(logs, 'vocab.log'), v.out);
  if (v.code !== 0) fail('vocab', v.out, vocabEvidence(v.code, v.out), ['tests', 'break-once']);
  gate('vocab', 'pass', vocabEvidence(v.code, v.out));

  gate('tests', 'running');
  const t = run(cfg.cmd, [], { shell: true });
  const tv = testsVerdict(t.code, t.out);
  fs.writeFileSync(path.join(logs, 'tests.log'), t.out);
  if (!tv.ok) fail('tests', t.out, tv.evidence, ['break-once']);
  gate('tests', 'pass', `${tv.evidence}, ${t.s} s`);

  gate('break-once', 'running');
  const ev = [];
  for (const b of cfg.break || []) {
    const r = run(process.execPath, [path.join(ct, 'scripts', 'break-once.mjs'), '--file', b.file, '--from', b.from, '--to', b.to,
      '--cmd', cfg.cmd, '--behaviour', b.behaviour || '', '--report', path.join(dir, 'break-once.json')]);
    ev.push(breakEvidence(b.behaviour, r.out));
    if (r.code !== 0) fail('break-once', r.out, ev.join('; '), []);
  }
  if (!ev.length) fail('break-once', 'gates.json has no "break" entries', 'no break-once entry in gates.json', []);
  gate('break-once', 'pass', ev.join('; '));
  st('step', 'gates', 'done', '--note', 'all green');
  console.log('GREEN: vocab, tests, break-once');
}

if (process.argv[1]?.endsWith('gates.mjs')) main();
