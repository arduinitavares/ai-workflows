import { appendFileSync, lstatSync, readdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { basename, extname, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const sensitive = /-----BEGIN [^-]*PRIVATE KEY-----|(?:sk-|gh[pousr]_|github_pat_)[\w-]{16,}|AKIA[A-Z0-9]{16}|\bBearer\s+[A-Za-z0-9._-]{20,}/i;
const excluded = /^(?:\.git|\.env(?:\..*)?|\.npmrc|\.netrc|id_rsa|id_ed25519|instruction\.md|.*(?:credential|secret|verdict|rationale).*|.*\.(?:pem|p12|pfx|key|keystore))$/i;

// An inclusion pattern alone does not establish that guidance is present.
export function guidance(directory) {
  const root = realpathSync(directory);
  const files = {};
  for (const name of ['.github/ai-config.json', 'docs/agents/triage-labels.md']) {
    const path = join(root, name);
    const stat = lstatSync(path, { throwIfNoEntry: false });
    if (!stat?.isFile() || stat.size > 32000 || realpathSync(path) !== path) return;
    const value = readFileSync(path, 'utf8');
    if (!value.trim() || value.includes('\0') || sensitive.test(value)) return;
    files[name] = value;
  }
  try {
    const rules = JSON.parse(files['.github/ai-config.json'])?.rules;
    if (typeof rules !== 'string' || !rules.trim()) return;
  } catch {
    return;
  }
  return files;
}

// Visit regular files only. Never resolve issue-supplied paths or follow links.
function* paths(root, dir = '') {
  for (const entry of readdirSync(join(root, dir), { withFileTypes: true })) {
    if (excluded.test(entry.name) || sensitive.test(entry.name)) continue;
    const name = join(dir, entry.name);
    if (entry.isDirectory()) yield* paths(root, name);
    else if (entry.isFile()) yield name;
  }
}

export function collect(root, issue) {
  const policy = guidance(root);
  const description = `${issue.title}\n${issue.body ?? ''}`.toLowerCase();
  if (!policy || sensitive.test(description)) return;

  // Prefer files named by the reporter, then overlaps with the issue vocabulary.
  const terms = new Set(description.match(/[a-z0-9]{3,}/g));
  const ranked = [];
  for (const path of paths(root)) {
    if (Object.hasOwn(policy, path) || path.length > 400) continue;
    const name = path.toLowerCase();
    const stem = basename(name, extname(name));
    const words = new Set(stem.match(/[a-z0-9]{3,}/g));
    const matches = [...words].filter(word => terms.has(word)).length;
    const exact = description.includes(name);
    ranked.push({ path, score: exact ? 1000 : matches });
  }
  ranked.sort((a, b) => b.score - a.score || a.path.localeCompare(b.path));

  // Keep the first selection stable. Build the follow-up index here, before
  // the API step. No model-supplied name is ever resolved on the filesystem.
  const excerpts = [];
  const reserve = [];
  let remaining = 72000;
  let indexSpace = 48000;
  for (const [rank, { path, score }] of ranked.entries()) {
    const initial = score > 0 && rank < 40 && remaining > 0 && excerpts.length < 12;
    if (!initial && indexSpace <= 0) break;
    const file = join(root, path);
    if (lstatSync(file).size > 512000) continue;
    const text = readFileSync(file, 'utf8');
    if (text.includes('\0') || sensitive.test(text)) continue;
    let offset = 0;
    if (initial) {
      const excerpt = text.slice(0, Math.min(12000, remaining));
      excerpts.push({ path, text: excerpt, truncated: excerpt.length !== text.length });
      remaining -= excerpt.length;
      offset = excerpt.length;
    }
    while (offset < text.length && indexSpace > 0) {
      const part = text.slice(offset, offset + 12000);
      const item = { id: reserve.length + 1, path, offset };
      indexSpace -= JSON.stringify(item).length + 1;
      if (indexSpace < 0) break;
      offset += part.length;
      reserve.push({ ...item, text: part, truncated: offset < text.length });
    }
  }
  return { issue, policy, excerpts, reserve };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { RUNNER_TEMP, GITHUB_OUTPUT, GITHUB_STEP_SUMMARY } = process.env;
  const issue = JSON.parse(readFileSync(join(RUNNER_TEMP, 'issue.json'), 'utf8'));
  // A checkout fallback without sparse support must never broaden the selection.
  const sparse = lstatSync('evidence/.git/info/sparse-checkout', { throwIfNoEntry: false });
  const input = sparse?.isFile() && collect('evidence', issue);
  if (input) {
    writeFileSync(join(RUNNER_TEMP, 'triage-input.json'), JSON.stringify(input), { mode: 0o600 });
    appendFileSync(GITHUB_OUTPUT, 'ready=true\n');
  } else {
    appendFileSync(GITHUB_STEP_SUMMARY,
      'Manual triage needed. Check the sparse checkout, sensitive content and required guidance. No model call made.\n');
  }
}
