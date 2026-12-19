import { execFileSync } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const categories = ['bug', 'enhancement'];
const states = ['needs-triage', 'needs-info', 'ready-for-agent', 'ready-for-human'];
const decisions = [...states, 'wontfix', 'invalid', 'duplicate'];

function github(endpoint, labels) {
  const args = ['api', endpoint];
  if (labels) args.push('--method', 'POST', '--input', '-');
  return JSON.parse(execFileSync('gh', args, {
    input: labels ? JSON.stringify({ labels }) : undefined,
    encoding: 'utf8',
  }));
}

function validText(value) {
  return typeof value === 'string' && value.trim() !== '' && value.length <= 1500;
}

export function validate({ category, state, reason, acceptance, questions, missing_evidence }) {
  if (!categories.includes(category) || !states.includes(state) || !validText(reason) ||
      ![acceptance, questions, missing_evidence].every(list => Array.isArray(list) && list.length <= 12 && list.every(validText)) ||
      (state === 'ready-for-agent' && (!acceptance.length || questions.length))) {
    throw new Error('Invalid triage report. No labels applied.');
  }
}

export function triage(event, report, api = github, preparedCategory) {
  const original = event.issue;
  const repository = event.repository?.full_name;
  const owner = event.repository?.owner?.id;
  if (event.action !== 'opened' || !repository || event.repository.owner?.type !== 'User' ||
      !Number.isSafeInteger(owner) || owner <= 0 ||
      event.sender?.id !== owner || original?.user?.id !== owner || original.pull_request ||
      !Number.isSafeInteger(original.number) || original.number <= 0) return;

  const endpoint = `repos/${repository}/issues/${original.number}`;
  const issue = api(endpoint);
  if (issue.id !== original.id || issue.number !== original.number || issue.pull_request ||
      issue.user.id !== owner || issue.state !== 'open' || issue.locked ||
      issue.title !== original.title || issue.body !== original.body) return;

  const labels = issue.labels.map(label => label.name.toLowerCase());
  const existing = categories.filter(category => labels.includes(category));
  if (existing.length > 1 || labels.some(label => decisions.includes(label))) return;

  const currentCategory = existing[0] ?? 'none';
  if (report === undefined) {
    const { title, body } = issue;
    return { issue: { title, body, category: currentCategory }, category: currentCategory };
  }
  if (currentCategory !== preparedCategory) return;
  validate(report);
  const { category, state, reason, acceptance, questions, missing_evidence } = report;
  if (existing.length && existing[0] !== category) return;
  const blocked = state === 'ready-for-agent' && issue.issue_dependencies_summary?.blocked_by !== 0;
  const incomplete = state === 'ready-for-agent' && missing_evidence.length > 0;
  const decision = blocked || incomplete ? 'needs-triage' : state;
  const additions = existing.length ? [decision] : [category, decision];
  const result = api(`${endpoint}/labels`, additions);
  if (!additions.every(name => result.some(label => label.name === name))) {
    throw new Error('GitHub did not confirm the requested labels.');
  }
  // GitHub's additive write cannot atomically check the previous labels. A
  // competing manual edit is never safe to undo with a second blind write.
  if (result.some(({ name }) => (decisions.includes(name) && name !== decision) ||
      (categories.includes(name) && name !== category))) {
    throw new Error('Concurrent label change. Review the conflicting labels on GitHub.');
  }

  // Keep model text inert in the run summary. No issue body edits or comments.
  const notes = [reason, ...missing_evidence.map(item => `Missing evidence: ${item}`),
    ...acceptance.map(item => `Check: ${item}`), ...questions.map(item => `Question: ${item}`)];
  if (blocked) notes.unshift('Open or unverified dependencies prevent agent readiness.');
  const text = notes.map(line => line.replace(/\s+/g, ' ').replaceAll('`', "'")).join('\n');
  return { summary: `### Issue #${issue.number} · ${category} · ${decision}\n\n\`\`\`text\n${text}\n\`\`\`\n` };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { GITHUB_EVENT_PATH, RUNNER_TEMP, GITHUB_OUTPUT, GITHUB_STEP_SUMMARY, REPORT } = process.env;
  const event = JSON.parse(readFileSync(GITHUB_EVENT_PATH, 'utf8'));
  const result = triage(event, process.argv[2] === 'label' ? JSON.parse(REPORT) : undefined,
    github, process.env.PREPARED_CATEGORY);
  if (result?.issue) {
    writeFileSync(join(RUNNER_TEMP, 'issue.json'), JSON.stringify(result.issue));
    appendFileSync(GITHUB_OUTPUT, `category=${result.category}\neligible=true\n`);
  } else {
    appendFileSync(GITHUB_STEP_SUMMARY, result?.summary ?? 'Skipped changed or already triaged issue.\n');
  }
}
