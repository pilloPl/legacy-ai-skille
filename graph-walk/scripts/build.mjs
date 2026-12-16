#!/usr/bin/env node
// Builds the graph database of graph-walk from a CodeGraph index plus project rules.
//   node build.mjs --repo <repo with .codegraph/codegraph.db> --out <graph.db> [--commit <sha>] [--llm <edges.json>]
//                 [--conditions <conditions.json>]
// Static edges are copied from the index (source = static). Project rules add what a parser cannot resolve
// (source = rule). Edges proposed by an LLM and checked against the code come from --llm (source = llm).
// Node 22.13+ (built-in node:sqlite), no npm install.
import fs from "node:fs";
import path from "node:path";
process.removeAllListeners("warning");
const { DatabaseSync } = await import("node:sqlite");

const arg = (n, d) => { const i = process.argv.indexOf("--" + n); return i > 0 ? process.argv[i + 1] : d; };
const REPO = path.resolve(arg("repo", "."));
const OUT = path.resolve(arg("out", "graph.db"));
const LLM = arg("llm", null), COND = arg("conditions", null);
const cg = new DatabaseSync(path.join(REPO, ".codegraph", "codegraph.db"), { readOnly: true });
fs.rmSync(OUT, { force: true });
const db = new DatabaseSync(OUT);
db.exec(`
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE node (id TEXT PRIMARY KEY, kind TEXT, name TEXT, qname TEXT, owner TEXT, file TEXT, line INTEGER, end_line INTEGER, test INTEGER);
CREATE TABLE edge (id INTEGER PRIMARY KEY, src TEXT, dst TEXT, kind TEXT, source TEXT, rule TEXT, evidence TEXT, note TEXT);
CREATE TABLE tag (node TEXT, tag TEXT, source TEXT, rule TEXT, evidence TEXT, note TEXT);
CREATE TABLE gap (node TEXT, kind TEXT, evidence TEXT, note TEXT);
CREATE TABLE cond (edge INTEGER, text TEXT, evidence TEXT, quote TEXT, source TEXT);
`);

// ---- 1. static: nodes and edges of the CodeGraph index ------------------------------------------------------
const KINDS = ["class", "interface", "enum", "method", "function", "route"];
const short = q => q.replace(/^io\.pillopl\./, "");
const insNode = db.prepare("INSERT INTO node VALUES (?,?,?,?,?,?,?,?,?)");
const nodes = cg.prepare(`SELECT id, kind, name, qualified_name q, file_path f, start_line s, end_line e FROM nodes
  WHERE kind IN (${KINDS.map(() => "?").join(",")})`).all(...KINDS);
db.exec("BEGIN");
for (const n of nodes) {
  const q = short(n.q), i = q.lastIndexOf("::");
  insNode.run(n.id, n.kind, n.name, q, i > 0 ? q.slice(0, i) : "", n.f, n.s, n.e, /\/src\/test\//.test(n.f) ? 1 : 0);
}
const insEdge = db.prepare("INSERT INTO edge (src, dst, kind, source, rule, evidence, note) VALUES (?,?,?,?,?,?,?)");
const fileOf = new Map(nodes.map(n => [n.id, n.f]));
for (const e of cg.prepare(`SELECT source s, target t, kind k, line l, provenance p, metadata m FROM edges
  WHERE kind IN ('calls','instantiates','extends','implements')`).all()) {
  if (!fileOf.has(e.s) || !fileOf.has(e.t)) continue;
  const by = e.p === "heuristic" ? "codegraph:" + (JSON.parse(e.m || "{}").synthesizedBy || "heuristic") : null;
  insEdge.run(e.s, e.t, e.k, "static", by, e.l ? `${fileOf.get(e.s)}:${e.l}` : null, null);
}
db.exec("COMMIT");

// ---- helpers over the copied graph --------------------------------------------------------------------------
const srcCache = new Map();
const lines = f => { if (!srcCache.has(f)) srcCache.set(f, fs.readFileSync(path.join(REPO, f), "utf8").split("\n")); return srcCache.get(f); };
const body = n => lines(n.file).slice(n.line - 1, n.end_line).join("\n");
const lineOf = (n, re) => { const L = lines(n.file); for (let i = n.line - 1; i < n.end_line; i++) if (re.test(L[i])) return i + 1; return n.line; };
const prod = db.prepare("SELECT * FROM node WHERE test = 0 AND file LIKE '%.java'").all();
const byOwner = new Map(); for (const n of prod) { if (!byOwner.has(n.owner)) byOwner.set(n.owner, []); byOwner.get(n.owner).push(n); }
const classes = prod.filter(n => n.kind === "class" || n.kind === "interface");
const classByName = new Map(); for (const c of classes) { if (!classByName.has(c.name)) classByName.set(c.name, []); classByName.get(c.name).push(c); }
const methodsOf = (c, name) => (byOwner.get(c.qname) || []).filter(m => m.kind === "method" && (!name || m.name === name));
const superOf = new Map(db.prepare("SELECT src, dst FROM edge WHERE kind = 'extends'").all().map(e => [e.src, e.dst]));
const nodeById = new Map(prod.map(n => [n.id, n]));
const tagIt = db.prepare("INSERT INTO tag VALUES (?,?,?,?,?,?)");
const gapIt = db.prepare("INSERT INTO gap VALUES (?,?,?,?)");
db.exec("BEGIN");

// ---- 2. rule event-bus: a method that sends an event reaches every listener of that event type ---------------
// The type is in the event class (super(EventType.X)) or in `new Event(EventType.X)`; a listener names its type in getType().
const typeOfEventClass = new Map();
for (const c of classes) {
  const m = body(c).match(/super\(EventType\.(\w+)\)/);
  if (m) typeOfEventClass.set(c.name, m[1]);
}
const listeners = new Map();                                   // EventType -> [{handler node, evidence}]
for (const c of classes) {
  const gt = methodsOf(c, "getType")[0]; if (!gt) continue;
  const m = body(gt).match(/return\s+EventType\.(\w+)/); if (!m) continue;
  let k = c, handler = null;
  for (let i = 0; i < 6 && k && !handler; i++) { handler = methodsOf(k, "handleEvent")[0] || null; k = nodeById.get(superOf.get(k.id)); }
  if (!handler) continue;
  if (!listeners.has(m[1])) listeners.set(m[1], []);
  listeners.get(m[1]).push({ handler, listener: c, ev: `${gt.file}:${lineOf(gt, /return\s+EventType\./)}` });
}
const sendTargets = prod.filter(n => n.owner === "event::EventService" && (n.name === "send" || n.name === "offer")).map(n => n.id);
const senders = db.prepare(`SELECT DISTINCT src FROM edge WHERE kind = 'calls' AND dst IN (${sendTargets.map(() => "?").join(",")})`).all(...sendTargets);
for (const { src } of senders) {
  const m = nodeById.get(src); if (!m || m.owner === "event::EventService") continue;
  const b = body(m), types = new Set();
  for (const x of b.matchAll(/new\s+(\w+)\s*\(/g)) if (typeOfEventClass.has(x[1])) types.add(typeOfEventClass.get(x[1]));
  for (const x of b.matchAll(/new\s+Event\(\s*EventType\.(\w+)/g)) types.add(x[1]);
  const at = `${m.file}:${lineOf(m, /\.(send|offer)\(/)}`;
  if (!types.size) { gapIt.run(m.id, "event-type-unknown", at, "sends an event built elsewhere; the type is not in this method"); continue; }
  for (const t of types) {
    const ls = listeners.get(t) || [];
    if (!ls.length) { tagIt.run(m.id, "no-listener", "rule", "event-bus", at, `sends ${t}; no listener of ${t} in the code`); continue; }
    for (const l of ls) insEdge.run(m.id, l.handler.id, "event", "rule", "event-bus", at, `${t}; listener type at ${l.ev}`);
  }
}

// ---- 3. rule event-task: a listener runs its anonymous EventTask on its own thread ----------------------------
for (const [, ls] of listeners) for (const { handler } of ls)
  for (const n of prod) if (n.kind === "method" && n.name === "handleEvent" && n.owner.startsWith(handler.qname + "::<EventTask$anon"))
    insEdge.run(handler.id, n.id, "calls", "rule", "event-task", `${n.file}:${n.line}`, "the task the listener hands to its executor");

// ---- 4. rule webservice-bean: X extends AbstractWebService<T, F>; getBean().m() calls T.m --------------------
for (const c of classes) {
  const head = lines(c.file).slice(c.line - 1, Math.min(c.end_line, c.line + 3)).join(" ");
  const m = head.match(/extends\s+AbstractWebService<\s*(\w+)\s*,/); if (!m) continue;
  const beans = classByName.get(m[1]) || []; if (beans.length !== 1) { gapIt.run(c.id, "bean-type-unknown", `${c.file}:${c.line}`, `getBean() type ${m[1]} not found exactly once`); continue; }
  for (const meth of methodsOf(c)) {
    const L = lines(meth.file);
    for (let i = meth.line - 1; i < meth.end_line; i++) for (const x of L[i].matchAll(/getBean\(\)\s*\.\s*(\w+)\s*\(/g)) {
      const targets = methodsOf(beans[0], x[1]);
      if (!targets.length) gapIt.run(meth.id, "bean-method-unknown", `${meth.file}:${i + 1}`, `${m[1]}.${x[1]} not in the index`);
      for (const t of targets) insEdge.run(meth.id, t.id, "calls", "rule", "webservice-bean", `${meth.file}:${i + 1}`, `getBean() is ${m[1]}`);
    }
  }
}

// ---- 4b. rule getter-chain: a.getX().m() where every getX() in the code returns the same class T calls T.m -------
// The parser loses the receiver type after a getter. Getters written out and Lombok getters of fields both count.
const getterTypes = new Map(), addGetter = (g, t) => (getterTypes.get(g) || getterTypes.set(g, new Set()).get(g)).add(t);
for (const c of classes) {
  const text = body(c), lombok = /@(Getter|Data|Value)\b/.test(lines(c.file).slice(Math.max(0, c.line - 8), c.line + 1).join("\n") + text);
  for (const x of text.matchAll(/\b([A-Z]\w*)(?:<[^>]*>)?\s+(get[A-Z]\w*)\s*\(\s*\)/g)) addGetter(x[2], x[1]);
  if (lombok) for (const x of text.matchAll(/private\s+(?:final\s+)?([A-Z]\w*)(?:<[^>]*>)?\s+(\w+)\s*[;=]/g)) addGetter("get" + x[2][0].toUpperCase() + x[2].slice(1), x[1]);
}
const hasEdge = new Set(db.prepare("SELECT src, dst FROM edge WHERE kind = 'calls'").all().map(e => e.src + ">" + e.dst));
for (const m of prod) if (m.kind === "method") {
  const L = lines(m.file);
  for (let i = m.line - 1; i < m.end_line; i++) for (const x of L[i].matchAll(/\.(get[A-Z]\w*)\(\)\s*\.\s*(\w+)\s*\(/g)) {
    const types = getterTypes.get(x[1]); if (!types || types.size !== 1) continue;
    let k = (classByName.get([...types][0]) || []).length === 1 ? classByName.get([...types][0])[0] : null, targets = [];
    for (let d = 0; d < 4 && k && !targets.length; d++) { targets = methodsOf(k, x[2]); k = nodeById.get(superOf.get(k.id)); }
    for (const t of targets) if (!hasEdge.has(m.id + ">" + t.id)) {
      hasEdge.add(m.id + ">" + t.id);
      insEdge.run(m.id, t.id, "calls", "rule", "getter-chain", `${m.file}:${i + 1}`, `${x[1]}() returns ${[...types][0]}`);
    }
  }
}

// ---- 5. dynamic sites no rule resolves: named as gaps (an LLM or a person reads them) ------------------------
for (const m of prod) if (m.kind === "method") {
  const L = lines(m.file);
  for (let i = m.line - 1; i < m.end_line; i++) {
    if (/\.getBean\(\s*\w+\s*,/.test(L[i])) gapIt.run(m.id, "bean-by-name", `${m.file}:${i + 1}`, L[i].trim());
    if (/Class\.forName|\.invoke\(|newInstance\(/.test(L[i]) && !/invoke\("/.test(L[i])) gapIt.run(m.id, "reflection", `${m.file}:${i + 1}`, L[i].trim());
  }
}

// ---- 6. tags: where a path starts (entry) and where it leaves the system (outbound) --------------------------
// "/a" + Paths.B + C  ->  the string, with constants looked up in the class that declares them
function strOf(expr, ctx, depth = 0) {
  if (!expr || depth > 5) return "";
  return expr.split("+").map(t => t.trim()).map(t => {
    if (/^"/.test(t)) return t.replace(/^"|"$/g, "");
    const m = t.match(/^(?:(\w+)\.)?(\w+)$/); if (!m) return "";
    const cls = m[1] ? (classByName.get(m[1]) || [])[0] : ctx; if (!cls) return "";
    const d = lines(cls.file).join("\n").match(new RegExp("\\b" + m[2] + "\\s*=\\s*([^;]+);"));
    return d ? strOf(d[1], cls, depth + 1) : "";
  }).join("");
}
for (const c of classes) {
  const L = lines(c.file), top = L.slice(Math.max(0, c.line - 8), c.line + 1).join("\n");
  const ms = methodsOf(c).sort((a, b) => a.line - b.line);
  if (/@RestController|@Controller/.test(top)) {
    const base = (top.match(/@RequestMapping\(([^)]*)\)/) || [])[1] || "";
    ms.forEach((m, k) => {
      if (m.name === c.name) return;
      const from = k ? ms[k - 1].end_line : c.line, win = L.slice(from, m.line + 2).join("\n");
      const a = win.match(/@(Get|Post|Put|Delete|Patch|Request)Mapping(\(([^)]*)\))?/);
      if (a) tagIt.run(m.id, "entry", "rule", "spring-mapping", `${m.file}:${m.line}`,
        `http ${a[1] === "Request" ? "ANY" : a[1].toUpperCase()} ${strOf(base.replace(/^\s*(value|path)\s*=\s*/, ""), c)}${strOf((a[3] || "").replace(/^\s*(value|path)\s*=\s*/, ""), c)}`);
    });
  }
  if (/extends\s+QuartzJobBean/.test(L.slice(c.line - 1, c.line + 2).join(" ")))
    for (const m of methodsOf(c, "executeInternal")) tagIt.run(m.id, "entry", "rule", "quartz-job", `${m.file}:${m.line}`, "scheduled job");
}
const OUTBOUND = { LocalCardListSender: "pedestal", PedestalLinkClientDispatcher: "pedestal", MailService: "mail" };
for (const [name, where] of Object.entries(OUTBOUND)) for (const c of classByName.get(name) || [])
  for (const m of methodsOf(c)) if (/^(send|delete|remote|request|reset)/.test(m.name)) tagIt.run(m.id, "outbound", "rule", "outbound-classes", `${m.file}:${m.line}`, where);

// ---- 7. llm: edges an LLM proposed for the gaps; each is kept only if both ends exist and the quote is on the line
let llmKept = 0, llmKnown = 0, llmDropped = [];
if (LLM) {
  const find = q => prod.filter(n => n.qname === short(q) || n.qname.endsWith("::" + q.replace(/\./g, "::")));
  for (const e of JSON.parse(fs.readFileSync(LLM, "utf8"))) {
    const a = find(e.from), b = find(e.to);
    const [f, l] = String(e.evidence).split(":");
    const ok = a.length === 1 && b.length === 1 && fs.existsSync(path.join(REPO, f)) && (lines(f)[+l - 1] || "").includes(e.quote);
    if (!ok) { llmDropped.push(e); continue; }
    if (hasEdge.has(a[0].id + ">" + b[0].id)) { llmKnown++; continue; }          // a rule or the parser already has it
    insEdge.run(a[0].id, b[0].id, e.kind || "dispatch", "llm", null, e.evidence, e.why); llmKept++;
  }
}
// ---- 8. conditions: under what condition a call is made. An LLM read them for the edges on the routes from the
// entries (--conditions). One is kept only if its edge exists and the quoted text stands on the given line inside
// the calling method; "always" has nothing to quote and is kept as the LLM's word.
let condKept = 0, condAlways = 0, condDropped = [];
if (COND) {
  const edgesOf = db.prepare(`SELECT e.id, s.file, s.line, s.end_line FROM edge e JOIN node s ON s.id = e.src JOIN node d ON d.id = e.dst
    WHERE s.qname = ? AND d.qname = ? AND e.evidence = ?`);
  const insCond = db.prepare("INSERT INTO cond VALUES (?,?,?,?,?)");
  const flat = t => String(t || "").replace(/\s+/g, " ").trim();
  for (const c of JSON.parse(fs.readFileSync(COND, "utf8"))) {
    const es = edgesOf.all(c.from, c.to, c.evidence);
    if (!es.length) { condDropped.push({ ...c, why: "no such edge" }); continue; }
    if (c.when === "always") { for (const e of es) insCond.run(e.id, "always", null, null, "llm"); condAlways++; continue; }
    const e0 = es[0], inside = c.at >= e0.line && c.at <= e0.end_line;
    const ok = inside && flat(c.quote).length > 2 && flat(lines(e0.file)[c.at - 1]).includes(flat(c.quote));
    if (!ok) { condDropped.push({ ...c, why: inside ? "quote not on the line" : "line outside the calling method" }); continue; }
    for (const e of es) insCond.run(e.id, flat(c.when), `${e0.file}:${c.at}`, flat(c.quote), "llm"); condKept++;
  }
}
db.exec("COMMIT");
db.exec(`CREATE INDEX edge_src ON edge(src); CREATE INDEX edge_dst ON edge(dst); CREATE INDEX node_name ON node(name);
         CREATE INDEX node_qname ON node(qname); CREATE INDEX tag_node ON tag(node);`);
const meta = db.prepare("INSERT INTO meta VALUES (?,?)");
meta.run("repo", arg("name", path.basename(REPO))); meta.run("commit", arg("commit", "unknown"));
meta.run("codegraph", String(cg.prepare("SELECT max(version) v FROM schema_versions").get().v));
meta.run("built", new Date().toISOString().slice(0, 10));
db.exec("VACUUM");
const c = q => db.prepare(q).get().n;
console.log(JSON.stringify({ nodes: c("SELECT count(*) n FROM node"), static: c("SELECT count(*) n FROM edge WHERE source='static'"),
  rule: db.prepare("SELECT rule, count(*) n FROM edge WHERE source='rule' GROUP BY 1").all(), llm: llmKept, llmKnown, llmDropped,
  conditions: { quoted: condKept, always: condAlways, dropped: condDropped.length, droppedWhy: condDropped.map(c => `${c.from} -> ${c.to}: ${c.why}`) },
  tags: db.prepare("SELECT tag, count(*) n FROM tag GROUP BY 1").all(), gaps: db.prepare("SELECT kind, count(*) n FROM gap GROUP BY 1").all(),
  bytes: fs.statSync(OUT).size }, null, 1));
