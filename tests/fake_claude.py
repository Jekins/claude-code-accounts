#!/usr/bin/env python3
"""Stand-in for the claude CLI in ccm tests.

FAKE_LOG          file that gets one JSON line per interactive launch
FAKE_LIMIT        accounts whose session stops at a usage limit
FAKE_REJECT       accounts whose quota probe reports a rejected window
FAKE_LOGGED_OUT   accounts that are not signed in
FAKE_NO_TRANSCRIPT accounts whose limited session saved no transcript
FAKE_UTIL         account=share pairs: the 5h window use the quota probe reports
FAKE_OVERAGE      accounts whose quota probe reports paid extra usage in use

Background-session commands (daemon, stop, --bg) append to <FAKE_LOG>.bg; a fake daemon
keeps its pid and account in <FAKE_LOG>.daemon.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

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


BG_LOG = Path(os.environ.get("FAKE_LOG", "/dev/null") + ".bg")
DAEMON = Path(os.environ.get("FAKE_LOG", "/dev/null") + ".daemon")


def bg_log(**entry):
    with open(BG_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def running_daemon():
    try:
        state = json.loads(DAEMON.read_text())
        os.kill(state["pid"], 0)
        return state
    except (OSError, ValueError, KeyError):
        return None


if args[:1] == ["--help"]:
    print(HELP)
    sys.exit(0)

if args[:2] == ["daemon", "status"]:
    state = running_daemon()
    print(f"pid:     {state['pid']}" if state else "no daemon running")
    sys.exit(0)

if args[:2] == ["daemon", "stop"]:
    bg_log(cmd="daemon stop", args=args[2:])
    state = running_daemon()
    if state:
        os.kill(state["pid"], signal.SIGTERM)
    DAEMON.unlink(missing_ok=True)
    sys.exit(0)

if args[:2] == ["daemon", "run"]:
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    bg_log(cmd="daemon run", account=os.environ.get("CCM_DAEMON_ACCOUNT"), token=token,
           child_session="CLAUDE_CODE_CHILD_SESSION" in os.environ)
    DAEMON.write_text(json.dumps({"pid": os.getpid()}))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    time.sleep(120)
    sys.exit(0)

if args[:1] == ["stop"]:
    bg_log(cmd="stop", job=args[1])
    sys.exit(0)

if args[:1] == ["--bg"]:
    bg_log(cmd="bg", args=args[1:], cwd=os.getcwd(), daemon=(running_daemon() or {}).get("pid"))
    sys.exit(0)

if args[:1] == ["setup-token"]:
    print("Your OAuth token: sk-ant-oat01-... (printed here)")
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
    used = dict(p.split("=") for p in os.environ.get("FAKE_UTIL", "").split(",") if "=" in p)
    reset = int(time.time()) + 3600
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": status,
        "resetsAt": reset,
        "overageStatus": "allowed",
        "isUsingOverage": listed("FAKE_OVERAGE"),
        "unifiedWindows": {
            "five_hour": {"status": status, "resetsAt": reset,
                          "utilization": 1.0 if status == "rejected" else float(used.get(account, 0.25))},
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
