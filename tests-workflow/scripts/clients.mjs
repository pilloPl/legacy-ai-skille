#!/usr/bin/env node
// Step 1, deterministic part: callers of a method from the CodeGraph index, written into the workflow state.
//
// node clients.mjs --symbol <methodName> [--file <path suffix>] [--dir analiza/tests-workflow] [--no-init]
//
// No .codegraph/ and `codegraph` on PATH -> runs `codegraph init -y` first (unless --no-init).
// Records every caller of every definition of the symbol as a client with source "codegraph" (tests marked
// kind "test"), and the count of distinct production callers as "CodeGraph: N".
// No codegraph at all -> records count 0 with the reason; the reading part of step 1 still runs.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from './state.mjs';

const STATE = path.join(path.dirname(fileURLToPath(import.meta.url)), 'state.mjs');

export const isTestPath = (p) => /(^|\/)(src\/test|test|tests|__tests__)\//.test(p) || /(Test|IT|Spec)\.\w+$/.test(p);

/** Callers from `codegraph callers --json`, one per caller symbol+line, with the definition they call. */
export function callersOf(json) {
  const out = [];
  const seen = new Set();
  for (const d of json.definitions || []) {
    const def = d.definition || {};
    const target = `${(def.qualifiedName || def.name || '').split('::').slice(-2).join('.')}`;
    for (const c of d.callers || []) {
      const edge = (d.edges || []).find((e) => e.source === c.id) || {};
      const line = edge.line || c.startLine;
      const k = `${c.filePath}:${line}:${target}`;
      if (seen.has(k)) continue;
      seen.add(k);
      const cls = path.basename(c.filePath).replace(/\.\w+$/, '');
      out.push({
        name: `${cls}.${c.name} → ${target}`,
        where: `${c.filePath}:${line}`,
        kind: isTestPath(c.filePath) ? 'test' : 'production',
        how: edge.metadata?.synthesizedBy ? `${edge.metadata.synthesizedBy} (${edge.provenance || 'heuristic'})` : 'call',
      });
    }
  }
  return out;
}

function sh(cmd, args) {
  // on Windows `codegraph` is a .cmd shim from npm: it only starts through a shell
  const shell = process.platform === 'win32' && cmd === 'codegraph';
  const r = spawnSync(cmd, args, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, shell });
  return { code: r.status ?? 1, out: r.stdout || '', err: (r.stderr || '') + (r.error ? String(r.error) : '') };
}

function state(dir, ...args) {
  const r = sh(process.execPath, [STATE, ...args, '--dir', dir]);
  if (r.code !== 0) throw new Error(r.err.trim());
}

function main() {
  const a = parseArgs(process.argv.slice(2));
  const dir = a.dir || path.join('analiza', 'tests-workflow');
  if (!a.symbol || a.symbol === true) { console.error('usage: node clients.mjs --symbol <methodName> [--file <suffix>]'); process.exit(2); }
  const has = sh('codegraph', ['--version']).code === 0;
  if (!has) {
    state(dir, 'codegraph', '--count', '0', '--note', 'codegraph not installed: no deterministic callers');
    console.log('CodeGraph: not installed (0). Continue with reading.');
    return;
  }
  if (!fs.existsSync('.codegraph')) {
    if (a['no-init']) { state(dir, 'codegraph', '--count', '0', '--note', 'no .codegraph/ index'); return; }
    state(dir, 'log', 'codegraph init -y (no index yet)');
    const t0 = Date.now();
    const r = sh('codegraph', ['init', '-y']);
    if (r.code !== 0) { state(dir, 'codegraph', '--count', '0', '--note', `codegraph init failed: ${r.err.slice(0, 120)}`); process.exit(1); }
    state(dir, 'log', `codegraph index built in ${Math.round((Date.now() - t0) / 1000)} s`);
  }
  const args = ['callers', a.symbol, '--json', '--limit', '200'];
  if (a.file && a.file !== true) args.push('--file', a.file);
  const r = sh('codegraph', args);
  if (r.code !== 0) { console.error(r.err); process.exit(1); }
  const callers = callersOf(JSON.parse(r.out));
  for (const c of callers) {
    state(dir, 'client', '--name', c.name, '--where', c.where, '--source', 'codegraph', '--kind', c.kind, '--how', c.how);
  }
  const prod = callers.filter((c) => c.kind === 'production').length;
  const tests = callers.length - prod;
  state(dir, 'codegraph', '--count', String(prod), '--note', `${prod} production caller(s)${tests ? `, ${tests} test(s)` : ''}`);
  console.log(`CodeGraph: ${prod} production caller(s), ${tests} test caller(s)`);
  for (const c of callers) console.log(`  [${c.kind}] ${c.name}  ${c.where}  (${c.how})`);
}

if (process.argv[1]?.endsWith('clients.mjs')) main();
