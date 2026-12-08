#!/usr/bin/env python3
"""Stand-in for the claude CLI in ccm tests.

FAKE_LOG          file that gets one JSON line per interactive launch
FAKE_LIMIT        accounts whose session stops at a usage limit
FAKE_REJECT       accounts whose quota probe reports a rejected window
FAKE_LOGGED_OUT   accounts that are not signed in
FAKE_NO_TRANSCRIPT accounts whose limited session saved no transcript
FAKE_UTIL         account=share pairs: the 5h window use the quota probe reports
FAKE_OVERAGE      accounts whose quota probe reports paid extra usage in use
FAKE_SAME_EMAIL   accounts whose first `auth login` lands on main's email
FAKE_LOGIN_AS     account=seat pairs: `auth login` signs the account in as <seat>@example.com
FAKE_TOKEN_GARBLED accounts whose `setup-token` prints no token
FAKE_SWITCH       account=target pairs: the session runs `ccm switch target`, as /ccm's button does

`auth login` / `auth logout` keep their result in <FAKE_LOG>.auth.

Background-session commands (agents --json, stop, --bg) append to <FAKE_LOG>.bg; --bg logs the env
of the --settings file it got, read at dispatch as Claude Code reads it, or without one the env of
ccm's background settings file, which a session started with it reads again when it wakes.
FAKE_AGENTS        what `agents --json` prints: the running background sessions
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


def fake_token(name):
    return "sk-ant-oat01-" + ("x" + name) * 30


def bg_log(**entry):
    with open(BG_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


if args[:1] == ["--help"]:
    print(HELP)
    sys.exit(0)

if args[:1] == ["--version"]:
    print("2.1.335 (Claude Code)")
    sys.exit(0)

if args[:1] == ["agents"] and "--json" in args:
    bg_log(cmd="agents", t=time.time())
    print(os.environ.get("FAKE_AGENTS", "[]"))
    sys.exit(0)

if args[:1] == ["stop"]:
    bg_log(cmd="stop", job=args[1], t=time.time())
    print(f"stopped {args[1]}")
    sys.exit(0)

if args[:1] == ["--bg"]:
    flag = args[args.index("--settings") + 1] if "--settings" in args else None
    settings = Path(flag) if flag else Path(os.path.expanduser("~/.claude/ccm-background.json"))
    bg_log(cmd="bg", args=args[1:], cwd=os.getcwd(), t=time.time(),
           settings_env=json.loads(settings.read_text()).get("env") if settings.exists() else None,
           settings_mode=settings.stat().st_mode & 0o777 if settings.exists() else None)
    session = args[args.index("--resume") + 1] if "--resume" in args else "new00000"
    # Settings passed on the command line start a copy under a new id; without, the session wakes.
    print(f"backgrounded · {'c0py' + session[:4] if flag else session[:8]} · task")
    sys.exit(0)


AUTH = Path(os.environ.get("FAKE_LOG", "/dev/null") + ".auth")


def auth_state():
    try:
        return json.loads(AUTH.read_text())
    except (OSError, ValueError):
        return {"emails": {}, "logins": {}}


def seat():
    """The Claude account this config dir is signed in to: its email's name, the dir's name by default."""
    email = auth_state()["emails"].get(account)
    return email.split("@")[0] if email else account


if args[:1] == ["setup-token"]:
    if listed("FAKE_TOKEN_GARBLED"):
        print("Something went wrong")
        sys.exit(1)
    token = fake_token(seat())
    # Like Claude Code's screen: colored, wrapped to the window width, a blank line after.
    wrapped = "\n".join(token[i:i + 30] for i in range(0, len(token), 30))
    sys.stdout.write("\x1b[32m✔\x1b[39m Long-lived authentication token created\n\n"
                     "Your OAuth token (valid for 1 year):\n\x1b[33m" + wrapped + "\x1b[39m\n\n"
                     "\x1b[2mStore this token securely. You won't be able to see it again.\x1b[22m\n")
    sys.exit(0)



if args[:2] == ["auth", "status"]:
    emails = auth_state()["emails"]
    if account in emails:
        email = emails[account]
    else:
        email = None if listed("FAKE_LOGGED_OUT") else f"{account}@example.com"
    print(json.dumps({"loggedIn": email is not None, "email": email, "subscriptionType": "team"}))
    sys.exit(0)

if args[:2] in (["auth", "login"], ["auth", "logout"]):
    state = auth_state()
    if args[1] == "login":
        count = state["logins"].get(account, 0) + 1
        state["logins"][account] = count
        same = listed("FAKE_SAME_EMAIL") and count == 1
        login_as = dict(p.split("=") for p in os.environ.get("FAKE_LOGIN_AS", "").split(",") if "=" in p)
        state["emails"][account] = "main@example.com" if same else f"{login_as.get(account, account)}@example.com"
    else:
        state["emails"][account] = None
    AUTH.write_text(json.dumps(state))
    sys.exit(0)

if "-p" in args:
    given = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    if given and given != fake_token(seat()):
        print("Invalid API key", file=sys.stderr)
        sys.exit(1)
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

switch = dict(p.split("=") for p in os.environ.get("FAKE_SWITCH", "").split(",") if "=" in p)
if account in switch:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    saved = os.path.join(config_dir or os.path.expanduser("~/.claude"), "projects", "fake", f"sess-{account}.jsonl")
    os.makedirs(os.path.dirname(saved), exist_ok=True)
    open(saved, "a").close()
    # The plugin runs `ccm switch` as a child of the session's Claude Code.
    done = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "ccm"), "switch", switch[account]],
                          env=dict(os.environ, CLAUDE_CODE_SESSION_ID=f"sess-{account}"), capture_output=True, text=True)
    with open(os.environ["FAKE_LOG"] + ".switch", "a") as out:
        out.write(done.stderr)
    time.sleep(10)
    sys.exit(0)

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
