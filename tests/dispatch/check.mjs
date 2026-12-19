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

// The owner gate and the shared job both run before any model invocation.
const shared = load(new URL("../../.github/workflows/issue-triage.yml", import.meta.url));
const { classify, label } = shared.jobs;
assert.equal(shared.on.workflow_call.inputs.sparse_checkout.required, true);
assert.deepEqual(classify.permissions, { contents: "read", issues: "read" });
assert.deepEqual(label.permissions, { contents: "read", issues: "write" });
for (const job of [classify, label]) {
  const source = job.steps.find(step => step.uses?.startsWith("actions/checkout@"));
  assert.equal(source.with.repository, "${{ job.workflow_repository }}");
  assert.equal(source.with.ref, "${{ job.workflow_sha }}");
  assert.equal(source.with["persist-credentials"], false);
}
assert.equal(label.steps.filter(s => s.uses).length, 1);
const selected = classify.steps.find(step => step.with?.path === "evidence");
assert.equal(selected.with["sparse-checkout"], "${{ inputs.sparse_checkout }}");
assert.equal(selected.with["sparse-checkout-cone-mode"], false);
assert.equal(selected.with["persist-credentials"], false);
const assess = classify.steps.find(step => step.id === "assess");
assert.equal(classify.steps.find(step => step.id === "evidence").if, "steps.prepare.outputs.eligible == 'true'");
assert.equal(assess.if, "steps.evidence.outputs.ready == 'true'");
assert.equal(assess.run, "node triage/classify.mjs");
assert.deepEqual(assess.env, { OPENAI_API_KEY: "${{ secrets.OPENAI_API_KEY }}" });
assert.equal(classify.outputs.report, "${{ steps.assess.outputs.report }}");
assert.equal(classify.steps.filter(step => step.uses).length, 2);
assert.ok(!JSON.stringify(label).includes("OPENAI_API_KEY"));

const owner = { id: 135, type: "User" };
const issue = { user: owner, state: "open" };
const event = { action: "opened", issue, repository: { owner } };
const github = { event, event_name: "issues", actor: "maintainer", triggering_actor: "maintainer",
  repository: "maintainer/sample", repository_id: "987", actor_id: "135",
  repository_owner_id: "135", run_attempt: "1" };
const template = readFileSync(new URL("../../skills/setup-ai-workflows/assets/issue-triage.yml.in", import.meta.url), "utf8");
const caller = parse(template.replaceAll("@@OWNER_ID@@", "135").replaceAll("@@REPO@@", github.repository)
  .replaceAll("@@REPO_ID@@", github.repository_id).replace("@@TRIAGE_SHA@@", "a".repeat(40))
  .replace("@@TRIAGE_PATHS@@", "/src/**/*.go"));
assert.deepEqual(caller.on.issues.types, ["opened"]);
function eligible(job, overrides = {}, enabled = "true") {
  return evaluate("${{ " + job.if + " }}", {
    github: { ...github, ...overrides }, vars: { AI_TRIAGE_ENABLED: enabled },
  });
}
for (const job of [caller.jobs.triage, classify]) {
  assert.equal(eligible(job), true);
  assert.equal(eligible(job, {}, "false"), false);
  for (const change of [{ actor_id: "21" }, { triggering_actor: "someone" }, { run_attempt: "2" },
    { event: { ...event, issue: { ...issue, user: { id: 21 } } } },
    { event: { ...event, issue: { ...issue, state: "closed" } } }]) {
    assert.equal(eligible(job, change), false);
  }
}
assert.equal(eligible(caller.jobs.triage, { repository_id: "1" }), false);
assert.equal(eligible(classify, { event: { ...event, action: "edited" } }), false);
assert.equal(eligible(classify, { event_name: "workflow_dispatch" }), false);
console.log("Issue triage owner, event, selection and permission checks passed");
