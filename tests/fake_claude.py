#!/usr/bin/env python3
"""Stand-in for the claude CLI in ccm tests.

FAKE_LOG          file that gets one JSON line per interactive launch
FAKE_LIMIT        accounts whose session stops at a usage limit
FAKE_REJECT       accounts whose quota probe reports a rejected window
FAKE_LOGGED_OUT   accounts that are not signed in
FAKE_NO_TRANSCRIPT accounts whose limited session saved no transcript
"""
import json
import os
import signal
import subprocess
import sys
import time

HELP = """Usage: claude [options] [command] [prompt]

Options:
  --add-dir <directories...>            More directories
  -c, --continue                        Continue the most recent conversation
  -d, --debug [filter]                  Debug mode
  --model <model>                       Model for the current session
  -p, --print                           Print response and exit
  --permission-mode <mode>              Permission mode
  -r, --resume [value]                  Resume a conversation
  --session-id <uuid>                   Use a specific session ID
  --settings <file-or-json>             Settings file
  --verbose                             Verbose
  -w, --worktree [name]                 Create a git worktree
  --allowedTools, --allowed-tools <tools...>
                                        Allowed tools
"""

args = sys.argv[1:]
config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
account = os.path.basename(config_dir) if config_dir else "main"


def listed(var):
    return account in os.environ.get(var, "").split(",")


if args[:1] == ["--help"]:
    print(HELP)
    sys.exit(0)

if args[:2] == ["auth", "status"]:
    print(json.dumps({
        "loggedIn": not listed("FAKE_LOGGED_OUT"),
        "email": f"{account}@example.com",
        "subscriptionType": "team",
    }))
    sys.exit(0)

if "-p" in args:
    status = "rejected" if listed("FAKE_REJECT") else "allowed"
    reset = int(time.time()) + 3600
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": status,
        "resetsAt": reset,
        "overageStatus": "rejected",
        "unifiedWindows": {
            "five_hour": {"status": status, "resetsAt": reset, "utilization": 1.0 if status == "rejected" else 0.25},
            "seven_day": {"status": "allowed", "resetsAt": reset + 86400, "utilization": 0.5},
        },
    }}))
    sys.exit(0)

with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"account": account, "args": args, "config_dir": config_dir}) + "\n")

if listed("FAKE_SUSPEND"):
    # Ctrl+Z in Claude Code stops only its own process.
    os.kill(os.getpid(), signal.SIGSTOP)

if not listed("FAKE_LIMIT"):
    sys.exit(0)

signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
base = config_dir or os.path.expanduser("~/.claude")
with open(os.path.join(base, "settings.json")) as f:
    settings = json.load(f)
transcript = os.path.join(base, "projects", "fake", f"sess-{account}.jsonl")
if not listed("FAKE_NO_TRANSCRIPT"):
    os.makedirs(os.path.dirname(transcript), exist_ok=True)
    open(transcript, "a").close()
payload = json.dumps({
    "session_id": f"sess-{account}",
    "transcript_path": transcript,
    "cwd": os.getcwd(),
    "hook_event_name": "StopFailure",
    "error": "rate_limit",
    "last_assistant_message": "You've hit your session limit",
})
for group in settings.get("hooks", {}).get("StopFailure", []):
    if group.get("matcher") in (None, "", "*", "rate_limit"):
        for hook in group["hooks"]:
            subprocess.run(["/bin/sh", "-c", hook["command"]], input=payload, text=True)
time.sleep(10)
sys.exit(0)
