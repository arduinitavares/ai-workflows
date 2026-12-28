"""Offline checks for a fresh deployment, existing installs and unsafe inputs."""

from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/setup-ai-workflows/scripts/setup.py"
SPEC = importlib.util.spec_from_file_location("setup_workflows", SCRIPT)
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)
SHA = "a" * 40
PATHS = "/.github/ai-config.json\n/docs/agents/triage-labels.md\n/src/**/*.go\n!/src/private/**\n"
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
        setup.stage(REPO, CFG, "Build and test", self.out, SHA, PATHS)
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
        caller = (files / ".github/workflows/issue-triage.yml").read_text()
        self.assertIn("arduinitavares/ai-workflows/.github/workflows/issue-triage.yml@" + SHA, caller)
        self.assertIn("github.repository == 'maintainer/sample'", caller)
        self.assertIn("github.repository_id == '987'", caller)
        self.assertIn("github.repository_owner_id == '135'", caller)
        selection = caller.split("sparse_checkout: |\n")[1].split("    secrets:")[0]
        rules = Path(self.tmp.name) / "patterns"
        rules.write_text("".join(line[8:] for line in selection.splitlines(keepends=True)))
        self.assertEqual(rules.read_text(), PATHS)
        matches = subprocess.check_output(
            ["git", "sparse-checkout", "check-rules", "--no-cone", "--rules-file", str(rules)],
            input="src/main.go\nsrc/private/example.go\n.env\n", text=True)
        self.assertEqual(matches, "src/main.go\n")
        self.assertFalse((files / "scripts/issue-triage.mjs").exists())
        self.assertFalse((files / ".github/issue-triage.schema.json").exists())
        with self.assertRaises(FileExistsError):
            setup.stage(REPO, dict(CFG, rules="Changed"), "Build and test", self.out, SHA, PATHS)
        self.assertEqual(json.loads((files / ".github/ai-config.json").read_text()), CFG)

    def test_unsafe_or_implicit_triage_inputs_leave_no_output(self):
        for sha, paths in [("main", PATHS), (SHA, ""), (SHA, "!/docs/**"), (SHA, "/src/**/*.go"),
                           (SHA, "/src/*\n  new-job:"), (SHA, "/${{ github.token }}")]:
            with self.assertRaises(ValueError):
                setup.stage(REPO, CFG, "CI", self.out, sha, paths)
            self.assertFalse(self.out.exists())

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
                setup.stage(repo, cfg, name, self.out, SHA, PATHS)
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
            "actions/secrets": [{"total_count": 2, "secrets": [{"name": "UNRELATED"}, {"name": "OPENAI_API_KEY"}]}],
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


class ActionKeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name) / "openai-key.json"
        self.source = dict(github_owner_id=135, op_account="example-id",
                           op_reference="op://Test Vault/Automation/credential")
        self.profile.write_text(json.dumps(self.source))
        self.repo = dict(REPO, permissions={"admin": True})
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(patch.object(setup, "KEY_SOURCE", self.profile))
        self.identity = self.enterContext(patch.object(setup, "identity", return_value=self.repo))
        self.present = self.enterContext(patch.object(setup, "key_present", return_value=False))
        self.run = self.enterContext(patch.object(subprocess, "run"))
        self.value = b"sk-" + b"x" * 40

    def test_ten_repos_one_read_then_noop(self):
        targets = [f"maintainer/project-{i}" for i in range(10)]
        self.identity.side_effect = lambda name: dict(self.repo, full_name=name, id=targets.index(name) + 1)
        written = []
        self.present.side_effect = lambda name: name in written

        def cli(args, **kwargs):
            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn(self.value.decode(), str(args))
            self.assertNotIn(self.value.decode(), str(kwargs["env"]))
            if args[0] == "op":
                self.assertEqual(args, ["op", "read", self.source["op_reference"],
                                        "--account", self.source["op_account"], "--no-newline"])
                self.assertNotIn("OP_SERVICE_ACCOUNT_TOKEN", kwargs["env"])
                self.assertIs(kwargs["stdout"], subprocess.PIPE)
                return subprocess.CompletedProcess(args, 0, self.value)
            self.assertEqual(args[:-1], ["gh", "secret", "set", "OPENAI_API_KEY", "--app", "actions", "--repo"])
            self.assertEqual(args[-1], "github.com/" + targets[len(written)])
            self.assertEqual(kwargs["input"], self.value)
            self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
            self.assertNotIn("GH_DEBUG", kwargs["env"])
            written.append(args[-1].removeprefix("github.com/"))
            return subprocess.CompletedProcess(args, 0)

        self.run.side_effect = cli
        with patch.dict(os.environ, {"GH_DEBUG": "api", "OP_SERVICE_ACCOUNT_TOKEN": "other"}):
            setup.ensure_keys(targets + targets[:1])
        self.assertEqual(written, targets)
        self.profile.unlink()
        setup.ensure_keys(targets)
        self.assertEqual(self.run.call_count, 11)
        self.assertNotIn(self.value.decode(), self.output.getvalue())
        self.assertNotIn(self.source["op_reference"], self.output.getvalue())

    def test_dry_run_and_ineligible_batch_do_not_read_vault(self):
        setup.ensure_keys([NAME], dry_run=True)
        for invalid in (dict(self.repo, owner={"id": 24}), dict(self.repo, permissions={"admin": False})):
            self.identity.side_effect = [self.repo, invalid]
            with self.assertRaises(ValueError):
                setup.ensure_keys([NAME, "maintainer/second"])
        self.run.assert_not_called()

    def test_locked_or_empty_vault_never_writes(self):
        for status, value in [(1, self.value), (0, b""), (0, b"bad"), (0, self.value + b"\nextra")]:
            self.run.reset_mock()
            self.run.return_value = subprocess.CompletedProcess(["op"], status, value)
            with self.assertRaises(ValueError) as error:
                setup.ensure_keys([NAME])
            self.assertEqual(self.run.call_count, 1)
            self.assertNotIn(self.value.decode(), str(error.exception) + self.output.getvalue())

    def test_invalid_profile_never_reaches_the_cli(self):
        for change in ({"github_owner_id": "135"}, {"op_account": None}, {"op_reference": self.value.decode()}):
            self.profile.write_text(json.dumps(self.source | change))
            with self.assertRaises(ValueError) as error:
                setup.ensure_keys([NAME], dry_run=True)
            self.assertNotIn(self.value.decode(), str(error.exception))
        self.run.assert_not_called()

    def test_recheck_after_approval(self):
        self.run.return_value = subprocess.CompletedProcess(["op"], 0, self.value)
        self.present.side_effect = [False, True]
        setup.ensure_keys([NAME])
        self.assertEqual(self.run.call_count, 1)
        for change in ({"id": 8}, {"private": False}, {"permissions": {"admin": False}}):
            self.identity.side_effect = [self.repo, self.repo | change]
            self.present.side_effect = [False]
            with self.assertRaises(ValueError):
                setup.ensure_keys([NAME])
        self.assertTrue(all(call.args[0][0] == "op" for call in self.run.call_args_list))

    def test_failure_or_missing_readback_stops_without_retry(self):
        for status in (0, 1):
            self.run.reset_mock()
            self.run.side_effect = [subprocess.CompletedProcess(["op"], 0, self.value),
                                    subprocess.CompletedProcess(["gh"], status)]
            with self.assertRaises(ValueError):
                setup.ensure_keys([NAME])
            self.assertEqual(self.run.call_count, 2)


class SecretInventoryTests(unittest.TestCase):
    def test_all_pages_required(self):
        pages = [{"total_count": 2, "secrets": [{"name": name}]} for name in ("OTHER", "OPENAI_API_KEY")]
        with patch.object(setup, "get", return_value=pages) as get:
            self.assertTrue(setup.key_present(NAME))
            get.assert_called_once_with(f"repos/{NAME}/actions/secrets?per_page=100", pages=True)
        for incomplete in ([], pages[:1]):
            with patch.object(setup, "get", return_value=incomplete), self.assertRaises(ValueError):
                setup.key_present(NAME)
