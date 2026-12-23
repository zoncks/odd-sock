"""Exercise the actual launcher in disposable Git repositories, without model access."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / "oddsock"
module = runpy.run_path(str(SCRIPT))
Pair = module["Pair"]
StaleReview = module["StaleReview"]


def verdict(blocked=False, ideas=()):
    findings = []
    if blocked:
        findings.append(dict(severity="blocker", file="file", line=1,
                             problem="missing check", trigger="empty", suggestion="add check"))
    return json.dumps(dict(verdict="changes_requested" if blocked else "approve",
                           summary="review text", checked=[], findings=findings,
                           improvements=ideas))


class SessionTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        environ = patch.dict(os.environ, env, clear=True)
        environ.start()
        self.addCleanup(environ.stop)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.git("init", "-q", "--template=")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "tester@example.invalid")
        self.file = Path("file")
        self.file.write_text("original\n")
        self.git("add", "file")
        self.git("commit", "-qm", "initial")
        self.args = SimpleNamespace(new=False, rounds=3, auto=True, settle=1,
                                    claude_bin="fake-claude", claude_model=None,
                                    claude_effort=None, allow=[])
        self.p = Pair(self.args)
        self.p.notify = Mock()
        self.p.stream = Mock(side_effect=AssertionError("unexpected model call"))
        self.p.gpt = Mock(return_value=verdict())

    def edit(self, *args, **kwargs):
        self.file.write_text("changed\n")
        return "edited"

    def watch(self, ticks):
        # Each poll advances by two seconds, enough to settle a batch.
        events = iter(ticks)

        def poll(*args):
            action = next(events, False)
            if action is False:
                return [sys.stdin], [], []
            if action:
                action()
            return [], [], []

        with patch("select.select", poll), patch("sys.stdin", io.StringIO("\n")), \
                patch("time.monotonic", side_effect=range(0, 100, 2)):
            self.p.watch()

    def test_watch_switch_during_review_never_dispatches_fix(self):
        def switch(*args, **kwargs):
            self.git("checkout", "-qb", "feature")
            return verdict(blocked=True)

        self.p.gpt.side_effect = switch
        self.watch([self.edit, None, None])
        self.p.gpt.assert_called_once()
        self.p.stream.assert_not_called()
        self.assertEqual(self.p.context["branch"], "feature")
        self.assertIsNone(self.p.state["base"])
        self.assertNotIn("approved", str(self.p.notify.call_args_list))

    def test_watch_retries_overlapping_edits(self):
        def overwrite(*args, **kwargs):
            self.file.write_text("newer\n")
            self.p.gpt.side_effect = None
            return verdict()

        self.p.gpt.side_effect = overwrite
        self.watch([self.edit, None, None, None])
        self.assertEqual(self.p.gpt.call_count, 2)
        self.assertEqual(self.out.getvalue().count("✓ Approved"), 1)
        self.assertEqual(self.p.reviewed, self.p.snapshot())
        self.assertEqual(self.p.state["base"], self.p.head_tree())

    def test_watch_runs_one_fix_and_reviews_the_result(self):
        def fix(cmd, prompt, on_event):
            self.assertIn("missing check", prompt)
            self.file.write_text("fixed")
            on_event(dict(type="result", result="fixed"))
            return 0, ""

        self.p.stream.side_effect = fix
        self.p.gpt.side_effect = [verdict(blocked=True), verdict()]
        self.watch([self.edit, None, None, None])
        self.p.stream.assert_called_once()
        self.assertEqual(self.p.gpt.call_count, 2)
        self.assertEqual(self.p.reviewed, self.p.snapshot())
        self.p.notify.assert_called_once_with("main: approved")

    def test_review_preserves_staged_content(self):
        self.file.write_text("staged")
        self.git("add", "file")
        self.edit()
        Path("extra").write_text("extra")
        self.p.command("/review")
        self.assertEqual(self.git("show", ":file"), "staged")
        self.assertEqual(self.git("show", self.p.reviewed + ":file"), "changed")
        self.assertEqual(self.git("show", self.p.reviewed + ":extra"), "extra")
        self.assertEqual(self.git("ls-files"), "file")

    def test_unborn_then_detached_head(self):
        self.git("checkout", "-q", "--orphan", "initial")
        initial = Pair(self.args)
        self.assertEqual(initial.context["branch"], "initial")
        self.assertNotEqual(initial.head_tree(), initial.current_tree())
        self.git("checkout", "-q", "--detach", "main")
        self.assertTrue(initial.sync_checkout())
        self.assertEqual(initial.context["commit"], self.git("rev-parse", "HEAD"))
        self.assertEqual(initial.head_tree(), initial.current_tree())

    def test_legacy_state_cannot_resume_an_unknown_checkout(self):
        Path(self.p.state_path).write_text(json.dumps(dict(base="old", task="task", gpt="id")))
        restored = Pair(self.args)
        self.assertIsNone(restored.state["base"])
        self.assertIsNone(restored.state["gpt"])

    def test_change_while_waiting_for_user_stops_fix(self):
        self.p.auto = False
        self.p.gpt.return_value = verdict(blocked=True)
        self.edit()
        with patch("builtins.input", side_effect=lambda _: self.file.write_text("late") and ""), \
                self.assertRaises(StaleReview):
            self.p.iterate(self.p.head_tree(), self.p.snapshot(), "task", "note")
        self.p.stream.assert_not_called()

    def test_new_commit_while_waiting_stops_fix_even_with_same_tree(self):
        self.p.auto = False
        self.p.gpt.return_value = verdict(blocked=True)
        self.edit()
        with patch("builtins.input", side_effect=lambda _: self.git("commit", "-qm", "new",
                                                                  "--allow-empty")), \
                self.assertRaises(StaleReview):
            self.p.iterate(self.p.head_tree(), self.p.snapshot(), "task", "note")
        self.p.stream.assert_not_called()

    def test_stale_one_off_never_approves_or_saves_ideas(self):
        self.p.claude = self.edit

        def newer(*args, **kwargs):
            Path("untracked").write_text("new")
            return verdict(ideas=["obsolete"])

        self.p.gpt.side_effect = newer
        with self.assertRaises(StaleReview):
            self.p.build("task")
        self.assertNotIn("✓ Approved", self.out.getvalue())
        self.assertIsNone(self.p.reviewed)
        self.assertFalse(self.p.state["improvements"])

    def test_saved_state_requires_same_branch_and_commit(self):
        self.p.state.update(claude="C", gpt="G", base=self.p.snapshot(), task="old")
        self.p.save()
        self.assertEqual(Pair(self.args).state, self.p.state)
        self.git("checkout", "-qb", "other")
        other = Pair(self.args)
        for key in ("claude", "gpt", "base", "task"):
            self.assertIsNone(other.state[key])
        other.state.update(base=other.snapshot(), task="next")
        other.save()
        self.git("commit", "-qm", "new", "--allow-empty")
        self.assertIsNone(Pair(self.args).state["base"])

    def test_clean_review_after_checkout_in_repl(self):
        self.p.state.update(base=self.p.snapshot(), task="old")
        self.git("checkout", "-qb", "other")
        self.edit()
        self.git("commit", "-qam", "other work")
        self.p.command("/review")
        self.p.gpt.assert_not_called()
        self.assertIn("Nothing has changed", self.out.getvalue())

    def test_failed_or_interrupted_task_restores_previous_baseline(self):
        base = self.p.snapshot()
        self.p.state.update(base=base, task="old")
        self.edit()
        for error in (module["PairError"]("offline"), KeyboardInterrupt(), OSError()):
            self.p.claude = Mock(side_effect=error)
            with self.assertRaises(type(error)):
                self.p.build("new")
            saved = Pair(self.args).state
            self.assertEqual((saved["base"], saved["task"]), (base, "old"))
        self.p.command("/review")
        self.p.gpt.assert_called_once()

    def test_partial_failure_preserves_new_baseline(self):
        self.edit()
        before = self.p.snapshot()

        def partial(*args, **kwargs):
            self.file.write_text("partial")
            raise module["PairError"]("offline")

        self.p.claude = partial
        with self.assertRaises(module["PairError"]):
            self.p.build("new")
        saved = Pair(self.args).state
        self.assertEqual((saved["base"], saved["task"]), (before, "new"))

    def test_new_clears_pending_review(self):
        self.edit()
        self.p.command("/review")
        self.p.command("/new")
        self.assertIsNone(self.p.reviewed)
        self.p.claude = Mock()
        self.p.command("/claude hello")
        self.assertEqual(self.p.claude.call_args[0], ("hello",))

    def test_empty_ideas_replace_old_ones_on_disk(self):
        self.edit()
        self.p.gpt.side_effect = [verdict(ideas=["idea"]), verdict()]
        self.p.command("/review")
        self.assertEqual(self.p.state["improvements"], ["idea"])
        self.p.command("/review")
        self.assertEqual(Pair(self.args).state["improvements"], [])

    def test_cli_exit_codes_and_real_streams(self):
        cli = Path(".git/fake-cli").resolve()
        cli.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
sys.stdin.read()
mode = os.environ["FAKE_MODE"]
if sys.argv[1] == "exec":
    if mode == "stale":
        Path("file").write_text("late")
    review = dict(summary="fine", verdict="approve", checked=[], findings=[], improvements=[])
    print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(review)))))
else:
    if mode == "error":
        sys.exit(1)
    if mode in ("edit", "stale", "partial"):
        Path("file").write_text(mode)
    denied = [dict(tool_name="Write")] if mode in ("blocked", "partial") else []
    print(json.dumps(dict(type="result", result=mode, permission_denials=denied)))
""")
        cli.chmod(0o755)
        for mode, status in (("noop", 0), ("blocked", 3), ("partial", 3), ("error", 1),
                             ("edit", 0), ("stale", 1)):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, str(SCRIPT), "--claude-bin", str(cli),
                                         "--codex-bin", str(cli), "--auto", mode],
                                        capture_output=True, text=True, timeout=20,
                                        env=dict(os.environ, FAKE_MODE=mode))
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertEqual("✓ Approved" in result.stdout, mode == "edit")
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
