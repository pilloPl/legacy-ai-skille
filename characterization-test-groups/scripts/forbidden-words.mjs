#!/usr/bin/env node
// Builds the forbidden vocabulary of an island: the words of the old model that must not appear in the
// scenario, DSL and port layers of a characterization test (only the driver may speak them).
//
// node forbidden-words.mjs --area <area> [--island <area>-current-model.json] [--files <list.md>] [--sql <file>]...
//                          [--root <repo>] [--out analiza/<area>/forbidden-words.json] [file ...]
//
// Sources of words, all from the island only:
//   - declarations in source files: class/interface/enum/record names, method names, field names;
//   - JPA mapping names: @Table/@Column/@JoinColumn/@JoinTable/@SecondaryTable/@CollectionTable(name = "...");
//   - SQL: string literals that look like SQL, whole .sql files, and in --sql files either the whole file or, for a
//     properties XML of named queries (<entry key="...">), only the entries whose key an island file mentions;
//   - `maps_to_tables` of the island artifacts (concept-explorer JSON);
//   - the structural words of a tree model (tokens.mjs STRUCTURAL), kept in the JSON as `structural`.
// Programming words (tokens.mjs GENERIC) never become forbidden. Words in `allowed` (with `why`) are kept across
// regenerations and win over everything; an allowed structural word prints a warning.
import fs from 'node:fs';
import path from 'node:path';
import { GENERIC, STRUCTURAL, WORD_RE, key, splitIdentifier } from './tokens.mjs';

function parseArgs(argv) {
  const a = { files: [], sql: [], lists: [], root: '.' };
  for (let i = 0; i < argv.length; i++) {
    const v = argv[i];
    const next = () => argv[++i];
    if (v === '--area') a.area = next();
    else if (v === '--island') a.island = next();
    else if (v === '--files') a.lists.push(next());
    else if (v === '--sql') a.sql.push(next());
    else if (v === '--root') a.root = next();
    else if (v === '--out') a.out = next();
    else if (v === '-h' || v === '--help') a.help = true;
    else a.files.push(v);
  }
  return a;
}

/** Paths from a file list: lines inside ``` blocks if there are any, otherwise every non-empty line. */
export function readFileList(text) {
  const blocks = [...text.matchAll(/```[^\n]*\n([\s\S]*?)```/g)].map((m) => m[1]);
  const lines = (blocks.length ? blocks.join('\n') : text).split(/\r?\n/);
  return lines.map((l) => l.trim().replace(/^[-*]\s+/, '').replace(/`/g, ''))
    .filter((l) => l && !/\s/.test(l) && /[/\\]/.test(l) && /\.\w+$/.test(l));
}

export function islandFromModel(json) {
  const files = new Set();
  const tables = new Set();
  const islands = Array.isArray(json.islands) ? json.islands : [json];
  for (const isl of islands) {
    for (const art of isl.artifacts || []) {
      if (art.file) files.add(String(art.file).split(':')[0]);
      for (const t of art.maps_to_tables || []) tables.add(t);
    }
  }
  return { files: [...files], tables: [...tables] };
}

// uppercase SQL, or lowercase SQL with its typical shape; plain sentences ("cannot delete it from ...") do not match
const SQL_LIKE = /\b(SELECT|INSERT|UPDATE|DELETE)\b[\s\S]*\b(FROM|INTO|SET|WHERE)\b|\bselect\s+[\w*.,\s]+\s+from\s+\w|\binsert\s+into\s+\w|\bupdate\s+\w+\s+set\s|\bdelete\s+from\s+\w/;

/** Identifier occurrences (word -> source label) found in one file. */
export function wordsOfSource(text, file) {
  const found = [];
  const add = (word, how) => found.push({ word, how: `${how} ${path.basename(file)}` });
  const ext = path.extname(file).toLowerCase();
  if (ext === '.sql') {
    for (const m of text.matchAll(WORD_RE)) add(m[0], 'sql');
    return found;
  }
  const code = text.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/\/\/[^\n]*/g, ' ');
  for (const m of code.matchAll(/\b(?:class|interface|enum|record|struct|trait|object)\s+([A-Za-z_]\w*)/g)) add(m[1], 'type');
  // method declarations: a return type (or modifiers) followed by name( ... ) {  or  ;  (interfaces)
  for (const m of code.matchAll(/(?:^|\n)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:(?:public|protected|private|static|final|abstract|synchronized|default|override|async|internal|virtual)\s+)*[\w<>\[\],.?]+(?:\s*<[^>]*>)?\s+([a-z_]\w*)\s*\([^;{]*\)\s*(?:throws[^{;]*)?[{;]/g)) {
    if (!['if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'else'].includes(m[1])) add(m[1], 'method');
  }
  // field declarations: modifiers + type + name followed by = or ;
  for (const m of code.matchAll(/(?:^|\n)\s*(?:(?:public|protected|private|static|final|transient|volatile|readonly|const)\s+)+[\w<>\[\],.?]+(?:\s*<[^>]*>)?\s+([A-Za-z_]\w*)\s*(?:=|;)/g)) add(m[1], 'field');
  // record components and plain fields without modifiers inside records are covered by the type/method passes
  for (const m of code.matchAll(/@(?:Table|Column|JoinColumn|JoinTable|SecondaryTable|CollectionTable)\s*\(([^)]*)\)/g)) {
    for (const n of m[1].matchAll(/name\s*=\s*"([^"]+)"/g)) add(n[1], 'mapping');
  }
  for (const m of text.matchAll(/"((?:[^"\\\n]|\\.)*)"/g)) {
    if (SQL_LIKE.test(m[1])) for (const w of m[1].matchAll(WORD_RE)) add(w[0], 'sql');
  }
  return found;
}

/** SQL of a --sql file: whole file, or for a named-query XML only the entries the island mentions. */
export function sqlOfFile(text, islandText) {
  const entries = [...text.matchAll(/<entry\s+key="([^"]+)"\s*>([\s\S]*?)<\/entry>/g)];
  if (!entries.length) return { sql: text, used: ['(whole file)'] };
  const used = entries.filter((e) => islandText.includes(`'${e[1]}'`) || islandText.includes(`"${e[1]}"`));
  return { sql: used.map((e) => e[2]).join('\n'), used: used.map((e) => e[1]) };
}

export function buildVocabulary({ sources, sqlTexts = [], tables = [], previous = {} }) {
  const structural = previous.structural || STRUCTURAL;
  const structuralKeys = new Set(structural.map(key));
  const allowed = previous.allowed || [];
  const allowedKeys = new Set(allowed.map((a) => key(a.word)));
  const byKey = new Map();
  const note = (word, how) => {
    for (const part of splitIdentifier(word)) {
      const k = key(part);
      if (GENERIC.has(k)) continue;
      if (!byKey.has(k)) byKey.set(k, { word: part, from: new Set(), count: 0 });
      const e = byKey.get(k);
      e.count++;
      if (e.from.size < 4) e.from.add(word);
    }
  };
  for (const { word, how } of sources) note(word, how);
  for (const sql of sqlTexts) for (const m of sql.matchAll(WORD_RE)) note(m[0], 'sql');
  for (const t of tables) note(t, 'table');
  const forbidden = [...byKey.entries()]
    .filter(([k]) => !allowedKeys.has(k) && !structuralKeys.has(k))
    .sort((a, b) => b[1].count - a[1].count || a[0].localeCompare(b[0]))
    .map(([, e]) => ({ word: e.word, count: e.count, from: [...e.from] }));
  const warnings = allowed.filter((a) => structuralKeys.has(key(a.word)))
    .map((a) => `allowed word '${a.word}' is structural; it is allowed only because of: ${a.why || '(no why!)'}`);
  for (const a of allowed) if (!a.why) warnings.push(`allowed word '${a.word}' has no "why"`);
  return { structural, forbidden, allowed, warnings };
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.area) {
    console.log('usage: node forbidden-words.mjs --area <area> [--island <current-model.json>] [--files <list>] '
      + '[--sql <file>]... [--root <repo>] [--out <json>] [file ...]');
    process.exit(args.help ? 0 : 2);
  }
  const root = path.resolve(args.root);
  let files = [...args.files];
  let tables = [];
  if (args.island) {
    const isl = islandFromModel(JSON.parse(fs.readFileSync(args.island, 'utf8')));
    files.push(...isl.files);
    tables = isl.tables;
  }
  for (const list of args.lists) files.push(...readFileList(fs.readFileSync(list, 'utf8')));
  files = [...new Set(files)];
  if (!files.length) {
    console.error('no island files: give --island, --files or file paths');
    process.exit(2);
  }
  const missing = [];
  const sources = [];
  let islandText = '';
  for (const f of files) {
    const p = path.resolve(root, f);
    if (!fs.existsSync(p)) { missing.push(f); continue; }
    const text = fs.readFileSync(p, 'utf8');
    islandText += text + '\n';
    sources.push(...wordsOfSource(text, p));
  }
  const sqlTexts = [];
  const sqlUsed = [];
  for (const s of args.sql) {
    const { sql, used } = sqlOfFile(fs.readFileSync(path.resolve(root, s), 'utf8'), islandText);
    sqlTexts.push(sql);
    sqlUsed.push(`${s}: ${used.join(', ') || '(no entry mentioned by the island)'}`);
  }
  const out = args.out || path.join('analiza', args.area, 'forbidden-words.json');
  const previous = fs.existsSync(out) ? JSON.parse(fs.readFileSync(out, 'utf8')) : {};
  const v = buildVocabulary({ sources, sqlTexts, tables, previous });
  const doc = {
    area: args.area,
    generated_by: 'characterization-test-groups/scripts/forbidden-words.mjs',
    generated_at: new Date().toISOString(),
    tokenization: 'words /[A-Za-z][A-Za-z0-9_$]*/, split on _ $ digits and camelCase (acronyms kept), lowercased, '
      + 'parts < 3 letters dropped, compared by naive singular (ies->y, -es after ch/sh/x/ss, -s not after s/u). '
      + 'Comments and strings are checked too. Programming words (tokens.mjs GENERIC) are never forbidden.',
    island_files: files.filter((f) => !missing.includes(f)),
    missing_files: missing,
    sql_sources: sqlUsed,
    structural: v.structural,
    allowed: v.allowed,
    forbidden: v.forbidden,
  };
  fs.mkdirSync(path.dirname(out), { recursive: true });
  fs.writeFileSync(out, JSON.stringify(doc, null, 2) + '\n');
  console.log(`${out}: ${v.forbidden.length} forbidden words from ${doc.island_files.length} island files, `
    + `${v.structural.length} structural, ${v.allowed.length} allowed`);
  if (missing.length) console.log(`missing island files (skipped): ${missing.join(', ')}`);
  for (const s of sqlUsed) console.log(`sql ${s}`);
  for (const w of v.warnings) console.log(`WARNING ${w}`);
  console.log('forbidden (word count): ' + v.forbidden.map((f) => `${f.word}(${f.count})`).join(', '));
  console.log('Move genuine domain words to "allowed" with a "why" (edit the JSON); re-running keeps them.');
}

if (import.meta.url === `file://${process.argv[1]}` || process.argv[1]?.endsWith('forbidden-words.mjs')) main();
