"""Offline checks for a fresh deployment, existing installs and unsafe inputs."""

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/setup-ai-workflows/scripts/setup.py"
SPEC = importlib.util.spec_from_file_location("setup_workflows", SCRIPT)
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)
NAME = "maintainer/sample"
REPO = dict(full_name=NAME, id=987, owner={"type": "User", "id": 135},
            default_branch="release/v2", private=True, has_issues=True, archived=False, disabled=False)
CFG = dict(version=1, ci="checks.yaml", include=["src/*.go"], exclude=[], context=["README.md"],
           comments="off", rules="Check behavior under concurrency.")


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "candidate"

    def test_new_repo(self):
        setup.stage(REPO, CFG, "Build and test", self.out)
        files = self.out / "files"
        self.assertEqual(json.loads((files / ".github/ai-config.json").read_text()), CFG)
        self.assertFalse((files / ".github/workflows/checks.yaml").exists())
        policy = json.loads((self.out / "policy.json").read_text())
        self.assertEqual(policy["conditions"]["workflow_path"],
                         {"include": [".github/workflows/ai-review.yml"], "exclude": []})
        rules = {r["type"]: r["parameters"] for r in policy["rules"]}
        self.assertEqual(rules["restrict_actions_actors"]["allowed_actors"], [{"type": "User", "id": 135}])
        self.assertCountEqual(rules["restrict_action_events"]["allowed_events"],
                              ["workflow_dispatch", "pull_request_target", "workflow_run"])
        for path in files.rglob("*"):
            if path.is_file():
                self.assertNotIn("@@", path.read_text())
        subprocess.run(["node", "--test", "tests/test_issue_triage.mjs"], cwd=files, check=True)
        with self.assertRaises(FileExistsError):
            setup.stage(REPO, dict(CFG, rules="Changed"), "Build and test", self.out)
        self.assertEqual(json.loads((files / ".github/ai-config.json").read_text()), CFG)

    def test_identity(self):
        for repo, actor in [(REPO, 22), (dict(REPO, full_name="other/sample"), 135),
                            (dict(REPO, owner={"type": "Organization", "id": 135}), 135),
                            (dict(REPO, id="987 || true"), 135), (dict(REPO, archived=True), 135)]:
            with patch.object(setup, "get", side_effect=[repo, {"id": actor}]):
                with self.assertRaises(ValueError):
                    setup.identity(NAME)
        with patch.object(setup, "get") as get:
            with self.assertRaises(ValueError):
                setup.identity("other/../../user")
            get.assert_not_called()

    def test_invalid_substitutions_leave_no_output(self):
        for repo, cfg, name in [
            (dict(REPO, default_branch="main' || true"), CFG, "CI"),
            (dict(REPO, has_issues=False), CFG, "CI"),
            (REPO, dict(CFG, ci="../other.yml"), "CI"),
            (REPO, dict(CFG, ci="ai-review.yml"), "CI"),
            (REPO, CFG, "CI']\n  push: [main]"), (REPO, CFG, "AI review"),
            (REPO, dict(CFG, include=[]), "CI"),
        ]:
            with self.assertRaises(ValueError):
                setup.stage(repo, cfg, name, self.out)
            self.assertFalse(self.out.exists())

    def test_inventory_reads_only_and_redacts(self):
        responses = {
            "actions/variables": [{"variables": [{"name": "AI_REVIEW_ENABLED", "value": "true"},
                                                {"name": "UNRELATED", "value": "do-not-print"}]}],
            "actions/permissions": {"enabled": True},
            "actions/workflows": [{"workflows": [{"path": ".github/workflows/checks.yaml",
                                                  "name": "Build and test", "state": "active"}]}],
            "actions/policies": [{"policies": [{"id": 77}]}],
            "pulls": [[{"number": 3, "head": {"ref": "prepare"}, "draft": True}]],
            "labels": [[{"name": "bug"}], [{"name": "enhancement"}]],
            "actions/secrets": [{"secrets": [{"name": "UNRELATED"}, {"name": "OPENAI_API_KEY"}]}],
        }

        def fake(command):
            self.assertEqual(command[:6], ["gh", "api", "--hostname", "github.com", "--method", "GET"])
            path = command[6].split("?")[0].removeprefix("repos/" + NAME + "/")
            return json.dumps(responses[path]).encode()

        with patch.object(subprocess, "check_output", side_effect=fake):
            result = setup.inspect(REPO)
        self.assertTrue(result["key_present"])
        self.assertTrue(result["enabled"]["AI_REVIEW_ENABLED"])
        self.assertIsNone(result["enabled"]["AI_TRIAGE_ENABLED"])
        self.assertEqual(result["open_prs"][0]["number"], 3)
        self.assertEqual(set(result["missing_labels"]), setup.LABELS - {"bug", "enhancement"})
        self.assertNotIn("UNRELATED", json.dumps(result))
        self.assertNotIn("do-not-print", json.dumps(result))
