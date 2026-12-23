# Odd Sock

Claude Code builds and Codex reviews in one terminal. Claude can fix a finding or explain why it disagrees. You can steer the next round or let the pair continue automatically. Changes are left uncommitted for you to check.

## Setup

Use a terminal on macOS or Linux with Git, Python 3, Claude Code on your PATH, and the Codex CLI. If `codex` is not on your PATH, Odd Sock uses the copy inside the ChatGPT Mac app. Sign in to both CLIs with your own accounts.

- Install Claude Code and run `claude auth login`. [Claude Code setup](https://code.claude.com/docs/en/setup)
- Install Codex and run `codex login`. [Codex CLI setup](https://learn.chatgpt.com/docs/cli)

Clone or download the repo, then run these commands from its directory.

~~~sh
mkdir -p ~/.local/bin
install -m 755 ./oddsock ~/.local/bin/oddsock
oddsock --doctor
~~~

Add `~/.local/bin` to your PATH if your shell cannot find `oddsock`. You can also run the script by its absolute path. Odd Sock uses the CLIs' existing sign-ins and leaves credential storage to them. Model usage counts against the account or API credentials each CLI uses.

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

One-off plans and reviews require only Codex and Git. `--plan` saves the plan and exits. Run `oddsock` and use `/plan` to read it and `/build` to proceed.

One-off reviews use a fresh, ephemeral Codex thread. Add `--independent` to a build or interactive session for the same behaviour. Ordinary independent reviews omit Claude's notes. Follow-up reviews get the previous findings and both the incremental and full diffs to inspect. If Claude pushes back without changing files, the next round uses a fresh reviewer to weigh both sides against the code. It counts towards the round limit. If that review still requests changes, auto mode stops for your decision.

| Command | Scope |
|---|---|
| `--review` or `/review HEAD` | All working files compared with HEAD, including untracked files Git would add |
| `/review` | The current task, falling back to all uncommitted changes |
| `--base main` or `/review main` | Changes since the shared ancestor with local `main`, including working edits |
| `--pr 42` or `/pr 42` | A GitHub pull request checked out locally at its exact head commit |

PR review uses the signed-in GitHub CLI (`gh`) to read the PR commit IDs. It requires a clean worktree and local history for both branches. It leaves the checkout alone and never posts comments or submits a GitHub review.

Add `--json` to a one-off review to write a single report to stdout. Progress goes to stderr. Inspect `status`, `ok`, `base`, `head`, `findings`, `improvements`, `checks` and session `usage`. A clean comparison yields `no_changes` and skips the model. Store reports outside the reviewed worktree to keep them out of subsequent diffs.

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

You can also set `turns`, `settle`, `gpt_model`, `claude_model` and `claude_effort`. Command-line values override file defaults. Providing any `--check` replaces the entire configured list. Odd Sock never auto-loads a project's settings. Checks execute with your account's permissions, including during PR reviews. Use them only with trusted code. Models receive the commands, the outcomes and the last 3,000 bytes of output from a failed check, so keep secrets out of both. JSON reports and transcripts include that output too.

Use `/usage` to see the allowance left on both accounts, with reset times. `oddsock --usage` shows the same from any directory. Neither contacts a model. An interactive session also shows a one-line summary at the start and after anything that used a model. Claude's figures come from the text of Claude Code's own `/usage` command, and ChatGPT's come from the Codex app server. If either changes format or you use an API key, that account shows as unavailable.

`/usage` then lists session calls, elapsed model time, token counts and reported dollar cost per CLI. Missing costs show as unavailable. These are provider-reported estimates, not a bill. Cached tokens can be included in input totals. `/new`, switching branches and rewriting history clear the counters.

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

You can run the doctor from any directory. It checks both CLIs' reported sign-in status and displays requested settings without making a model request. A live session exercises model access and the requested effort. Codex uses its normal sign-in store and skips its user configuration when Odd Sock starts a session.

## Local state

Odd Sock keeps session IDs and transcripts in an `odd-sock` directory under the worktree's Git metadata. Use `git rev-parse --absolute-git-dir` to find it. The CLIs may keep their own histories. Reviews include changes to tracked files and untracked files Git would normally add, so keep local credentials and other private inputs out of the repo. Ignoring a file only keeps it out of the diff. Both models can still open ignored files such as `.env`, and what they read goes to their providers. The reviewer runs in Codex's read-only sandbox, and Claude can edit your worktree and run permitted commands.

## Tests

Run the regression suite from the repository root. It uses Python's standard library, temporary Git repositories and simulated CLI responses. It makes no model requests.

~~~sh
python3 -B -m unittest discover -s tests -v
~~~
