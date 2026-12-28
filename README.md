# AI workflows

Reusable GitHub Actions for issue triage and pull request review. The PR reviewer
runs Codex on selected patches and repository decisions, then posts an advisory PR comment.
Findings include a concrete trigger, impact, fix and proposed regression test.
A separate diagnosis comment can cover failed CI jobs. Existing CI and human
approval stay in charge of merging.

## Set up a personal repository with Codex

Install [setup-ai-workflows](skills/setup-ai-workflows/SKILL.md) from this
repository's `skills/setup-ai-workflows` directory. In the target checkout, say

```text
$setup-ai-workflows Set up this repo.
```

For a read-only check, say `$setup-ai-workflows Audit this repo.`
The skill checks existing workflows, policies and setup PRs, then adapts
the test commands and review scope. It includes owner-only issue triage,
review and CI diagnosis. You approve publication and paid activation.
The `ready-for-agent` label leaves implementation to you in Codex.
The manual instructions below cover the generic reviewer alone.

### Reuse an existing key from 1Password

For the setup skill, you can configure one key for multiple personal
repositories. Install the 1Password CLI and connect it to the desktop app.
Create `~/.config/ai-workflows/openai-key.json` on the machine running the
skill, outside any checkout. Replace the example values with your numeric
GitHub ID from `gh api user --jq .id`, an account ID from `op account list`
and a 1Password secret reference. Keep the file private and put only the
reference in it.

```json
{
  "github_owner_id": 123456,
  "op_account": "ACCOUNT-ID",
  "op_reference": "op://Example Vault/Shared CI/credential"
}
```

For a batch, name the repositories in one setup request. The skill checks
each target, reads the item once and adds only missing `OPENAI_API_KEY`
Actions secrets. Audits and dry runs never read the item. GitHub stores a
copy per repository. Updating the vault item does not rotate those copies.
See [the deployment checklist](skills/setup-ai-workflows/references/deploy.md#provision-the-actions-key)
for scope and verification.

## Share issue triage on GitHub.com

The [shared workflow](.github/workflows/issue-triage.yml) classifies an issue
once when a personal repository owner opens it. The caller pins a reviewed
commit, checks the repository and owner IDs, and lists exactly which files
can inform triage. Missing or unusable project rules stop classification
before any credits are spent. Only the separate label writer can add labels.
It rechecks the current issue before writing.

The read-only job starts with the issue, the two guidance files and up to
12 excerpts from the approved sparse checkout. It uses Sol 6.2 at high
effort through the caller's Responses API key, with no model tools and
`store: false`. It also provides a directory of unseen passages with numeric
IDs, file names and character offsets. No model-supplied path is opened.

Sol can request more passages when a specific gap could change the decision.
Each follow-up must add new evidence. It retains prior excerpts, project rules
and the unresolved question. A human decision still needs a human answer.
There is no fixed request count. Repeated or unavailable IDs and evidence
that cannot fit the context leave the issue for manual triage. The entire
assessment shares a five-minute deadline. Errors and timeouts stop the run
without retrying or publishing a partial decision.

The first selection prioritizes paths in the issue, then filename matches.
The collector skips symlinks, binary content and files over 512,000 bytes.
It uses passages of up to 12,000 characters, with 72,000 characters in the
initial selection, up to 48,000 for the index and 240,000 for accumulated
excerpts. Include relevant paths and a sanitized reproduction. Review the
allowlist before updating a caller pin. Additional requests can send more
of the selected files and use additional API credits. Content filters cannot
identify every secret.

Use the [setup checklist](skills/setup-ai-workflows/references/deploy.md)
to stage or migrate a caller. Existing installations keep their current
logic until their owner adopts the shared workflow. Review each pin update
in the consuming repository. Reverting the caller change restores the prior
version. The PR reviewer has its own independent pin.

Run `node --test tests/test_issue_triage.mjs` and
`python3 -m unittest discover -s tests -v` offline. After installing the
locked test dependencies in `tests/dispatch`, run `node tests/dispatch/check.mjs`
from the repository root to exercise the workflow expressions.

## Install on GitHub.com

1. Pick a reviewed 40-character commit SHA from this repository. Copy
   [the caller](examples/ai-review.yml) to `.github/workflows/ai-review.yml`
   in your repository. Replace `REVIEWED_COMMIT_SHA`, set the default branch
   and the display name of your CI workflow.
2. Copy [the policy](examples/ai-config.json) to `.github/ai-config.json`.
   Set the CI filename, narrow the file patterns and list existing Markdown
   documents from your default branch. A directory ending in `/` loads its
   immediate Markdown files. Review the policy as carefully as the workflow.
3. Once both files are on the default branch, go to **Actions → AI review →
   Run workflow**. Choose the default branch and enter an open PR number.
   Keep **Preview** checked for the first run. Check the Actions summary for
   revision, coverage counts and prompt size. Preview uses no model and writes
   no comment.
4. For paid runs, configure a restricted, spend-limited repository Actions
   secret named `OPENAI_API_KEY`. Verify the project, available credits and
   limits first. Uncheck **Preview** for one run. Inspect the report, cost and
   any false positives before enabling automatic runs. Never store keys here.

| Mode | Use |
| --- | --- |
| `review` | Manual review including drafts. An unchanged head can be reviewed again manually. |
| `diagnose` | Enter the failed GitHub Actions **run ID** on the current head. Only job and step names are supplied. The reviewer has no raw logs. |
| `suggest` | Request a full review with optional one-line GitHub suggestions on added lines. A maintainer chooses whether to apply each edit. |

Automatic runs are off by default. Set the caller repository variable
`AI_REVIEW_ENABLED` to `true` for non-draft PRs opened, updated, reopened or
marked ready. Set `AI_DIAGNOSIS_ENABLED` to `true` independently for failed
PR runs of the named workflow that GitHub associates with a PR. Use manual
diagnosis if the run lacks a PR association. The action checks the triggering
actor's write access. No bot bypass is configured. New runs cancel older runs
of the same kind for that PR. Cancellation cannot recover spend already incurred.

To pause, turn both variables off and cancel in-flight runs. To roll back, revert
the caller pin or remove the two caller files. Revoke unused keys separately.
Changing this repository alone does not update a pinned caller.

## PR review scope and safeguards

- The caller checks the default branch and rejects fork events. The reviewer
  checks the live PR before collecting evidence and before posting. Only open
  PRs from the same repository targeting the default branch are eligible.
- Both jobs check out this workflow's own source at the exact
  [workflow revision](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#job-context).
  No PR checkout, dependency install from the caller, PR scripts, build
  artifacts, cache restore or code execution from the diff. PR data enters as
  untrusted JSON. Never add a PR checkout to these privileged triggers.
- The model runs last in a read-only job with `drop-sudo`, Sol 6.2 and high
  reasoning effort. Only that step receives the API key. A fresh job with PR
  write access and no OpenAI secret validates added-line anchors and publishes
  escaped feedback. It cannot push code, approve or merge. Suggestions are
  optional and are never applied automatically.
- Paths use Python `fnmatchcase` rules. A star can span directories. Exclusions
  win and check both sides of renames. Common sensitive paths and credential
  patterns are filtered, but the filters cannot detect every secret. Exclude
  sensitive sources upfront. Included content is sent to OpenAI and output
  may be visible in Actions logs and on the PR. Use only with trusted writers.
- The policy and context use the trusted default-branch revision that triggered
  the run. An older PR base still identifies the diff. A maximum of 25
  Markdown files and 80,000 context characters is enforced. The reviewer
  considers up to 60 patches and 100,000 patch characters. Binary, missing,
  oversized and excluded patches are omitted. GitHub may truncate diffs.
  `trusted` includes the latest 16 bounded messages from owners, members and
  collaborators across discussion, review and inline threads. `off` excludes
  those messages. A prior bot report can still inform a follow-up.
- A follow-up uses current PR patches for files changed since the previous bot
  report. A changed base, divergent or missing comparison, or a comparison at
  the file limit falls back to the full eligible PR. A skipped review leaves
  earlier reports in place. A narrower follow-up preserves the previous
  comment if it had findings. Other reviews update the current comment.
  Reports with invalid findings show a withheld count. Automatic events from
  bot accounts are ignored. Always check the displayed SHA. This is advisory,
  scope-limited feedback, never an assertion that a PR is safe.

## Development

Run `python3 -m unittest discover -s tests -v` from the project root with
Python 3.12 or later. Tests use fake GitHub responses and no paid requests.

Run `npm ci --ignore-scripts --prefix tests/dispatch` and then
`node tests/dispatch/check.mjs` from the root to check the example using
GitHub’s expression evaluator. Pass caller YAML paths to test installed copies.
Manual dispatch can supply numeric fields as strings. The caller normalizes
both IDs before passing them to the reusable workflow. Keep the preview flag
in the typed `inputs` context.

The [review prompt](review/prompt.md) adapts the review stages from the
[Superpowers reviewer](https://github.com/obra/superpowers/blob/22f0b463e7a5e579904dd6211a520321035526f7/skills/requesting-code-review/code-reviewer.md)
to diff-only review and material findings. The [Codex action](https://github.com/openai/codex-action)
and CLI are pinned separately. Review both when upgrading.
