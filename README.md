# Odd Sock

**Claude writes the code. ChatGPT reviews it. You referee.**

Odd Sock runs Claude Code and OpenAI's Codex together in one terminal. You give it a task, Claude builds it, and ChatGPT checks the result and pushes back. Claude then fixes the problems or argues its case. You can step in at any point, and nothing is committed until you do it yourself.

~~~text
oddsock> Fix the crash when the list is empty

● Claude
  12 steps · 0m 29s
mean() now returns None for an empty list instead of crashing.
… 24 more lines · /more

● ChatGPT
  5 steps · 0m 24s
✓ Approved
  The change prevents the crash and keeps the result the same for other lists.

✓ Task finished.
~~~

This is an unofficial personal project. It is not made or endorsed by Anthropic or OpenAI.

## What you need

- A Mac, or Linux. It is developed on macOS and has not been tried on Linux yet. Windows is not supported.
- Git and Python 3.9 or later. On a Mac, `xcode-select --install` provides both.
- [Claude Code](https://code.claude.com/docs/en/setup), signed in to your own Claude account.
- Codex, signed in to your own ChatGPT account. On a Mac, the ChatGPT app may already include it, and Odd Sock will find it there. Otherwise install the [Codex CLI](https://learn.chatgpt.com/docs/cli).
- Optional: the [GitHub CLI](https://cli.github.com), so both models can read your issues and pull requests.

Each task uses the allowance on **both** accounts, or your API credit if you signed in with a key. `/usage` shows what is left on a subscription.

## Getting started

**1. Sign in to both tools.** Skip any you already use.

~~~sh
claude auth login
codex login
~~~

If your Mac says `codex` is not found but you have the ChatGPT app, sign in to the app and carry on.

**2. Install Odd Sock.** It is a single file.

~~~sh
git clone https://github.com/zoncks/odd-sock.git
cd odd-sock
mkdir -p ~/.local/bin
install -m 755 ./oddsock ~/.local/bin/oddsock
~~~

**3. Check it works.** This does not use any allowance.

~~~sh
oddsock --doctor
~~~

If you see `command not found`, add the folder to your PATH and try again. This is for zsh, the Mac default. For bash, use `~/.bashrc`.

~~~sh
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
~~~

**4. Use it in a project.** Any Git repository will do. Commit your own work first, so it is easy to see and undo what changes.

~~~sh
cd ~/path/to/your/project
oddsock
~~~

Type a task in plain English. When it finishes, use `/diff` to see the changes, then commit them yourself if you are happy.

## Everyday commands

| Type | What happens |
|---|---|
| a task | Claude builds it and ChatGPT reviews it |
| `/plan <task>` then `/build` | Agree a plan and what counts as done before any code is written |
| `/pick <task>` | Claude proposes what to work on and ChatGPT challenges it first |
| `/ask <question>` | Ask both about their reasoning, or use `/ask claude` or `/ask gpt` |
| `/ask gpt` | On its own, get ChatGPT's view of whatever you were just shown |
| `/review` | Review changes you made yourself |
| `/diff` | See what changed |
| `/more` | Read the last report and review in full |
| `/rollback` | Preview going back to before the task |
| `/model` and `/effort` | See or change the model and effort for either one |
| `/usage` | See how much of each allowance is left |
| `/permissions auto` | Stop being asked to approve commands (read the next section first) |
| `/help` | Everything else |

Ctrl-C stops whoever is working. `exit` leaves. If you paste several lines, they stay together as one message and wait for you to press Enter.

## When ChatGPT runs out

Odd Sock checks before Claude starts. If your ChatGPT allowance has run out, it offers a **backup reviewer**: a fresh Claude session that can read but not edit, and starts without the builder's conversation. It shares Claude's blind spots, so it is a weaker check than ChatGPT, and its verdicts are always labelled. ChatGPT takes over again once its allowance resets. The backup uses your Claude allowance, and `/model backup` picks a different model for it.

## Staying safe

- **Claude can change and delete files in your project without asking.** `/rollback task` restores them, except files that Git ignores.
- **Commands run in a sandbox.** It cannot write outside the project and temporary folders, or use the internet, without permission. Some build tools and read-only GitHub commands run outside it.
- **It is told never to commit or push,** and its `git commit` and `git push` commands are blocked.
- **ChatGPT is read-only.** If it wants to run something outside its sandbox, you are asked first.
- **`/permissions auto` stops most questions.** Claude Code's own safety checker decides for Claude instead of you, and it can make mistakes. ChatGPT stays read-only. Turn it off with `/permissions ask`.
- **Both companies see your code.** The models can read any file in the project, including ignored ones such as `.env`. Keep passwords and keys out of the folder.
- **Only use it on code you trust.** Building a project runs that project's own scripts on your computer.

Odd Sock has no server and collects nothing. It uses the sign-ins you already have and never stores your passwords or keys. Transcripts stay inside your project's `.git` folder, and your settings are in `~/.config/odd-sock`.

## Updating and removing

To update, from the folder you cloned:

~~~sh
git pull
install -m 755 ./oddsock ~/.local/bin/oddsock
~~~

To remove it, delete `~/.local/bin/oddsock` and `~/.config/odd-sock`. Each project you used it in also has a `.git/odd-sock` folder of transcripts that you can delete.

## More

The [reference](docs/reference.md) covers watch mode, one-off and scripted use, reviewing pull requests, automatic checks, permissions and rollback in detail.

To run the tests, which use no allowance:

~~~sh
python3 -B -m unittest discover -s tests
~~~
