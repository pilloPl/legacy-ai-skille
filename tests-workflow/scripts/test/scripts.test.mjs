// node --test <skill-dir>/scripts/test/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { apply, freshState, pace, report } from '../state.mjs';
import { callersOf, isTestPath } from '../clients.mjs';
import { breakEvidence, surefireSummary, testsVerdict, vocabEvidence } from '../gates.mjs';

const scripts = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'tw-'));
process.env.TW_NO_PACE = '1';
const node = (cwd, ...args) => spawnSync(process.execPath, args, { cwd, encoding: 'utf8' });

test('steps get timestamps; a question is asked first and answered later with its source', () => {
  let st = freshState('setX');
  st = apply(st, 'step', { _: ['advisor', 'running'] });
  st = apply(st, 'ask', { _: [], id: 'q1', q: 'Who may set it?' });
  assert.equal(st.questions[0].a, null);
  st = apply(st, 'answer', { _: [], id: 'q1', a: 'TARIFF_EDIT right', source: 'code', where: 'A.java:10' });
  st = apply(st, 'step', { _: ['advisor', 'done'] });
  const s = st.steps.find((x) => x.id === 'advisor');
  assert.ok(s.started_at && s.finished_at);
  assert.equal(st.questions[0].source, 'code');
  assert.throws(() => apply(st, 'answer', { _: [], id: 'q9', a: 'x', source: 'code' }), /ask it first/);
  assert.throws(() => apply(st, 'answer', { _: [], id: 'q1', a: 'x', source: 'guess' }), /code or assumption/);
});

test('pick marks only the chosen effects and records who picked; attempt resets the gates', () => {
  let st = freshState('setX');
  st = apply(st, 'effect', { _: [], id: 'e1', text: 'price shown', recommended: true });
  st = apply(st, 'effect', { _: [], id: 'e2', text: 'audit line' });
  st = apply(st, 'pick', { _: [], ids: 'e1', by: 'auto' });
  assert.deepEqual(st.effects.map((e) => e.picked), [true, false]);
  assert.equal(st.pick.by, 'auto');
  st = apply(st, 'gate', { _: [], id: 'tests', status: 'fail', evidence: 'Tests run: 0' });
  st = apply(st, 'attempt', { _: [] });
  assert.equal(st.attempts, 2);
  assert.equal(st.gates.find((g) => g.id === 'tests').status, 'pending');
  assert.match(report(st), /Picked automatically/);
});

test('CLI writes state.json and the state.js mirror the dashboard loads', () => {
  const d = tmp();
  assert.equal(node(d, path.join(scripts, 'state.mjs'), 'init', '--target', 'setX (POST /x)').status, 0);
  assert.equal(node(d, path.join(scripts, 'state.mjs'), 'client', '--name', 'Page', '--where', 'a.tsx:3', '--source', 'reading').status, 0);
  const js = fs.readFileSync(path.join(d, 'analiza/tests-workflow/state.js'), 'utf8');
  assert.match(js, /^window\.STATE = \{/);
  const st = JSON.parse(fs.readFileSync(path.join(d, 'analiza/tests-workflow/state.json'), 'utf8'));
  assert.equal(st.clients[0].source, 'reading');
  assert.notEqual(node(d, path.join(scripts, 'state.mjs'), 'client', '--name', 'P', '--source', 'magic').status, 0);
  assert.equal(node(d, path.join(scripts, 'dashboard.mjs')).status, 0);
  assert.ok(fs.existsSync(path.join(d, 'analiza/tests-workflow/dashboard.html')));
});

test('CodeGraph callers: one per caller, tests marked, interface dispatch named', () => {
  const json = { definitions: [{
    definition: { name: 'setX', qualifiedName: 'p::Impl::setX' },
    callers: [{ id: 'a', name: 'setX', filePath: 'api/src/main/java/Api.java', startLine: 63 },
      { id: 'b', name: 'itWorks', filePath: 'core/src/test/java/ImplTest.java', startLine: 96 }],
    edges: [{ source: 'a', line: 63, provenance: 'heuristic', metadata: { synthesizedBy: 'interface-impl' } }],
  }] };
  const c = callersOf(json);
  assert.equal(c.length, 2);
  assert.equal(c[0].name, 'Api.setX → Impl.setX');
  assert.equal(c[0].kind, 'production');
  assert.match(c[0].how, /interface-impl/);
  assert.equal(c[1].kind, 'test');
  assert.ok(isTestPath('x/src/test/java/A.java') && !isTestPath('x/src/main/java/Testing.java'));
});

test('gates read the Surefire summary after Results and refuse zero tests', () => {
  const out = '[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0 -- in A\n[INFO] Results:\n[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0\n';
  assert.deepEqual(surefireSummary(out), { run: 2, failures: 0, errors: 0, skipped: 0 });
  assert.equal(testsVerdict(0, out).ok, true);
  assert.equal(testsVerdict(0, '[INFO] Tests run: 0, Failures: 0, Errors: 0, Skipped: 0').ok, false);
  assert.equal(testsVerdict(1, 'BUILD FAILURE').ok, false);
  assert.match(vocabEvidence(1, "a.java:3:5  'group' (structural) in \"groupId\"  | x\nvocab-check: 3 files, 40 forbidden words (w.json): 1 hits"), /first: a\.java:3:5/);
  assert.equal(breakEvidence('price', 'broken run: red-from-assertion (exit 1)\nrestored run: green-after-restore (exit 0)'),
    'price: red-from-assertion → green-after-restore');
});

test('pace: batched findings are refused, so the dashboard shows them one by one', () => {
  delete process.env.TW_NO_PACE;
  try {
    const st = freshState('setX');
    const at = new Date(Date.now() - 500).toISOString();
    st.questions.push({ id: 'q1', q: 'Who?', a: null, asked_at: at });
    assert.throws(() => pace(st, 'answer', { id: 'q1' }), /look the answer to q1 up/);
    assert.throws(() => pace(st, 'ask', { id: 'q2' }), /answer q1 before/);
    st.questions[0].a = 'x'; st.questions[0].answered_at = at;
    assert.throws(() => pace(st, 'ask', { id: 'q2' }), /one finding per tool call/);
    assert.doesNotThrow(() => pace(st, 'ask', { id: 'q2' }, Date.now() + 5000));
    st.clients.push({ source: 'codegraph', at });
    assert.doesNotThrow(() => pace(st, 'client', { source: 'reading' }));
  } finally { process.env.TW_NO_PACE = '1'; }
});
