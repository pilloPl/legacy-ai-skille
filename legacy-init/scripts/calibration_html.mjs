// Offline presentation of calibration; ratings come from evidence, never an inferred score.
// Port of calibration_html.py (Node 22, standard library only).

export function text(value) {
  return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
}

export function heuristicId(heuristic) {
  return heuristic.id || heuristic.name;
}

const isLevel = level => Number.isInteger(level);

export function validateAssessments(data, artifacts) {
  const ids = data.heuristics.map(heuristicId);
  if (ids.some(i => !i) || new Set(ids).size !== ids.length) throw new Error('Heuristics need unique IDs or names.');
  for (const candidate of data.candidates || []) {
    for (const [key, assessment] of Object.entries(candidate.assessments || {})) {
      if (!ids.includes(key)) throw new Error('Assessment references an unknown heuristic: ' + key);
      const level = assessment.level;
      if (!isLevel(level) && level !== 'unknown' && level !== 'n/a') throw new Error('Assessment level must be 0..3, unknown or n/a.');
      if (isLevel(level) && (level < 0 || level > 3)) throw new Error('Assessment level must be 0..3, unknown or n/a.');
      if (!assessment.reason) throw new Error('Assessment needs a reason.');
      const references = assessment.evidence_ids || [];
      if (isLevel(level) && !references.length) throw new Error('An assessed signal needs evidence IDs, including level zero.');
      if (references.some(i => !(i in artifacts) || !candidate.evidence_ids.includes(i)))
        throw new Error('Assessment evidence must be registered and listed on the candidate.');
    }
  }
}

// Label sets; calibration "language" picks one ("pl" when missing, so older runs render as before).
export const LABELS = {
  pl: { lang: 'pl', title: 'Kalibracja analizy · miejsca do sprawdzenia', eyebrow: 'Legacy init / kalibracja analizy', h1: 'Miejsca do sprawdzenia',
    levels: { 0: '0 · Nie rozpoznano', 1: '1 · Słaba', 2: '2 · Umiarkowana', 3: '3 · Silna', unknown: '? · Brak danych', 'n/a': '— · Nie dotyczy' },
    notAssessed: 'Nie oceniono tej heurystyki dla tego miejsca.', noUnknowns: 'Nie zapisano niewiadomych.',
    empty: 'Nie wskazano jeszcze miejsc. Kalibracja pozostaje użyteczna bez kandydatur.',
    scope: 'Roboczy zakres', start: 'Punkt wyjścia', counts: (c, h) => `${c} miejsc · ${h} heurystyk`,
    order: 'Kolejność z kalibracji. Bez sumowania ocen i automatycznego rankingu.',
    reasons: 'Przesłanki wyboru miejsc', filter: 'Filtruj miejsca', search: 'Szukaj miejsca, powodu lub dowodu…',
    place: 'Miejsce / lokalizacja', why: 'Dlaczego warto sprawdzić',
    legend: ['0 · Nie rozpoznano sygnału', '1 · Słaba', '2 · Umiarkowana', '3 · Silna', '? · Brak danych', '— · Nie dotyczy'],
    note: `Intensywność koloru oznacza siłę konkretnej przesłanki w świetle wskazanych dowodów. Kliknij ocenę, aby zobaczyć uzasadnienie.
Kolor identyfikuje heurystykę, nie wartość domenową miejsca. Oceny są jawne i wymagają odczytania dowodów.
Brak danych różni się od oceny 0; nie rozpoznano sygnału nie znaczy, że zachowanie nie istnieje. Oceny różnych heurystyk nie tworzą wspólnej skali.`,
    next: 'Co sprawdzić dalej', unknowns: 'Niewiadome i ograniczenia',
    footer: (plan, rev) => `Źródło: calibration.json · Evidence Plan: ${plan} · Wersja kodu: ${rev}<br>Statyczny raport offline. Graf nie jest wymagany. Aktualność należy sprawdzić przed ponownym użyciem.`,
    unknownRev: 'nieznana',
    rt: { h2: 'Co zadziałało w działającej aplikacji', action: 'Akcja (wywołania API)', concept: 'Pojęcie', written: 'Zapis', read: 'Tylko odczyt',
      functions: 'Funkcje bazy', failed: 'nie wszystkie wywołania się udały', statements: n => `${n} instrukcji SQL`, evidence: 'Dowód',
      cmp: 'Kandydaci ze źródeł statycznych a to, co zadziałało', candidate: 'Kandydat', result: 'Wynik', fired: 'Zadziałało', silent: 'Nie zadziałało',
      baseline: 'Tło każdej akcji (nie liczy się jako potwierdzenie):', unclaimed: 'Zadziałało, choć żaden kandydat tam nie wskazywał:',
      write: 'zapis', dbFunctions: 'funkcje bazy',
      status: { reached: 'dotknięte w całości', 'partly-reached': 'dotknięte częściowo', 'not-reached': 'nie zadziałało',
        'not-exercised': 'nie przećwiczone', 'baseline-only': 'tylko tło (logowanie, uprawnienia)', 'no-expectation': 'bez oczekiwań' } } },
  en: { lang: 'en', title: 'Analysis calibration · places to inspect', eyebrow: 'Legacy init / analysis calibration', h1: 'Places to inspect',
    levels: { 0: '0 · Not recognised', 1: '1 · Weak', 2: '2 · Moderate', 3: '3 · Strong', unknown: '? · No data', 'n/a': '— · Not applicable' },
    notAssessed: 'This heuristic was not assessed for this place.', noUnknowns: 'No unknowns recorded.',
    empty: 'No places named yet. The calibration stays useful without candidates.',
    scope: 'Working scope', start: 'Starting point', counts: (c, h) => `${c} places · ${h} heuristics`,
    order: 'Order as given in the calibration. Ratings are not summed and there is no automatic ranking.',
    reasons: 'Why these places', filter: 'Filter places', search: 'Search a place, reason or evidence…',
    place: 'Place / location', why: 'Why inspect it',
    legend: ['0 · No signal recognised', '1 · Weak', '2 · Moderate', '3 · Strong', '? · No data', '— · Not applicable'],
    note: `Colour intensity shows how strongly the cited evidence supports one heuristic. Click a rating to see its reason.
The colour identifies the heuristic, not the domain value of the place. Ratings are explicit and require reading the evidence.
No data differs from 0; no signal recognised does not mean the behaviour is absent. Ratings of different heuristics do not share a scale.`,
    next: 'What to check next', unknowns: 'Unknowns and limitations',
    footer: (plan, rev) => `Source: calibration.json · Evidence Plan: ${plan} · Code revision: ${rev}<br>Static offline report. No graph required. Check freshness before reuse.`,
    unknownRev: 'unknown',
    rt: { h2: 'What fired in the running application', action: 'Action (API calls)', concept: 'Concept', written: 'Written', read: 'Read only',
      functions: 'Database functions', failed: 'not all calls succeeded', statements: n => `${n} SQL statements`, evidence: 'Evidence',
      cmp: 'Candidates from static sources vs what fired', candidate: 'Candidate', result: 'Result', fired: 'Fired', silent: 'Did not fire',
      baseline: 'Background of every action (does not count as confirmation):', unclaimed: 'Fired although no candidate pointed there:',
      write: 'written', dbFunctions: 'database functions',
      status: { reached: 'fully reached', 'partly-reached': 'partly reached', 'not-reached': 'did not fire',
        'not-exercised': 'not exercised', 'baseline-only': 'background only (login, rights)', 'no-expectation': 'no expectation' } } } };
const labelsFor = data => LABELS[data.language] || LABELS.pl;
const codes = list => (list || []).map(t => '<code>' + text(t) + '</code>').join('') || '—';

function comparison(c, R) {
  if (!c) return '';
  const STATUS = R.status;
  const rows = (c.candidates || []).map(k => `<tr><td><strong>${text(k.name)}</strong></td><td class="st-${text(k.status)}">${text(STATUS[k.status] || k.status)}</td>`
    + `<td>${codes(k.fired)}</td><td>${codes(k.never_fired)}</td></tr>`).join('');
  return `<h2 style="margin-top:22px">${R.cmp}</h2><p class="note">${text(c.note || '')}</p>`
    + `<table><thead><tr><th>${R.candidate}</th><th>${R.result}</th><th>${R.fired}</th><th>${R.silent}</th></tr></thead><tbody>${rows}</tbody></table>`
    + (c.baseline?.length ? `<p><strong>${R.baseline}</strong> ${codes(c.baseline)}</p>` : '')
    + `<p><strong>${R.unclaimed}</strong> ${R.write} ${codes(c.unclaimed_written)} · ${R.dbFunctions} ${codes(c.unclaimed_functions)}</p>`;
}

export function render(data) {
  const heuristics = data.heuristics;
  const L = labelsFor(data); const R = L.rt; const labels = L.levels;
  const hues = [215, 165, 275, 35, 335, 190];
  const rows = (data.candidates || []).map((candidate, i) => {
    const index = i + 1;
    const locations = candidate.locations.map(loc => '<code>' + text(loc) + '</code>').join('');
    const evidence = candidate.evidence_ids.map(text).join(' · ');
    const cells = heuristics.map((heuristic, col) => {
      const rating = (candidate.assessments || {})[heuristicId(heuristic)] || {};
      const level = rating.level ?? 'unknown';
      const reason = rating.reason ?? L.notAssessed;
      const references = (rating.evidence_ids || []).map(text).join(' · ');
      const lightness = { 0: 97, 1: 91, 2: 80, 3: 65 }[level] ?? 97;
      const style = isLevel(level) ? `background:hsl(${hues[col % hues.length]} 64% ${lightness}%)` : '';
      return `<td class="signal ${!isLevel(level) ? 'unknown' : 'measured'}" style="${style}">`
        + `<details><summary>${labels[level]}</summary><p>${text(reason)}</p>`
        + `<small>${references}</small></details></td>`;
    });
    return `<tr><td class="place"><span class="number">${String(index).padStart(2, '0')}</span>`
      + `<strong>${text(candidate.name || candidate.id || candidate.locations[0])}</strong>`
      + `${locations}</td><td class="reason">${text(candidate.reason)}<small>${evidence}</small></td>`
      + cells.join('') + '</tr>';
  });
  const headers = heuristics.map((h, i) => `<th style="border-top:4px solid hsl(${hues[i % hues.length]} 55% 48%)">`
    + `${text(h.name || heuristicId(h))}<small>${text(h.reason)}</small></th>`).join('');
  const checks = heuristics.map(h => `<li><strong>${text(h.name || heuristicId(h))}</strong> — ${text(h.check)}</li>`).join('');
  const unknowns = (data.unknowns || []).map(u => '<li>' + text(u) + '</li>').join('') || '<li>' + L.noUnknowns + '</li>';
  const rt = data.runtime;
  const runtime = !rt ? '' : `<section class="runtime"><h2>${R.h2}</h2>`
    + `<p class="note">${text(rt.limitations)}</p><table><thead><tr><th>${R.action}</th><th>${R.concept}</th><th>${R.written}</th><th>${R.read}</th><th>${R.functions}</th></tr></thead><tbody>`
    + (rt.actions || []).map(a => `<tr><td><strong>${text(a.name)}</strong>${a.http_ok === false ? '<small>' + R.failed + '</small>' : ''}<small>${R.statements(a.statements ?? '?')}</small></td>`
      + `<td>${text(a.concept || '')}</td><td>${(a.written || []).map(t => '<code>' + text(t) + '</code>').join('')}</td>`
      + `<td>${(a.tables || []).filter(t => !(a.written || []).includes(t)).map(t => '<code>' + text(t) + '</code>').join('')}</td>`
      + `<td>${(a.functions || []).map(t => '<code>' + text(t) + '</code>').join('')}</td></tr>`).join('')
    + `</tbody></table>${comparison(rt.comparison, R)}<small>${R.evidence}: ${text(rt.artifact_id)}${rt.run ? ' · telemetry/' + text(rt.run) : ''}</small></section>`;
  const empty = `<tr><td colspan="${heuristics.length + 2}" class="empty">${L.empty}</td></tr>`;
  return head(L) + `
<p class="goal">${text(data.goal)}</p><div class="context"><div><div class="eyebrow">${L.scope}</div>${text(data.scope)}</div>
<div><div class="eyebrow">${L.start}</div>${L.counts((data.candidates || []).length, heuristics.length)}<small>${L.order}</small></div></div>
<div class="toolbar"><h2>${L.reasons}</h2><input id="filter" type="search" aria-label="${L.filter}" placeholder="${L.search}"></div>
<div class="table-wrap"><table><thead><tr><th>${L.place}</th><th>${L.why}</th>${headers}</tr></thead><tbody>${rows.join('') || empty}</tbody></table></div>
<div class="legend">${L.legend.map((t, i) => i < 4 ? `<span>${t}</span>` : `<span class="missing">${t}</span>`).join('')}</div>
<p class="note">${L.note}</p>
${runtime}<div class="lower"><section><h2>${L.next}</h2><ul>${checks}</ul></section><section><h2>${L.unknowns}</h2><ul>${unknowns}</ul></section></div>
<footer>${L.footer(text(data.evidence_plan ?? 'evidence-plan.json'), text((data.source || {}).revision || L.unknownRev))}</footer>
</main><script>document.getElementById('filter').addEventListener('input',function(){const q=this.value.toLocaleLowerCase();document.querySelectorAll('tbody tr').forEach(row=>{row.hidden=!row.textContent.toLocaleLowerCase().includes(q)})});</script></html>`;
}

const head = L => `<!doctype html><html lang="${L.lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${L.title}</title><style>h1,h2{font-family:"Fraunces",Georgia,serif;font-weight:560}code{font-family:"IBM Plex Mono",ui-monospace,monospace}
*{box-sizing:border-box}body{margin:0;background:#f4efe6;color:#201a16;font:15px/1.55 "IBM Plex Sans","Segoe UI",system-ui,sans-serif}
main{max-width:1600px;margin:auto;padding:44px 32px}.eyebrow{text-transform:uppercase;letter-spacing:.16em;color:#b5632b;font-size:11px;font-weight:750}
h1{font-size:clamp(28px,4vw,44px);letter-spacing:-.04em;line-height:1.15;margin:12px 0 18px}h2{font-size:18px;margin:0 0 12px}
.goal{max-width:950px;font-size:19px}.muted,small{color:#6b5f54}small{display:block;font-size:12px;margin-top:8px;font-weight:400}
.context{display:flex;gap:24px;flex-wrap:wrap;margin:24px 0}.context>div{flex:1;min-width:240px;background:#fbf8f2;border:1px solid #d8cdbb;border-radius:14px;padding:20px}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:16px;margin:34px 0 14px;flex-wrap:wrap}
input{font:inherit;border:1px solid #d8cdbb;border-radius:9px;padding:10px 14px;min-width:260px;background:#fbf8f2}
.table-wrap{overflow:auto;border:1px solid #d8cdbb;border-radius:14px;background:#fbf8f2;box-shadow:0 6px 26px #3c281408;max-height:75vh}
table{border-collapse:separate;border-spacing:0;width:100%;min-width:900px}th{text-align:left;background:#fbf8f2;position:sticky;top:0;z-index:1;padding:18px 16px;min-width:175px;border-bottom:1px solid #d8cdbb;font-size:13px;vertical-align:top}
th small{max-width:240px}td{padding:18px 16px;border-bottom:1px solid #e6dccb;vertical-align:top}tr:last-child td{border-bottom:0}
.place{min-width:230px;max-width:340px}.place strong{display:block;font-size:16px}.number{font-size:11px;color:#7a6d60;font-variant-numeric:tabular-nums}
code{display:block;overflow-wrap:anywhere;font-size:11px;margin-top:7px;color:#5a4d42}.reason{min-width:260px;max-width:420px}.signal{min-width:175px;border-left:4px solid #fbf8f2}.signal p{font-size:13px;margin:12px 0 4px}
summary{cursor:pointer;font-size:13px;font-weight:650}.unknown{background:repeating-linear-gradient(135deg,#efe7da,#efe7da 7px,#e6dccb 7px,#e6dccb 8px);color:#6b5f54}
.legend{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}.legend span{border-radius:6px;padding:5px 10px;font-size:12px;background:#efe7da}.legend .missing{border:1px dashed #a89884;background:#efe7da}
.note{max-width:1100px;font-size:13px;color:#6b5f54}.lower{display:grid;grid-template-columns:1.4fr 1fr;gap:24px;margin-top:30px}.lower section{padding:24px;background:#fbf8f2;border:1px solid #d8cdbb;border-radius:14px}li{margin:10px 0}ul{padding-left:20px}.empty{padding:40px;color:#6b5f54}footer{margin-top:28px;font-size:11px;color:#7a6d60;overflow-wrap:anywhere}
.runtime{margin-top:30px;padding:24px;background:#fbf8f2;border:1px solid #d8cdbb;border-radius:14px;overflow:auto}.runtime table{min-width:700px}.runtime th{position:static}.runtime p code{display:inline;margin:0 6px 0 0}.st-not-reached{background:#f3d6cc}.st-partly-reached{background:#f4e7c8}.st-reached{background:#d5ead8}.st-baseline-only{background:#ece4f3}
@media(max-width:700px){main{padding:24px 16px}.lower{grid-template-columns:1fr}input{width:100%}}@media print{input{display:none}.table-wrap{overflow:visible;max-height:none}th{position:static}details>p{display:block}.signal{print-color-adjust:exact}}
</style><main><div class="eyebrow">${L.eyebrow}</div><h1>${L.h1}</h1>`;
