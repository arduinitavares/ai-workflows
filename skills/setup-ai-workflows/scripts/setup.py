#!/usr/bin/env python3
"""Inspect one personal GitHub repository or stage owner-bound files for review."""

import argparse
import json
from pathlib import Path
import re
import subprocess

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SWITCHES = {"AI_REVIEW_ENABLED", "AI_DIAGNOSIS_ENABLED", "AI_TRIAGE_ENABLED"}
LABELS = {"bug", "enhancement", "needs-triage", "needs-info", "ready-for-agent", "ready-for-human", "wontfix"}
TEMPLATES = {
    ".github/workflows/ai-review.yml": "ai-review.yml.in",
    ".github/workflows/issue-triage.yml": "issue-triage.yml.in",
    "docs/agents/triage-labels.md": "triage-labels.md.in",
}


def get(endpoint, *, pages=False):
    args = ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint]
    if pages:
        args += ["--paginate", "--slurp"]
    return json.loads(subprocess.check_output(args))


def identity(name):
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", name) or name.split("/")[1] in {".", ".."}:
        raise ValueError("Expected OWNER/REPO on github.com")
    repo = get("repos/" + name)
    owner = repo["owner"]
    if repo["full_name"] != name:
        raise ValueError("Confirm the current canonical repository name and run again")
    if owner["type"] != "User" or owner["id"] != get("user")["id"]:
        raise ValueError("This profile requires the signed-in personal owner. Resolve ownership first.")
    if repo["archived"] or repo["disabled"]:
        raise ValueError("Repository is archived or disabled")
    for n in (repo["id"], owner["id"]):
        if type(n) is not int or not 0 < n < 2**53:
            raise ValueError("Expected numeric repository and owner IDs")
    return repo


def inspect(repo):
    prefix = "repos/" + repo["full_name"] + "/"

    def rows(path, key=None):
        pages = get(prefix + path + "?per_page=100", pages=True)
        return [item for page in pages for item in (page[key] if key else page)]

    variables = {v["name"]: v["value"] == "true"
                 for v in rows("actions/variables", "variables") if v["name"] in SWITCHES}
    return {
        "repo": repo["full_name"], "id": repo["id"], "owner_id": repo["owner"]["id"],
        "branch": repo["default_branch"], "private": repo["private"], "issues": repo["has_issues"],
        "actions": get(prefix + "actions/permissions")["enabled"],
        "workflows": [{k: w[k] for k in ("name", "path", "state")}
                      for w in rows("actions/workflows", "workflows")],
        "policy_ids": [p["id"] for p in rows("actions/policies", "policies")],
        "open_prs": [{"number": p["number"], "branch": p["head"]["ref"], "draft": p["draft"]}
                     for p in rows("pulls")],
        "missing_labels": sorted(LABELS - {item["name"].lower() for item in rows("labels")}),
        "enabled": {name: variables.get(name) for name in sorted(SWITCHES)},
        "key_present": any(s["name"] == "OPENAI_API_KEY" for s in rows("actions/secrets", "secrets")),
    }


def stage(repo, cfg, ci_name, out, triage_sha, triage_paths):
    # Only insert validated identifiers into YAML, expressions, JS and jq.
    if not re.fullmatch(r"[0-9a-f]{40}", triage_sha):
        raise ValueError("Use a reviewed full commit SHA for issue triage")
    paths = triage_paths.splitlines()
    if not any(path.startswith("/") for path in paths) or any(
        not re.fullmatch(r"!?/[A-Za-z0-9_.*?/+-]+", path) for path in paths
    ):
        raise ValueError("Provide one rooted non-cone pattern per line with at least one inclusion")
    for guidance in ("/.github/ai-config.json", "/docs/agents/triage-labels.md"):
        if guidance not in paths:
            raise ValueError("Explicitly include " + guidance + " in the triage selection")
    branch = repo["default_branch"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", branch):
        raise ValueError("Default branch needs manual quoting and event filter review")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_ /().:+-]*", ci_name) or ci_name in {"AI review", "Issue triage"}:
        raise ValueError("Expected the exact, distinct test workflow display name")
    if not repo["has_issues"]:
        raise ValueError("Issues disabled. Resolve scope before staging issue triage.")
    if not isinstance(cfg, dict) or set(cfg) != {"version", "ci", "rules", "comments", "include", "exclude", "context"}:
        raise ValueError("Expected the seven review policy fields")
    if cfg["version"] != 1 or cfg["comments"] not in ("trusted", "off"):
        raise ValueError("Use version 1 and trusted or off comments")
    if not isinstance(cfg["rules"], str) or not 0 < len(cfg["rules"].strip()) <= 4000:
        raise ValueError("Supply focused review rules")
    for field in ("include", "exclude", "context"):
        if not isinstance(cfg[field], list) or any(not isinstance(p, str) or not p.strip() for p in cfg[field]):
            raise ValueError("Expected lists of paths")
    if not cfg["include"] or len(cfg["context"]) > 25:
        raise ValueError("Narrow the review scope and context")
    ci = cfg["ci"]
    if not isinstance(ci, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.ya?ml", ci):
        raise ValueError("Expected a test workflow filename, e.g. ci.yml")
    if ci in {"ai-review.yml", "issue-triage.yml"}:
        raise ValueError("Cannot use an AI caller for CI")
    owner = repo["owner"]["id"]
    values = dict(REPO=repo["full_name"], REPO_ID=repo["id"], OWNER_ID=owner,
                  BRANCH=branch, CI_NAME=ci_name, CI_FILE=ci, TRIAGE_SHA=triage_sha,
                  TRIAGE_PATHS="\n        ".join(paths))
    policy = {
        "name": "AI review — owner only", "enforcement": "active",
        "conditions": {"workflow_path": {"include": [".github/workflows/ai-review.yml"], "exclude": []}},
        "rules": [
            {"type": "restrict_actions_actors",
             "parameters": {"allowed_actors": [{"type": "User", "id": owner}]}},
            {"type": "restrict_action_events",
             "parameters": {"allowed_events": ["workflow_dispatch", "pull_request_target", "workflow_run"]}},
        ],
    }
    out.mkdir(exist_ok=False)
    (out / "policy.json").write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    files = out / "files"
    for target, template in TEMPLATES.items():
        source = (ASSETS / template).read_text(encoding="utf-8")
        rendered = re.sub(r"@@([A-Z_]+)@@", lambda match: str(values[match[1]]), source)
        path = files / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
    (files / ".github/ai-config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    print(f"Staged for {repo['full_name']} in {out}. Supply or verify {ci_name} in .github/workflows/{ci}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("inspect").add_argument("repo")
    build = commands.add_parser("stage")
    build.add_argument("repo")
    build.add_argument("--config", required=True, type=Path)
    build.add_argument("--ci-name", required=True)
    build.add_argument("--triage-sha", required=True)
    build.add_argument("--triage-paths", required=True, type=Path)
    build.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        repo = identity(args.repo)
        if args.action == "inspect":
            print(json.dumps(inspect(repo), indent=2))
        else:
            stage(repo, json.loads(args.config.read_text(encoding="utf-8")), args.ci_name, args.out,
                  args.triage_sha, args.triage_paths.read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
