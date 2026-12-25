"""Exercise the actual launcher in disposable Git repositories, without model access."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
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
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   XDG_CONFIG_HOME=str(Path(tmp.name).resolve() / ".git" / "config-home"))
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
        self.assertEqual(Pair(self.args).state["task"], "next")
        self.git("commit", "-qm", "rewritten", "--allow-empty", "--amend")
        self.assertIsNone(Pair(self.args).state["base"])

    def test_commit_keeps_session_plan_and_checkpoints(self):
        self.edit()
        tree = self.p.snapshot()
        self.p.state.update(claude="C", gpt="G", base=self.p.head_tree(), task="task",
                            plan=dict(task="t", steps=["s"], criteria=["c"], head=tree))
        self.p.checkpoint("task", tree)
        self.git("commit", "-qam", "approved work")
        self.p.command("/review")
        self.p.gpt.assert_called_once()
        self.assertEqual((self.p.state["claude"], self.p.state["gpt"]), ("C", "G"))
        self.assertEqual(self.p.state["checkpoints"], {"task": tree})
        self.p.command("/plan")
        self.assertIn("Use /build", self.out.getvalue())

    def test_moving_a_detached_head_starts_fresh(self):
        self.git("commit", "-qm", "second", "--allow-empty")
        self.git("checkout", "-q", "HEAD~1")
        self.p.sync_checkout()
        self.p.state.update(task="old")
        self.git("checkout", "-q", "main")
        self.git("checkout", "-q", "--detach")
        self.assertTrue(self.p.sync_checkout())
        self.assertIsNone(self.p.state["task"])

    def test_watch_reviews_edits_committed_before_they_settle(self):
        def commit():
            self.edit()
            self.git("commit", "-qam", "quick")

        self.watch([commit, None, None])
        self.p.gpt.assert_called_once()
        self.assertEqual(self.p.reviewed, self.p.head_tree())

    def test_watch_retries_when_a_commit_interrupts_a_review(self):
        def commit(*args, **kwargs):
            self.git("commit", "-qam", "during review")
            self.p.gpt.side_effect = None
            return verdict()

        self.p.gpt.side_effect = commit
        self.watch([self.edit, None, None, None, None])
        self.assertEqual(self.p.gpt.call_count, 2)
        self.assertEqual(self.out.getvalue().count("✓ Approved"), 1)

    def test_effort_uses_the_option_every_codex_version_accepts(self):
        self.p.gpt = Pair.gpt.__get__(self.p)
        self.args.codex_bin, self.args.gpt_model = "fake-codex", None
        self.args.gpt_effort = "high"

        def respond(cmd, prompt, on):
            self.assertNotIn("--effort", cmd)
            self.assertEqual(cmd[cmd.index("-c") + 1], 'model_reasoning_effort="high"')
            on(dict(type="item.completed", item=dict(type="agent_message", text="ok")))
            return 0, ""

        self.p.stream.side_effect = respond
        self.p.gpt("hello")

    def test_denied_command_is_reported_to_the_reviewer(self):
        def respond(cmd, prompt, on):
            self.edit()
            on(dict(type="result", result="done",
                    permission_denials=[dict(tool_name="Bash",
                                             tool_input=dict(command="pytest -q"))]))
            return 0, ""

        self.p.stream.side_effect = respond
        self.assertTrue(self.p.build("task"))
        self.assertIn("pytest -q", self.p.gpt.call_args[0][0])
        self.p.command("/review")
        self.assertNotIn("pytest -q", self.p.gpt.call_args[0][0])

    def test_denied_fix_that_changes_nothing_is_not_a_dispute(self):
        self.edit()
        self.p.gpt.return_value = verdict(blocked=True)

        def respond(cmd, prompt, on):
            on(dict(type="result", result="blocked", permission_denials=[dict(tool_name="Edit")]))
            return 0, ""

        self.p.stream.side_effect = respond
        with self.assertRaises(module["Blocked"]):
            self.p.iterate(self.p.head_tree(), self.p.snapshot(), "task", "note")
        self.p.gpt.assert_called_once()

    def test_claude_may_run_checks_and_sees_why_they_failed(self):
        self.args.check_timeout = 5
        self.args.check = ["sh -c 'echo useful clue; exit 1'", "ls *"]
        seen = []

        def respond(cmd, prompt, on):
            seen.append((cmd, prompt))
            self.file.write_text("fix %d" % len(seen))
            on(dict(type="result", result="fixed"))
            return 0, ""

        self.p.stream.side_effect = respond
        self.p.rounds = 2
        self.assertFalse(self.p.build("task"))
        self.assertIn("Bash(%s)" % self.args.check[0], seen[0][0])
        self.assertNotIn("Bash(ls *)", seen[0][0])
        self.assertNotIn("useful clue\n", seen[0][1])
        self.assertIn("(exit 1):\nuseful clue", seen[1][1])
        self.p.command("/fix 1")
        self.assertIn("(exit 1):\nuseful clue", seen[2][1])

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
if sys.argv[1] == "app-server":
    sys.exit(1)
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
        for mode, status in (("noop", 0), ("blocked", 3), ("partial", 0), ("error", 1),
                             ("edit", 0), ("stale", 1)):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, str(SCRIPT), "--claude-bin", str(cli),
                                         "--codex-bin", str(cli), "--auto", mode],
                                        capture_output=True, text=True, timeout=20,
                                        env=dict(os.environ, FAKE_MODE=mode))
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertEqual("✓ Approved" in result.stdout, mode in ("edit", "partial"))
                self.assertNotIn("Traceback", result.stderr)


    def test_independent_review_and_usage(self):
        self.p.gpt = Pair.gpt.__get__(self.p)
        self.p.state["gpt"] = "previous-thread"
        self.args.independent = True
        self.args.codex_bin = "fake-codex"
        self.args.gpt_model = self.args.gpt_effort = None
        self.edit()

        def respond(cmd, prompt, on):
            if cmd[0] == "fake-claude":
                on(dict(type="result", result="builder claim", total_cost_usd=0.03,
                        usage=dict(input_tokens=3, output_tokens=4)))
            else:
                self.assertIn("--ephemeral", cmd)
                self.assertNotIn("resume", cmd)
                self.assertNotIn("builder claim", prompt)
                on(dict(type="thread.started", thread_id="isolated"))
                on(dict(type="item.completed", item=dict(type="agent_message", text=verdict())))
                on(dict(type="turn.completed", usage=dict(input_tokens=40, cached_input_tokens=10)))
            return 0, ""

        self.p.stream.side_effect = respond
        note = self.p.claude("task")
        self.p.review(self.p.head_tree(), self.p.current_tree(), "task", note)
        saved = Pair(self.args)
        self.assertEqual(saved.state["gpt"], "previous-thread")
        self.assertEqual(saved.state["usage"]["Claude"]["usd"], 0.03)
        self.assertEqual(saved.state["usage"]["Codex"]["input_tokens"], 40)
        saved.command("/usage")
        self.assertIn("cost unavailable", self.out.getvalue())
        self.assertIn("10 cached input", self.out.getvalue())

    def test_failed_and_timed_out_checks_override_approval(self):
        self.args.check_timeout = 1
        self.args.check = ["true", "false", "sleep 10"]
        self.edit()
        report = self.p.review_changes()
        self.assertFalse(report["ok"])
        self.assertEqual(report["verdict"], "changes_requested")
        self.assertEqual([c["status"] for c in report["checks"]], ["exit 0", "exit 1", "timed out"])
        self.assertEqual(len(report["findings"]), 2)

    def test_check_that_edits_files_invalidates_review(self):
        self.args.check_timeout = 5
        self.args.check = ["touch extra"]
        self.edit()
        with self.assertRaises(StaleReview):
            self.p.review_changes()
        self.p.gpt.assert_not_called()

    def test_dispute_is_arbitrated_once_then_stops(self):
        self.edit()
        self.p.claude = Mock(return_value="not reachable, see line 15")
        self.p.gpt.return_value = verdict(blocked=True)
        self.p.rounds = 10
        self.assertFalse(self.p.iterate(self.p.head_tree(), self.p.snapshot(), "task", "note"))
        self.p.claude.assert_called_once()
        self.assertEqual(self.p.gpt.call_count, 2)
        prompt = self.p.gpt.call_args[0][0]
        self.assertTrue(self.p.gpt.call_args[1]["isolated"])
        self.assertIn("see line 15", prompt)
        self.assertIn("missing check", prompt)

    def test_incremental_review_and_selective_fix_after_restart(self):
        self.edit()
        r = json.loads(verdict(blocked=True))
        r["findings"].append(dict(r["findings"][0], problem="other problem"))
        self.p.gpt.return_value = json.dumps(r)
        report = self.p.review_changes()
        resumed = Pair(self.args)
        resumed.gpt = Mock(return_value=verdict())
        resumed.claude = Mock(side_effect=lambda *a, **kw: self.file.write_text("fixed") and "done")
        resumed.command("/status")
        resumed.command("/findings")
        resumed.gpt.assert_not_called()
        self.assertIn("other problem", self.out.getvalue())
        with self.assertRaises(module["PairError"]):
            resumed.command("/fix 1,4")
        resumed.claude.assert_not_called()
        resumed.command("/fix 2")
        msg = resumed.claude.call_args[0][0]
        self.assertIn("other problem", msg)
        self.assertNotIn("missing check", msg)
        prompt = resumed.gpt.call_args[0][0]
        self.assertIn("git diff %s %s" % (report["head"], resumed.snapshot()), prompt)
        self.assertIn("git diff %s %s" % (report["base"], resumed.snapshot()), prompt)
        self.assertIn("missing check", prompt)

    def test_stale_fixes_and_ideas_never_dispatch(self):
        self.p.gpt.return_value = verdict(blocked=True, ideas=["suggestion"])
        self.edit()
        self.p.review_changes()
        self.file.write_text("changed again")
        self.p.claude = Mock()
        for line in ["/fix all", "/improve 1"]:
            with self.assertRaises(StaleReview):
                self.p.command(line)
        self.p.claude.assert_not_called()

    def test_plan_requires_explicit_build_and_fresh_tree(self):
        self.p.gpt.return_value = json.dumps(dict(steps=["edit file"], criteria=["works offline"]))
        self.p.claude = Mock(side_effect=self.edit)
        self.p.command("/plan change something")
        self.p.claude.assert_not_called()
        self.p.gpt.return_value = json.dumps(dict(json.loads(verdict()), acceptance=[
            dict(status="met", evidence="offline test passed")]))
        self.p.command("/build")
        self.assertIn("works offline", self.p.claude.call_args[0][0])
        self.assertIn("works offline", self.p.gpt.call_args[0][0])
        with self.assertRaises(StaleReview):
            self.p.command("/build")
        self.p.claude.assert_called_once()

    def test_plan_no_op_still_requires_evidence_for_every_criterion(self):
        self.p.claude = Mock(return_value="already done")
        self.p.rounds = 1
        self.p.gpt.return_value = json.dumps(dict(json.loads(verdict()), acceptance=[
            dict(status="unverified", evidence="no offline test")]))
        self.assertFalse(self.p.build("task", criteria=["offline"]))
        self.assertIn("[unverified] offline", self.out.getvalue())
        self.p.gpt.return_value = json.dumps(dict(json.loads(verdict()), acceptance=[]))
        with self.assertRaises(module["PairError"]):
            self.p.command("/review")

    def test_suggest_persists_ranked_ideas_and_improve_selects(self):
        self.p.claude = Mock(return_value="proposals")
        self.p.gpt.return_value = json.dumps(dict(improvements=["one", "two", "three"]))
        self.p.command("/suggest parser")
        self.assertTrue(self.p.claude.call_args[1]["talk"])
        self.assertEqual(Pair(self.args).state["improvements"], ["one", "two", "three"])
        self.p.build = Mock()
        self.p.command("/improve 3,1,3")
        chosen = self.p.build.call_args[0][0]
        self.assertEqual(chosen.count("three"), 1)
        self.assertNotIn("two", chosen)
        self.assertIn("one", chosen)

    def test_checkpoint_restores_binary_untracked_and_preserves_index(self):
        self.file.write_text("staged")
        self.git("add", "file")
        self.edit()
        original = Path("old file")
        original.write_bytes(b"\x00binary")
        self.p.command("/checkpoint")
        original.unlink()
        self.file.write_text("later")
        extra = Path("created file")
        extra.write_bytes(b"\x00new")
        Path(".git/info").mkdir(exist_ok=True)
        Path(".git/info/exclude").write_text("ignored\n")
        Path("ignored").write_text("private")
        self.p.command("/rollback")
        self.assertTrue(extra.exists())
        self.p.command("/rollback confirm")
        self.assertFalse(extra.exists())
        self.assertEqual(original.read_bytes(), b"\x00binary")
        self.assertEqual(self.file.read_text(), "changed\n")
        self.assertEqual(self.git("show", ":file"), "staged")
        self.assertEqual(Path("ignored").read_text(), "private")
        self.p.command("/rollback undo")
        self.p.command("/rollback confirm")
        self.assertEqual(extra.read_bytes(), b"\x00new")
        self.assertEqual(self.file.read_text(), "later")

    def test_auto_checkpoint_refuses_unpreviewed_or_stale_rollback(self):
        self.p.claude = self.edit
        self.p.build("task")
        self.assertEqual(self.p.state["checkpoints"]["task"], self.p.head_tree())
        with self.assertRaises(module["PairError"]):
            self.p.command("/rollback confirm")
        self.p.command("/rollback")
        self.file.write_text("important user edit")
        with self.assertRaises(StaleReview):
            self.p.command("/rollback confirm")
        self.assertEqual(self.file.read_text(), "important user edit")

    def test_merge_base_and_pr_require_matching_checkout(self):
        original = self.p.head_tree()
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "feature")
        self.edit()
        self.git("commit", "-qam", "feature")
        self.p.sync_checkout()
        self.assertEqual(self.p.review_changes(ref="main")["base"], original)
        gh = Path(".git/gh")
        gh.write_text("#!/bin/sh\necho '{\"baseRefOid\":\"%s\",\"headRefOid\":\"%s\"}'\n"
                      % (base, self.git("rev-parse", "HEAD")))
        gh.chmod(0o755)
        with patch.dict(os.environ, PATH=str(gh.parent.resolve()) + ":" + os.environ["PATH"]):
            self.assertEqual(self.p.review_changes(pr="42")["base"], original)
            self.file.write_text("dirty")
            with self.assertRaises(module["PairError"]):
                self.p.review_changes(pr="42")
            self.edit()
            self.git("commit", "-qm", "later", "--allow-empty")
            self.p.sync_checkout()
            with self.assertRaises(module["PairError"]):
                self.p.review_changes(pr="42")

    def fake_accounts(self):
        cli = Path(".git/accounts").resolve()
        cli.write_text("""#!/usr/bin/env python3
import json, sys
if 'app-server' not in sys.argv:
    print(json.dumps(dict(result='Current session: 4% used \u00b7 4m of 5h \u00b7 resets 1:40pm (Europe/London)\\n'
                                 'Current week (all models): 95% used \u00b7 resets Dec 26 at 2am (Europe/London)')))
    sys.exit()
def efforts(*names):
    return [dict(reasoningEffort=n) for n in names]
for line in sys.stdin:
    ask = json.loads(line)
    if ask['method'] == 'initialize':
        result = {}
    elif ask['method'] == 'account/rateLimits/read':
        print(json.dumps(dict(method='some/notification')), flush=True)
        result = dict(rateLimits=dict(primary=dict(usedPercent=60, windowDurationMins=300, resetsAt=1800000000),
                                      secondary=None, credits=dict(hasCredits=True, balance='12.5')))
    elif ask['method'] == 'model/list':
        result = dict(data=[
            dict(model='big', isDefault=True, defaultReasoningEffort='low',
                 supportedReasoningEfforts=efforts('low', 'high', 'ultra')),
            dict(model='small', supportedReasoningEfforts=efforts('low', 'high'))])
    else:
        continue
    print(json.dumps(dict(id=ask['id'], result=result)), flush=True)
""", encoding="utf-8")
        cli.chmod(0o755)
        return str(cli)

    def test_usage_mode_shows_allowance_left_on_both_accounts(self):
        cli = self.fake_accounts()
        cmd = [sys.executable, str(SCRIPT), "--usage", "--claude-bin", cli, "--codex-bin"]
        result = subprocess.run(cmd + [cli], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("96% left", "5% left", "resets Dec 26 at 2am", "40% left", "credits: 12.50"):
            self.assertIn(text, result.stdout)
        false = shutil.which("false")
        result = subprocess.run(cmd + [false], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("96% left", result.stdout)
        self.assertIn("Allowance unavailable", result.stdout)

    def test_model_and_effort_changes_apply_now_and_are_remembered(self):
        self.args.codex_bin = self.fake_accounts()
        self.args.gpt_model = self.args.gpt_effort = None
        self.p.command("/effort")
        self.assertIn("model default (big) · effort default (low)", self.out.getvalue())
        self.p.command("/effort gpt ultra")
        self.p.command("/effort claude high")
        self.p.command("/model claude opus")
        with patch("builtins.input", return_value="2"):
            self.p.command("/model gpt")
        self.assertEqual(self.args.gpt_model, "small")
        self.assertIsNone(self.args.gpt_effort)  # small has no ultra
        for bad in ("/effort gpt ultra", "/effort claude silly", "/model gpt nope",
                    "/model claude --bad", "/model nobody x"):
            with self.subTest(bad=bad), self.assertRaises(module["PairError"]):
                self.p.command(bad)
        self.assertEqual(module["load_settings"](),
                         dict(claude_effort="high", claude_model="opus", gpt_model="small"))
        self.p.stream.side_effect = lambda cmd, prompt, on: (
            on(dict(type="result", result="ok")), (0, ""))[1]
        self.p.claude("task")
        cmd = self.p.stream.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        self.p.command("/effort claude default")
        self.assertNotIn("claude_effort", module["load_settings"]())

    def test_claude_asks_live_and_always_is_remembered_for_the_project(self):
        cli = Path(".git/live").resolve()
        cli.write_text("""#!/usr/bin/env python3
import json, sys
assert '--permission-prompt-tool' in sys.argv
json.loads(sys.stdin.readline())
rule = dict(type='addRules', behavior='allow', rules=[dict(toolName='Bash', ruleContent='make x')])
print(json.dumps(dict(type='control_request', request_id='r', request=dict(subtype='can_use_tool',
    tool_name='Bash', input=dict(command='make x', dangerouslyDisableSandbox=True), permission_suggestions=[rule]))), flush=True)
answer = json.loads(sys.stdin.readline())['response']
assert answer['request_id'] == 'r'
print(json.dumps(dict(type='result', result=json.dumps(answer['response']))), flush=True)
assert sys.stdin.read() == ''
""")
        cli.chmod(0o755)
        self.p.live, self.args.claude_bin = True, str(cli)
        for typed, behavior in (("", "deny"), ("y", "allow")):
            with patch("builtins.input", return_value=typed):
                self.assertEqual(json.loads(self.p.claude("go"))["behavior"], behavior)
            self.assertEqual(self.p.allowed("claude"), [])
        with patch("builtins.input", return_value="a"):
            self.assertIn("updatedPermissions", json.loads(self.p.claude("go")))
        self.assertEqual(Pair(self.args).allowed("claude"), ["Bash(make x)"])
        self.p.command("/allow remove 1")
        self.assertEqual(self.p.allowed("claude"), [])

    def fake_codex_server(self, tools="{}", sandbox="readOnly"):
        cli = Path(".git/server").resolve()
        cli.write_text("""#!/usr/bin/env python3
import json, sys
def say(**m):
    print(json.dumps(m), flush=True)
if 'exec' in sys.argv:
    say(type='item.completed', item=dict(type='agent_message', text='from exec'))
    sys.exit()
for line in sys.stdin:
    m = json.loads(line)
    if m.get('method') == 'initialized':
        continue
    if 'method' not in m:
        say(method='item/completed', params=dict(item=dict(type='agentMessage', text=json.dumps(m['result']))))
        say(method='thread/tokenUsage/updated', params=dict(tokenUsage=dict(last=dict(inputTokens=7, outputTokens=2))))
        say(method='turn/completed', params=dict(turn=dict(status='completed')))
        continue
    p = m.get('params') or {}
    if m['method'] == 'thread/start':
        assert p['config'] == {'mcp_servers.butler.enabled': False} and p['sandbox'] == 'read-only'
    say(id=m['id'], result={
        'config/read': dict(config=dict(mcp_servers=dict(butler={}))),
        'thread/start': dict(thread=dict(id='T'), sandbox=dict(type='SANDBOX', networkAccess=False)),
        'mcpServerStatus/list': dict(data=[dict(name='butler', tools=TOOLS)]),
    }.get(m['method'], {}))
    if m['method'] == 'turn/start':
        say(id=99, method='item/commandExecution/requestApproval',
            params=dict(command="/bin/zsh -lc 'make x'", reason='needs network'))
""".replace("TOOLS", tools).replace("SANDBOX", sandbox))
        cli.chmod(0o755)
        self.p.gpt = Pair.gpt.__get__(self.p)
        self.p.catalogue = [dict(model="sol", isDefault=True)]
        self.p.live, self.args.codex_bin = True, str(cli)
        self.args.gpt_model = self.args.gpt_effort = None

    def test_gpt_asks_live_and_always_skips_the_next_question(self):
        self.fake_codex_server()
        with patch("builtins.input", return_value=""):
            self.assertEqual(json.loads(self.p.gpt("go", isolated=True)), {"decision": "decline"})
        with patch("builtins.input", return_value="a"):
            self.assertEqual(json.loads(self.p.gpt("go", isolated=True)), {"decision": "accept"})
        with patch("builtins.input", side_effect=AssertionError("asked again")):
            self.assertEqual(json.loads(self.p.gpt("go", isolated=True)), {"decision": "accept"})
        self.assertEqual(self.p.state["usage"]["Codex"]["input_tokens"], 21)

    def test_gpt_never_runs_live_with_personal_tools_or_write_access(self):
        for options in (dict(tools="dict(nuki_unlock={})"), dict(sandbox="workspaceWrite")):
            with self.subTest(options=options):
                self.fake_codex_server(**options)
                self.p.stream = Pair.stream.__get__(self.p)
                self.assertEqual(self.p.gpt("go", isolated=True), "from exec")

    def test_gpt_falls_back_when_codex_works_differently(self):
        for old, new in (("if 'exec' in sys.argv:", "if 'app-server' in sys.argv:\n    sys.exit(2)\nif 'exec' in sys.argv:"),
                         ("    p = m.get('params') or {}\n", "    say(id=m['id'], error=dict(message='unknown'))\n    continue\n")):
            with self.subTest(new=new):
                self.fake_codex_server()
                cli = Path(self.args.codex_bin)
                self.assertIn(old, cli.read_text())
                cli.write_text(cli.read_text().replace(old, new))
                self.p.stream = Pair.stream.__get__(self.p)
                self.assertEqual(self.p.gpt("go", isolated=True), "from exec")

    def test_short_view_hides_commands_and_more_shows_everything(self):
        self.p.brief = True
        report = "\n".join("line %d" % n for n in range(1, 31))

        def respond(cmd, prompt, on):
            for n in range(3):
                on(dict(type="assistant", message=dict(content=[dict(
                    type="tool_use", name="Bash", input=dict(command="noisy %d" % n))])))
            on(dict(type="result", result=report))
            return 0, ""
        self.p.stream.side_effect = respond
        self.p.claude("task")
        shown = self.out.getvalue()
        self.assertNotIn("noisy 1\n", shown)  # only ever on the redrawn line
        self.assertIn("3 steps · 0m 00s\n", shown)
        self.assertIn("line 10\n… 20 more lines", shown)
        self.assertNotIn("line 11", shown)
        self.p.command("/more")
        self.assertIn("line 30", self.out.getvalue())
        self.p.gpt.return_value = json.dumps(dict(json.loads(verdict(True, ["idea"])), checked=["proof"]))
        self.edit()
        self.p.command("/review")
        shown = self.out.getvalue()
        self.assertIn("missing check", shown)
        self.assertIn("1 checked", shown)
        self.assertNotIn("proof", shown)
        self.p.command("/more")
        self.assertIn("proof", self.out.getvalue())
        self.p.command("/detail")
        self.assertFalse(self.p.brief)
        self.assertEqual(module["load_settings"]()["detail"], "full")

    def test_choice_is_challenged_before_anything_is_built(self):
        self.p.auto = False
        self.p.claude = Mock()
        self.p.claude.side_effect = lambda *a, **k: (
            "CHOICE\nIssue 1" if self.p.claude.call_count == 1 else self.edit())
        self.p.gpt.side_effect = ["DISAGREE: issue 2 is smaller", verdict()]
        with patch("builtins.input", return_value="use issue 2"):
            self.p.command("fix the easiest issue on the list")
        self.assertTrue(self.p.claude.call_args_list[0][1]["choosing"])
        self.assertIn("Issue 1", self.p.gpt.call_args_list[0][0][0])
        second = self.p.claude.call_args_list[1][0][0]
        self.assertIn("issue 2 is smaller", second)
        self.assertIn("outranks you both): use issue 2", second)
        self.assertIn("use issue 2", self.p.gpt.call_args_list[1][0][0])  # the reviewer is told
        self.assertIn("Task finished", self.out.getvalue())

    def test_stopping_at_the_choice_changes_nothing(self):
        self.p.auto = False
        self.p.claude = Mock(return_value="CHOICE\nIssue 1")
        self.p.gpt.return_value = "AGREE"
        with patch("builtins.input", return_value="s"):
            self.p.command("fix the easiest issue")
        self.assertEqual(self.p.claude.call_count, 1)
        self.assertIsNone(self.p.state["base"])

    def test_ask_is_read_only_and_shared_with_the_other_model_once(self):
        self.p.gpt = Pair.gpt.__get__(self.p)
        self.args.codex_bin, self.args.gpt_model, self.args.gpt_effort = "fake-codex", None, None
        seen = []

        def respond(cmd, prompt, on):
            seen.append((cmd, prompt))
            if cmd[0] == "fake-claude":
                on(dict(type="result", result="claude because"))
            else:
                on(dict(type="item.completed", item=dict(type="agent_message", text="gpt because")))
            return 0, ""
        self.p.stream.side_effect = respond
        self.p.command("/ask why that way?")
        settings = json.loads(seen[0][0][seen[0][0].index("--settings") + 1])
        self.assertIn(self.p.root, settings["sandbox"]["filesystem"]["denyWrite"])
        self.assertIn("Edit", settings["hooks"]["PreToolUse"][0]["matcher"])
        self.assertIn("The user asked Claude: why that way?", seen[1][1])
        self.assertIn("claude because", seen[1][1])
        self.p.command("/ask-claude and now?")
        self.assertIn("gpt because", seen[2][1])
        self.p.command("/ask claude again?")
        self.assertNotIn("gpt because", seen[3][1])
        self.p.gpt("fresh", isolated=True)
        self.assertNotIn("and now?", seen[4][1])
        self.p.command("/ask gpt you?")
        self.assertIn("and now?", seen[5][1])
        self.p.command("/ask gpt")
        self.assertIn("What do you make of this?", seen[6][1])
        with self.assertRaises(module["PairError"]):
            self.p.command("/ask")

    def test_builds_are_sandboxed_away_from_git_metadata(self):
        self.p.stream.side_effect = lambda cmd, prompt, on: (
            on(dict(type="result", result="ok")), (0, ""))[1]
        self.p.claude("task")
        cmd = self.p.stream.call_args[0][0]
        box = json.loads(cmd[cmd.index("--settings") + 1])["sandbox"]
        self.assertTrue(box["enabled"])
        self.assertIn(str(Path(".git").resolve()), box["filesystem"]["denyWrite"])

    def test_render_wraps_and_drops_markup(self):
        shown = module["render"]("## Title\n- **bold** and `code` " + "word " * 40 +
                                 "\n[issue](https://example.com/1)\x1b[2J\n```\nraw  text\n```")
        self.assertTrue(shown.startswith("Title\n• bold and code word"))
        self.assertTrue(all(len(line) <= 100 for line in shown.split("\n")))
        self.assertIn("\n  word", shown)  # wrapped bullets line up
        self.assertIn("raw  text", shown)
        for gone in ("**", "`", "https://", "\x1b"):
            self.assertNotIn(gone, shown)

    def test_auto_permissions_never_widen_the_reviewer(self):
        self.p.command("/permissions auto")
        self.assertEqual(module["load_settings"]()["permissions"], "auto")
        self.assertFalse(Pair(self.args).auto_allow)  # not without a terminal
        self.p.ask = Mock(side_effect=AssertionError("asked"))

        def gpt(command):
            return self.p.answer_gpt("item/commandExecution/requestApproval",
                                     dict(command=command))["decision"]
        self.assertEqual(gpt("git push --force"), "decline")
        self.assertEqual(gpt("gh issue view 1"), "accept")
        self.p.ask = Mock(return_value="no")
        self.p.answer_claude(dict(tool_name="Bash", input=dict(command="cat $X")))
        self.p.ask.assert_called_once()  # Claude Code's checker was unsure, so the user decides
        self.p.stream.side_effect = lambda cmd, prompt, on: (
            on(dict(type="result", result="ok")), (0, ""))[1]
        self.p.claude("task")
        cmd = self.p.stream.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "auto")
        self.assertIn("Bash(git push *)", cmd[cmd.index("--disallowedTools"):])
        self.p.command("/permissions ask")
        self.assertNotIn("permissions", module["load_settings"]())

    def test_choices_are_recognised(self):
        for task in ("Take the easiest defect in the example github list", "pick a bug and fix it",
                     "fix the most important open issue in the tracker",
                     "Fix the easiest CODE bug listed in BUGS.md", "fix the easiest issue",
                     "Review the defect backlog, then pick up the easiest defect and fix.",
                     "Do the next task on the list", "take a bug from our github issues and fix it",
                     "fix one of the open bugs", "fix any open issue", "choose what to work on"):
            self.assertTrue(module["leaves_a_choice"](task), task)
        for task in ("fix #43", "fix the easiest part of issue 43", "add a search box",
                     "fix the bug in calc.py", "rename the list view", "pick a nicer colour",
                     "Fix a bug in the login screen", "Add an undo feature from the edit menu",
                     "Add a new feature in settings to export data", "Fix a bug in the todo list",
                     "Fix one small problem in Reminders.swift", "Let users pick a task from the menu",
                     "There is a problem in the parser, fix it", "Fix a crash bug in the issues screen",
                     "Could you both review main. Check for any obvious defects in it"):
            self.assertFalse(module["leaves_a_choice"](task), task)

    def test_missing_linux_sandbox_means_asking(self):
        with patch.object(sys, "platform", "linux"), patch.object(shutil, "which", return_value=None):
            self.assertFalse(Pair.contained(dict(command="cat x")))

    @unittest.skipUnless(sys.platform == "darwin", "depends on the macOS sandbox")
    def test_only_sandboxed_commands_skip_the_question(self):
        asked = self.p.ask = Mock(return_value="no")
        reply = self.p.answer_claude(dict(tool_name="Bash", input=dict(command="for f in *; do cat $f; done")))
        asked.assert_not_called()
        guarded = reply["updatedInput"]["command"]
        self.assertTrue(guarded.endswith("\nfor f in *; do cat $f; done"))
        # Outside a sandbox the guard refuses to run the command.
        run = subprocess.run(["sh", "-c", guarded], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (126, ""))
        for given in (dict(command="cat x", dangerouslyDisableSandbox=True),
                      dict(command="cd ios; xcodebuild archive"), dict(command="x=1; gh issue close 1")):
            asked.reset_mock()
            self.p.answer_claude(dict(tool_name="Bash", input=given))
            asked.assert_called_once()
        asked.reset_mock()
        self.p.answer_claude(dict(tool_name="SandboxNetworkAccess", input=dict(host="example.com")))
        self.assertEqual(asked.call_args[0][1], "connect to example.com")

    def test_gpt_rules_do_not_stretch(self):
        matches = module["rule_matches"]
        self.assertTrue(matches("gh issue view *", "gh issue view 12"))
        for command in ("gh issue view 1; rm x", "gh issue view $(rm x)", "gh issue view 1 | sh",
                        "gh issue viewer", "gh issue close 1", "gh issue view 1\nrm x"):
            self.assertFalse(matches("gh issue view *", command), command)
        self.assertFalse(matches("make", "make install"))
        asks = self.p.ask = Mock(return_value="no")
        self.p.answer_gpt("item/commandExecution/requestApproval",
                          dict(command="gh issue list", cwd="/"))
        asks.assert_called_once()
        self.assertEqual(self.p.answer_gpt("item/fileChange/requestApproval", {}),
                         {"decision": "decline"})
        for bad in ("/allow gpt *", "/allow claude **", "/allow make x"):
            with self.assertRaises(module["PairError"]):
                self.p.command(bad)

    def test_cli_config_json_and_codex_only_review(self):
        cli = Path(".git/codex").resolve()
        cli.write_text("#!/bin/sh\necho '%s'\n" % json.dumps(
            dict(type="item.completed", item=dict(type="agent_message", text=verdict()))))
        cli.chmod(0o755)
        config = Path(".git/config.json")
        config.write_text(json.dumps(dict(check=["false"], rounds=2)))

        def run(*args):
            return subprocess.run([sys.executable, str(SCRIPT), "--codex-bin", str(cli),
                                   "--claude-bin", "absent-claude", "--review", "--json",
                                   "--config", str(config), *args],
                                  capture_output=True, text=True, timeout=20)

        result = run("--check", "true")
        self.assertEqual(json.loads(result.stdout)["status"], "no_changes")
        self.edit()
        result = run()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(json.loads(result.stdout)["ok"])
        result = run("--check", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])
        config.write_text(json.dumps(dict(auto=True)))
        self.assertEqual(run().returncode, 2)


    def test_rollback_refuses_to_replace_a_now_ignored_file(self):
        Path("local").write_text("old")
        self.p.command("/checkpoint")
        Path(".git/info").mkdir(exist_ok=True)
        Path(".git/info/exclude").write_text("local\n")
        Path("local").write_text("private")
        self.p.command("/rollback")
        with self.assertRaises(module["PairError"]):
            self.p.command("/rollback confirm")
        self.assertEqual(Path("local").read_text(), "private")

    def test_interactive_cli_plans_then_builds_with_checks(self):
        cli = Path(".git/paired").resolve()
        cli.write_text("""#!/usr/bin/env python3
import sys, json
from pathlib import Path
if 'app-server' in sys.argv or '/usage' in sys.argv:
    sys.exit(1)
prompt = sys.stdin.read()
if sys.argv[1] == 'exec':
    assert '--ephemeral' in sys.argv
    path = Path(sys.argv[sys.argv.index('--output-schema') + 1])
    required = json.loads(path.read_text())['required']
    if 'steps' in required:
        response = dict(steps=['change file'], criteria=['updated content'])
    else:
        assert 'updated content' in prompt and 'exit 0' in prompt and 'builder note' not in prompt
        response = dict(verdict='approve', summary='looks good', checked=[], findings=[],
                        improvements=[], acceptance=[dict(status='met', evidence='file content')])
    assert set(response) == set(required)
    print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text=json.dumps(response)))))
else:
    assert 'updated content' in prompt
    Path('file').write_text('edited')
    print(json.dumps(dict(type='result', result='builder note')))
""")
        cli.chmod(0o755)
        cmd = [sys.executable, str(SCRIPT), "--codex-bin", str(cli), "--claude-bin", str(cli)]
        plan = subprocess.run(cmd + ["--plan", "replace content"], text=True,
                              capture_output=True, timeout=20)
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertEqual(self.file.read_text(), "original\n")
        run = subprocess.run(cmd + ["--independent", "--check", "grep edited file"],
                             input="/build\n/status\n/usage\n/rollback task\n/rollback confirm\n/q\n",
                             text=True, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        for marker in ("✓ Approved", "[met] updated content", "cost unavailable", "Restored"):
            self.assertIn(marker, run.stdout)
        self.assertEqual(self.file.read_text(), "original\n")

    def test_noop_does_not_lose_previous_automatic_checkpoint(self):
        self.p.claude = self.edit
        self.p.build("first")
        self.p.claude = Mock(return_value="nothing to do")
        self.p.build("second")
        self.p.command("/rollback task")
        self.p.command("/rollback confirm")
        self.assertEqual(self.file.read_text(), "original\n")

    def paste(self, *typed):
        """Type into a real terminal, one burst per prompt, and return the messages read."""
        import pty
        import select
        script = ("import runpy, sys\nread = runpy.run_path(sys.argv[1])['read_message']\n"
                  "print('GOT', repr(read('ready> ')), flush=True)")
        pid, fd = pty.fork()
        if not pid:
            os.execv(sys.executable, [sys.executable, "-B", "-c", script, str(SCRIPT)])
        seen, typed, end = "", list(typed), time.time() + 20
        prompts = 0
        while time.time() < end and "GOT" not in seen[:seen.rfind("\n") + 1]:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    seen += os.read(fd, 65536).decode(errors="replace")
                except OSError:
                    break
            elif typed and seen.count("> ") > prompts:
                prompts = seen.count("> ")
                os.write(fd, typed.pop(0).encode())
        os.close(fd)
        os.waitpid(pid, 0)
        return seen[seen.rfind("GOT") + 4:].strip()

    def test_a_paste_stays_one_message_and_waits_for_enter(self):
        self.assertEqual(self.paste("one line\r"), "'one line'")
        for ending in ("", "\r"):
            self.assertEqual(self.paste("fix it\rkeep caf\u00e9\rnot this" + ending, "\r"),
                             "'fix it\\nkeep caf\u00e9\\nnot this'")
        self.assertEqual(self.paste("fix it\rlast", "and this\r"), "'fix it\\nlast\\nand this'")
        self.assertEqual(self.paste("an error\rmore of it", "c\r", "real task\r"), "'real task'")

    def test_plain_words_never_become_tasks(self):
        self.p.build = Mock(side_effect=AssertionError("built"))
        for word in ("exit", "quit", "Q", "/quit"):
            self.assertFalse(self.p.command(word))
        for word in ("help", "oddsock"):
            self.assertTrue(self.p.command(word))
        self.p.build = Mock()
        self.p.command("/pick a bug\nfrom here")
        self.assertEqual(self.p.build.call_args[0][0], "a bug\nfrom here")

    def test_both_are_asked_when_nothing_was_edited(self):
        self.p.claude = Mock(return_value="claude's view")
        self.p.gpt.return_value = "gpt's view"
        self.p.command("Explain how this works")
        self.p.gpt.assert_not_called()
        self.p.command("Could you both review main? Check for any obvious defects")
        self.assertIn("claude's view", self.p.gpt.call_args[0][0])
        self.assertIn("gpt's view", self.p.state["notes"]["claude"][0])
        self.assertIn("gpt's view", self.p.state["shown"]["text"])

    def test_questions_are_about_what_was_shown_last(self):
        self.p.claude, answer = Mock(return_value="because"), Pair.claude.__get__(self.p)
        self.edit()
        self.p.gpt.return_value = verdict(ideas=["an old idea"])
        self.p.command("/review")
        self.p.command("/ask claude and this?")
        self.assertIn("so what words", self.p.claude.call_args[0][0])
        self.assertNotIn("Background", self.p.claude.call_args[0][0])
        self.assertIn("review text", self.p.claude.call_args[0][0])
        self.p.gpt.return_value = json.dumps(dict(steps=["step one"], criteria=["done"]))
        self.p.command("/plan something else")
        with patch.dict(self.p.state, json.loads(json.dumps(self.p.state))):
            self.p.command("/ask claude what do you make of the above?")
            asked = self.p.claude.call_args[0][0]
            self.assertLess(asked.index("Background, an older review"), asked.index("step one"))
            self.assertTrue(asked.rstrip().endswith("Question: what do you make of the above?"))
            self.assertNotIn("A plan the user asked", str(self.p.state["notes"]["claude"]))
        self.p.stream.side_effect = lambda cmd, prompt, on: (
            on(dict(type="result", result="ok")), (0, ""))[1]
        answer("next")
        self.assertIn("step one", self.p.stream.call_args[0][1])
        answer("next")
        self.assertNotIn("step one", self.p.stream.call_args[0][1])
        self.assertIn("A plan the user asked", str(self.p.state["notes"]["gpt"]))
        self.p.build = Mock()
        self.p.command("/build")
        self.assertNotIn("A plan the user asked", str(self.p.state["notes"]["gpt"]))
        self.p.command("/new")
        self.assertEqual((self.p.latest, self.p.state.get("shown")), ({}, None))

    def test_questions_and_choices_keep_the_same_tools(self):
        # Removing a tool makes Claude reload, and charge for, the whole conversation.
        self.p.stream.side_effect = lambda cmd, prompt, on: (
            on(dict(type="result", result="ok")), (0, ""))[1]
        seen = []
        for options in ({}, dict(talk=True), dict(choosing=True)):
            self.p.claude("x", **options)
            cmd = self.p.stream.call_args[0][0]
            seen.append(cmd[cmd.index("--disallowedTools"):])
            self.assertNotIn("--tools", cmd)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[0], seen[2])

    def test_cost_counts_each_turn_once(self):
        def turn(cost, counted, session="s"):
            self.p.stream.side_effect = lambda cmd, prompt, on: (on(dict(
                type="result", result="ok", session_id=session, total_cost_usd=cost,
                usage=dict(input_tokens=10), modelUsage=dict(m=dict(inputTokens=counted)))),
                (0, ""))[1]
            self.p.claude("go")
            return round(self.p.state["usage"]["Claude"]["usd"], 2)
        self.assertEqual(turn(1.0, 10), 1.0)
        self.assertEqual(turn(1.5, 20), 1.5)  # a running total
        self.assertEqual(turn(2.0, 10), 3.5)  # this turn alone
        self.assertEqual(turn(0.5, 10, "new"), 4.0)
        del self.p.state["claude_cost"]  # saved by a version that counted too much
        self.p.save()
        self.assertNotIn("usd", Pair(self.args).state["usage"]["Claude"])

    def run_out(self, resets=4000000000):
        """ChatGPT with nothing left, and a Claude that builds, or reviews when given a schema."""
        cli = Path(".git/run-out").resolve()
        cli.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
def say(**m):
    print(json.dumps(m), flush=True)
with open('.git/calls', 'a') as f:
    f.write(' '.join(sys.argv[1:3]) + (' review' if '--json-schema' in sys.argv else '') + '\\n')
if 'app-server' in sys.argv:
    for line in sys.stdin:
        m = json.loads(line)
        if m['method'] == 'account/rateLimits/read':
            say(id=m['id'], result=dict(rateLimits=dict(secondary=dict(usedPercent=USED, resetsAt=RESETS))))
        elif 'id' in m:
            say(id=m['id'], result={})
elif 'exec' in sys.argv:
    sys.stdin.read()
    say(type='turn.failed', error=dict(message="You've hit your usage limit."))
elif '--json-schema' in sys.argv:
    assert 'You are standing in' not in sys.argv and '--no-session-persistence' in sys.argv
    assert '--resume' not in sys.argv and 'Edit' in sys.argv
    asked = json.loads(sys.stdin.readline())['message']['content']
    assert 'git diff' in asked
    for command in ('for f in *; do cat $f; done', 'gh pr merge 1'):
        say(type='control_request', request_id='r', request=dict(subtype='can_use_tool',
            tool_name='Bash', input=dict(command=command)))
        answer = json.loads(sys.stdin.readline())['response']['response']
        assert answer['behavior'] == ('deny' if 'merge' in command or not BOX else 'allow'), answer
    say(type='result', result='done', total_cost_usd=0.5, structured_output=dict(verdict='approve',
        summary='stand-in view', checked=[], findings=[], improvements=[]))
else:
    sys.stdin.read()
    Path('file').write_text('built')
    say(type='result', result='builder note')
""".replace("RESETS", str(resets)).replace("USED", "100").replace(
            "BOX", str(Pair.contained(dict(command="x")))), encoding="utf-8")
        cli.chmod(0o755)
        self.args.claude_bin = self.args.codex_bin = str(cli)
        self.args.gpt_model = self.args.gpt_effort = None
        self.p.stream, self.p.gpt = (getattr(Pair, n).__get__(self.p) for n in ("stream", "gpt"))
        return cli

    def test_script_stops_before_building_unless_a_backup_is_allowed(self):
        cli = str(self.run_out())
        cmd = [sys.executable, str(SCRIPT), "--codex-bin", cli, "--claude-bin", cli]
        result = subprocess.run(cmd + ["change it"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no allowance left until", result.stderr)
        self.assertIn("--backup", result.stderr)
        self.assertEqual(self.file.read_text(), "original\n")
        result = subprocess.run(cmd + ["--backup", "change it"], capture_output=True, text=True,
                                timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("✓ Approved · by the backup reviewer, not ChatGPT", result.stdout)
        self.assertIn("ChatGPT has not seen this", result.stdout)
        self.assertNotIn("exec", Path(".git/calls").read_text())
        result = subprocess.run(cmd + ["--backup", "--review", "--json"], capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(json.loads(result.stdout)["reviewer"], "The backup reviewer")

    def test_backup_is_offered_and_chatgpt_returns(self):
        self.run_out()
        self.p.live, self.p.auto = True, False
        with patch("builtins.input", return_value="s"), self.assertRaises(module["PairError"]):
            self.p.build("change it")
        self.assertEqual(self.file.read_text(), "original\n")
        self.edit()
        with patch("builtins.input", return_value="") as asked:  # it ran out during a review
            self.p.command("/review")
            self.p.command("/review")
        asked.assert_called_once()
        report = self.p.state["review"]
        self.assertEqual((report["reviewer"], report["ok"]), ("The backup reviewer", True))
        self.assertIn("stood in for you", self.p.state["notes"]["gpt"][0])
        self.assertEqual(self.p.state["usage"]["Backup reviewer"]["usd"], 1.0)
        self.p.command("/model backup sonnet")
        self.assertIn("model sonnet · effort same as Claude", self.out.getvalue())
        cli = Path(self.args.codex_bin)
        cli.write_text(cli.read_text().replace("usedPercent=100", "usedPercent=99"))
        self.p.check_reviewer()
        self.assertFalse(self.p.standing_in())


if __name__ == "__main__":
    unittest.main()
