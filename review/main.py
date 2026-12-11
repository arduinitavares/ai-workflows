import json
import os
from pathlib import Path
import sys

from api import GitHub
from context import PROMPT, Skip, collect
from policy import SENSITIVE
from publish import publish


def main(stage):
    env = os.environ
    api = GitHub()
    number = int(env["PR_NUMBER"])
    run_id = int(env.get("CI_RUN") or "0")
    event, mode, default = env["GITHUB_EVENT_NAME"], env["MODE"], env["DEFAULT_BRANCH"]
    if event not in ("workflow_dispatch", "pull_request_target", "workflow_run"):
        raise Skip("Unsupported event.")
    if (env["GITHUB_REF"] != f"refs/heads/{default}" or number < 1
            or mode not in ("review", "diagnose", "suggest")
            or (event == "pull_request_target" and mode != "review")
            or (event == "workflow_run" and mode != "diagnose")):
        raise Skip("Invalid trigger, branch or review mode.")
    expected = env.get("EXPECTED_HEAD", "")
    if event != "workflow_dispatch" and not expected:
        raise Skip("Automatic reviews require an event head.")
    evidence = collect(api, number, default, event, mode, expected, run_id,
                       policy_sha=env["GITHUB_SHA"])
    if stage == "publish":
        if evidence["base"] != env["REVIEWED_BASE"] or evidence["head"] != env["REVIEWED_HEAD"]:
            raise Skip("A new revision superseded the report.")
        publish(api, number, default, event, json.loads(env["REPORT"]), evidence, run_id)
        return
    if stage != "prepare":
        raise ValueError("Unknown step")
    prompt = PROMPT.read_text() + "\n\n" + json.dumps(evidence, ensure_ascii=False)
    if SENSITIVE.search(prompt):
        raise ValueError("Potential credential in review input")
    preview = env["DRY_RUN"] == "true"
    summary = (
        f"### {'Preview' if preview else 'Review inputs'} for PR #{number}\n\n"
        f"Head `{evidence['head']}` · {evidence['scope']} · {mode}\n\n"
        f"{len(evidence['patches'])} patches, {evidence['skipped']} omitted in scope, "
        f"{len(evidence['documents'])} base documents, "
        f"{len(evidence.get('discussion', []))} comments, {len(prompt)} characters.\n"
    )
    if preview:
        summary += "\nPreview only. No model call or PR comment.\n"
    with open(env["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(summary)
    if preview:
        return
    Path(env["RUNNER_TEMP"], "review-prompt.txt").write_text(prompt)
    with open(env["GITHUB_OUTPUT"], "a") as f:
        f.write(f"head={evidence['head']}\nbase={evidence['base']}\n")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Skip as reason:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as file:
            file.write(f"Review skipped. {reason}\n")
