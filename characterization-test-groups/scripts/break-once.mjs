#!/usr/bin/env node
// Break a green characterization test once: change one `then` (expected value or refusal reason), run the test,
// require red FROM THE ASSERTION (not an exception), restore the file, run again, require green.
//
// node break-once.mjs --file <scenario file> --from "<exact text>" --to "<broken text>" --cmd "<test command>"
//                     [--behaviour "<name>"] [--report analiza/break-once.json] [--assert-pattern <regex>]
//
// --from must occur exactly once in the file. The file is restored even when the command fails or is
// interrupted, and checked byte for byte. Use a command that prints the test summary (Maven: no -q).
// Verdict (in the JSON report and the exit code 0/1):
//   red-from-assertion  the broken run failed by an assertion (Surefire/Gradle: Failures > 0, Errors = 0)
//   red-from-error      the broken run failed by an exception or the build (Errors > 0, compile error, ...)
//   still-green         the broken run passed: the `then` does not check what you changed
//   no-tests-ran        the command ran no test (wrong filter?)
// After the restore the second run must be green with tests run > 0 ("green-after-restore").
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';

const DEFAULT_ASSERT = 'AssertionFailedError|AssertionError|ComparisonFailure|expected:|Expecting|assert\\w*\\(';

function parseArgs(argv) {
  const a = {};
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i].replace(/^--/, '');
    a[k] = argv[++i];
  }
  return a;
}

/** Last test summary in the output: Surefire/Failsafe "Tests run: n, Failures: f, Errors: e" or Gradle "n tests completed, f failed". */
export function summaryOf(output) {
  const sure = [...output.matchAll(/Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)/g)];
  if (sure.length) {
    const results = output.lastIndexOf('Results:');
    const after = results >= 0 ? sure.filter((m) => m.index > results) : [];
    const m = (after.length ? after : sure).at(-1);
    return { run: +m[1], failures: +m[2], errors: +m[3] };
  }
  const gr = [...output.matchAll(/(\d+) tests? completed(?:, (\d+) failed)?/g)].at(-1);
  if (gr) return { run: +gr[1], failures: +(gr[2] || 0), errors: 0 };
  return null;
}

export function classifyBroken(exitCode, output, assertPattern = DEFAULT_ASSERT) {
  const s = summaryOf(output);
  if (s) {
    if (s.run === 0) return 'no-tests-ran';
    if (s.errors > 0) return 'red-from-error';
    if (s.failures > 0) return 'red-from-assertion';
    return exitCode === 0 ? 'still-green' : 'red-from-error';
  }
  if (exitCode === 0) return 'still-green';
  return new RegExp(assertPattern).test(output) ? 'red-from-assertion' : 'red-from-error';
}

export function classifyGreen(exitCode, output) {
  const s = summaryOf(output);
  if (exitCode !== 0) return 'red-after-restore';
  if (s && s.run === 0) return 'no-tests-ran';
  return 'green-after-restore';
}

function run(cmd, logFile) {
  const t0 = Date.now();
  const r = spawnSync(cmd, { shell: true, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024 });
  const output = (r.stdout || '') + (r.stderr || '');
  fs.writeFileSync(logFile, output);
  return { code: r.status ?? 1, output, seconds: Math.round((Date.now() - t0) / 1000) };
}

const sha = (b) => crypto.createHash('sha256').update(b).digest('hex');

function main() {
  const a = parseArgs(process.argv.slice(2));
  if (!a.file || a.from === undefined || a.to === undefined || !a.cmd) {
    console.error('usage: node break-once.mjs --file <f> --from "<text>" --to "<text>" --cmd "<test command>" '
      + '[--behaviour <name>] [--report analiza/break-once.json] [--assert-pattern <regex>]');
    process.exit(2);
  }
  const original = fs.readFileSync(a.file);
  const text = original.toString('utf8');
  const n = text.split(a.from).length - 1;
  if (n !== 1) {
    console.error(`--from must occur exactly once in ${a.file}, found ${n}`);
    process.exit(2);
  }
  const report = a.report || path.join('analiza', 'break-once.json');
  fs.mkdirSync(path.dirname(report), { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const logBroken = path.join(path.dirname(report), `break-once-${stamp}-broken.log`);
  const logGreen = path.join(path.dirname(report), `break-once-${stamp}-restored.log`);
  const restore = () => fs.writeFileSync(a.file, original);
  const onSignal = () => { restore(); process.exit(130); };
  process.on('SIGINT', onSignal);
  process.on('SIGTERM', onSignal);

  let broken;
  try {
    fs.writeFileSync(a.file, text.replace(a.from, () => a.to));
    console.log(`broken: ${a.file}: "${a.from}" -> "${a.to}"; running: ${a.cmd}`);
    broken = run(a.cmd, logBroken);
  } finally {
    restore();
  }
  const restored = sha(fs.readFileSync(a.file)) === sha(original);
  const brokenVerdict = classifyBroken(broken.code, broken.output, a['assert-pattern']);
  console.log(`broken run: ${brokenVerdict} (exit ${broken.code}, ${broken.seconds}s, log ${logBroken})`);
  const failLines = broken.output.split(/\r?\n/).filter((l) => new RegExp(a['assert-pattern'] || DEFAULT_ASSERT).test(l)).slice(0, 3);
  for (const l of failLines) console.log(`  ${l.trim().slice(0, 200)}`);

  console.log(`restored: ${restored ? 'identical' : 'DIFFERENT - check the file!'}; running again`);
  const green = run(a.cmd, logGreen);
  const greenVerdict = classifyGreen(green.code, green.output);
  console.log(`restored run: ${greenVerdict} (exit ${green.code}, ${green.seconds}s, log ${logGreen})`);

  const ok = brokenVerdict === 'red-from-assertion' && greenVerdict === 'green-after-restore' && restored;
  const entry = {
    at: new Date().toISOString(), behaviour: a.behaviour || null, file: a.file, from: a.from, to: a.to, cmd: a.cmd,
    broken: { verdict: brokenVerdict, exit: broken.code, summary: summaryOf(broken.output), seconds: broken.seconds,
      log: logBroken, assertion_lines: failLines.map((l) => l.trim().slice(0, 300)) },
    restored: { identical: restored, verdict: greenVerdict, exit: green.code, summary: summaryOf(green.output),
      seconds: green.seconds, log: logGreen },
    ok,
  };
  const all = fs.existsSync(report) ? JSON.parse(fs.readFileSync(report, 'utf8')) : [];
  all.push(entry);
  fs.writeFileSync(report, JSON.stringify(all, null, 2) + '\n');
  console.log(`${ok ? 'OK' : 'NOT OK'}: break-once recorded in ${report}`);
  process.exit(ok ? 0 : 1);
}

if (process.argv[1]?.endsWith('break-once.mjs')) main();
