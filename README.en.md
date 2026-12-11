# brief-desk

[繁體中文](README.md)

Say one sentence; an AI does the work; a **different** AI verifies it; nothing merges until you press the button. brief-desk reads your notes vault (Obsidian format) before every task and writes the outcome back, so it gets to know you over time.

```
sentence ──▶ brief from your vault ──▶ you confirm ──▶ isolated git branch, implement
   ▲                                                         │
   │                                               your checks (tests)
   │                                                         │
write back to vault ◀── you press "merge" (one-click revert) ◀── another AI reviews (retry with reasons, max 3)
```

> A personal project with no maintenance guarantee. It is a tool that **acts on your machine** — read the Safety section first.
> The user interface is in Traditional Chinese.

## Requirements

- macOS or Linux, Python 3.11+ (standard library only), git.
- At least one AI CLI that **you install and sign in to yourself**: Claude Code (`claude`) or Codex CLI (`codex`). Both is best: one implements, the other reviews.
- A notes vault (**required**): an Obsidian-format folder. `brief-desk init` creates one. Opening it in [Obsidian](https://obsidian.md) is recommended, but brief-desk only reads and writes the files; Obsidian does not need to be running.

## Quick start

```bash
git clone <this repo> && cd brief-desk
python3 -m venv ~/.brief-desk && ~/.brief-desk/bin/pip install .   # or pipx install . ; or python3 -m brief_desk
export PATH="$HOME/.brief-desk/bin:$PATH"
brief-desk init                      # config, vault at ~/brief-vault, demo project at ~/brief-demo
brief-desk doctor
brief-desk submit "add a subtract function to the calculator"
brief-desk list / approve <id> / revert <id>
brief-desk serve                     # local web UI (127.0.0.1 only) and optional Telegram bot
```

## What it enforces

- Implementer and reviewer must be different providers (config is rejected otherwise, unless you explicitly allow it).
- A task passes only if your checks pass, the reviewer returns valid JSON, and every acceptance criterion has evidence.
- Any change to the branch after review invalidates the review; merging is refused until re-reviewed.
- Per-task and per-day spending caps; the task stops and notifies you, never auto-continues.
- Merges require a human (projects marked `sensitive` can never auto-merge); a backup tag is created first and revert is one click.
- On restart, tasks that were running are marked interrupted and wait for you; nothing is blindly re-run.
- No vault, no start.

## Safety (please read)

1. **Telegram is a remote control.** It refuses to start without an `owner` ID or if the token file is not `chmod 600`, and only accepts private messages from the owner.
2. **Your notes are sent to the AI provider** you configure. Only `read_folders` are read; `.briefignore` excludes files; files that look like they contain keys or passwords are skipped and reported. This is a basic safeguard, not a guarantee — keep secrets out of the vault.
3. **Prompt injection.** The briefing step gets no tools; the reviewer is read-only; the implementer may only edit its branch and run your checks plus read-only git commands. **Fundamental limit:** your checks run project code that the agent can modify, so the agent can effectively run arbitrary code through them. For real isolation, run brief-desk and your projects in a container or VM without your credentials.
4. **Cost.** Caps are checked between AI calls, so a single call can overshoot (in our test a 0.05 USD cap stopped after a 0.18 USD call). Codex does not report cost; `estimated_usd_per_run` is used and marked as an estimate.
5. **"Passed review" is not a guarantee of correctness.** Look at the diff before merging.
6. **Web UI** listens on 127.0.0.1 only, with a random token in the URL and Host/Origin checks. Do not forward the port.
7. **Third parties** (Telegram, your voice-typing tool, AI providers) see what you send them, under their own privacy policies.
8. **Terms of service are your responsibility.** brief-desk never handles logins; it runs the CLIs you signed in to, like you typing in a terminal. Anthropic's [legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance) says subscription usage limits assume ordinary individual use and third parties may not route requests through users' subscription credentials — if you build a service for others, use an API key. We have not reviewed every provider's terms; check that your plan allows this kind of automation.

Report vulnerabilities privately — see [SECURITY.md](SECURITY.md).

## Known limitations

- One task, and one AI call, at a time (so concurrent requests cannot jointly overshoot the cap); new briefs wait while a task is running.
- If the server is killed hard (`kill -9`, power off), the AI call in flight may be under-recorded; trust your provider's billing.
- The cap is enforced within one brief-desk process; running `serve` and a CLI `submit` at the same time can jointly exceed the daily cap.
- Only the `claude` and `codex` CLIs are supported.
- The UI is in Traditional Chinese.
- Notes that are not UTF-8, symlinks, and files that look like they contain secrets are never sent (they are listed as skipped).
- Tasks interrupted by a restart or Ctrl-C wait for `brief-desk resume <id>`; nothing is re-run on its own.
- New files created by checks (caches, logs) are cleaned and never merged, but files the AI leaves while implementing are committed: keep a complete `.gitignore` (`doctor` warns when there is none).
- A task that passes review without changing any file ends as "no change"; there is nothing to merge.
- The leak scan guards against slips, not against someone determined: deliberately encrypted or rewritten text will get through. PDFs, Office files and archives cannot be scanned reliably, so they are refused outright.
- "Is this task still running" is decided by a lock file taken as soon as a task is queued and shared with the AI process; the OS releases it only when all of them have exited (even on a crash). Closing the terminal stops the running AI first (a server started with `nohup` is left alone). The server checks every minute and marks tasks whose processes are all gone as interrupted. Keep the state folder on a local disk.
- Cancelling a queued task (even while its branch is being prepared) means no AI is called and nothing is merged; stopping a queued task does nothing and costs nothing.
- Merges and reverts are refused if they would overwrite untracked files (including ignored `.env` and nested git repos) or local edits hidden with assume-unchanged / skip-worktree.

## Development

```bash
python3 -m unittest discover -s tests -t .
git config core.hooksPath .githooks   # leak scan on commit, commit message, and full history before push
```

## License

[MIT](LICENSE). Provided "as is", without warranty of any kind.
