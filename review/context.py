"""Collect review evidence without checking out, importing or running PR files."""

import re
from pathlib import Path

from api import NotFound
from policy import SHA, SENSITIVE, config, documents, read_file, select

BOT = "github-actions[bot]"
MARKER = re.compile(r"^<!-- ai-workflows:(review|diagnose):([0-9a-f]{40}):([0-9a-f]{40}) -->\n")
PROMPT = Path(__file__).with_name("prompt.md")


class Skip(Exception):
    """The requested review is ineligible or superseded."""


def validate(pr, repo, default, event, expected=""):
    head, base = pr["head"], pr["base"]
    if (pr["state"] != "open" or not head["repo"] or head["repo"]["full_name"] != repo
            or base["repo"]["full_name"] != repo or base["ref"] != default):
        raise Skip("Only open, same-repository PRs into the default branch are eligible.")
    if not all(SHA.fullmatch(side["sha"]) for side in (head, base)):
        raise ValueError("Invalid PR revision")
    if event != "workflow_dispatch" and pr["draft"]:
        raise Skip("Automatic review skips draft PRs.")
    if expected and expected != head["sha"]:
        raise Skip("A newer revision superseded this run.")


def check_ci(api, run_id, head, cfg):
    if run_id < 1:
        raise ValueError("Diagnosis needs a failed CI run ID")
    run = api.request(f"actions/runs/{run_id}")
    if (run["head_sha"] != head or run["head_repository"]["full_name"] != api.repo
            or run["event"] != "pull_request" or run["conclusion"] != "failure"
            or run["path"] != ".github/workflows/" + cfg["ci"]):
        raise Skip("Expected a failed pull-request CI run on the current head.")
    return run


def failed_steps(api, run_id):
    failures = []
    for job in api.pages(f"actions/runs/{run_id}/jobs", "jobs"):
        if job["conclusion"] in ("failure", "timed_out"):
            steps = [s["name"][:160] for s in job.get("steps", [])
                     if s["conclusion"] in ("failure", "timed_out")]
            failures.append({"job": job["name"][:160], "steps": steps[:8]})
    return failures[:8]


def prior_comment(comments, mode):
    kind = "diagnose" if mode == "diagnose" else "review"
    for item in reversed(comments):
        match = MARKER.match(item.get("body") or "")
        if (match and match[1] == kind and item["user"]["login"] == BOT
                and item["user"]["type"] == "Bot"):
            return item, match[2], match[3]
    return None, None, None


def discussions(api, number, comments):
    # Fetch discussions, review bodies and inline threads. Only trusted participants
    # enter the prompt; every included message remains untrusted model input.
    messages = []
    for source in (comments, api.pages(f"pulls/{number}/reviews"),
                   api.pages(f"pulls/{number}/comments")):
        for item in source:
            body = item.get("body") or ""
            if (body and item.get("author_association") in {"OWNER", "MEMBER", "COLLABORATOR"}
                    and not SENSITIVE.search(body) and item["user"]["type"] == "User"):
                messages.append((item.get("submitted_at") or item.get("created_at") or "", body[:750]))
    return [body for _, body in sorted(messages)[-16:]]


def added_lines(patch):
    line = None
    added = {}
    for row in patch.split("\n"):
        match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", row)
        if match:
            line = int(match[1])
        elif line is not None and row.startswith(("+", " ")):
            if row.startswith("+"):
                added[line] = row[1:]
            line += 1
    return added


def collect(api, number, default, event, mode, expected="", run_id=0, *, policy_sha):
    pr = api.request(f"pulls/{number}")
    validate(pr, api.repo, default, event, expected)
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    # The default-branch event pins policy for both jobs. A PR may still report
    # a base revision that predates installation, even after the policy lands.
    if not SHA.fullmatch(policy_sha):
        raise ValueError("Invalid default-branch policy revision")
    cfg = config(read_file(api, policy_sha, ".github/ai-config.json"))
    comments = list(api.pages(f"issues/{number}/comments"))
    prior, old, old_base = prior_comment(comments, mode)
    evidence = {"mode": mode, "head": head, "base": base, "scope": "PR"}
    changed = None
    if mode == "diagnose":
        check_ci(api, run_id, head, cfg)
        evidence["failed_jobs"] = failed_steps(api, run_id)
    elif mode == "review" and prior and old_base == base:
        if old == head and event != "workflow_dispatch":
            raise Skip("Already reviewed this revision.")
        if old != head:
            try:
                comparison = api.request(f"compare/{old}...{head}")
            except NotFound:
                # The previous revision may have been garbage-collected after a force push.
                comparison = {"status": "unavailable"}
            if comparison["status"] == "ahead" and len(comparison["files"]) < 300:
                changed = {f["filename"] for f in comparison["files"]}
                evidence["scope"] = "follow-up"
                evidence["prior_report"] = prior["body"][:6000]
                evidence["previous_head"] = old

    files = list(api.pages(f"pulls/{number}/files"))
    if len(files) != pr["changed_files"]:
        raise Skip("Unable to obtain a consistent file list.")
    patches, skipped = select(files, cfg, changed)
    if not patches:
        raise Skip("No eligible text patches in this scope. No review was performed.")
    evidence.update(patches=patches, skipped=skipped, rules=cfg["rules"],
                    documents=documents(api, policy_sha, cfg))
    if cfg["comments"] == "trusted":
        evidence["discussion"] = discussions(api, number, comments)
    latest = api.request(f"pulls/{number}")
    validate(latest, api.repo, default, event, head)
    if latest["base"]["sha"] != base:
        raise Skip("Base moved during collection.")
    return evidence
