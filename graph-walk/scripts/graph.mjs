#!/usr/bin/env node
// graph-walk: walks the project's dependency graph kept in one SQLite file (data/graph.db next to this script).
// The graph is a CodeGraph index (source = static) plus edges a parser cannot resolve, added by project rules
// (source = rule) and by an LLM whose proposals were checked against the code (source = llm).
// Deterministic: the same file gives the same answer. Node 22.13+ (built-in node:sqlite), no npm install.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const [maj, min] = process.versions.node.split(".").map(Number);
if (maj < 22 || (maj === 22 && min < 13)) {
  console.error(`graph-walk needs Node 22.13+ (built-in node:sqlite); this is Node ${process.versions.node}.`);
  process.exit(1);
}
process.removeAllListeners("warning");           // node:sqlite prints an ExperimentalWarning on some versions
const { DatabaseSync } = await import("node:sqlite");

const HELP = `graph-walk <command> [arguments] [options]

Walk the graph
  blast <symbol>        what to test before changing it: entries that reach it, what it reaches outside the
                        system, events on the way, tests that exist; each line says whether a parser alone sees it
  upstream <symbol>     entries (http endpoints, jobs) that reach the symbol, with one shortest path each
  downstream <symbol>   what the symbol reaches: outbound calls, events sent, classes
  path <from> <to>      shortest path between two symbols, hop by hop, with the evidence of every hop
  route <symbol>        how to get there: the way from every entry drawn hop by hop, the part all entries share
                        drawn once; each hop names its mechanism and leaves "when: ?" for the condition in the code
  route <from> <to>     the same drawing for one path between two symbols
  callers <symbol>      direct callers        callees <symbol>   direct callees
  tests <symbol>        tests around the symbol: those that call it, those that call the methods it uses in its own
                        class, those that call the far side; and the far-side methods no test calls

Where the edges come from
  edges --source rule|llm|static [--rule <name>]   list edges by source (rule + llm = what a parser does not have)
  gaps                  where the graph stops: events nobody listens to, dynamic sites no rule resolves
  tags [entry|outbound|no-listener]                nodes carrying a tag

Look around
  find <text>           nodes whose name contains the text
  schema                tables, columns, sources, rules, tags, counts
  sql "<select ...>"    any read-only query on the file

<symbol> is Class, Class.method or method (add the package when the name is not unique: card::Authorization).
Options: --static-only (walk as a parser would)   --tests (include test code)   --all (no cut of long lists)
         --depth <n> (default 25)                 --db <file> (default: data/graph.db next to the script)`;

const argv = process.argv.slice(2);
const opt = n => { const i = argv.indexOf("--" + n); if (i < 0) return null; const v = argv[i + 1]; argv.splice(i, 2); return v; };
const flag = n => { const i = argv.indexOf("--" + n); if (i < 0) return false; argv.splice(i, 1); return true; };
const DB = opt("db") || process.env.GRAPH_WALK_DB || path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "data", "graph.db");
const DEPTH = +(opt("depth") || 25), SRC = opt("source"), RULE = opt("rule");
const STATIC = flag("static-only"), TESTS = flag("tests"), ALL = flag("all");
const [cmd, ...rest] = argv;
if (!cmd || cmd === "help" || cmd === "--help") { console.log(HELP); process.exit(0); }
if (!fs.existsSync(DB)) { console.error(`No graph file at ${DB}. Pass --db <file>.`); process.exit(1); }
const db = new DatabaseSync(DB, { readOnly: true });
const all = (q, ...p) => db.prepare(q).all(...p);
const die = m => { console.error(m); process.exit(2); };

// ---- the graph in memory (a few thousand nodes) --------------------------------------------------------------
const N = new Map(all("SELECT * FROM node").map(n => [n.id, n]));
const WALK = new Set(["calls", "event", "dispatch"]);
const E = all("SELECT * FROM edge").filter(e => WALK.has(e.kind) && N.has(e.src) && N.has(e.dst));
const OUT = new Map(), IN = new Map();
for (const e of E) { (OUT.get(e.src) || OUT.set(e.src, []).get(e.src)).push(e); (IN.get(e.dst) || IN.set(e.dst, []).get(e.dst)).push(e); }
// conditions an LLM read for the edges on the routes from the entries (an older graph file has no such table)
const COND = new Map(); try { for (const c of all("SELECT * FROM cond")) COND.set(c.edge, c); } catch {}
const TAGS = new Map(); for (const t of all("SELECT * FROM tag")) (TAGS.get(t.node) || TAGS.set(t.node, []).get(t.node)).push(t);
const tag = (id, name) => (TAGS.get(id) || []).find(t => t.tag === name);
const meta = Object.fromEntries(all("SELECT * FROM meta").map(r => [r.key, r.value]));
const label = n => n.qname.split("::").slice(1).join(".").replace(/<(\w+)\$anon@\d+>/g, "<$1>") || n.name;
const where = n => `${n.file}:${n.line}`;
const classOf = n => n.qname.split("::").find(s => /^[A-Z]/.test(s)) || n.name;   // the top-level class, also for anonymous tasks
const how = e => e.source === "static" ? (e.rule ? `static, ${e.rule}` : "static") : e.source === "rule" ? `rule ${e.rule}` : "llm";
const cut = (rows, n = 15) => ALL || rows.length <= n ? rows : [...rows.slice(0, n), `  … ${rows.length - n} more (--all)`];

function resolve(sym) {
  if (!sym) die("Give a symbol: Class, Class.method or method.");
  const norm = sym.replace(/[.#]/g, "::"), pool = [...N.values()].filter(n => TESTS || !n.test);
  let hit = pool.filter(n => n.qname === norm);
  if (!hit.length) hit = pool.filter(n => n.qname.endsWith("::" + norm) && n.kind !== "route");
  if (!hit.length) die(`No node matches "${sym}". Try: find ${sym.split(/[.:#]+/).pop()}`);
  const classes = hit.filter(n => n.kind !== "method" && n.kind !== "function");
  if (classes.length > 1) die(`"${sym}" matches several classes, add the package:\n` + classes.map(n => "  " + n.qname).join("\n"));
  if (classes.length === 1) return pool.filter(n => n.owner === classes[0].qname && (n.kind === "method" || n.kind === "function"));
  const owners = [...new Set(hit.map(n => n.owner))];
  if (owners.length > 1) die(`"${sym}" is in several classes, say which:\n` + cut(owners.map(o => "  " + o + "::" + hit[0].name), 20).join("\n"));
  return hit;
}

// breadth-first walk; prev keeps the edge that first reached a node, so paths are shortest
function walk(start, dir, staticOnly) {
  const prev = new Map(start.map(n => [n.id, null])); let frontier = start.map(n => n.id);
  for (let d = 0; d < DEPTH && frontier.length; d++) {
    const next = [];
    for (const id of frontier) for (const e of (dir === "up" ? IN : OUT).get(id) || []) {
      const to = dir === "up" ? e.src : e.dst;
      if (prev.has(to) || (staticOnly && e.source !== "static") || (!TESTS && N.get(to).test)) continue;
      prev.set(to, e); next.push(to);
    }
    frontier = next;
  }
  return prev;
}
function trail(prev, id, dir) {                                   // edges from the start to id (down) or from id to the start (up)
  const es = []; for (let e = prev.get(id); e; e = prev.get(dir === "up" ? e.dst : e.src)) es.push(e);
  return dir === "up" ? es : es.reverse();
}
const viaOf = es => [...new Set(es.filter(e => e.source !== "static").map(e => e.source === "rule" ? e.rule : "llm"))];
function printPath(es) {
  if (!es.length) return;
  console.log("      " + label(N.get(es[0].src)) + "   " + where(N.get(es[0].src)));
  for (const e of es) console.log(`        -> ${label(N.get(e.dst))}   [${how(e)}${e.note && e.source !== "static" ? ": " + e.note.split(";")[0] : ""}]   ${e.evidence || ""}`);
}
// How a hop happens, in words. The graph knows the mechanism of a hop, not the condition under which it is taken.
const mech = e => {
  const note = e.note ? e.note.split(";")[0] : "";
  if (e.source === "llm") return `runtime dispatch, proposed by an LLM: ${note}`;
  if (e.rule === "event-bus") return `event ${note} on the event bus, asynchronous`;
  if (e.rule === "event-task") return "a task on the listener's own thread, asynchronous";
  if (e.rule === "webservice-bean") return `call, ${note}`;
  if (e.rule === "getter-chain") return `call through a getter, ${note}`;
  if (e.rule === "codegraph:interface-impl") return "call through an interface";
  return "call";
};
function drawHops(es) {
  for (const e of es) {
    console.log(`    │  ${mech(e)}   [${how(e)}]`);
    const c = COND.get(e.id);
    console.log(`    │  read ${e.evidence || where(N.get(e.src))}   when: ${c ? c.text + (c.evidence ? `   [llm, line ${c.evidence.split(":").pop()}]` : "   [llm]") : "?"}`);
    console.log("    ▼");
    console.log(`  ${label(N.get(e.dst))}`);
  }
}
const WHEN = `\nThe graph draws the way. A "when:" marked [llm] is a condition an LLM read in the code; it was kept only if the quoted\ncondition stands on that line of the calling method ([llm] alone: "always", nothing to quote). Check it before you rely on it.\nEvery "when: ?" is still open: read the line after "read" and write the condition and the parameter values yourself.`;
const mark = via => via.length ? `[not in a parser's graph: ${via.join(", ")}]` : "[static]";

// one section of blast/upstream/downstream: tagged nodes reached, split by whether the static walk reaches them too
function reached(start, dir, tagName) {
  const full = walk(start, dir, false), stat = walk(start, dir, true), rows = [];
  for (const id of full.keys()) {
    const t = tag(id, tagName); if (!t || start.some(s => s.id === id)) continue;
    const es = trail(full, id, dir);
    rows.push({ n: N.get(id), t, es, onlyEnriched: !stat.has(id), via: stat.has(id) ? [] : viaOf(es) });
  }
  rows.sort((a, b) => (b.onlyEnriched - a.onlyEnriched) || a.es.length - b.es.length || label(a.n).localeCompare(label(b.n)));
  return { rows, full, stat };
}
function section(title, r, withPaths) {
  const hidden = r.rows.filter(x => x.onlyEnriched).length;
  console.log(`\n${title}: ${r.rows.length}` + (r.rows.length ? `, ${hidden} of them reached only through edges a parser does not have` : ""));
  const lines = []; let shown = 0;
  for (const x of r.rows) {
    lines.push(`  ${x.onlyEnriched ? mark(x.via) : "[static]"}  ${x.t.note}   ${label(x.n)}   (${x.es.length} hops)`);
    if (withPaths && shown++ < (ALL ? 1e9 : 2)) lines.push(x);
  }
  for (const l of cut(lines, withPaths ? 24 : 15)) typeof l === "string" ? console.log(l) : printPath(l.es);
}
const head = (what, start) => console.log(`${what} ${[...new Set(start.map(label))].join(", ")}   ${where(start[0])}\n` +
  `graph: ${meta.repo} @${meta.commit}` + (STATIC ? "   (static edges only)" : ""));

// tests are nodes of the graph too (node.test = 1); a test "calls" a method when an edge leaves one of its methods for it
function testsOf(ids) {
  const m = new Map();
  for (const id of ids) for (const e of IN.get(id) || []) {
    const s = N.get(e.src); if (!s.test) continue;
    const v = m.get(classOf(s)) || m.set(classOf(s), { file: s.file, methods: new Set(), targets: new Set() }).get(classOf(s));
    v.methods.add(s.name); v.targets.add(label(N.get(id)));
  }
  return m;
}
function testsAround(start, down) {
  // the methods of its own class that it uses, however deep, over static calls
  const own = new Set(), cls = start[0].owner; let frontier = start.map(s => s.id);
  while (frontier.length) { const next = []; for (const id of frontier) for (const e of OUT.get(id) || []) { const d = N.get(e.dst); if (e.source === "static" && d.owner === cls && !own.has(d.id) && !start.some(s => s.id === d.id)) { own.add(d.id); next.push(d.id); } } frontier = next; }
  // the far side: the methods on the paths to outbound calls, after the first hop a parser does not have
  const far = new Set();
  for (const x of down.rows) { const k = x.es.findIndex(e => e.source !== "static"); if (k >= 0) x.es.slice(k).forEach(e => far.add(e.dst)); }
  const farTests = testsOf([...far]), called = new Set([...farTests.values()].flatMap(v => [...v.targets]));
  return { direct: testsOf(start.map(s => s.id)), own: testsOf([...own]), ownMethods: new Set([...own].map(id => N.get(id).name)), far: farTests,
    farUntested: [...far].map(id => label(N.get(id))).filter(l => !called.has(l) && !l.includes("<")).sort() };
}

const commands = {
  blast(sym) {
    const start = resolve(sym); head("BLAST RADIUS of", start);
    const up = reached(start, "up", "entry"), down = reached(start, "down", "outbound");
    section("Entries that reach it (who triggers this code)", up, true);
    section("Outbound calls it reaches (what leaves the system)", down, true);
    const ev = new Map();
    for (const [id, e] of [...up.full, ...down.full]) if (e && e.kind === "event") ev.set(e.note.split(";")[0] + (up.full.get(id) === e ? "  (on the way in)" : "  (on the way out)"), e);
    console.log(`\nEvents on the way: ${ev.size}`); for (const [k, e] of ev) console.log(`  ${k}   sent at ${e.evidence}`);
    const cls = prev => new Set([...prev.keys()].map(id => classOf(N.get(id))));
    const cAll = cls(down.full), cStat = cls(down.stat), extra = [...cAll].filter(c => !cStat.has(c)).sort();
    console.log(`\nClasses it reaches: ${cStat.size} in a parser's graph, ${cAll.size} with rules and llm edges` + (extra.length ? `\n  the ${extra.length} a parser misses: ${cut(extra, 30).join(", ")}` : ""));
    const ta = testsAround(start, down), names = m => cut([...m.keys()].sort(), 20).join(", ") || "none";
    console.log(`\nTests that call it directly: ${names(ta.direct)}`);
    console.log(`Tests of the methods it uses in its own class (${[...ta.ownMethods].sort().join(", ") || "none"}): ${names(ta.own)}`);
    console.log(`Tests that call the far side (the methods past the first hop a parser misses): ${names(ta.far)}`);
    if (ta.farUntested.length) console.log(`Far-side methods no test calls: ${cut(ta.farUntested, 12).join(", ")}`);
    console.log("  (a test is listed when it calls the method; whether it asserts what you need is in the test: tests <symbol>)");
    console.log("  Not searched: tests that reach it through its callers (a test of an entry, or of the method that sends the event). Look for those in the code before you say something has no test.");
  },
  tests(sym) {
    const start = resolve(sym); head("TESTS around", start);
    const ta = testsAround(start, reached(start, "down", "outbound"));
    const show = (title, m) => { console.log(`\n${title}: ${m.size}`); for (const [c, v] of [...m].sort()) console.log(`  ${c}   ${v.file}\n      calls ${[...v.targets].sort().join(", ")}\n      in ${cut([...v.methods].sort(), 8).join(", ")}`); };
    show("Call it directly", ta.direct);
    show(`Call the methods it uses in its own class (${[...ta.ownMethods].sort().join(", ") || "none"})`, ta.own);
    show("Call the far side (the methods past the first hop a parser misses)", ta.far);
    console.log(`\nFar-side methods no test calls: ${ta.farUntested.length}`); cut(ta.farUntested.map(x => "  " + x)).forEach(l => console.log(l));
    console.log("\nNot searched: tests that reach it through its callers (a test of an entry, or of the method that sends the event). Look for those in the code before you say something has no test.");
  },
  upstream(sym) { const start = resolve(sym); head("UPSTREAM of", start); section("Entries that reach it", reached(start, "up", "entry"), true); },
  downstream(sym) {
    const start = resolve(sym); head("DOWNSTREAM of", start);
    const r = reached(start, "down", "outbound"); section("Outbound calls it reaches", r, true);
    const nl = [...r.full.keys()].map(id => tag(id, "no-listener") && `  ${label(N.get(id))}: ${tag(id, "no-listener").note}`).filter(Boolean);
    console.log(`\nEvents sent with no listener in the code: ${nl.length}`); cut(nl).forEach(l => console.log(l));
    const cls = new Map(); for (const id of r.full.keys()) { const c = classOf(N.get(id)); cls.set(c, (cls.get(c) || 0) + 1); }
    console.log(`\nClasses reached: ${cls.size}\n  ` + cut([...cls.keys()].sort(), 60).join(", "));
  },
  path(a, b) {
    const from = resolve(a), to = resolve(b), prev = walk(from, "down", STATIC), hit = to.find(n => prev.has(n.id));
    if (!hit) return console.log(`No path from ${a} to ${b}` + (STATIC ? " over static edges." : `. Try the other direction or --depth.`));
    const es = trail(prev, hit.id, "down"); console.log(`PATH ${es.length} hops  ${mark(viaOf(es))}\ngraph: ${meta.repo} @${meta.commit}`); printPath(es);
  },
  route(a, b) {
    if (b) {
      const from = resolve(a), to = resolve(b), prev = walk(from, "down", STATIC), hit = to.find(n => prev.has(n.id));
      if (!hit) return console.log(`No route from ${a} to ${b}` + (STATIC ? " over static edges." : `. Try the other direction or --depth.`));
      const es = trail(prev, hit.id, "down");
      console.log(`ROUTE from ${label(N.get(es[0].src))} to ${label(hit)}   ${es.length} hops  ${mark(viaOf(es))}\ngraph: ${meta.repo} @${meta.commit}\n`);
      console.log(`  ${label(N.get(es[0].src))}`); drawHops(es); return console.log(WHEN);
    }
    const start = resolve(a), rows = reached(start, "up", "entry").rows.sort((x, y) => x.t.note.localeCompare(y.t.note));
    head("ROUTE to", start);
    if (!rows.length) return console.log("\nNo entry reaches it in the graph. Try: callers, or route <from> <to>.");
    // the hops every entry shares: the longest common end of all the paths
    let k = 0;
    if (rows.length > 1) while (rows.every(r => r.es.length > k) && rows.every(r => r.es.at(-1 - k).id === rows[0].es.at(-1 - k).id)) k++;
    console.log(`${rows.length} ${rows.length > 1 ? "entries reach" : "entry reaches"} it` + (k ? `; all of them share the last ${k} hops, drawn once at the end` : ""));
    const shown = ALL ? rows : rows.slice(0, 6);
    shown.forEach((r, i) => {
      const own = r.es.slice(0, r.es.length - k);
      console.log(`\nEntry ${i + 1}   ${r.t.note}   ${r.onlyEnriched ? mark(r.via) : "[static]"}`);
      console.log(`  ${label(r.n)}`); drawHops(own);
      if (k) console.log("    (continues in the shared part)");
    });
    if (rows.length > shown.length) console.log(`\n… ${rows.length - shown.length} more entries (--all)`);
    if (k) { const sh = rows[0].es.slice(-k); console.log(`\nShared part, all ${rows.length} entries`); console.log(`  ${label(N.get(sh[0].src))}`); drawHops(sh); }
    console.log(WHEN);
  },
  callers(sym) { near(sym, IN, "src", "CALLERS of"); },
  callees(sym) { near(sym, OUT, "dst", "CALLEES of"); },
  edges() {
    if (!SRC) die("Say which: edges --source rule|llm|static [--rule <name>]");
    const rows = all("SELECT * FROM edge WHERE source = ?" + (RULE ? " AND rule = ?" : "") + " ORDER BY rule, evidence", ...(RULE ? [SRC, RULE] : [SRC])).filter(e => N.has(e.src) && N.has(e.dst));
    console.log(`${rows.length} edges with source = ${SRC}` + (RULE ? `, rule = ${RULE}` : "") + `   graph: ${meta.repo} @${meta.commit}`);
    for (const l of cut(rows.map(e => `  ${label(N.get(e.src))} -> ${label(N.get(e.dst))}   [${e.kind}${e.rule ? ", " + e.rule : ""}]   ${e.evidence || ""}${e.note ? "\n      " + e.note : ""}`), 40)) console.log(l);
    if (SRC !== "static") all("SELECT rule, count(*) n FROM edge WHERE source = ? GROUP BY 1", SRC).forEach(r => console.log(`  ${r.rule || "(llm)"}: ${r.n}`));
  },
  gaps() {
    const g = all("SELECT * FROM gap"), nl = all("SELECT * FROM tag WHERE tag = 'no-listener'");
    console.log(`Dynamic sites no rule resolves: ${g.length}`); for (const x of g) console.log(`  ${label(N.get(x.node))}   ${x.kind}   ${x.evidence}\n      ${x.note}`);
    console.log(`\nEvents sent with no listener in the code: ${nl.length}`); for (const t of nl) console.log(`  ${label(N.get(t.node))}   ${t.evidence}\n      ${t.note}`);
  },
  tags(name) {
    if (!name) return all("SELECT tag, rule, count(*) n FROM tag GROUP BY 1, 2").forEach(r => console.log(`${r.tag}   ${r.n}   (rule ${r.rule})`));
    const rows = all("SELECT * FROM tag WHERE tag = ?", name).filter(t => N.has(t.node));
    console.log(`${rows.length} nodes tagged ${name}`); cut(rows.map(t => `  ${label(N.get(t.node))}   ${t.note}   ${t.evidence}`), 40).forEach(l => console.log(l));
  },
  find(text) {
    if (!text) die("find <text>");
    const rows = [...N.values()].filter(n => (TESTS || !n.test) && n.kind !== "route" && n.name.toLowerCase().includes(text.toLowerCase()));
    console.log(`${rows.length} nodes`); cut(rows.map(n => `  ${n.kind}   ${n.qname}   ${where(n)}`), 40).forEach(l => console.log(l));
  },
  schema() {
    console.log(`graph: ${meta.repo} @${meta.commit}, built ${meta.built} from a CodeGraph index\n
node (id, kind, name, qname, owner, file, line, end_line, test)   classes, methods, functions; test = 1 for test code
edge (id, src, dst, kind, source, rule, evidence, note)           src and dst are node ids; evidence is file:line
tag  (node, tag, source, rule, evidence, note)                     entry, outbound, no-listener
gap  (node, kind, evidence, note)                                  dynamic sites nobody resolved yet
meta (key, value)\n
edge.source   static = the parser (rule is set only for its own heuristics, e.g. codegraph:interface-impl)
              rule   = a project rule, deterministic, written once for this codebase
              llm    = an LLM read the code and proposed the edge; kept only if both ends exist and the quoted line is there
cond (edge, text, evidence, quote, source)                        under what condition the call of an edge is made; read by an
              LLM for the edges on the routes from the entries, kept only if the quote stands on the evidence line
edge.kind     calls, event (sender -> listener of the same event type), dispatch (chosen at runtime), instantiates, extends, implements\n`);
    all("SELECT source, coalesce(rule, '-') rule, kind, count(*) n FROM edge GROUP BY 1, 2, 3 ORDER BY 1, 2").forEach(r => console.log(`  ${r.source.padEnd(7)} ${r.rule.padEnd(28)} ${r.kind.padEnd(13)} ${r.n}`));
    console.log(); all("SELECT tag, count(*) n FROM tag GROUP BY 1").forEach(r => console.log(`  tag ${r.tag}: ${r.n}`));
    console.log(`  nodes: ${N.size}`);
  },
  sql(q) {
    if (!q || !/^\s*(select|with)\b/i.test(q) || /;\s*\S/.test(q)) die('sql takes one read-only query: sql "select ..."');
    const rows = all(q); if (!rows.length) return console.log("0 rows");
    console.log(Object.keys(rows[0]).join(" | ")); cut(rows.map(r => Object.values(r).join(" | ")), 200).forEach(l => console.log(l));
  },
};
function near(sym, index, side, title) {
  const start = resolve(sym); head(title, start);
  const rows = start.flatMap(s => index.get(s.id) || []).filter(e => (TESTS || !N.get(e[side]).test) && (!STATIC || e.source === "static") && (!SRC || e.source === SRC));
  console.log(`${rows.length} edges`); cut(rows.map(e => `  ${label(N.get(e[side]))}   [${how(e)}${e.note && e.source !== "static" ? ": " + e.note.split(";")[0] : ""}]   ${e.evidence || ""}`), 40).forEach(l => console.log(l));
}
if (!commands[cmd]) die(`Unknown command "${cmd}".\n\n${HELP}`);
commands[cmd](...rest);
