import { appendFileSync, lstatSync, readFileSync, realpathSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

// The caller controls sparse selection. A deleted, filtered or symlinked
// policy must stop classification even when its pattern is still present.
export function guidance(directory) {
  const root = realpathSync(directory);
  const files = {};
  for (const name of ['.github/ai-config.json', 'docs/agents/triage-labels.md']) {
    const path = join(root, name);
    const stat = lstatSync(path, { throwIfNoEntry: false });
    if (!stat?.isFile() || stat.size > 32000 || realpathSync(path) !== path) return;
    const value = readFileSync(path, 'utf8');
    if (!value.trim() || value.includes('\0')) return;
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

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (guidance('evidence')) {
    appendFileSync(process.env.GITHUB_OUTPUT, 'ready=true\n');
  } else {
    appendFileSync(process.env.GITHUB_STEP_SUMMARY,
      'Manual triage needed. Check .github/ai-config.json and docs/agents/triage-labels.md. No model call made.\n');
  }
}
