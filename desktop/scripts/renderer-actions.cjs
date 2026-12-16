// Resolve literal unions at real request sites. Strings in translations, fixtures
// and the demo backend cannot satisfy the desktop coverage check.
const path = require("node:path");
const ts = require("typescript");

const config = ts.readConfigFile("tsconfig.json", ts.sys.readFile);
if (config.error) throw new Error("Run from the desktop directory");
const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, process.cwd());
const program = ts.createProgram(parsed.fileNames, parsed.options);
const types = program.getTypeChecker();
const calls = {};
for (const file of program.getSourceFiles()) {
  const name = path.relative(process.cwd(), file.fileName).split(path.sep).join("/");
  if (!/^src\/(features|state)\//.test(name) || name.includes(".test.")) continue;
  function visit(node) {
    if (ts.isCallExpression(node) && ["request", "decision.send"].includes(node.expression.getText(file))) {
      const at = name + ":" + (file.getLineAndCharacterOfPosition(node.getStart()).line + 1);
      const action = types.getTypeAtLocation(node.arguments[0]);
      for (const variant of action.isUnion() ? action.types : [action]) {
        if (!variant.isStringLiteral()) throw new Error(at + " needs a finite action type");
        (calls[variant.value] ??= []).push(at);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
}
process.stdout.write(JSON.stringify(calls));
