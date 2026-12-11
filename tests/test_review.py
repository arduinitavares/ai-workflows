import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "review"))
from api import GitHub
from context import BOT, Skip, added_lines, collect, prior_comment, validate
from main import main
from policy import config, select
from publish import publish, render

BASE, HEAD, OLD = ("a" * 40, "b" * 40, "c" * 40)
PATCH = "@@ -1,2 +1,2 @@\n keep\n-old\n+changed\n@@ -9 +9,2 @@\n keep\n+added"
FILE = {"filename": "src/file.py", "patch": PATCH}
POLICY = {"version": 1, "include": ["src/*.py"], "exclude": ["src/private/*"],
          "context": ["AGENTS.md", "docs/adr/"], "comments": "trusted",
          "rules": "Watch compatibility.", "ci": "ci.yml"}
FINDING = {"severity": "Important", "path": "src/file.py", "line": 2,
           "trigger": "When saving", "impact": "existing settings are lost.",
           "fix": "Preserve settings.", "test": "Load and save twice.", "replacement": "fixed"}
REPORT = {"findings": [FINDING], "diagnosis": ""}


def previous(sha=OLD, author=BOT):
    return {"id": 123, "user": {"login": author, "type": "Bot"},
            "body": f"<!-- ai-workflows:review:{sha}:{BASE} -->\nEarlier finding"}


class FakeGitHub(GitHub):
    def __init__(self):
        self.repo = "demo/example"
        self.pr = {"state": "open", "draft": False, "changed_files": 1,
                   "head": {"sha": HEAD, "repo": {"full_name": self.repo}},
                   "base": {"ref": "main", "sha": BASE, "repo": {"full_name": self.repo}}}
        self.run = {"head_sha": HEAD, "head_repository": {"full_name": self.repo},
                    "event": "pull_request", "conclusion": "failure",
                    "path": ".github/workflows/ci.yml"}
        self.files = [FILE]
        self.history = []
        self.inline = []
        self.writes = []
        self.reads = []
        self.cfg = POLICY.copy()
        self.policy_sha = BASE
        self.compare = {"status": "ahead", "files": [FILE]}

    def request(self, path, method="GET", payload=None):
        if method != "GET":
            self.writes.append((path, method, payload))
            return {}
        self.reads.append(path)
        if path.startswith("contents/"):
            assert path.endswith("?ref=" + self.policy_sha), "Wrong policy revision: " + path
            if path.startswith("contents/docs/adr?"):
                return [{"type": "file", "name": "a.md", "path": "docs/adr/a.md"}]
            text = json.dumps(self.cfg) if "ai-config" in path else "Architecture"
            return {"type": "file", "size": len(text), "encoding": "base64",
                    "content": base64.b64encode(text.encode()).decode()}
        routes = {"pulls/1": self.pr, "pulls/1/files": self.files, "pulls/1/reviews": [],
                  "issues/1/comments": self.history, "pulls/1/comments": self.inline,
                  f"compare/{OLD}...{HEAD}": self.compare, "actions/runs/15": self.run,
                  "actions/runs/15/jobs": {"jobs": [{"name": "Tests", "conclusion": "failure",
                    "steps": [{"name": "Unit", "conclusion": "failure", "log": "no"}]}]}}
        return routes[path.split("?")[0]]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGitHub()

    def collect(self, mode="review", **kwargs):
        return collect(self.api, 1, "main", "workflow_dispatch", mode, policy_sha=BASE, **kwargs)

    def post(self, report, evidence):
        publish(self.api, 1, "main", "workflow_dispatch", report, evidence)

    def test_refuse_forks_before_context(self):
        self.api.pr["head"]["repo"]["full_name"] = "someone/fork"
        with self.assertRaises(Skip):
            self.collect()
        self.assertEqual(self.api.reads, ["pulls/1"])

    def test_wrong_base_closed_and_old_events(self):
        pr = self.api.pr
        for candidate in [dict(pr, state="closed"), dict(pr, base=dict(pr["base"], ref="other"))]:
            with self.assertRaises(Skip):
                validate(candidate, self.api.repo, "main", "workflow_dispatch")
        with self.assertRaises(Skip):
            self.collect(expected=OLD)

    def test_manual_draft_and_automatic_skip(self):
        self.api.pr["draft"] = True
        self.assertEqual(len(self.collect()["documents"]), 2)
        with self.assertRaises(Skip):
            collect(self.api, 1, "main", "pull_request_target", "review", policy_sha=BASE)

    def test_policy_denies_incomplete_and_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            config('{"version":1}')
        with self.assertRaises(ValueError):
            config(json.dumps(dict(POLICY, include=[])))
        paths = ["src/private/a.py", "src/../a.py", "src/secret.py", "src/verdict.py",
                 "src/.env.local", "src/rationale.py", "src/credential.py", "src/instruction.md"]
        files = [dict(FILE, filename=p) for p in paths]
        files.extend([dict(FILE, previous_filename="src/private/old.py"), dict(FILE, patch=None),
                      dict(FILE, patch="+" + "sk-" + "Z" * 30), dict(FILE, patch="a" * 100001)])
        self.assertEqual(select(files, POLICY), ({}, len(files)))
        self.assertEqual(select([dict(FILE, filename="src/instruction.md")],
                                dict(POLICY, include=["*"])), ({}, 1))

    def test_filtered_diff_skips_spend(self):
        self.api.files = [dict(FILE, filename="other")]
        with self.assertRaises(Skip):
            self.collect()

    def test_discussion_and_spoofed_marker(self):
        self.api.history = [previous(author="another[bot]"),
                            {"body": "fact", "user": {"type": "User"}, "author_association": "OWNER"},
                            {"body": "untrusted", "user": {"type": "User"}, "author_association": "NONE"}]
        evidence = self.collect()
        self.assertEqual(evidence["discussion"], ["fact"])
        self.assertEqual(evidence["scope"], "PR")
        self.assertIsNone(prior_comment(self.api.history, "review")[0])
        self.api.cfg["comments"] = "off"
        self.assertNotIn("discussion", self.collect())

    def test_targeted_review_and_force_push(self):
        self.api.history = [previous()]
        self.api.files.append(dict(FILE, filename="src/unmodified.py"))
        self.api.pr["changed_files"] = 2
        self.assertEqual(list(self.collect()["patches"]), ["src/file.py"])
        self.api.compare = {"status": "diverged"}
        self.assertEqual(len(self.collect()["patches"]), 2)
        self.api.history = [previous(HEAD)]
        with self.assertRaises(Skip):
            collect(self.api, 1, "main", "pull_request_target", "review", HEAD, policy_sha=BASE)

    def test_ci_only_on_qualified_current_failure(self):
        evidence = self.collect("diagnose", run_id=15)
        self.assertEqual(evidence["failed_jobs"], [{"job": "Tests", "steps": ["Unit"]}])
        body, _ = render({"diagnosis": "Inspect Unit", "findings": []}, evidence, 15)
        self.assertIn("Run 15", body)
        self.api.run["conclusion"] = "success"
        with self.assertRaises(Skip):
            self.collect("diagnose", run_id=15)
        self.api.run.update(conclusion="failure", head_sha=OLD)
        with self.assertRaises(Skip):
            self.collect("diagnose", run_id=15)

    def test_followup_preserves_unchecked_prior_report(self):
        old = previous()
        old["body"] += "\n**Critical** · <code>src/old.py:7</code>"
        self.api.history = [old]
        self.post({"findings": [], "diagnosis": ""}, self.collect())
        self.assertEqual(self.api.writes[0][:2], ("issues/1/comments", "POST"))

    def test_mixed_results_keep_valid_findings(self):
        self.post(dict(REPORT, findings=[dict(FINDING, line=1), FINDING]), self.collect())
        body = self.api.writes[0][2]["body"]
        self.assertIn("1 finding(s) withheld", body)
        self.assertIn("src/file.py:2", body)

    def test_no_unvalidated_findings(self):
        self.assertEqual(added_lines(PATCH), {2: "changed", 10: "added"})
        evidence = self.collect()
        for change in [dict(line=1), dict(line=True), dict(path="src/private/a.py"),
                       dict(severity="Minor"), dict(fix=""), dict(test="X" * 501)]:
            body, suggestions = render(dict(REPORT, findings=[dict(FINDING, **change)]), evidence, 0)
            self.assertIn("1 finding(s) withheld", body)
            self.assertNotIn("No critical", body)
            self.assertFalse(suggestions)
        with self.assertRaises(ValueError):
            self.post(dict(REPORT, findings=[dict(FINDING, fix="sk-" + "X" * 32)]), evidence)
        self.assertFalse(self.api.writes)

    def test_no_post_if_base_or_head_moves(self):
        evidence = self.collect()
        for side in ["head", "base"]:
            with patch.dict(self.api.pr[side], sha=OLD), self.assertRaises(Skip):
                self.post(REPORT, evidence)
        self.assertEqual(self.api.writes, [])

    def test_escape_output_without_sending_edits(self):
        self.post(dict(REPORT, findings=[dict(FINDING, fix="@team ![link](https://x)\n<img>")]),
                  self.collect())
        self.assertEqual(len(self.api.writes), 1)
        body = self.api.writes[0][2]["body"]
        for literal in ("@team", "![", "<img>", "https://", "suggestion"):
            self.assertNotIn(literal, body)
        self.assertIn("Regression test", body)

    def test_suggestions_require_opt_in_and_are_idempotent(self):
        self.api.history = [previous()]
        self.post(REPORT, self.collect("suggest"))
        self.assertEqual(self.api.writes[0][:2], ("issues/comments/123", "PATCH"))
        self.assertEqual(self.api.writes[1][:2], ("pulls/1/comments", "POST"))
        suggestion = self.api.writes[1][2]
        self.api.inline = [dict(suggestion, user={"login": BOT}, original_commit_id=HEAD)]
        self.post(REPORT, self.collect("suggest"))
        self.assertEqual(len(self.api.writes), 3)
        _, edits = render(dict(REPORT, findings=[dict(FINDING, replacement="bad\nedit")]),
                          self.collect("suggest"), 0)
        self.assertEqual(edits, [])

    def test_preview_before_policy_was_merged(self):
        # Existing PRs can retain an older base SHA with no policy file.
        self.api.pr["base"]["sha"] = OLD
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA=BASE,
                       DEFAULT_BRANCH="main", PR_NUMBER="1", MODE="review",
                       GITHUB_REF="refs/heads/main", CI_RUN="0", RUNNER_TEMP=directory,
                       GITHUB_OUTPUT=str(root/"out"), DRY_RUN="true",
                       GITHUB_STEP_SUMMARY=str(root/"summary"), EXPECTED_HEAD="")
            with patch.dict(os.environ, env), patch("main.GitHub", return_value=self.api):
                main("prepare")
            self.assertIn("Preview only", (root / "summary").read_text())
            self.assertFalse((root / "out").exists())
            self.assertFalse(self.api.writes)

    def test_preview_and_live_job_interface(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA=BASE, DEFAULT_BRANCH="main",
                       PR_NUMBER="1", MODE="review", GITHUB_REF="refs/heads/main", CI_RUN="0",
                       RUNNER_TEMP=directory, GITHUB_OUTPUT=str(root/"out"), DRY_RUN="true",
                       GITHUB_STEP_SUMMARY=str(root/"summary"), EXPECTED_HEAD="")
            with patch.dict(os.environ, env), patch("main.GitHub", return_value=self.api):
                main("prepare")
                self.assertFalse((root/"out").exists())
                self.assertFalse((root/"review-prompt.txt").exists())
                os.environ["DRY_RUN"] = "false"
                main("prepare")
                self.assertIn(HEAD, (root/"out").read_text())
                self.assertIn("src/file.py", (root/"review-prompt.txt").read_text())
                os.environ.update(REPORT=json.dumps(REPORT), REVIEWED_HEAD=HEAD, REVIEWED_BASE=BASE)
                main("publish")
                self.assertEqual(len(self.api.writes), 1)
