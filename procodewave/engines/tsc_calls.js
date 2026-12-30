// TypeScript language service > call graph records (one JSON per line). Reads only the copied sources
// and the pinned compiler folder; run by engines/typescript.py, see the request file for the inputs.
'use strict';
const fs = require('fs');
const path = require('path');

const request = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const ts = require(request.compiler);
const root = fs.realpathSync(request.source);
const compilerFolder = path.dirname(request.compiler);
const SOURCE = /\.(js|jsx|mjs|cjs|ts|tsx)$/;
// a call on an unknown receiver with more same-named definitions than this says nothing
const MAXIMUM_GUESSES = 5;

// the compiler writes `/` and path.* writes `\` on Windows: compare both resolved
const isWithin = (file, folder) => {
  const full = path.resolve(file), base = path.resolve(folder);
  return full === base || full.startsWith(base + path.sep);
};
let unparsed = new Set();
const isReadable = file => !unparsed.has(path.resolve(file))
  && (isWithin(path.resolve(file), root) || isWithin(path.resolve(file), compilerFolder));
const toRelative = file => path.relative(root, file).split(path.sep).join('/');

const files = [];
(function walk(folder) {
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    const child = path.join(folder, entry.name);
    if (entry.isDirectory()) walk(child);
    else if (entry.isFile() && SOURCE.test(entry.name)) files.push(child);
  }
})(root);

// The parser and the binder are recursive: a deeply nested or very long generated file overflows the stack
// inside the compiler, which would fail the whole run. Such a file is left out before the compiler sees it.
// The extra frames keep a margin, since the compiler works from deeper down than this check.
const STACK_MARGIN_FRAMES = 500;
function parses(file) {
  const below = frames => {
    if (frames > 0) return below(frames - 1);
    const source = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.ESNext, true);
    ts.bindSourceFile(source, { target: ts.ScriptTarget.ESNext, allowJs: true });
    return true;
  };
  try {
    return below(STACK_MARGIN_FRAMES);
  } catch (error) {
    return false;
  }
}
unparsed = new Set(files.filter(file => !parses(file)));
files.splice(0, files.length, ...files.filter(file => !unparsed.has(file)));

const records = [];
const emit = (record, fields) => records.push(JSON.stringify({ record, ...fields }));

// ---- module resolution: aliases of the nearest config, workspace packages by name ----
const baseOptions = {
  allowJs: true, noEmit: true, skipLibCheck: true, types: [], jsx: ts.JsxEmit.Preserve,
  module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler, target: ts.ScriptTarget.ESNext,
  maxNodeModuleJsDepth: 0,
};
const workspacePaths = {};
for (const [folder, name] of Object.entries(request.packages)) {
  const base = path.join(root, folder);
  workspacePaths[name] = [base + '/src/index', base + '/index'];
  workspacePaths[name + '/*'] = [base + '/src/*', base + '/*'];
}
const aliasFolders = Object.keys(request.aliases).sort((a, b) => b.length - a.length);
const optionsByFolder = new Map();
function optionsFor(file) {
  const relative = toRelative(file);
  const folder = aliasFolders.find(f => f === '.' || relative.startsWith(f + '/'));
  if (!optionsByFolder.has(folder)) {
    const alias = folder === undefined ? null : request.aliases[folder];
    optionsByFolder.set(folder, {
      ...baseOptions, baseUrl: alias ? path.join(root, alias.base) : root,
      paths: { ...workspacePaths, ...(alias ? alias.paths : {}) },
    });
  }
  return optionsByFolder.get(folder);
}

const system = {
  fileExists: file => isReadable(file) && ts.sys.fileExists(file),
  readFile: file => (isReadable(file) ? ts.sys.readFile(file) : undefined),
  directoryExists: folder => isReadable(folder) && ts.sys.directoryExists(folder),
  getDirectories: folder => (isReadable(folder) ? ts.sys.getDirectories(folder) : []),
  realpath: file => file,
};
let unresolvedImports = 0;
const resolutionCaches = new Map();
const host = {
  ...system,
  getScriptFileNames: () => files,
  getScriptVersion: () => '1',
  getScriptSnapshot: file => {
    const text = system.readFile(file);
    return text === undefined ? undefined : ts.ScriptSnapshot.fromString(text);
  },
  getCurrentDirectory: () => root,
  getCompilationSettings: () => baseOptions,
  getDefaultLibFileName: options => path.join(compilerFolder, ts.getDefaultLibFileName(options)),
  resolveModuleNameLiterals: (literals, containingFile) => literals.map(literal => {
    const options = optionsFor(containingFile);
    if (!resolutionCaches.has(options)) resolutionCaches.set(options, ts.createModuleResolutionCache(root, f => f, options));
    const result = ts.resolveModuleName(literal.text, containingFile, options, system, resolutionCaches.get(options));
    if (!result.resolvedModule && literal.text.startsWith('.') && !/\.\w+$/.test(literal.text)) unresolvedImports++;
    return result;
  }),
};
const service = ts.createLanguageService(host);
const program = service.getProgram();

// ---- definitions ----
const lineOf = (source, position) => source.getLineAndCharacterOfPosition(position).line + 1;
const idOf = node => toRelative(node.getSourceFile().fileName) + ':' + node.getStart();
const functionsByName = new Map();
const declared = new Set();

function nameOfFunction(node) {
  if (node.name) return node.name.getText();
  if (ts.isConstructorDeclaration(node)) return node.parent.name ? node.parent.name.text : 'constructor';
  const owner = node.parent;
  if (owner && (ts.isVariableDeclaration(owner) || ts.isPropertyDeclaration(owner) || ts.isPropertyAssignment(owner))) {
    return owner.name.getText();
  }
  if (owner && ts.isBinaryExpression(owner) && ts.isPropertyAccessExpression(owner.left)) return owner.left.name.text;
  return '';
}

function classOf(node) {
  let current = node.parent;
  while (current && !ts.isFunctionLike(current)) {
    if (ts.isClassLike(current)) return current;
    current = current.parent;
  }
  return null;
}

function declare(node, name) {
  const id = idOf(node);
  if (declared.has(id)) return id;
  declared.add(id);
  const source = node.getSourceFile();
  const owner = classOf(node);
  emit('function', {
    id, name: name || '<anonymous>', file: toRelative(source.fileName), line: lineOf(source, node.getStart()),
    end_line: lineOf(source, node.getEnd()), owner: owner ? idOf(owner) : '',
  });
  if (name) {
    if (!functionsByName.has(name)) functionsByName.set(name, []);
    functionsByName.get(name).push(id);
  }
  return id;
}

/** module level code of a file, so a call outside any function still has a caller */
function declareModule(source) {
  const id = toRelative(source.fileName);
  if (!declared.has(id)) {
    declared.add(id);
    emit('function', { id, name: '<module>', file: id, line: 1, end_line: lineOf(source, source.getEnd()), owner: '' });
  }
  return id;
}

/** the declaration a language service result points at > the function node that runs */
function functionAt(file, position) {
  const source = program.getSourceFile(file);
  if (!source || !isWithin(file, root) || file.endsWith('.d.ts')) return null;
  let node = ts.getTouchingPropertyName(source, position);
  if (node && ts.isIdentifier(node) && node.parent && ts.isClassLike(node.parent) && node.parent.name === node) {
    const owner = node.parent;
    return owner.members.find(m => ts.isConstructorDeclaration(m) && m.body) || owner;
  }
  // a result may be the name of a declaration, or the whole function (properties holding arrows)
  for (let step = 0; node && step < 4; step++, node = node.parent) {
    // a function received as a parameter, or a member without a body, is not the function around it
    if (ts.isParameter(node) || ts.isBindingElement(node)) return null;
    if (ts.isFunctionLike(node)) return node.body ? node : null;
    const value = node.initializer || (ts.isBinaryExpression(node) ? node.right : null);
    if (value && (ts.isArrowFunction(value) || ts.isFunctionExpression(value))) return value;
    if (ts.isClassLike(node) || ts.isStatement(node)) return null;
  }
  return null;
}

/** every function a name at `position` may call */
function targetsAt(file, position) {
  const found = new Set();
  const add = (name, at) => { const node = functionAt(name, at); if (node) found.add(node); };
  for (const item of [].concat(service.prepareCallHierarchy(file, position) || [])) {
    if (item.kind !== 'module') add(item.file, item.selectionSpan.start);
  }
  if (!found.size) {
    const definitions = service.getDefinitionAtPosition(file, position) || [];
    for (const definition of definitions) add(definition.fileName, definition.textSpan.start);
    // an interface or abstract member declared here: the implementations are the alternatives.
    // The search is slow, so only for declarations inside the repository that have no body
    if (!found.size && definitions.some(d => isWithin(d.fileName, root) && /member|method|property/.test(d.kind))) {
      for (const implementation of service.getImplementationAtPosition(file, position) || []) {
        add(implementation.fileName, implementation.textSpan.start);
      }
    }
  }
  return [...found];
}

const calledName = node => (ts.isPropertyAccessExpression(node) ? node.name : ts.isIdentifier(node) ? node : null);
function calleeOf(node) {
  if (ts.isCallExpression(node) || ts.isNewExpression(node)) return calledName(node.expression);
  if (ts.isTaggedTemplateExpression(node)) return calledName(node.tag);
  if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
    return /^[A-Z]|\./.test(node.tagName.getText()) ? calledName(node.tagName) : null;
  }
  return null;
}

const checker = program.getTypeChecker();
/** `callback()` where callback is a parameter: which function arrives is not known, even with a `typeof` type */
function isParameterCall(name) {
  if (!ts.isIdentifier(name) || ts.isPropertyAccessExpression(name.parent)) return false;
  const symbol = checker.getSymbolAtLocation(name);
  let declaration = symbol && symbol.valueDeclaration;
  while (declaration && (ts.isBindingElement(declaration) || ts.isObjectBindingPattern(declaration)
      || ts.isArrayBindingPattern(declaration))) declaration = declaration.parent;
  return !!declaration && ts.isParameter(declaration);
}

const isUnknownReceiver = name => ts.isPropertyAccessExpression(name.parent)
  && (checker.getTypeAtLocation(name.parent.expression).flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) !== 0;

/** A walk that fails (a very long expression overflows the stack) leaves out that file, not the repository */
const unreadable = new Set();
function eachFile(walk) {
  for (const source of sources) {
    try {
      walk(source);
    } catch (error) {
      unreadable.add(toRelative(source.fileName));
    }
  }
}

// ---- pass 1: every definition, so unknown receivers can be matched by name ----
const sources = files.map(file => program.getSourceFile(file)).filter(Boolean);
eachFile(source => {
  declareModule(source);
  (function visit(node) {
    if (ts.isFunctionLike(node) && node.body) declare(node, nameOfFunction(node));
    if (ts.isClassLike(node) && !node.members.some(m => ts.isConstructorDeclaration(m) && m.body)) {
      declare(node, node.name ? node.name.text : '');
    }
    if (ts.isClassLike(node)) {
      for (const clause of node.heritageClauses || []) {
        for (const type of clause.types) {
          const symbol = checker.getSymbolAtLocation(type.expression);
          const target = symbol && (symbol.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol);
          const declaration = target && (target.declarations || [])[0];
          if (declaration && isWithin(declaration.getSourceFile().fileName, root)) {
            emit('parent', { child: idOf(node), parent: idOf(declaration) });
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  })(source);
});

// ---- facts for the rules that need two files ----
const fact = (kind, node, fields) => emit('fact', {
  kind, file: toRelative(node.getSourceFile().fileName), line: lineOf(node.getSourceFile(), node.getStart()), ...fields,
});
const isAsync = node => !!(ts.getCombinedModifierFlags(node) & ts.ModifierFlags.Async);

/** an await or throw that no catch of this function takes care of */
function canReject(fn) {
  const throwsAgain = block => !!block && (function has(n) {
    return ts.isThrowStatement(n) || (!ts.isFunctionLike(n) && !!ts.forEachChild(n, c => (has(c) ? true : undefined)));
  })(block);
  return (function walk(node, isCaught) {
    if (node !== fn && ts.isFunctionLike(node)) return false;
    if (!isCaught && ts.isThrowStatement(node)) return true;
    if (!isCaught && ts.isAwaitExpression(node) && !/\.catch\(/.test(node.expression.getText())) return true;
    if (ts.isTryStatement(node)) {
      const covers = !!node.catchClause && !throwsAgain(node.catchClause.block);
      return walk(node.tryBlock, isCaught || covers)
        || !!(node.catchClause && walk(node.catchClause.block, isCaught))
        || !!(node.finallyBlock && walk(node.finallyBlock, isCaught));
    }
    return !!ts.forEachChild(node, child => (walk(child, isCaught) ? true : undefined));
  })(fn.body, false);
}

const BOOLEAN_OPERATORS = new Set([ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken]);
/** is the value of `node` only tested for truth */
function isTested(node) {
  const parent = node.parent;
  if (ts.isParenthesizedExpression(parent)) return isTested(parent);
  if (ts.isPrefixUnaryExpression(parent)) return parent.operator === ts.SyntaxKind.ExclamationToken;
  if (ts.isBinaryExpression(parent)) return BOOLEAN_OPERATORS.has(parent.operatorToken.kind) && isTested(parent);
  if (ts.isIfStatement(parent) || ts.isWhileStatement(parent) || ts.isDoStatement(parent)) return parent.expression === node;
  return ts.isConditionalExpression(parent) && parent.condition === node;
}

/** the try whose catch looks like it covers `node`, inside the same function */
function coveringTry(node) {
  for (let child = node, parent = node.parent; parent && !ts.isFunctionLike(parent); child = parent, parent = parent.parent) {
    if (ts.isTryStatement(parent) && parent.tryBlock === child && parent.catchClause) return parent;
  }
  return null;
}

/** `catch (e) { throw e }` hands the error on exactly as no catch would */
function onlyRethrows({ variableDeclaration, block }) {
  const [statement] = block.statements;
  return block.statements.length === 1 && ts.isThrowStatement(statement) && !!variableDeclaration
    && ts.isIdentifier(statement.expression) && statement.expression.text === variableDeclaration.name.getText();
}

/** an async function of another file used without await where that changes what the code does */
function missingAwait(node, target) {
  if (!ts.isCallExpression(node) || !ts.isFunctionLike(target) || !isAsync(target)) return;
  if (target.getSourceFile() === node.getSourceFile()) return;
  const fields = {
    name: nameOfFunction(target) || 'function', target_file: toRelative(target.getSourceFile().fileName),
    target_line: lineOf(target.getSourceFile(), target.getStart()),
  };
  if (isTested(node)) fact('async-result-tested', node, fields);
  else if ((ts.isExpressionStatement(node.parent) || ts.isReturnStatement(node.parent)) && canReject(target)) {
    // only when this call is all the try block does: with other work there, the catch is often meant for that
    const covering = coveringTry(node);
    if (covering && covering.tryBlock.statements.length === 1 && covering.tryBlock.statements[0] === node.parent
        && !onlyRethrows(covering.catchClause)) {
      fact('catch-cannot-catch', node, fields);
    }
  }
}

const SANITIZER = /sanitiz|escape|purify|encode|strip/i;
const REQUEST_VALUE = /^(req|request|ctx\.request|ctx)\.(query|body|params)\b|^(window\.|document\.)?location\.(search|hash|href)\b/;
const SEARCH_PARAMS = /(searchParams|urlParams|queryParams|URLSearchParams\([^)]*\))\.get$/i;
const isSanitized = node => ts.isCallExpression(node) && SANITIZER.test(node.expression.getText());

/** text the person calling the page or the server chooses */
function isRequestValue(node, depth = 0) {
  if (!node || depth > 3 || isSanitized(node)) return false;
  if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) return REQUEST_VALUE.test(node.getText());
  if (ts.isCallExpression(node)) return SEARCH_PARAMS.test(node.expression.getText());
  if (ts.isTemplateExpression(node)) return node.templateSpans.some(s => isRequestValue(s.expression, depth));
  if (ts.isBinaryExpression(node)) return isRequestValue(node.left, depth) || isRequestValue(node.right, depth);
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node)) {
    return isRequestValue(node.expression, depth);
  }
  if (ts.isIdentifier(node)) {
    const symbol = checker.getSymbolAtLocation(node);
    const declaration = symbol && symbol.valueDeclaration;
    if (declaration && ts.isVariableDeclaration(declaration)) return isRequestValue(declaration.initializer, depth + 1);
  }
  return false;
}

/** the value written as HTML by `node`, if it is an HTML sink */
function htmlSink(node) {
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
      && /\.(innerHTML|outerHTML)$/.test(node.left.getText())) return node.right;
  if (ts.isCallExpression(node)) {
    const called = node.expression.getText();
    if (/\.insertAdjacentHTML$/.test(called)) return node.arguments[1];
    if (called === 'document.write') return node.arguments[0];
    if (/^(res|response)\.(send|write|end)$/.test(called) && node.arguments[0]
        && /<\/?[a-z]/i.test(node.arguments[0].getText())) return node.arguments[0];
  }
  if (ts.isPropertyAssignment(node) && node.name.getText() === '__html') return node.initializer;
  return null;
}

/** names of the parameters (or destructured props) a function writes as HTML */
const sinkNamesByFunction = new Map();
function sinkNames(fn) {
  if (sinkNamesByFunction.has(fn)) return sinkNamesByFunction.get(fn);
  const names = new Set();
  sinkNamesByFunction.set(fn, names);
  (function visit(node) {
    const value = htmlSink(node);
    if (value) {
      (function used(part) {
        if (isSanitized(part)) return;
        if (ts.isIdentifier(part) || (ts.isPropertyAccessExpression(part) && part.expression.getText() === 'props')) {
          names.add(part.getText().replace(/^props\./, ''));
          return;
        }
        ts.forEachChild(part, used);
      })(value);
    }
    ts.forEachChild(node, visit);
  })(fn);
  return names;
}

function requestValueToHtml(node, target) {
  if (!ts.isFunctionLike(target) || target.getSourceFile() === node.getSourceFile()) return;
  const names = sinkNames(target);
  if (!names.size) return;
  const report = (value, name) => fact('html-from-request', value, {
    name: nameOfFunction(target) || 'function', parameter: name, target_file: toRelative(target.getSourceFile().fileName),
    target_line: lineOf(target.getSourceFile(), target.getStart()),
  });
  if (ts.isCallExpression(node)) {
    node.arguments.forEach((argument, index) => {
      const parameter = target.parameters[index];
      if (parameter && names.has(parameter.name.getText()) && isRequestValue(argument)) report(argument, parameter.name.getText());
    });
  } else if (node.attributes) {
    for (const attribute of node.attributes.properties) {
      const value = attribute.initializer && attribute.initializer.expression;
      if (value && names.has(attribute.name.getText()) && isRequestValue(value)) report(value, attribute.name.getText());
    }
  }
}

// ---- pass 2: calls ----
let failedCalls = 0;
let crowdedCalls = 0;
eachFile(source => {
  (function visit(node, caller) {
    const inside = ts.isFunctionLike(node) && node.body ? idOf(node) : caller;
    const name = calleeOf(node);
    if (name) {
      try {
        const targets = isParameterCall(name) ? [] : targetsAt(source.fileName, name.getStart());
        if (targets.length === 1) {
          missingAwait(node, targets[0]);
          requestValueToHtml(node, targets[0]);
        }
        let candidates = targets.map(n => declare(n, nameOfFunction(n)));
        let receiver = null;
        if (!candidates.length && isUnknownReceiver(name)) {
          // kept as uncertain: the reader can see who may call, nothing is built on it
          const sameName = functionsByName.get(name.text) || [];
          if (sameName.length > MAXIMUM_GUESSES) crowdedCalls++;
          else { candidates = sameName; receiver = ''; }
        }
        if (candidates.length) {
          emit('call', {
            caller: inside, name: name.text, file: toRelative(source.fileName), line: lineOf(source, name.getStart()),
            candidates, receiver, is_closed_set: receiver === null && candidates.length > 1,
          });
        }
      } catch (error) {
        failedCalls++;
      }
    }
    ts.forEachChild(node, child => visit(child, inside));
  })(source, toRelative(source.fileName));
});

// ---- entry point facts: the language adapter turns them into entry points ----
const frameworkFolders = Object.keys(request.frameworks).sort((a, b) => b.length - a.length);
// some projects generate package.json at install time, so an import of the package counts as well
const imported = new Set();
for (const source of sources) {
  for (const found of source.text.matchAll(/(?:require\(|from\s+)['"](express|next|react)(?:\/[^'"]*)?['"]/g)) imported.add(found[1]);
}
function uses(framework, file) {
  const relative = toRelative(file);
  const listed = frameworkFolders.some(f => (f === '.' || relative.startsWith(f + '/')) && request.frameworks[f].includes(framework));
  return listed || (!request.has_root_manifest && imported.has(framework));
}
const entry = (node, kind, label) => emit('entry', { function: declare(node, nameOfFunction(node) || label), kind, label });
const HTTP_METHODS = new Set(['get', 'post', 'put', 'patch', 'delete', 'all', 'use']);
const ROUTER_NAME = /^(app|server|router|routes)$|(Router|App)$/;
const pathLiteral = node => node && (ts.isStringLiteralLike(node) || ts.isTemplateExpression(node))
  && /^['"`]\//.test(node.getText()) ? node.getText().slice(1, -1) : null;

/** functions an Express argument runs: inline, named, or wrapped like tryRoute(controllers.x.get) */
function handlersOf(argument) {
  if (ts.isArrowFunction(argument) || ts.isFunctionExpression(argument)) return [argument];
  if (ts.isArrayLiteralExpression(argument)) return argument.elements.flatMap(handlersOf);
  if (ts.isCallExpression(argument)) return argument.arguments.flatMap(handlersOf);
  const name = calledName(argument);
  return name ? targetsAt(name.getSourceFile().fileName, name.getStart()) : [];
}

function expressRoute(node) {
  const callee = node.expression;
  let verb, routePath, rest;
  if (ts.isPropertyAccessExpression(callee) && HTTP_METHODS.has(callee.name.text)
      && ts.isIdentifier(callee.expression) && ROUTER_NAME.test(callee.expression.text)) {
    routePath = pathLiteral(node.arguments[0]);
    verb = callee.name.text;
    rest = node.arguments.slice(routePath === null ? 0 : 1);
  } else {
    // a project helper such as setupRoute(router, 'put', '/:id', middlewares, handler)
    const [router] = node.arguments;
    const at = node.arguments.findIndex(a => pathLiteral(a) !== null);
    if (!router || !ts.isIdentifier(router) || !ROUTER_NAME.test(router.text) || at < 1) return;
    const word = node.arguments[1];
    verb = at === 2 && ts.isStringLiteralLike(word) && HTTP_METHODS.has(word.text) ? word.text : 'route';
    routePath = pathLiteral(node.arguments[at]);
    rest = node.arguments.slice(at + 1);
  }
  if (routePath === null && verb !== 'use') return;
  const label = `${verb.toUpperCase()} ${routePath === null ? '(every path)' : routePath}`;
  for (const handler of rest.flatMap(handlersOf)) entry(handler, 'http-route', label);
}

const NEXT_FILE = /(?:^|\/)(?:src\/)?(app|pages)\/(.*?)\.(?:js|jsx|ts|tsx)$/;
const APP_PARTS = new Set(['page', 'layout', 'template', 'default', 'error', 'loading', 'not-found', 'route']);
const SERVER_DIRECTIVE = 'use server';
const hasDirective = body => !!body && !!body.statements && body.statements.some(
  s => ts.isExpressionStatement(s) && ts.isStringLiteral(s.expression) && s.expression.text === SERVER_DIRECTIVE);

function exportsOf(source) {
  const symbol = checker.getSymbolAtLocation(source);
  return symbol ? checker.getExportsOfModule(symbol).map(exported => {
    const target = exported.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(exported) : exported;
    const declaration = target.valueDeclaration || (target.declarations || [])[0];
    if (!declaration) return null;
    const file = declaration.getSourceFile().fileName;
    const node = functionAt(file, (declaration.name || declaration).getStart())
      // export default defineHandler(async () => {}): the function handed to the wrapper
      || (ts.isExportAssignment(declaration) && ts.isCallExpression(declaration.expression)
        ? declaration.expression.arguments.find(a => ts.isArrowFunction(a) || ts.isFunctionExpression(a)) : null);
    return node && ts.isFunctionLike(node) ? { name: exported.name, node } : null;
  }).filter(Boolean) : [];
}

const urlOf = segments => '/' + segments.filter(s => s && s !== 'index' && !/^\(.*\)$|^@/.test(s)).join('/');

function nextEntries(source, exported) {
  const relative = toRelative(source.fileName);
  const found = relative.match(NEXT_FILE);
  if (found) {
    const segments = found[2].split('/');
    const last = segments[segments.length - 1];
    if (found[1] === 'app' && APP_PARTS.has(last)) {
      const url = urlOf(segments.slice(0, -1));
      for (const { name, node } of exported) {
        if (last === 'route' && /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)$/.test(name)) entry(node, 'http-route', `${name} ${url}`);
        else if (last !== 'route' && name === 'default') entry(node, 'next-page', `${last} ${url}`);
      }
    } else if (found[1] === 'pages' && !/\.(test|spec)$/.test(last)) {
      const api = segments[0] === 'api';
      for (const { name, node } of exported) {
        if (name === 'default') entry(node, api ? 'http-route' : 'next-page', `${api ? 'API' : 'page'} ${urlOf(segments)}`);
        else if (/^get(ServerSideProps|StaticProps|StaticPaths)$/.test(name)) entry(node, 'next-page', `${name} ${urlOf(segments)}`);
      }
    }
  }
  if (/(^|\/)(src\/)?(middleware|proxy)\.(js|ts)$/.test(relative)) {
    for (const { name, node } of exported) if (/^(default|middleware|proxy)$/.test(name)) entry(node, 'next-middleware', name);
  }
  const wholeFile = hasDirective(source);
  if (wholeFile) for (const { name, node } of exported) entry(node, 'server-action', name);
  else {
    (function visit(node) {
      if (ts.isFunctionLike(node) && node.body && hasDirective(node.body)) entry(node, 'server-action', nameOfFunction(node) || 'action');
      ts.forEachChild(node, visit);
    })(source);
  }
}

const rendersJsx = node => ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)
  || !!ts.forEachChild(node, child => (rendersJsx(child) ? true : undefined));

function reactEntries(exported) {
  for (const { name, node } of exported) {
    const own = name === 'default' ? nameOfFunction(node) : name;
    if (/^use[A-Z0-9]/.test(own)) entry(node, 'react-hook', own);
    else if (/^[A-Z]/.test(own) && node.body && rendersJsx(node.body)) entry(node, 'react-component', own);
  }
}

const TEST_FILE = /(^|\/)(tests?|__tests__|__mocks__|e2e)\/|\.(test|spec|stories)\./;
for (const source of sources) {
  if (TEST_FILE.test(toRelative(source.fileName))) continue;
  try {
    if (uses('express', source.fileName)) {
      (function visit(node) {
        if (ts.isCallExpression(node)) expressRoute(node);
        ts.forEachChild(node, visit);
      })(source);
    }
    const isNext = uses('next', source.fileName);
    const isReact = uses('react', source.fileName);
    if (isNext || isReact) {
      const exported = exportsOf(source);
      if (isNext) nextEntries(source, exported);
      if (isReact) reactEntries(exported);
    }
  } catch (error) {
    emit('note', { text: `entry points of ${toRelative(source.fileName)} could not be read` });
  }
}

for (const file of unparsed) emit('note', { text: `${toRelative(file)} was not traced: it is nested too deeply for the compiler` });
for (const file of unreadable) emit('note', { text: `${file} was not traced completely: the compiler failed on it` });
if (failedCalls) emit('note', { text: `${failedCalls} calls could not be resolved because the compiler failed on them` });
if (crowdedCalls) {
  emit('note', { text: `${crowdedCalls} calls on a value of unknown type match more than ${MAXIMUM_GUESSES} definitions and are not listed` });
}
if (unresolvedImports) emit('note', { text: `${unresolvedImports} relative imports point at no source file` });

fs.writeFileSync(request.output, records.join('\n'));
