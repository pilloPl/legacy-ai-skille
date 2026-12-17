// node --test <skill-dir>/scripts/test
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { key, splitIdentifier } from '../tokens.mjs';
import { buildVocabulary, readFileList, sqlOfFile, wordsOfSource } from '../forbidden-words.mjs';
import { checkText, loadVocabulary } from '../vocab-check.mjs';
import { classifyBroken, classifyGreen, summaryOf } from '../break-once.mjs';

const dir = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'ct-'));

test('identifiers split by camelCase, underscores and acronyms; plurals share a key', () => {
  assert.deepEqual(splitIdentifier('findSubtreeGroupIds'), ['find', 'subtree', 'group', 'ids']);
  assert.deepEqual(splitIdentifier('TBL_GROUP'), ['tbl', 'group']);
  assert.deepEqual(splitIdentifier('XMLParser2Node'), ['xml', 'parser', 'node']);
  assert.equal(key('groups'), key('group'));
  assert.equal(key('ancestries'), 'ancestry');
  assert.equal(key('status'), 'status');
});

test('island words come from declarations, JPA names and SQL; programming words are not forbidden', () => {
  const java = `
    @Table(name = "TBL_GROUP")
    public class GroupService {
      private final GroupDao groupDao;
      // findManageable is not a declaration in a comment
      public List<Long> findManageable(Group group) { return dao.q("SELECT ID FROM TBL_GROUP WHERE PARENT_ID = :id"); }
      String msg = "cannot delete it from the list";
    }`;
  const v = buildVocabulary({ sources: wordsOfSource(java, 'GroupService.java') });
  const words = v.forbidden.map((f) => f.word);
  assert.ok(words.includes('manageable'));
  assert.ok(!words.includes('service') && !words.includes('find') && !words.includes('cannot'));
  assert.ok(v.structural.includes('group') && v.structural.includes('parent'));
});

test('named-query XML contributes only the entries the island mentions', () => {
  const xml = `<entry key="usedQuery"><![CDATA[SELECT LVL FROM TBL_GROUP]]></entry>
               <entry key="otherQuery"><![CDATA[SELECT X FROM UNRELATED_TABLE]]></entry>`;
  const { sql, used } = sqlOfFile(xml, `@Value("#{sqls['usedQuery']}")`);
  assert.deepEqual(used, ['usedQuery']);
  assert.ok(sql.includes('TBL_GROUP') && !sql.includes('UNRELATED_TABLE'));
});

test('file list takes paths from code blocks and ignores commands', () => {
  const md = 'Intro\n```pliki\na/b/Group.java\nc/D.java\n```\n```bash\ngit -C .claude/skills fetch -q\n```\n';
  assert.deepEqual(readFileList(md), ['a/b/Group.java', 'c/D.java']);
});

test('allowed words win and are kept; vocab check finds forbidden words in code and comments', () => {
  const v = buildVocabulary({
    sources: wordsOfSource('class CampsiteGroupTariff { }', 'X.java'),
    previous: { allowed: [{ word: 'campsite', why: 'what the business sells at' }] },
  });
  const forbidden = loadVocabulary(v);
  const hits = checkText('// moves the campsite to another parent\nvoid moveCampsite() {}\nTariffs tariffs;', 'Dsl.java', forbidden);
  assert.deepEqual(hits.map((h) => `${h.line}:${h.word}`), ['1:parent', '3:tariff', '3:tariff']);
});

test('vocab-check CLI exits 1 with file:line and 0 when clean', () => {
  const d = tmp();
  const words = path.join(d, 'fw.json');
  fs.writeFileSync(words, JSON.stringify({ structural: ['tree'], forbidden: [{ word: 'manageable' }], allowed: [] }));
  fs.writeFileSync(path.join(d, 'Bad.java'), 'class A {\n  boolean isManageable; // tree walk\n}\n');
  fs.writeFileSync(path.join(d, 'Good.java'), 'class B { boolean canServiceTheSocket; }\n');
  const run = (f) => spawnSync(process.execPath, [path.join(dir, 'vocab-check.mjs'), '--words', words, f], { encoding: 'utf8' });
  const bad = run(path.join(d, 'Bad.java'));
  assert.equal(bad.status, 1);
  assert.match(bad.stdout, /Bad\.java:2:\d+ +'manageable'/);
  assert.match(bad.stdout, /Bad\.java:2:\d+ +'tree'/);
  assert.equal(run(path.join(d, 'Good.java')).status, 0);
});

test('break-once tells an assertion failure from an exception', () => {
  const assertionRed = 'Results:\n[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0';
  const exceptionRed = 'Results:\n[ERROR] Tests run: 1, Failures: 0, Errors: 1, Skipped: 0';
  assert.deepEqual(summaryOf(assertionRed), { run: 1, failures: 1, errors: 0 });
  assert.equal(classifyBroken(1, assertionRed), 'red-from-assertion');
  assert.equal(classifyBroken(1, exceptionRed), 'red-from-error');
  assert.equal(classifyBroken(0, 'Tests run: 1, Failures: 0, Errors: 0'), 'still-green');
  assert.equal(classifyBroken(1, 'Tests run: 0, Failures: 0, Errors: 0'), 'no-tests-ran');
  assert.equal(classifyBroken(1, 'AssertionError: expected 5 but was 4'), 'red-from-assertion');
  assert.equal(classifyGreen(0, 'Tests run: 3, Failures: 0, Errors: 0'), 'green-after-restore');
});

test('break-once CLI breaks, restores byte for byte and records the verdict', () => {
  const d = tmp();
  const f = path.join(d, 'Scenario.txt');
  fs.writeFileSync(f, 'then price is 0.35\n');
  // the "test": fails with an assertion when the file says 0.99, passes otherwise
  const t = path.join(d, 't.mjs');
  fs.writeFileSync(t, `import fs from 'node:fs';
    const ok = fs.readFileSync(${JSON.stringify(f)}, 'utf8').includes('0.35');
    console.log('Results:'); console.log(ok ? 'Tests run: 1, Failures: 0, Errors: 0' : 'AssertionError expected 0.35\\nTests run: 1, Failures: 1, Errors: 0');
    process.exit(ok ? 0 : 1);`);
  const report = path.join(d, 'break-once.json');
  const r = spawnSync(process.execPath, [path.join(dir, 'break-once.mjs'), '--file', f, '--from', '0.35', '--to', '0.99',
    '--cmd', `"${process.execPath}" "${t}"`, '--report', report], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stdout + r.stderr);
  assert.equal(fs.readFileSync(f, 'utf8'), 'then price is 0.35\n');
  const [entry] = JSON.parse(fs.readFileSync(report, 'utf8'));
  assert.equal(entry.broken.verdict, 'red-from-assertion');
  assert.equal(entry.restored.verdict, 'green-after-restore');
});
