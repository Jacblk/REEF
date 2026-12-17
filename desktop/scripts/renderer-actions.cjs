// Resolve action names at real request sites. A name may be forwarded, but its
// type must still be a finite set of known strings. A plain string, or any type
// that does not reduce to those names, cannot satisfy the coverage check.
// Strings in translations, fixtures and the demo backend are not request sites.
const path = require("node:path");
const ts = require("typescript");

function finiteActionNames(type, checker, seen = new Set()) {
  if (!type || seen.has(type)) return null;
  seen.add(type);
  const base = checker.getBaseConstraintOfType(type);
  if (base && base !== type) return finiteActionNames(base, checker, seen);
  if (type.isUnion()) {
    const names = [];
    for (const part of type.types) {
      if (part.flags & ts.TypeFlags.Never) continue;
      const inner = finiteActionNames(part, checker, seen);
      if (!inner) return null;
      for (const name of inner) if (!names.includes(name)) names.push(name);
    }
    return names.length ? names : null;
  }
  if ((type.flags & ts.TypeFlags.StringLiteral) && typeof type.value === "string") return [type.value];
  return null;
}

function namesAtRequestCalls(source) {
  const file = ts.createSourceFile("sample.ts", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const host = {
    getSourceFile: (name) => name === "sample.ts" ? file : undefined,
    getDefaultLibFileName: () => "lib.d.ts",
    writeFile: () => {},
    getCurrentDirectory: () => "/",
    getCanonicalFileName: (name) => name,
    useCaseSensitiveFileNames: () => true,
    getNewLine: () => "\n",
    fileExists: (name) => name === "sample.ts",
    readFile: () => "",
  };
  const program = ts.createProgram(["sample.ts"], { strict: true, noLib: true }, host);
  const checker = program.getTypeChecker();
  const found = [];
  function visit(node) {
    if (ts.isCallExpression(node) && node.expression.getText(file) === "request") {
      const names = node.arguments[0] && finiteActionNames(checker.getTypeAtLocation(node.arguments[0]), checker);
      if (!names) throw new Error("sample.ts needs a finite action type");
      found.push(names);
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
  return found;
}

function collectCalls(program) {
  const checker = program.getTypeChecker();
  const calls = {};
  for (const file of program.getSourceFiles()) {
    const name = path.relative(process.cwd(), file.fileName).split(path.sep).join("/");
    if (!/^src\/(features|state)\//.test(name) || name.includes(".test.")) continue;
    function visit(node) {
      const callee = ts.isCallExpression(node) ? node.expression.getText(file) : null;
      const detail = callee === "readDetail" && node.arguments[0]?.getText(file) === "request";
      if (detail || callee === "request" || callee === "decision.send") {
        const at = name + ":" + (file.getLineAndCharacterOfPosition(node.getStart()).line + 1);
        const action = node.arguments[detail ? 1 : 0];
        const names = action && finiteActionNames(checker.getTypeAtLocation(action), checker);
        if (!names) throw new Error(at + " needs a finite action type");
        for (const value of names) (calls[value] ??= []).push(at);
      }
      ts.forEachChild(node, visit);
    }
    visit(file);
  }
  return calls;
}

module.exports = { finiteActionNames, namesAtRequestCalls, collectCalls };

if (require.main === module) {
  const config = ts.readConfigFile("tsconfig.json", ts.sys.readFile);
  if (config.error) throw new Error("Run from the desktop directory");
  const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, process.cwd());
  const program = ts.createProgram(parsed.fileNames, parsed.options);
  process.stdout.write(JSON.stringify(collectCalls(program)));
}
