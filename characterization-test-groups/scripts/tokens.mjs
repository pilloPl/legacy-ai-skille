// Tokenization shared by forbidden-words.mjs and vocab-check.mjs (Node 22, no dependencies).
//
// 1. A word is a run of ASCII letters, digits, `_` and `$` that starts with a letter: /[A-Za-z][A-Za-z0-9_$]*/.
//    Anything else (spaces, dots, quotes, national letters) separates words. National letters are not transliterated.
// 2. A word is split into parts on `_`, `$`, digits and camelCase boundaries, acronyms kept together:
//    `findSubtreeGroupIds` -> find, subtree, group, ids; `TBL_GROUP` -> tbl, group; `XMLParser` -> xml, parser.
// 3. Parts are lowercased; parts shorter than 3 letters are dropped.
// 4. A part is compared by its key: a naive singular (ies -> y, ches/shes/xes/ses -> drop es, s -> drop s, but
//    not after s or u), so `groups` and `group` collide, `status` stays `status`.

export const WORD_RE = /[A-Za-z][A-Za-z0-9_$]*/g;

export function splitIdentifier(word) {
  return word
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
    .split(/[^A-Za-z]+/)
    .map((p) => p.toLowerCase())
    .filter((p) => p.length >= 3);
}

export function key(part) {
  const p = part.toLowerCase();
  if (p.length > 4 && p.endsWith('ies')) return p.slice(0, -3) + 'y';
  if (p.length > 4 && /(ches|shes|xes|sses)$/.test(p)) return p.slice(0, -2);
  if (p.length > 3 && p.endsWith('s') && !/[su]s$/.test(p)) return p.slice(0, -1);
  return p;
}

/** Every word of a line with its column and its parts: [{word, col, parts}]. */
export function wordsOf(line) {
  const out = [];
  for (const m of line.matchAll(WORD_RE)) {
    out.push({ word: m[0], col: m.index + 1, parts: splitIdentifier(m[0]) });
  }
  return out;
}

// Programming words that say nothing about the model. They never become forbidden words, even when an island
// identifier contains them (`GroupService` forbids `group`, not `service`).
export const GENERIC = new Set([
  // verbs of code
  'get', 'set', 'is', 'has', 'can', 'find', 'fetch', 'load', 'save', 'store', 'read', 'write', 'create', 'delete',
  'remove', 'update', 'add', 'put', 'new', 'build', 'builder', 'check', 'validate', 'collect', 'extract', 'resolve',
  'determine', 'compute', 'calculate', 'init', 'initialize', 'handle', 'process', 'convert', 'map', 'mapper',
  'parse', 'format', 'apply', 'run', 'execute', 'call', 'send', 'make', 'copy', 'clear', 'reset', 'refresh', 'reload',
  'list', 'count', 'contains', 'equals', 'hash', 'hashcode', 'tostring', 'compare', 'sort', 'filter', 'merge', 'flush',
  'translate', 'wrap', 'unwrap', 'log', 'warn', 'debug', 'trace', 'info', 'error', 'throw', 'try', 'catch',
  // nouns of code
  'service', 'helper', 'impl', 'dao', 'repository', 'repo', 'api', 'dto', 'entity', 'manager', 'util', 'utils',
  'config', 'configuration', 'factory', 'provider', 'handler', 'controller', 'web', 'request', 'response', 'client',
  'exception', 'result', 'value', 'values', 'key', 'name', 'type', 'code', 'size', 'index', 'data', 'object',
  'string', 'long', 'int', 'integer', 'boolean', 'bool', 'double', 'decimal', 'number', 'date', 'time', 'void',
  'array', 'collection', 'stream', 'optional', 'null', 'true', 'false', 'this', 'that', 'the', 'and', 'for', 'with',
  'from', 'into', 'all', 'any', 'none', 'not', 'one', 'only', 'other', 'own', 'test', 'tests', 'mock', 'spec',
  'public', 'private', 'protected', 'static', 'final', 'class', 'interface', 'enum', 'record', 'return', 'import',
  'package', 'override', 'transactional', 'autowired', 'component', 'bean', 'java', 'lang', 'logger', 'log',
  'serial', 'version', 'uid', 'serializable', 'abstract', 'base', 'default', 'internal', 'temp', 'tmp', 'old',
  'first', 'last', 'next', 'prev', 'previous', 'current', 'total', 'max', 'min', 'sum', 'avg', 'item', 'items',
  'element', 'entry', 'entries', 'field', 'column', 'table', 'row', 'rows', 'query', 'sql', 'jdbc', 'jpa',
  'template', 'param', 'params', 'parameter', 'arg', 'args', 'context', 'state', 'status', 'flag', 'mode', 'kind',
  'page', 'pagination', 'ids', 'now', 'out', 'use', 'concat', 'delim', 'hex', 'found',
  'nothing', 'cannot', 'matches', 'pretty', 'persist', 'unknown', 'failed', 'comparator', 'text', 'message', 'msg', 'description', 'display', 'label', 'note', 'comment',
  // SQL keywords seen as identifiers
  'select', 'where', 'join', 'left', 'right', 'inner', 'outer', 'union', 'order', 'having', 'distinct', 'insert',
  'values', 'case', 'when', 'then', 'else', 'end', 'exists', 'between', 'like', 'limit', 'offset', 'recursive',
  'cte', 'cdata', 'xml', 'properties', 'with',
].map(key));

// Mechanism words of a tree/group model, forbidden whatever the island says. Edit `structural` in the JSON.
export const STRUCTURAL = [
  'group', 'subgroup', 'tree', 'subtree', 'parent', 'child', 'children', 'ancestor', 'descendant', 'root', 'node',
  'leaf', 'prefix', 'hierarchy', 'hierarchical', 'nested', 'inherit', 'inherits', 'inherited', 'inheritance',
];
