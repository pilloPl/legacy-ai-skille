#!/usr/bin/env node
// Copies the live dashboard next to the state and prints its path.
//
// node dashboard.mjs [--dir analiza/tests-workflow] [--open]
//
// The page reloads dashboard-data.js every 2 s, so it works opened straight from disk (file://), no server.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from './state.mjs';

const a = parseArgs(process.argv.slice(2));
const dir = a.dir || path.join('analiza', 'tests-workflow');
const src = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'assets', 'dashboard.html');
fs.mkdirSync(dir, { recursive: true });
const out = path.resolve(dir, 'dashboard.html');
fs.copyFileSync(src, out);
if (!fs.existsSync(path.join(dir, 'state.js'))) fs.writeFileSync(path.join(dir, 'state.js'), 'window.STATE = null;\n');
if (!fs.existsSync(path.join(dir, 'dashboard-data.js'))) fs.writeFileSync(path.join(dir, 'dashboard-data.js'), 'window.MAISTER_DATA = null;\n');
console.log(out);
if (a.open) {
  const opener = process.platform === 'darwin' ? 'open' : process.platform === 'win32' ? 'explorer' : 'xdg-open';
  spawnSync(opener, [out], { stdio: 'ignore' });
}
