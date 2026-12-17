#!/usr/bin/env node
// Checks that scenario, DSL and port files do not speak the old model's vocabulary.
//
// node vocab-check.mjs [--words analiza/<area>/forbidden-words.json] <file|dir> ...
//
// Every line is checked, comments and strings included, and so is the file name. Tokenization: tokens.mjs.
// Exit 0 = clean, 1 = forbidden words found (file:line:col), 2 = usage error.
// Do not pass the driver: it is the one layer allowed to use the old vocabulary.
import fs from 'node:fs';
import path from 'node:path';
import { key, wordsOf } from './tokens.mjs';

const SKIP_DIRS = new Set(['.git', 'node_modules', 'target', 'build', 'dist', 'out', 'bin', 'obj']);

function walk(p, acc) {
  const st = fs.statSync(p);
  if (st.isDirectory()) {
    for (const e of fs.readdirSync(p)) if (!SKIP_DIRS.has(e)) walk(path.join(p, e), acc);
  } else acc.push(p);
  return acc;
}

function findWordsFile() {
  const base = 'analiza';
  if (!fs.existsSync(base)) return null;
  const hits = fs.readdirSync(base).map((d) => path.join(base, d, 'forbidden-words.json')).filter((f) => fs.existsSync(f));
  return hits.length === 1 ? hits[0] : hits.length ? hits : null;
}

export function loadVocabulary(doc) {
  const allowed = new Set((doc.allowed || []).map((a) => key(a.word)));
  const forbidden = new Map();
  for (const w of doc.structural || []) if (!allowed.has(key(w))) forbidden.set(key(w), { word: w, kind: 'structural' });
  for (const f of doc.forbidden || []) {
    if (!allowed.has(key(f.word))) forbidden.set(key(f.word), { word: f.word, kind: 'island', from: f.from });
  }
  return forbidden;
}

export function checkText(text, file, forbidden) {
  const hits = [];
  const lines = [path.basename(file), ...text.split(/\r?\n/)];
  lines.forEach((line, i) => {
    for (const w of wordsOf(line)) {
      for (const part of w.parts) {
        const f = forbidden.get(key(part));
        if (f) hits.push({ file, line: i, col: w.col, word: f.word, in: w.word, kind: f.kind, text: line.trim() });
      }
    }
  });
  return hits;
}

function main() {
  const argv = process.argv.slice(2);
  let wordsFile = null;
  const targets = [];
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--words') wordsFile = argv[++i];
    else targets.push(argv[i]);
  }
  if (!wordsFile) {
    const found = findWordsFile();
    if (Array.isArray(found)) { console.error(`several vocabularies, pick one with --words: ${found.join(', ')}`); process.exit(2); }
    wordsFile = found;
  }
  if (!wordsFile || !targets.length) {
    console.error('usage: node vocab-check.mjs [--words analiza/<area>/forbidden-words.json] <file|dir> ...');
    process.exit(2);
  }
  const forbidden = loadVocabulary(JSON.parse(fs.readFileSync(wordsFile, 'utf8')));
  const files = targets.flatMap((t) => walk(t, []));
  const hits = files.flatMap((f) => checkText(fs.readFileSync(f, 'utf8'), f, forbidden));
  for (const h of hits) {
    const where = h.line === 0 ? `${h.file}:name` : `${h.file}:${h.line}:${h.col}`;
    console.log(`${where}  '${h.word}' (${h.kind}) in "${h.in}"  | ${h.text.slice(0, 120)}`);
  }
  console.log(`vocab-check: ${files.length} files, ${forbidden.size} forbidden words (${wordsFile}): `
    + (hits.length ? `${hits.length} hits` : 'clean'));
  process.exit(hits.length ? 1 : 0);
}

if (process.argv[1]?.endsWith('vocab-check.mjs')) main();
