# ccm — Claude Code on several accounts

When your Claude account is about to run out of usage, `ccm` moves Claude Code to your next account, before paid extra usage starts. The session carries on with its history. Background tasks (`claude --bg`) move too.

You need macOS or Linux and Claude Code signed in to your main account. Use only seats issued to you.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/Jekins/claude-code-accounts/main/install.sh | sh
```

A wizard installs `ccm` and connects your other accounts. For each one, the browser opens twice: sign in to **that** account both times. Then open a new terminal and restart any open Claude Code windows.

## Update

```sh
ccm update
```

## Use

```sh
ccm              # instead of claude, with any of its flags: only these sessions switch
ccm agents       # the agents view: a task that switches keeps its place, Enter opens it again
claude --bg "…"  # background tasks as usual: they switch on their own
ccm status       # your accounts and their 5h/7d usage
```

> [!NOTE]
> **Thrown back to the session list?** When a background task switches accounts, Claude Code restarts it, so the agents view goes back to the list and says "That session was stopped". Nothing is lost: the task already carries on, on the next account, and the cursor is on it. Press **Enter** to open it again.
>
> This holds for tasks started in the agents view that `ccm` opened. A task started anywhere else switches once as a new row in the list.

Inside Claude Code, `/ccm` shows every account's usage and the date and time its 5h and 7d windows reset, and `[ switch ]` moves the session to another account.

`ccm help` lists every command.

## Change accounts

```sh
ccm login 2      # sign account 2 in again, also as another Claude account: it gets a new token
ccm login main   # sign your main account in again
ccm remove 2     # sign out of account 2 and delete it
ccm add 5        # add an account named 5 and sign in to it
```

`ccm status` and `/ccm` warn when two accounts are signed in as the same Claude account: sign the wrong one in again.

## Uninstall

```sh
ccm remove 2               # for each extra account (ccm status lists them): sign out, delete its folder and token
ccm uninstall              # remove ccm, its hooks and /ccm
rm -rf ~/.claude-accounts  # what is left: logs and state
```

Your main account stays as it was. Setup turned off "Continue automatically at usage limit": turn it back on in `/config` if you want it.
