# ccm — Claude Code on several accounts

Have more than one Claude account? `ccm` moves Claude Code to the next account when the current one runs out of usage. Work carries on from where it stopped, background tasks (`claude --bg`) included. The switch happens before paid extra usage: `ccm` never relies on it.

## Install

You will need:

- macOS or Linux.
- Claude Code installed and signed in to your main account.
- Your other Claude accounts: you will sign in to each of them in the browser.
- A couple of minutes per account.

Paste one command into a terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/install.sh | sh
```

A setup wizard then walks you through three steps, waiting for Enter before each step and before each browser window:

1. **Check:** finds Claude Code and checks that you are signed in to your main account.
2. **Install:** shows what will change, then installs `ccm`, its hooks and the `/ccm` command for Claude Code.
3. **Accounts:** asks how many accounts you have and connects the others one by one. For each, the browser opens twice: to sign in, and to create a token for background tasks. Both times sign in to **that** account. If the browser signs you in to your main account on its own, open the link from the Claude Code screen in a private window.

At the end the wizard shows which accounts are connected and briefly explains how to use them.

## Use

```sh
ccm              # run instead of claude, with any of its flags
claude --bg "…"  # start background tasks as usual; they switch accounts on their own
ccm status       # your accounts, their 5h/7d usage and which have run out
ccm update       # install the latest version of ccm
```

Inside Claude Code, type `/ccm` to see every account and its usage at that moment.

After installing, open a new terminal window and restart any Claude Code windows that are already open.

To connect more accounts, run the install command again. The wizard skips accounts that are already set up.

## Usage of every account inside Claude Code

Type `/ccm` in any Claude Code session, even while Claude is working: like `/usage`, it does not wait for the turn to end. A panel opens over the prompt, checks every account in a few seconds and shows each one's sign-in and 5h/7d usage, with `← this session` next to the account the session runs on. Esc closes it. Nothing of it goes into the conversation. In the fullscreen layout the panel docks beside the conversation, as wide as its content; `ctrl+x ←` and `ctrl+x →` widen and narrow it, and Claude Code then keeps that width for every plugin panel.

To move the session to another account, click `[ switch ]` next to it (or Tab to it and press Enter). `ccm` closes Claude Code and opens the same session on that account, with its history; the account it leaves is not marked as run out. While Claude is working, the first press only warns that the move stops the turn, and a second press within 10 seconds moves. This works in sessions started with `ccm`. In any other session the button reads `[ use next ]` and makes the account the one the next `ccm` starts on. As with any move, the first reply on the new account reads the whole context again.

`/ccm` is a small Claude Code plugin that `ccm` writes to `~/.claude/skills/ccm`. Claude Code loads it by itself, in every account. Restart Claude Code windows that were open during setup.

To see the usage all the time instead, at the bottom of every session:

```sh
ccm statusline on    # ccm statusline off puts your own status line back
```

```
ccm 5h·7d  ● main 52%·9%   2 78%·50%   3 ✗ 17:29   4 ?
```

`●` marks this session's account, with live numbers. The others show their last check. `✗ 17:29`: run out until 17:29. `?`: not checked yet. `–`: the window has reset since the last check.

## Update

```sh
ccm update
```

Once a day `ccm` looks for a new version in the background. When one is out, `ccm status` and `ccm` say so. Claude Code windows that are already open use the new version from their next tool call. Versions before 1.3.0 have no `ccm update`: run the install command once more instead.

## Remove

`ccm uninstall` (accounts stay; to remove an account, `ccm remove NAME`).

## Release a new version

Raise `VERSION` in `ccm` and push to `main`. Within a day, everyone's `ccm status` mentions the new version, and `ccm update` installs it. A push that keeps `VERSION` reaches only new installs.

---

The rest is detail for those curious how it works.

## How it works

- Each account has its own Claude Code folder (`CLAUDE_CONFIG_DIR`) and its own sign-in. Settings, plugins, `CLAUDE.md`, memory and session history are shared by all accounts: they are links to `~/.claude`.
- Two hooks are added to `~/.claude/settings.json`, both running `ccm hook`:
  - `PostToolUse` fires after every tool call. Every 2 minutes it asks the account in the background how much usage is left (a tiny request to Haiku). If the 5h or 7d window is 97% used, or the account is already on extra usage, `ccm` marks the account as used up. The next tool call on that account stops the turn, and the session moves.
  - `StopFailure` with the `rate_limit` matcher is the fallback: a reply was cut off at the limit after all.
- A session started with `ccm`: `ccm` closes Claude Code and runs `claude --resume <session> "Continue…"` under the next account.
- A background task: `ccm` restarts the background-task daemon on the next account (`claude daemon stop --keep-workers`, so other tasks are not interrupted). Then it runs `claude stop <id>` and `claude --bg --resume <session> "Continue…"`. The task keeps its id, history and launch options.
- An account that has run out is skipped until its window resets.
- If every account has run out, `ccm` waits for the earliest reset and carries on by itself. In a terminal, Ctrl+C stops the wait.

### Why background tasks need a token

Background tasks run on the daemon's sign-in, and the daemon has one sign-in: the main account. To start the daemon under another account, `ccm` gives it that account's long-lived token (`claude setup-token`, valid for a year) through `CLAUDE_CODE_OAUTH_TOKEN`. Claude Code does not pass this variable on to session hooks (verified). The main account needs no token: the daemon runs on its regular sign-in.

## Commands

| Command | What it does |
|---|---|
| `ccm [claude arguments]` | runs Claude Code with automatic switching |
| `ccm setup [N]` | step-by-step setup; the install command runs it too. N is the total number of accounts |
| `ccm login [NAME]` | signs in to accounts that are not signed in and creates missing tokens; with NAME, signs in to that account again |
| `ccm token NAME [--remove]` | creates the account's background-task token again, or deletes it |
| `ccm status [--quota]` | accounts, sign-ins, tokens, which have run out, where background tasks run, and 5h/7d usage from the last check; `--quota` checks every account now |
| `/ccm` (inside Claude Code) | a panel with every account and its usage, checked now, even while Claude works, and a button to move the session to another account; Esc closes it |
| `ccm switch NAME` | inside a session started with `ccm`: move it to this account now; elsewhere, the same as `ccm use NAME` |
| `ccm statusline on` / `off` | always show every account's usage at the bottom of Claude Code sessions / put your status line back |
| `ccm update` | install the latest version of `ccm` |
| `ccm use NAME` | the next run starts on this account |
| `ccm as NAME [arguments]` | `claude` under this account only, without switching |
| `ccm add NAME` / `ccm remove NAME` | add an account with a name of your choice / sign out of it and delete its folder and token |
| `ccm sync` | copy MCP servers and project settings from the main account to the others |
| `ccm uninstall` | remove the hooks, `/ccm`, the usage line and `ccm`; accounts and tokens stay |

Setup without questions (from a script, for example): `python3 ccm setup 4`, then `ccm login`.

`setup` copies `ccm` to `~/.local/bin` and adds that folder to `PATH`, installs the hooks and turns off "Continue automatically at usage limit": otherwise Claude Code waits for the limit to reset instead of switching. Before `settings.json` is changed, a copy is saved next to it as `settings.json.bak-ccm-<time>`.

`ccm` reads the background-task token from the `claude setup-token` screen by itself and checks it. If that fails, it asks you to paste the token (input is hidden).

## Settings

| Variable | What it sets |
|---|---|
| `CCM_SWITCH_AT` | at what percentage of the 5h or 7d window to switch (default 97) |
| `CCM_CHECK_SEC` | how often to check what an account has left, in seconds (default 120) |
| `CCM_RESUME_PROMPT` | the text a session continues with on the new account |
| `CCM_NO_WAIT=1` | don't wait for a reset when every account has run out |
| `CCM_COOLDOWN_MIN` | how many minutes to skip an account when its reset time is unknown (default 30) |
| `CCM_SHARE_EXTRA` | more files and folders from `~/.claude` to share |
| `CCM_HOME` | where accounts, tokens and state are kept (default `~/.claude-accounts`) |
| `CCM_BIN_DIR` | where `ccm` is installed (default `~/.local/bin`) |
| `CCM_URL` | where `ccm update` downloads `ccm` from (default: this repository's `main` branch) |
| `CCM_NO_UPDATE_CHECK=1` | don't look for a new version once a day |

The hooks read `CCM_SWITCH_AT` and `CCM_CHECK_SEC` from the session's environment. For background tasks, set them in the `env` section of `~/.claude/settings.json`.

## What is shared and what each account has of its own

Shared (links to `~/.claude`):
- `settings.json`, `CLAUDE.md`, `keybindings.json`;
- `commands`, `agents`, `skills`, `hooks`, `plugins`, `output-styles`;
- `projects` (session history and memory), `file-history`, `todos`, `plans`, `tasks`, `history.jsonl`.

Each account's own:
- sign-in (a macOS Keychain entry or `.credentials.json`);
- background-task token: the file `~/.claude-accounts/tokens/<name>`, mode 600, folder 700;
- `.claude.json`;
- caches.

Background tasks are shared by all accounts: one daemon of the main account, and `claude agents` lists them as usual.

Personal MCP servers are copied to a new account when it is created. If you add one later, run `ccm sync`. MCP servers with their own OAuth sign-in must be authorized in each account separately.

## Caveats

- **How it was tested.** Real Claude Code 2.1.335 ran against a local API stub. Three cases were tested:
  - a session started with `ccm` got a 429 and continued on the second account with its full history;
  - a background task got a 429; the daemon restarted on the second account, and the task continued under the same id;
  - an account was marked as used up; a background task stopped right after a tool call, without sending another request, and continued on the third account.

  **Not tested** on a real plan limit or with real `setup-token` tokens: that only shows when a limit actually runs out.
- **Between checks.** What is left is checked every `CCM_CHECK_SEC` seconds, so the 97% threshold leaves a margin. With very fast use, a window can reach 100% before the next check. Then, if extra usage is on, a few requests go to it. If it is off, the `StopFailure` fallback hook fires.
- **A turn without tools.** A session stops only at a tool-call boundary. A long command (a build, tests) finishes first.
- **Tasks on the old account.** Background tasks that were running while the daemon restarted stay on the previous account. They move at their next tool call.
- **The daemon restarted by itself.** The daemon shuts down when there are no background tasks. The next `claude --bg` starts it on the main account. If the main account has run out, the task moves at its first tool call. One request goes out before that.
- **Plain `claude` in a terminal** (not through `ccm`, not `--bg`) does not switch.
- **An empty session.** If the limit runs out on the very first message of a session started with `ccm`, Claude Code does not save it. `ccm` opens a new session on the next account, and the request has to be sent again. Background tasks save their first message and continue.
- **The first reply on a new account is slower and costlier than usual.** The prompt cache does not carry over between accounts, so Claude reads the whole context again.
- **Ctrl+Z works, with a catch.** `ccm` stops together with Claude Code, and `fg` brings both back.
- **Log.** Checks and background-task moves are written to `~/.claude-accounts/state/ccm.log`.
- **Rules.** Use only seats issued to you. Anthropic's terms forbid sharing a sign-in or token with other people. Before using several seats, agree on it with your team's Claude admin.

## Uninstall

```sh
ccm remove 2          # sign out of the account, delete its folder and token (for each account)
ccm uninstall         # remove the hooks, /ccm, ccm itself and the PATH line it added
```

Waiting at the usage limit is turned back on in `/config` → "Continue automatically at usage limit".

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests run `ccm` in a separate `HOME` with a fake `claude` (`tests/fake_claude.py`) and do not touch your settings.
