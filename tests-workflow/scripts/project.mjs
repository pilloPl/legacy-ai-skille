// Projection of the run's state onto the data the dashboard reads (window.MAISTER_DATA in dashboard-data.js).
// The dashboard is the operator dashboard of the maister plugin, adapted: steps as a list, gates as cards on top,
// assumptions of the advisor as open questions. state.mjs rewrites the file on every change of the state.
const STATUS = { done: 'completed', running: 'in_progress', pending: 'pending', skipped: 'skipped', failed: 'failed' };
const ICON = { clients: 'analysis', advisor: 'spec', pick: 'plan', tests: 'code', gates: 'verify' };
const short = (t, n = 110) => (String(t).length > n ? String(t).slice(0, n - 1) + '…' : String(t));

export function project(s) {
  const clients = s.clients || [], effects = s.effects || [], tests = s.tests || [], gates = s.gates || [];
  // ids s1, s2, … are set-up steps the test-writing agent did around the system (step 4), not the advisor's questions
  const setUp = (s.questions || []).filter((q) => /^s\d/.test(q.id));
  const questions = (s.questions || []).filter((q) => !/^s\d/.test(q.id));
  const fromCode = questions.filter((q) => q.a && q.source === 'code').length;
  const assumed = questions.filter((q) => q.a && q.source !== 'code');
  const picked = effects.filter((e) => e.picked);
  const detail = {
    clients: () => ({ summary: clients.length ? `${clients.length} clients: ${clients.filter((c) => c.source === 'codegraph').length} from CodeGraph, ${clients.filter((c) => c.source !== 'codegraph').length} found by reading. ${clients.map((c) => short(c.name, 60)).join(' · ')}` : null }),
    advisor: () => ({
      summary: questions.length ? `${questions.length} questions: ${fromCode} answered from the code, ${assumed.length} assumed. ${effects.length} effects.` : null,
      risks: assumed.map((q) => `${q.q} → assumed: ${q.a}`),
      artifacts: questions.length ? [{ path: 'advisor.md', label: 'advisor.md', html: false }] : [],
    }),
    pick: () => ({
      summary: picked.length ? picked.map((e, i) => `${i + 1}. ${short(e.text, 160)}`).join(' ') : null,
      gate: s.pick ? { question: 'Which effects do we test?', answer: `${(s.pick.ids || []).join(', ')} (${s.pick.by}${s.pick.note ? ': ' + s.pick.note : ''})` } : null,
    }),
    tests: () => ({
      summary: tests.length ? `${tests.length} files: ${[...new Set(tests.map((t) => t.layer))].join(', ')}. Attempt ${s.attempts || 1} of ${(s.max_retries || 2) + 1}.${setUp.length ? ` Set-up done around the system: ${setUp.length}.` : ''}` : null,
      risks: setUp.map((q) => `${q.q} → ${q.a || 'not answered'}`),
      artifacts: tests.map((t) => ({ path: '../../' + t.file, label: `${t.layer}: ${t.file.split('/').pop()}`, html: false })),
    }),
    gates: () => ({ summary: gates.some((g) => g.status !== 'pending') ? gates.map((g) => `${g.id}: ${g.status}`).join(' · ') : null }),
  };
  const phases = (s.steps || []).map((p, i) => {
    const d = detail[p.id] ? detail[p.id]() : {};
    return { id: `step-${i + 1}`, name: `${i + 1}. ${p.title}`, icon_hint: ICON[p.id] || 'analysis', status: STATUS[p.status] || p.status,
      started: p.started_at, completed: p.finished_at, skip_reason: null,
      summary: [p.by && `Who decides: ${p.by}.`, p.note, d.summary].filter(Boolean).join(' '),
      decisions: [], risks: d.risks || [], artifacts: d.artifacts || [], gate: d.gate || null };
  });
  const red = gates.filter((g) => g.status === 'fail');
  const running = (s.steps || []).find((p) => p.status === 'running');
  const allPass = gates.length > 0 && gates.every((g) => g.status === 'pass');
  return {
    generated: s.updated_at,
    task: { title: s.target, type: 'tests-workflow',
      status: s.status === 'done' ? 'completed' : s.status === 'stopped' ? 'blocked' : 'in_progress',
      description: 'Characterization tests for one method: five steps, three gates.', path: 'analiza/tests-workflow',
      current_activity: running ? running.title : null },
    characteristics: {},
    phases,
    gates: gates.map((g) => ({ id: g.id, title: g.title, status: g.status, evidence: g.evidence || null })),
    verification: { status: allPass ? 'passed' : red.length ? 'failed' : null,
      issues: red.map((g) => ({ severity: 'critical', category: 'gate', description: `${g.title}: ${g.evidence || ''}`, fixable: true, fixed: false })),
      fixes: [], reverify_count: Math.max(0, (s.attempts || 1) - 1) },
  };
}
