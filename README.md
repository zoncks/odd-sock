# Odd Sock

Claude Code builds and Codex reviews in one terminal. Claude can fix a finding or explain why it disagrees. You can steer the next round or let the pair continue automatically. Changes are left uncommitted for you to check.

## Setup

Use a terminal on macOS or Linux with Git, Python 3, Claude Code, and the Codex CLI on your PATH. Sign in to both CLIs with your own accounts.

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

## Models and effort

Use `--claude-model` and `--gpt-model` with model names available to your accounts. Use `--claude-effort` and `--gpt-effort` with levels supported by the chosen models and installed CLI versions. Omit a flag to use that CLI's default or saved session setting. Use `--new` to start fresh after switching accounts.

~~~sh
oddsock --doctor --claude-effort high --gpt-effort high
oddsock --new --claude-effort high --gpt-effort high
~~~

You can run the doctor from any directory. It checks both CLIs' reported sign-in status and displays requested settings without making a model request. A live session exercises model access and the requested effort. Codex uses its normal sign-in store and skips its user configuration when Odd Sock starts a session.

## Local state

Odd Sock keeps session IDs and transcripts in a `odd-sock` directory under the worktree's Git metadata. Use `git rev-parse --absolute-git-dir` to find it. The CLIs may keep their own histories. Reviews include changes to tracked files and untracked files Git would normally add, so keep local credentials and other private inputs in ignored paths. The reviewer runs in Codex's read-only sandbox, and Claude can edit your worktree and run permitted commands.
