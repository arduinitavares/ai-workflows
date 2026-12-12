// Exercise the caller's actual expressions without a secret or a model call.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { parse } from "yaml";
import { data, Lexer, Parser, Evaluator } from "@actions/expressions";
import assert from "node:assert/strict";

const load = path => parse(readFileSync(path, "utf8"));
const schema = load(new URL("../../.github/workflows/pr-review.yml", import.meta.url)).on.workflow_call.inputs;
const inputs = process.argv.slice(2).map(path => resolve(path));
if (!inputs.length) inputs.push(new URL("../../examples/ai-review.yml", import.meta.url));

function evaluate(expression, context) {
  const source = expression.match(/^\$\{\{([\s\S]*)\}\}$/)[1];
  const { tokens } = new Lexer(source).lex();
  const tree = new Parser(tokens, Object.keys(context), []).parse();
  const result = new Evaluator(tree, JSON.parse(JSON.stringify(context), data.reviver)).evaluate();
  return JSON.parse(JSON.stringify(result, data.replacer));
}

for (const file of inputs) {
  const caller = load(file);
  const args = caller.jobs.advisory.with;
  const cases = [];
  function manual(pr, preview, mode, run) {
    const fields = { pr_number: pr, dry_run: preview, mode };
    if (run !== undefined) fields.ci_run = run;
    const event = { inputs: Object.fromEntries(Object.entries(fields).map(([k,v]) => [k,String(v)])) };
    cases.push([{ inputs: fields, github: { event_name: "workflow_dispatch", event } },
      { pr_number: Number(pr), dry_run: preview, mode, ci_run: Number(run ?? 0) }]);
  }
  manual("118", true, "review");
  manual(118, true, "review");
  manual("119", false, "suggest");
  cases.push([{ inputs: {}, github: { event_name: "pull_request_target", event: { pull_request: { number: 42 } } } },
    { pr_number: 42, dry_run: false, mode: "review", ci_run: 0 }]);
  if (caller.on.workflow_run) {
    manual("118", true, "diagnose", "48899618181");
    manual("118", false, "review", "0");
    const workflow_run = { id: 48899618181, pull_requests: [{number: 118}] };
    cases.push([{ inputs: {}, github: { event_name: "workflow_run", event: { workflow_run } } },
      { pr_number: 118, dry_run: false, mode: "diagnose", ci_run: 48899618181 }]);
  }
  for (const [context, expected] of cases) {
    for (const [key, definition] of Object.entries(schema)) {
      const actual = key in args ? evaluate(args[key], context) : definition.default;
      assert.equal(typeof actual, definition.type, key + " received " + JSON.stringify(actual));
      assert.equal(actual, expected[key], key);
    }
  }
  console.log(file.toString(), cases.length, "caller scenarios passed");
}
