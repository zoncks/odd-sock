# Odd Sock reference

Everything Odd Sock can do. To install it and get going, start with the [README](../README.md).

## Start a session

Run from a Git repo or worktree.

~~~sh
oddsock
oddsock "Fix the empty search state and run the relevant tests"
oddsock --auto "Fix the empty search state and run the relevant tests"
oddsock --watch --auto
~~~

In an interactive session, `/help` lists the commands. Try `/talk <topic>` to discuss a change, `/review` to review edits, or `/diff` to see the changes since the current task started. When a review requests changes and another round is available, press Enter to continue, type guidance, or enter `s` to stop. `--auto` continues without pausing. The default limit is three reviews per task. Watch mode starts from the current tree and reviews subsequent edits once they settle.

## Plan, build and verify

Use `/plan <task>` to ask Codex for steps and testable acceptance criteria. Read the plan before running `/build`. A plan stays in the worktree's session across restarts. If files change before the build, generate a new plan.

~~~text
/plan Keep search results available offline
/plan
/build
/status
/findings
/fix 1,3
~~~

The reviewer must give evidence for each criterion, even if Claude changes nothing. An unmet or unverified criterion blocks approval. `/fix 1,3` asks Claude to address only the selected findings and runs one review over the original scope. `/fix all` selects every finding. Check the saved review with `/findings` and the current task, transcript, checks and checkpoints with `/status`. Neither command contacts a model.

For ideas, `/suggest [area]` asks Claude for proposals and Codex to rank up to five. `/improve` lists ideas from the latest suggestion run or review. Use `/improve 2`, `/improve 1,3` or `/improve all` to start one build. Files must still match the snapshot that produced the list.

## Independent and incremental reviews

~~~sh
oddsock --plan "Keep search results available offline"
oddsock --independent --check "npm test" "Fix offline search"
oddsock --review
oddsock --base main --json
oddsock --pr 42
~~~

One-off plans and reviews require only Codex and Git, plus Claude Code if you use `--backup`. `--plan` saves the plan and exits. Run `oddsock` and use `/plan` to read it and `/build` to proceed.

One-off reviews use a fresh, ephemeral Codex thread. Add `--independent` to a build or interactive session for the same behaviour. Ordinary independent reviews omit Claude's notes. Follow-up reviews get the previous findings and both the incremental and full diffs to inspect. If Claude pushes back without changing files, the next round uses a fresh reviewer to weigh both sides against the code. It counts towards the round limit. If that review still requests changes, auto mode stops for your decision.

| Command | Scope |
|---|---|
| `--review` or `/review HEAD` | All working files compared with HEAD, including untracked files Git would add |
| `/review` | The current task, falling back to all uncommitted changes |
| `--base main` or `/review main` | Changes since the shared ancestor with local `main`, including working edits |
| `--pr 42` or `/pr 42` | A GitHub pull request checked out locally at its exact head commit |

PR review uses the signed-in GitHub CLI (`gh`) to read the PR commit IDs. It requires a clean worktree and local history for both branches. It leaves the checkout alone and never posts comments or submits a GitHub review.

Add `--json` to a one-off review to write a single report to stdout. Progress goes to stderr. Inspect `status`, `ok`, `reviewer`, `base`, `head`, `findings`, `improvements`, `checks` and session `usage`. A clean comparison yields `no_changes` and skips the model. Store reports outside the reviewed worktree to keep them out of subsequent diffs.

## Project checks and settings

Pass `--check` once per build or test command. Odd Sock runs the commands in order from the repository root before each review. `/check` runs them on demand. A failure or timeout blocks approval. A check that changes the snapshot stops the review. Keep generated files in ignored paths. Claude may run the same commands, exactly as written, while it works. Commands containing `*` are left out of that permission. Commands run directly with quoted arguments and no shell expansion. Each gets 300 seconds by default.

For reusable defaults, save a trusted JSON file and pass its path explicitly, for example `oddsock --config ~/.config/oddsock/search.json`.

~~~json
{
  "check": ["npm run build", "npm test"],
  "check_timeout": 180,
  "rounds": 3,
  "independent": true,
  "gpt_effort": "high"
}
~~~

You can also set `turns`, `settle`, `gpt_model`, `claude_model`, `claude_effort`, `backup`, `backup_model` and `backup_effort`. Command-line values override file defaults. Providing any `--check` replaces the entire configured list. Odd Sock never auto-loads a project's settings. Checks execute with your account's permissions, including during PR reviews. Use them only with trusted code. Models receive the commands, the outcomes and the last 3,000 bytes of output from a failed check, so keep secrets out of both. JSON reports and transcripts include that output too.

Use `/usage` to see the allowance left on both accounts, with reset times. `oddsock --usage` shows the same from any directory. Neither contacts a model. An interactive session also shows a one-line summary at the start and after anything that used a model. Claude's figures come from the text of Claude Code's own `/usage` command, and ChatGPT's come from the Codex app server. If either changes format or you use an API key, that account shows as unavailable.

`/usage` then lists session calls, elapsed model time, token counts and reported dollar cost per CLI. Missing costs show as unavailable. These are provider-reported estimates, not a bill. Claude Code reports a running total for a resumed session, so Odd Sock adds only what each turn cost. Cached tokens can be included in input totals. `/new`, switching branches and rewriting history clear the counters.

## Checkpoints and rollback

Odd Sock records a task checkpoint before a build or fix. In watch mode it saves the user's edits immediately before Claude starts fixing them. `/checkpoint` saves a separate manual checkpoint.

1. Use `/rollback` to preview the manual checkpoint if one exists, otherwise the task checkpoint. Use `/rollback task` to choose the task explicitly.
2. Read the list of files to add, change or remove. The restore covers the whole visible working tree, including new untracked files and your own edits since the checkpoint.
3. Use `/rollback confirm` to apply that preview. A changed snapshot cancels the restore. Use `/rollback undo` and then `/rollback confirm` to reverse the last restore.

Rollback uses a Git patch and leaves the staging area alone. It skips ignored files and rejects submodule changes and unresolved index conflicts. Checkpoints use Git tree objects and normal Git content filters. They are temporary. Starting fresh, switching branches or rewriting history clears checkpoint references, and Git maintenance may prune unreferenced objects. Keep separate backups of important work.

## Reviews and interrupted runs

Odd Sock checks the branch, HEAD commit and working files before accepting a review or asking Claude to apply fixes. If files change during a review, the result is discarded. Run `/review` again, or let watch mode review the newer edits once they settle. These checks do not lock the worktree. Wait for a running Claude command to finish before switching branches, or use a separate worktree.

New commits on the same branch keep the session, task, plan and checkpoints. Watch mode reviews committed edits too, including commits you pull. A commit during a review still discards that review, and watch mode tries again.

Switching branches, moving a detached HEAD or rewriting history (amend, rebase or reset) starts fresh sessions for both models and clears the previous task and suggestions. Watch mode starts watching the new checkout from its current state. The first run after upgrading from a version without branch information also starts fresh. Use `/new` to reset both sessions manually.

If Claude is refused permission for a command but still makes edits, the review goes ahead and the reviewer is told what was blocked. If it changes nothing, the run stops so you can allow the command.

### Display

A terminal session uses a short view: one progress line while a model works, the first lines of Claude's report, and the review's summary and findings. `/more` shows the last report and review in full. `/detail` switches to every command and message as it happens, and is remembered. Transcripts always hold the full messages. One-off scripts and piped output use the full view.

### Typing and pasting

Several pasted lines stay together as one message. Odd Sock shows how many there are and waits: press Enter to send, type to add more, or enter `c` to cancel. `exit`, `quit` and `help` work with or without the slash.

### When ChatGPT runs out

Before each build, Odd Sock checks ChatGPT's allowance, so you find out before Claude does any work. If it has run out, or runs out partway, you can press Enter to use a backup reviewer or enter `s` to stop. With `/auto` on, it switches without asking.

The backup is a new Claude session for every review, plan or answer. It cannot edit files, its commands run in a sandbox that cannot write to the project, and any request for more access is refused without asking you. It gets the task, the diff and the builder's note, but not the conversation. It is still Claude checking Claude, so its verdicts say "by the backup reviewer, not ChatGPT". ChatGPT returns when its allowance resets, and is told what the backup last said. Use `/review` then if you want its own view of the work.

The backup uses the same model and effort as Claude. `/model backup sonnet` and `/effort backup high` change that and are remembered. In scripts and `--json` mode, Odd Sock stops with exit code 1 unless you add `--backup`. JSON reports name the `reviewer`.

If Odd Sock cannot read the allowance, for example with an API key, it carries on and offers the backup only if ChatGPT reports that a limit was reached.

### Choices and questions

If you leave the choice of work open, such as "fix the easiest bug on the list", Claude proposes a pick first. ChatGPT checks the candidates and challenges it before anything is built. You can then press Enter to let Claude weigh that up, or type your decision. With `/auto` on it carries on without waiting. Odd Sock spots this from the wording of the task. Naming the work, such as "fix a bug in the login screen", skips it. Use `/pick <task>` to force it.

`/ask <question>` asks both models about their reasoning. `/ask claude <question>` and `/ask gpt <question>` ask one. Questions are read-only and also work at the prompt between reviews. The other model is given the question and the answer with its next message. The exception is an independent review, which deliberately starts without the conversation.

Words like "this" and "the above" mean the last thing you were shown, such as a plan, a review or a list of ideas. `/ask gpt` or `/ask claude` with no question asks what that model makes of it.

If a request changes no files, there is nothing to review. When you asked for both, as in "could you both check main for defects", ChatGPT then looks for itself and responds to Claude's answer.

### Permissions

Claude can edit files and run commands in Claude Code's sandbox without asking. The sandbox can write to the worktree and a temporary folder, but not to Git metadata, and has no network access unless you allow a host. That includes deleting files in the worktree. `/rollback task` restores tracked and untracked files, but not ignored ones. `gh`, `xcodebuild`, `xcrun` and `swift` run outside the sandbox, so only the common forms run without asking. On Linux, Claude Code's sandbox needs `bubblewrap` and `socat`. Without them, commands go through the normal permission requests. ChatGPT works in a read-only sandbox without network access. Both can read GitHub issues and pull requests with `gh`.

In a terminal session, either model can ask for something more while it works. Odd Sock shows the full command and waits:

~~~text
y      allow it once
a      always allow it in this project, when offered
Enter  refuse
~~~

To stop being asked, use `/permissions auto`. It is remembered, and `/permissions ask` turns it off. In auto mode, Claude Code's own safety checker approves or refuses what Claude wants to do, and you are only asked if it passes a request on. A checker can make mistakes, so use it on projects you could restore. ChatGPT does not ask in auto mode. It can still read GitHub and run anything you have always allowed it, and every other request to leave its read-only sandbox is refused. Auto mode only applies in a terminal session, never in scripts. It is separate from `/auto`, which skips the pause after each review.

For Claude, "always" shows the rules it would save, using Claude Code's own suggestions. For ChatGPT, it saves that exact command. A command you allow ChatGPT to run executes outside its sandbox. Claude's `git commit` and `git push` commands are always denied, and requests from ChatGPT to edit files are always refused.

Use `/allow` to list what is always allowed, `/allow claude make test` or `/allow gpt make *` to add something, and `/allow remove 1` to stop. Choices apply to every worktree of the project and are kept in `~/.config/odd-sock/permissions.json`, outside the repo. Read a command before allowing it, because it runs with your account's permissions.

Asking needs a terminal. In scripts and `--json` mode, Claude can still use its sandbox, and anything beyond it that is not already allowed is refused. Claude's saved rules apply there too, and `--allow "Bash(make *)"` adds one for a single run.

ChatGPT's requests come through the Codex app server, which reads your Codex configuration. Odd Sock switches off your configured MCP servers, plugins, apps, memories and hooks for these sessions, and sets the model and effort itself, so your Codex defaults for those are not used. If it cannot confirm that the sandbox is read-only and no MCP tools are loaded, it falls back to `codex exec`, where ChatGPT cannot ask. Approval rules already saved in `~/.codex/rules` still apply.

If Claude stops before changing any files, `/diff` and `/review` still refer to the previous task. If Claude leaves partial edits, they refer to the interrupted task. Odd Sock leaves your staging area intact.

For one-off tasks, the exit status tells you what happened.

| Exit code | Meaning |
|---|---|
| 0 | Approved, no changes with passing checks, or plan saved. |
| 1 | The run failed, stopped, ran out of rounds or the review became stale. |
| 2 | Invalid command-line arguments. |
| 3 | Claude was refused permission and changed nothing in that round. Edits from earlier rounds are kept. |

## Models and effort

Change either model or its effort during a session, including at the prompt between reviews:

~~~text
/model               show the current settings
/model gpt           pick from a numbered list
/effort claude high  set it directly
/effort gpt default  go back to the CLI default
~~~

Changes apply from the next message and are remembered for every project in `~/.config/odd-sock/settings.json`. Command-line flags and `--config` values override remembered choices. The ChatGPT list comes from your account through Codex. The Claude list holds the common aliases, and `/model claude` also accepts a full model name.

Use `--claude-model` and `--gpt-model` with model names available to your accounts. Use `--claude-effort` and `--gpt-effort` with levels supported by the chosen models and installed CLI versions. Omit a flag to use your remembered choice, or that CLI's default. Use `--new` to start fresh after switching accounts.

~~~sh
oddsock --doctor --claude-effort high --gpt-effort high
oddsock --new --claude-effort high --gpt-effort high
~~~

You can run the doctor from any directory. It checks both CLIs' reported sign-in status and displays requested settings without making a model request. A live session exercises model access and the requested effort.

## Local state

Odd Sock keeps session IDs and transcripts in an `odd-sock` directory under the worktree's Git metadata. Use `git rev-parse --absolute-git-dir` to find it. The CLIs may keep their own histories. Reviews include changes to tracked files and untracked files Git would normally add, so keep local credentials and other private inputs out of the repo. Ignoring a file only keeps it out of the diff. Both models can still open ignored files such as `.env`, and what they read goes to their providers. The reviewer runs in Codex's read-only sandbox, and Claude can edit your worktree and run permitted commands.
