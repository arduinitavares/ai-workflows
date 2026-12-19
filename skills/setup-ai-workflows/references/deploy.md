# Deployment checklist

## 1. Choose the real tests

Work from a clean checkout of the verified default branch or the selected
setup PR. Respect repository instructions. Keep temporary files outside
the tracked tree. Record the original head, relevant variables, Actions
policy JSON, workflow state and existing labels for rollback. Never export
secret values. Check whether an existing trigger could already spend
credits on a push or on marking the setup PR ready.

Reuse working CI. Match its exact display name and filename. Select a
unique workflow that runs on `pull_request` for the default branch, including
drafts, and on pushes to that branch. Include `opened`, `synchronize`,
`reopened` and `ready_for_review`. Preserve unrelated jobs and required
check names. If needed, add a conventional workflow with read-only
contents, a timeout, pinned actions and no persisted checkout credentials.
Use hosted runners for untrusted PRs. Keep PR code away from API keys,
privileged runners and write tokens. Do not change a publication or
production deployment workflow into the test workflow.

Derive actual setup and tests from manifests, lockfiles, documentation,
prior runs and the repository's test commands. Confirm they discover tests.
Use locked dependencies and isolated test data. Never copy a different
project's timing allowances or weaken failing assertions. Run the shared
triage tests at the reviewed revision with Node 22 or newer.

## 2. Stage only the missing pieces

Create a trusted review configuration in scratch space. Example for a
Python service with a Node dashboard, to adapt before use.

```json
{
  "version": 1,
  "include": ["src/*.py", "tests/*.py", "assets/*.js", ".github/workflows/*.yml"],
  "exclude": ["tests/fixtures/*", "*/node_modules/*"],
  "context": ["README.md"],
  "comments": "off",
  "ci": "ci.yml",
  "rules": "Check service behavior, backwards compatibility and observable test coverage."
}
```

Use narrow paths, existing repository-specific rules and exclusions for
credentials, personal data, generated files and fixtures. A star can span
directories. Use `trusted` comments only when appropriate for this repo.
Context must exist on the trusted revision. Include at most 25 Markdown files,
each at most 48,000 bytes, at most 80,000 characters combined. A directory
ending in a slash includes its immediate Markdown files. Confirm the policy
is small enough to load and covers representative changes. Check consent
for sharing private content. Paid runs can send issue titles, bodies and
repository evidence, or eligible PR patches, context and permitted discussion
to OpenAI. Findings and Actions output can be visible to repository readers.

Set `CONFIG` to this JSON file, `CI_NAME` to the exact test workflow name
and `STAGE` to a **new** directory in a trusted scratch parent.
Set `TRIAGE_SHA` to a reviewed 40-character commit of
`arduinitavares/ai-workflows` containing the reusable issue workflow.
Set `TRIAGE_PATHS` to a text file of approved non-cone Git patterns.
Use a rooted inclusion or an exclusion beginning with `!/` on each line.
For example, a small caller might use this selection.

```text
/.github/ai-config.json
/docs/agents/triage-labels.md
/src/**/*.py
/tests/**/*.py
!/**/fixtures/**
```

Check actual matching paths with
`git ls-files | git sparse-checkout check-rules --no-cone --rules-file "$TRIAGE_PATHS"`.
Use project-specific exclusions for sensitive material. Check the final file
list before enabling the caller. Always include both `/.github/ai-config.json` and
`/docs/agents/triage-labels.md` explicitly. Keep each file under 32,000 bytes.
The classifier verifies both regular files and nonempty policy rules before
a paid request. If the check fails, the Actions summary calls for manual
triage and the issue keeps its current labels. Record human-only boundaries
in the selected guidance. Commands in evidence are data for triage.
Tool-free Responses API requests send the issue, required files, an index
of eligible passages and selected excerpts to Sol 6.2 at high effort.
Each follow-up includes new evidence. There is no fixed request count.
Review the full sparse selection and the scope of additional API usage
before updating a pin. The assessment stops at the shared deadline.
Ensure the caller key has Responses API access and the owner approves this
scope. A failed request needs manual follow-up. Never send credentials or
human-only files.

```sh
python3 "$SKILL/scripts/setup.py" stage "$REPO" --config "$CONFIG" --ci-name "$CI_NAME" \
  --triage-sha "$TRIAGE_SHA" --triage-paths "$TRIAGE_PATHS" --out "$STAGE"
```

Review `$STAGE/files` against the target. Integrate selected changes only,
without replacing existing rules, documentation, unrelated labels or CI.
Author or adapt the actual CI file from step 1 separately. The helper does
not invent a project test command. Keep `$STAGE/policy.json` outside the repo.
Check that the reviewer pin resolves to the intended public
`arduinitavares/ai-workflows` workflow at the reviewed 40-character commit.
Do not follow a mutable ref. Keep tested equivalent pins unless an upgrade
is needed. The generic example caller in the shared repo lacks this
profile's owner checks. Use the skill's caller for new deployments.

### Migrate an existing installation

Compare the old checkout patterns, prompt restrictions, owner IDs and switch
with the generated caller. Preserve custom restrictions and confirm the
repository variable `AI_TRIAGE_ENABLED` is set as intended. Some earlier
installations used workflow activation alone. Changing paid activation still
requires consent. Replace the old workflow at its existing path so one issue
has only one trigger. Remove obsolete local scripts and schemas after moving
their behavior to the shared version. Replace local implementation tests
with checks of the caller and its effective selection. Retain the original
commit for rollback. To upgrade, review the shared diff and update only the
triage pin. To roll back, revert the migration or pin update in the caller.

## 3. Validate before publishing

Run actionlint, the project's tests, the triage tests and diff checks.
Review the exact proposed tree and policy independently under the current
working agreements. Verify the default branch filter, repository and owner
IDs, CI name and filename, and numeric dispatch conversions. Exercise
draft, fork, non-owner, stale revision, no PR association, trusted owner,
disabled switches and rerun cases. The read-only job uses a tool-free
classifier followed by an isolated label job that refreshes the issue and validates its output.
Do not execute issue text, PR code or untrusted artifacts with credentials.
Never accept a green skipped job alone as evidence of paid review.

## 4. Publish within the approved scope

- If only a draft is authorized, leave activation and merge pending.
  On public repos a missing event policy may cause a startup failure on
  the old caller. Explain that separately from test failures.
- Before enabling `pull_request_target`, check applicable policies and
  existing workflows. Only allow the owner and the three events in the
  staged policy for `.github/workflows/ai-review.yml`. Reuse an equivalent
  policy. With approval, update an existing dedicated policy by ID after
  backing it up. Preserve unrelated restrictions. Avoid an overlapping
  policy or a repository-wide exception. For a confirmed missing policy
  use the following command and verify the returned ID, scope and rules.

  ```sh
  gh api --method POST "repos/$REPO/actions/policies" --input "$STAGE/policy.json"
  ```

- Create only missing labels from the inventory with `gh label create` in
  the target repo. Preserve existing definitions. Use the meanings in
  `docs/agents/triage-labels.md`. No test issues, messages or implementation PRs
  without authorization. No new tickets are required for setup.
- Publish a focused PR or update the matching one. Check the remote head,
  base, changed paths, CI and actual review results. Resolve material
  findings. A PR targeting an old caller may use that caller until merge.
  If authorized, merge only the reviewed head, respecting protections.
  Verify the merged tree against the reviewed files. Never bypass a block.
- If the repo lacks `OPENAI_API_KEY`, provide the repository's Actions
  secret settings link. The owner adds the restricted key directly in
  GitHub. Do not retrieve another repo's secret. Never enable paid work
  without authority, a verified secret name and confirmed spending limits.
  Keep ordinary CI usable independently.

## 5. Activate and verify

For the newly generated callers, activate only the authorized switches on the
trusted default branch. Confirm each current value before changing it.

```sh
gh variable set AI_REVIEW_ENABLED --repo "$REPO" --body true
gh variable set AI_DIAGNOSIS_ENABLED --repo "$REPO" --body true
gh variable set AI_TRIAGE_ENABLED --repo "$REPO" --body true
```

Rerun inventory, verify policy and merged workflow states, and follow
default-branch CI to completion. When an open same-repo PR is available,
preview its scope without a paid call or comment.

```sh
gh workflow run ai-review.yml --repo "$REPO" --ref "$BRANCH" -f pr_number="$PR" -f dry_run=true -f mode=review -f ci_run=0
```

Verify scope and skipped model and comment steps. Use an authorized real
event to verify paid output if available. Otherwise simulate it offline
and identify untested live paths. Never force a failure, create a public
issue or replay a paid job just to test it. Issue reruns and reopens
intentionally skip paid triage. After an outage use interactive follow-up.

To pause a generated automation, set its switch to `false` and check
in-flight runs separately. For rollback with authority, restore original
variables and scoped policy, remove only a policy created by this deployment
and revert the setup changes. Preserve user-managed secrets and issue history.
After a failed request check whether it took effect before retrying.
