import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CCM = ROOT / "ccm"
FAKE = Path(__file__).resolve().parent / "fake_claude.py"


def load_module():
    loader = importlib.machinery.SourceFileLoader("ccm_module", str(CCM))
    spec = importlib.util.spec_from_loader("ccm_module", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


ccm = load_module()


class Sandbox:
    """A fake $HOME with a main Claude config and the fake claude CLI."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(os.path.realpath(self.tmp.name))
        self.bin = self.home / "bin"
        self.work = self.home / "work"
        self.log = self.home / "launches.jsonl"
        self.work.mkdir()
        main = self.home / ".claude"
        (main / "projects").mkdir(parents=True)
        (main / "CLAUDE.md").write_text("# shared\n")
        (main / "settings.json").write_text(json.dumps({
            "model": "opus",
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo other"}]}]},
        }))
        (self.home / ".claude.json").write_text(json.dumps({
            "oauthAccount": {"emailAddress": "main@example.com"},
            "userID": "secret-ish",
            "hasCompletedOnboarding": True,
            "mcpServers": {"tool": {"command": "tool-mcp"}},
            "projects": {str(self.work): {"hasTrustDialogAccepted": True, "lastCost": 1.5}},
        }))

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CCM_", "FAKE_")) and k != "CLAUDE_CONFIG_DIR"}
        env.update(
            HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            CCM_BIN_DIR=str(self.bin), CCM_CLAUDE_BIN=str(FAKE), CCM_KILL_DELAY="0.3",
            CCM_URL=CCM.as_uri(), CCM_NO_UPDATE_CHECK="1", FAKE_LOG=str(self.log),
        )
        env.update(extra)
        return env

    def ccm(self, *args, stdin=None, **extra):
        return subprocess.run(
            [sys.executable, str(CCM)] + list(args), env=self.env(**extra), cwd=str(self.work),
            capture_output=True, text=True, timeout=60,
            **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}),
        )

    def state(self):
        return self.home / ".claude-accounts" / "state"

    def bg_log(self):
        path = Path(str(self.log) + ".bg")
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def launches(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def settings(self):
        return json.loads((self.home / ".claude" / "settings.json").read_text())

    def account(self, name):
        return self.home / ".claude-accounts" / "accounts" / name

    def mark(self, name):
        path = self.home / ".claude-accounts" / "state" / "marks" / f"{name}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def close(self):
        self.tmp.cleanup()


def fake_token(name):
    return "sk-ant-oat01-" + ("x" + name) * 30


TOKEN2 = fake_token("2")
TOKEN3 = fake_token("3")


def wait_for(condition, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)

    def setup_accounts(self, total=3):
        result = self.box.ccm("setup", str(total))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def save_token(self, name):
        result = self.box.ccm("token", name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class SetupTest(SandboxTest):
    def test_creates_accounts_sharing_main_config(self):
        self.setup_accounts(3)
        main = self.box.home / ".claude"
        for name in ("2", "3"):
            profile = self.box.account(name)
            self.assertEqual(os.readlink(profile / "settings.json"), str(main / "settings.json"))
            self.assertEqual(os.readlink(profile / "projects"), str(main / "projects"))
            self.assertEqual(os.readlink(profile / "CLAUDE.md"), str(main / "CLAUDE.md"))
            cfg = json.loads((profile / ".claude.json").read_text())
            self.assertEqual(cfg["mcpServers"], {"tool": {"command": "tool-mcp"}})
            self.assertNotIn("oauthAccount", cfg)
            self.assertNotIn("userID", cfg)
            self.assertEqual(cfg["projects"], {str(self.box.work): {"hasTrustDialogAccepted": True}})
            self.assertFalse(os.path.lexists(profile / ".credentials.json"))
        self.assertTrue((self.box.bin / "ccm").is_file())

    def test_adds_hook_once_and_keeps_user_settings(self):
        self.setup_accounts(2)
        self.setup_accounts(2)
        settings = self.box.settings()
        self.assertEqual(settings["model"], "opus")
        self.assertFalse(settings["autoContinueAtUsageLimit"])
        self.assertEqual(settings["hooks"]["Stop"][0]["hooks"][0]["command"], "echo other")
        command = f"{self.box.bin / 'ccm'} hook"
        groups = settings["hooks"]["StopFailure"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "rate_limit")
        self.assertEqual(groups[0]["hooks"][0]["command"], command)
        groups = settings["hooks"]["PostToolUse"]
        self.assertEqual(len(groups), 1)
        self.assertNotIn("matcher", groups[0])
        self.assertEqual(groups[0]["hooks"][0]["command"], command)
        backups = list((self.box.home / ".claude").glob("settings.json.bak-ccm-*"))
        self.assertEqual(len(backups), 1)

    def test_uninstall_removes_only_its_hook(self):
        self.setup_accounts(2)
        result = self.box.ccm("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = self.box.settings()
        self.assertNotIn("StopFailure", settings["hooks"])
        self.assertNotIn("PostToolUse", settings["hooks"])
        self.assertEqual(settings["hooks"]["Stop"][0]["hooks"][0]["command"], "echo other")
        self.assertFalse((self.box.bin / "ccm").exists())
        self.assertTrue(self.box.account("2").is_dir())

    def test_installs_the_ccm_command_for_claude_code(self):
        self.setup_accounts(2)
        root = self.box.home / ".claude" / "skills" / "ccm"
        module = (root / "hooks" / "register.tsx").read_text()
        self.assertIn(json.dumps(str(self.box.bin / "ccm")), module)
        self.assertIn("'status', ...(quota ? ['--quota'] : []), '--here', '--json'", module)
        self.assertIn("[CCM, 'switch', name]", module)
        self.assertIn("closeOnEscape: true", module)
        # Full blocks on the 5h and 7d rows merge into one rectangle; line glyphs keep the bars apart.
        self.assertIn("━", module)
        self.assertNotIn("█", module)
        manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual((manifest["name"], manifest["types"]), ("ccm", "./types/index.d.ts"))
        self.assertIn("ccm: { view: Shaped<CcmView> }", (root / "types" / "index.d.ts").read_text())
        # Every account reaches it through the shared skills folder.
        self.assertTrue((self.box.account("2") / "skills" / "ccm" / "hooks" / "register.tsx").is_file())
        # A file an earlier version wrote goes on the next run.
        (root / "hooks" / "register.ts").write_text("old")
        self.setup_accounts(2)
        self.assertFalse((root / "hooks" / "register.ts").exists())
        self.assertEqual(self.box.ccm("uninstall").returncode, 0)
        self.assertFalse(root.exists())

    def test_leaves_a_skill_of_the_same_name_alone(self):
        root = self.box.home / ".claude" / "skills" / "ccm"
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text("mine")
        result = self.setup_accounts(2)
        self.assertIn("is not ccm's", result.stdout + result.stderr)
        self.assertEqual(os.listdir(root), ["SKILL.md"])
        self.box.ccm("uninstall")
        self.assertEqual(os.listdir(root), ["SKILL.md"])

    def test_refuses_broken_settings(self):
        (self.box.home / ".claude" / "settings.json").write_text("{broken")
        result = self.box.ccm("setup", "2")
        self.assertEqual(result.returncode, 2)
        self.assertIn("is not valid JSON", result.stderr)
        self.assertEqual((self.box.home / ".claude" / "settings.json").read_text(), "{broken")


class SwitchTest(SandboxTest):
    def test_session_without_limit_runs_once(self):
        self.setup_accounts(3)
        result = self.box.ccm("--model", "opus", "fix the bug")
        self.assertEqual(result.returncode, 0, result.stderr)
        launches = self.box.launches()
        self.assertEqual(len(launches), 1)
        self.assertEqual(launches[0]["account"], "main")
        self.assertIsNone(launches[0]["config_dir"])
        self.assertEqual(launches[0]["args"], ["--model", "opus", "fix the bug"])

    def test_limit_resumes_session_on_next_account(self):
        self.setup_accounts(3)
        started = time.time()
        result = self.box.ccm("--model", "opus", "--add-dir", "../x", "-c", "fix the bug",
                              FAKE_LIMIT="main", FAKE_REJECT="main")
        self.assertEqual(result.returncode, 0, result.stderr)
        launches = self.box.launches()
        self.assertEqual([x["account"] for x in launches], ["main", "2"])
        self.assertEqual(launches[1]["config_dir"], str(self.box.account("2")))
        self.assertEqual(launches[1]["args"][:6], ["--model", "opus", "--add-dir", "../x", "--resume", "sess-main"])
        self.assertEqual(len(launches[1]["args"]), 7)
        self.assertIn("usage limit", launches[1]["args"][6])
        self.assertIn("main (main@example.com) ran out", result.stderr)
        mark = self.box.mark("main")
        self.assertGreater(mark["until"], started + 600)
        state = self.box.home / ".claude-accounts" / "state"
        self.assertEqual((state / "current").read_text().strip(), "2")
        self.assertEqual(list((state / "run").iterdir()), [])
        cfg = json.loads((self.box.account("2") / ".claude.json").read_text())
        self.assertTrue(cfg["projects"][str(self.box.work)]["hasTrustDialogAccepted"])

    def test_switch_moves_the_session_to_the_chosen_account(self):
        self.setup_accounts(3)
        result = self.box.ccm("--model", "opus", "fix the bug", FAKE_SWITCH="main=3")
        self.assertEqual(result.returncode, 0, result.stderr)
        launches = self.box.launches()
        self.assertEqual([x["account"] for x in launches], ["main", "3"])
        # The person picked the account: no "Continue…" prompt, and main is not marked as run out.
        self.assertEqual(launches[1]["args"], ["--model", "opus", "--resume", "sess-main"])
        self.assertIn("Moving this session to 3", result.stderr)
        self.assertIn("moving this session to 3", Path(str(self.box.log) + ".switch").read_text())
        self.assertIsNone(self.box.mark("main"))
        self.assertEqual((self.box.state() / "current").read_text().strip(), "3")
        self.assertEqual(list((self.box.state() / "run").iterdir()), [])

    def test_switch_outside_a_ccm_session_sets_the_next_start(self):
        self.setup_accounts(3)
        result = self.box.ccm("switch", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("the next ccm starts on 3", result.stderr)
        self.assertEqual((self.box.state() / "current").read_text().strip(), "3")
        refused = self.box.ccm("switch", "2", FAKE_LOGGED_OUT="2")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not signed in", refused.stderr)
        self.assertEqual((self.box.state() / "current").read_text().strip(), "3")

    def test_session_without_transcript_starts_fresh_on_next_account(self):
        self.setup_accounts(2)
        result = self.box.ccm("--model", "opus", "fix the bug", FAKE_LIMIT="main", FAKE_NO_TRANSCRIPT="main")
        launches = self.box.launches()
        self.assertEqual([x["account"] for x in launches], ["main", "2"])
        self.assertEqual(launches[1]["args"], ["--model", "opus"])
        self.assertIn("send your request again", result.stderr)

    def test_next_start_skips_limited_account(self):
        self.setup_accounts(3)
        self.box.ccm("go", FAKE_LIMIT="main")
        self.box.log.unlink()
        self.box.ccm("use", "main")
        self.box.ccm("again")
        self.assertEqual([x["account"] for x in self.box.launches()], ["2"])

    def test_skips_account_that_is_not_signed_in(self):
        self.setup_accounts(3)
        self.box.ccm("go", FAKE_LIMIT="main", FAKE_LOGGED_OUT="2")
        self.assertEqual([x["account"] for x in self.box.launches()], ["main", "3"])

    def test_all_accounts_limited_stops_with_resume_hint(self):
        self.setup_accounts(3)
        result = self.box.ccm("go", FAKE_LIMIT="main,2,3", FAKE_REJECT="main,2,3", CCM_NO_WAIT="1")
        self.assertEqual([x["account"] for x in self.box.launches()], ["main", "2", "3"])
        self.assertIn("Every account has run out", result.stderr)
        self.assertIn("ccm --resume sess-3", result.stderr)

    def test_suspend_stops_wrapper_and_continue_resumes_both(self):
        self.setup_accounts(2)
        wrapper = subprocess.Popen([sys.executable, str(CCM), "go"], env=self.box.env(FAKE_SUSPEND="main"),
                                   cwd=str(self.box.work), start_new_session=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 20
            state = ""
            while time.time() < deadline and not state.startswith("T"):
                time.sleep(0.2)
                state = subprocess.run(["ps", "-o", "stat=", "-p", str(wrapper.pid)],
                                       capture_output=True, text=True).stdout.strip()
            self.assertTrue(state.startswith("T"), f"wrapper state {state!r}")
            os.killpg(wrapper.pid, signal.SIGCONT)
            self.assertEqual(wrapper.wait(timeout=20), 0)
        finally:
            if wrapper.poll() is None:
                os.killpg(wrapper.pid, signal.SIGKILL)

    def test_status_lists_accounts(self):
        self.setup_accounts(3)
        self.box.ccm("go", FAKE_LIMIT="main")
        result = self.box.ccm("status", "--quota")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2@example.com", result.stdout)
        self.assertIn("ran out, back at", result.stdout)
        self.assertRegex(result.stdout, r"5h [█░]{10} +25%")
        self.assertIn("! no token", result.stdout)
        self.assertIn("▸ the next ccm starts on 2", result.stdout)
        self.assertNotIn("\x1b[", result.stdout)
        # Without --quota the usage the last check left behind is shown, with its age.
        cached = self.box.ccm("status")
        self.assertRegex(cached.stdout, r"5h [█░]{10} +25% .*just now")
        self.assertIn("check usage on every account now: ccm status --quota", cached.stdout)

    def test_status_json_for_the_ccm_command(self):
        self.setup_accounts(3)
        self.box.ccm("go", FAKE_LIMIT="main")
        result = self.box.ccm("status", "--quota", "--here", "--json", CLAUDE_CONFIG_DIR=str(self.box.account("2")))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["version"], report["switchAt"], report["quota"]), (ccm.VERSION, 0.97, True))
        accounts = {account["name"]: account for account in report["accounts"]}
        self.assertEqual(list(accounts), ["main", "2", "3"])
        self.assertTrue(accounts["2"]["here"])
        self.assertFalse(accounts["main"]["here"])
        self.assertEqual(accounts["main"]["tone"], "err")
        self.assertIn("ran out, back at", accounts["main"]["badge"])
        windows = accounts["2"]["windows"]
        self.assertEqual([{k: w[k] for k in ("label", "used", "level")} for w in windows],
                         [{"label": "5h", "used": 0.25, "level": "ok"}, {"label": "7d", "used": 0.5, "level": "ok"}])
        # The fake account's 5h window resets in an hour, its 7d window a day after that, always with the date.
        for window, hours in zip(windows, (1, 25)):
            moments = [time.localtime(t + hours * 3600) for t in (time.time() - 30, time.time())]
            shown = {f"{time.strftime('%b', at)} {at.tm_mday} {time.strftime('%H:%M', at)}" for at in moments}
            self.assertIn(window["resets"], shown)
        self.assertEqual(accounts["2"]["email"], "2@example.com")
        # Outside a session ccm started, a button makes the account the next start: not the next one, not a used-up one.
        self.assertEqual(report["move"], "next")
        self.assertEqual([accounts[n]["switchable"] for n in ("main", "2", "3")], [False, False, True])

    def test_status_quota_marks_an_account_at_the_switch_point(self):
        self.setup_accounts(3)
        result = self.box.ccm("status", "--quota", "--json", FAKE_UTIL="3=0.98")
        self.assertNotIn("running out", result.stderr)
        log = (self.box.home / ".claude-accounts" / "state" / "ccm.log").read_text()
        self.assertIn("check 3: running out", log)
        accounts = {account["name"]: account for account in json.loads(result.stdout)["accounts"]}
        self.assertIn("ran out, back at", accounts["3"]["badge"])
        self.assertNotIn("ran out", accounts["2"]["badge"])
        # Switching reads the same mark, so it skips account 3.
        self.assertIn("ran out, back at", self.box.ccm("status").stdout)

    def test_status_from_claude_code_marks_the_session_account(self):
        self.setup_accounts(3)
        result = self.box.ccm("status", "--here", CLAUDE_CONFIG_DIR=str(self.box.account("2")), CCM_COLOR="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\x1b[", result.stdout)
        marked = [row for row in (ccm.ANSI_RE.sub("", r) for r in result.stdout.splitlines()) if "← this session" in row]
        self.assertEqual(len(marked), 1)
        self.assertRegex(marked[0], r"^\s+2\s")


class HookTest(SandboxTest):
    PAYLOAD = json.dumps({"hook_event_name": "StopFailure", "session_id": "s1", "error": "rate_limit"})

    def run_dir(self):
        return self.box.home / ".claude-accounts" / "state" / "run"

    def test_ignored_outside_ccm(self):
        result = subprocess.run([sys.executable, str(CCM), "hook"], input=self.PAYLOAD, text=True,
                                env=self.box.env(), capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(self.run_dir().exists())

    # Runs `ccm hook` under `depth` + 1 intermediate processes below this test, which plays the wrapper.
    CHAIN = (
        "import subprocess, sys\n"
        "depth, ccm, payload, code = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]\n"
        "if depth > 0:\n"
        "    subprocess.run([sys.executable, '-c', code, str(depth - 1), ccm, payload, code])\n"
        "else:\n"
        "    subprocess.run([sys.executable, ccm, 'hook'], input=payload, text=True)\n"
    )

    def fire_hook(self, depth, payload=PAYLOAD, **extra):
        env = self.box.env(CCM_WRAPPER_PID=str(os.getpid()), CCM_ACCOUNT="main", **extra)
        result = subprocess.run([sys.executable, "-c", self.CHAIN, str(depth), str(CCM), payload, self.CHAIN],
                                env=env, check=True, capture_output=True, text=True)
        self.output = result.stdout
        return self.run_dir() / f"{os.getpid()}.json"

    def test_recorded_when_claude_runs_the_hook_through_a_shell(self):
        # wrapper -> claude -> sh -> hook
        record = json.loads(self.fire_hook(1).read_text())
        self.assertEqual(record["session_id"], "s1")

    def test_ignored_for_claude_started_inside_the_session(self):
        # wrapper -> claude -> its Bash tool shell -> nested claude -> hook
        self.assertFalse(self.fire_hook(2).exists())

    TOOL_PAYLOAD = json.dumps({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Bash"})

    def test_tool_call_starts_quota_check_that_marks_account_at_switch_point(self):
        self.setup_accounts(2)
        self.assertFalse(self.fire_hook(1, self.TOOL_PAYLOAD, FAKE_UTIL="main=0.98").exists())
        self.assertEqual(self.output, "")
        self.assertTrue(wait_for(lambda: self.box.mark("main") is not None))
        mark = self.box.mark("main")
        self.assertEqual(mark["source"], "check")
        self.assertGreater(mark["until"], time.time() + 3000)

    def test_tool_call_on_used_up_account_stops_turn_and_hands_session_to_wrapper(self):
        self.setup_accounts(2)
        self.box.ccm("check", "main", FAKE_OVERAGE="main")
        self.assertIsNotNone(self.box.mark("main"))
        record = json.loads(self.fire_hook(1, self.TOOL_PAYLOAD).read_text())
        self.assertEqual(record["session_id"], "s1")
        self.assertFalse(json.loads(self.output)["continue"])


class QuotaTest(SandboxTest):
    def test_check_leaves_account_below_switch_point(self):
        self.setup_accounts(2)
        self.assertEqual(self.box.ccm("check", "main", FAKE_UTIL="main=0.9").returncode, 0)
        self.assertIsNone(self.box.mark("main"))

    def test_switch_point_is_configurable(self):
        self.setup_accounts(2)
        self.box.ccm("check", "main", FAKE_UTIL="main=0.9", CCM_SWITCH_AT="90")
        self.assertEqual(self.box.mark("main")["source"], "check")


class BackgroundTest(SandboxTest):
    SESSION = "abcd1234-1111-2222-3333-444455556666"

    def bg_hook(self, event, session=SESSION, job=None, **extra):
        payload = {"hook_event_name": event, "session_id": session, "cwd": str(self.box.work)}
        if event == "StopFailure":
            payload["error"] = "rate_limit"
        job_dir = self.box.home / ".claude" / "jobs" / (job or session[:8])
        env = self.box.env(CLAUDE_JOB_DIR=str(job_dir), CLAUDE_CODE_SESSION_ID=session, CLAUDECODE="1",
                           CLAUDE_CODE_CHILD_SESSION="1", **extra)
        return subprocess.run([sys.executable, str(CCM), "hook"], input=json.dumps(payload), text=True,
                              env=env, capture_output=True, timeout=30)

    def resumed(self):
        return [e for e in self.box.bg_log() if e["cmd"] == "bg"]

    def queue(self):
        path = self.box.state() / "bg" / "queue"
        return list(path.glob("*.json")) if path.exists() else []

    def setUp(self):
        super().setUp()
        self.setup_accounts(3)
        self.save_token("2")
        self.save_token("3")
        self.settings_file = self.box.home / ".claude" / "ccm-background.json"

    def log_text(self):
        path = self.box.state() / "ccm.log"
        return path.read_text() if path.exists() else ""

    def moved_to(self, entry):
        """The account a resumed session runs on: its settings file's token's, or main's login without one."""
        env = entry["settings_env"]
        self.assertEqual(entry["settings_mode"], 0o600)
        self.assertEqual(env["CCM_BG_SETTINGS"], str(self.settings_file))
        if env["CCM_BG_ACCOUNT"] == "main":
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", env)
        else:
            self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], fake_token(env["CCM_BG_ACCOUNT"]))
        return env["CCM_BG_ACCOUNT"]

    def view_on(self):
        cfg = json.loads((self.box.home / ".claude.json").read_text())
        cfg["defaultToAgentsView"] = True
        (self.box.home / ".claude.json").write_text(json.dumps(cfg))

    def test_limit_resumes_session_with_next_accounts_token(self):
        result = self.bg_hook("StopFailure", FAKE_REJECT="main")
        self.assertEqual(result.stdout, "")
        self.assertTrue(wait_for(lambda: self.resumed()), self.log_text())
        log = self.box.bg_log()
        self.assertEqual([e["cmd"] for e in log], ["agents", "stop", "bg"])
        self.assertEqual(log[1]["job"], "abcd1234")
        # A session started without the settings file gets it now, as a copy under a new id.
        self.assertEqual(log[2]["args"][:4], ["--resume", self.SESSION, "--settings", str(self.settings_file)])
        self.assertIn("usage limit", log[2]["args"][4])
        self.assertEqual(log[2]["cwd"], str(self.box.work))
        self.assertEqual(self.moved_to(log[2]), "2")
        self.assertTrue(wait_for(lambda: not self.queue()))
        self.assertIsNotNone(self.box.mark("main"))
        self.assertIn("task abcd1234 (main) continued on 2 as c0pyabcd", self.log_text())

    def test_session_from_the_agents_view_moves_under_its_own_id(self):
        self.bg_hook("StopFailure", CCM_BG_SETTINGS=str(self.settings_file), FAKE_REJECT="main")
        self.assertTrue(wait_for(lambda: self.resumed()), self.log_text())
        entry = self.resumed()[0]
        self.assertEqual(entry["args"][:2], ["--resume", self.SESSION])
        self.assertNotIn("--settings", entry["args"])
        self.assertEqual(self.moved_to(entry), "2")
        self.assertTrue(wait_for(lambda: "continued on 2" in self.log_text()))
        self.assertIn("task abcd1234 (main) continued on 2\n", self.log_text())

    def test_resume_waits_for_the_stopped_session_to_exit(self):
        # Resumed before its process is gone, a session starts as a copy and leaves its place in the agents view.
        worker = subprocess.Popen(["sleep", "1.5"])
        threading.Thread(target=worker.wait, daemon=True).start()
        started = time.time()
        agents = json.dumps([{"id": "abcd1234", "pid": worker.pid, "sessionId": self.SESSION, "state": "done"}])
        self.bg_hook("StopFailure", CCM_BG_SETTINGS=str(self.settings_file), FAKE_REJECT="main", FAKE_AGENTS=agents)
        self.assertTrue(wait_for(lambda: self.resumed()), self.log_text())
        self.assertGreaterEqual(self.resumed()[0]["t"], started + 1.4)

    def test_tool_call_on_used_up_account_stops_turn_and_moves_session(self):
        self.box.ccm("check", "main", FAKE_UTIL="main=0.99")
        result = self.bg_hook("PostToolUse", FAKE_UTIL="main=0.99")
        self.assertFalse(json.loads(result.stdout)["continue"])
        self.assertTrue(wait_for(lambda: self.resumed()))
        self.assertEqual(self.moved_to(self.resumed()[0]), "2")

    def test_two_sessions_move_to_the_same_account(self):
        self.bg_hook("StopFailure", FAKE_REJECT="main")
        self.assertTrue(wait_for(lambda: len(self.resumed()) == 1))
        other = "ffff0000-1111-2222-3333-444455556666"
        self.bg_hook("PostToolUse", session=other, FAKE_REJECT="main")
        self.assertTrue(wait_for(lambda: len(self.resumed()) == 2))
        self.assertEqual(self.resumed()[1]["args"][1], other)
        self.assertEqual([self.moved_to(e) for e in self.resumed()], ["2", "2"])

    def test_moved_session_is_charged_to_its_own_account(self):
        self.bg_hook("StopFailure", CCM_BG_ACCOUNT="2", FAKE_REJECT="2")
        self.assertTrue(wait_for(lambda: self.resumed()))
        self.assertEqual(self.moved_to(self.resumed()[0]), "3")
        self.assertIsNotNone(self.box.mark("2"))
        self.assertIsNone(self.box.mark("main"))

    def test_daemon_account_does_not_decide_the_sessions_account(self):
        # A daemon an older ccm started on 3 still runs the session on the main login.
        self.bg_hook("StopFailure", CCM_DAEMON_ACCOUNT="3", FAKE_REJECT="main")
        self.assertTrue(wait_for(lambda: self.resumed()))
        self.assertIsNotNone(self.box.mark("main"))
        self.assertIsNone(self.box.mark("3"))
        self.assertEqual(self.moved_to(self.resumed()[0]), "2")

    def test_session_moving_to_main_runs_on_its_login(self):
        # A session an older ccm moved to 3 names its own settings file; it gets the shared one without a token.
        self.bg_hook("StopFailure", CCM_BG_ACCOUNT="3", FAKE_REJECT="3")
        self.assertTrue(wait_for(lambda: self.resumed()))
        self.assertIn("--settings", self.resumed()[0]["args"])
        self.assertEqual(self.moved_to(self.resumed()[0]), "main")

    def test_removing_an_account_takes_its_token_out_of_session_settings(self):
        self.bg_hook("StopFailure", CCM_BG_SETTINGS=str(self.settings_file), FAKE_REJECT="main")
        self.assertTrue(wait_for(lambda: self.resumed()))
        self.assertEqual(self.moved_to(self.resumed()[0]), "2")
        older = self.box.home / ".claude-accounts" / "tokens" / "2.settings.json"
        older.write_text(json.dumps({"env": {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN2, "CCM_BG_ACCOUNT": "2"}}))
        self.assertEqual(self.box.ccm("remove", "2", "--yes").returncode, 0)
        # Sessions still name both files and cannot restart without them.
        self.assertEqual(json.loads(older.read_text()), {})
        env = json.loads(self.settings_file.read_text())["env"]
        self.assertEqual(env["CCM_BG_ACCOUNT"], "3")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN3)

    def test_agents_view_hands_its_sessions_the_settings_file(self):
        self.view_on()
        self.assertEqual(self.box.ccm().returncode, 0)
        self.assertEqual(self.box.ccm("agents", "--cwd", "x").returncode, 0)
        launches = self.box.launches()
        self.assertEqual([x["args"] for x in launches],
                         [["agents", "--settings", str(self.settings_file)],
                          ["agents", "--cwd", "x", "--settings", str(self.settings_file)]])
        self.assertEqual([x["config_dir"] for x in launches], [None, None])
        self.assertEqual(json.loads(self.settings_file.read_text()),
                         {"env": {"CCM_BG_ACCOUNT": "main", "CCM_BG_SETTINGS": str(self.settings_file)}})
        self.assertEqual(self.settings_file.stat().st_mode & 0o777, 0o600)

    def test_agents_view_starts_sessions_on_the_next_account_when_main_is_used_up(self):
        self.box.ccm("check", "main", FAKE_UTIL="main=0.99")
        self.assertEqual(self.box.ccm("agents").returncode, 0)
        self.assertEqual(self.box.launches()[0]["config_dir"], None)
        env = json.loads(self.settings_file.read_text())["env"]
        self.assertEqual(env["CCM_BG_ACCOUNT"], "2")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN2)

    def test_uninstall_leaves_session_settings_without_a_token(self):
        self.box.ccm("check", "main", FAKE_UTIL="main=0.99")
        self.box.ccm("agents")
        self.assertIn(TOKEN2, self.settings_file.read_text())
        self.assertEqual(self.box.ccm("uninstall").returncode, 0)
        self.assertEqual(json.loads(self.settings_file.read_text()), {})

    def test_every_account_used_up_keeps_session_queued(self):
        self.bg_hook("StopFailure", FAKE_REJECT="main,2,3", CCM_NO_WAIT="1")
        log_file = self.box.state() / "ccm.log"
        self.assertTrue(wait_for(lambda: log_file.exists() and "every account has run out" in log_file.read_text()))
        self.assertEqual(len(self.queue()), 1)
        self.assertEqual(self.resumed(), [])

    def test_claude_started_inside_a_background_session_is_ignored(self):
        result = self.bg_hook("StopFailure", session="99990000-1111-2222-3333-444455556666", job="abcd1234")
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.queue(), [])

    def test_background_session_of_another_account_dir_is_ignored(self):
        result = self.bg_hook("StopFailure", CLAUDE_CONFIG_DIR=str(self.box.account("2")))
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.queue(), [])

    def test_token_is_kept_private_and_checked(self):
        path = self.box.home / ".claude-accounts" / "tokens" / "2"
        self.assertEqual(path.read_text().strip(), TOKEN2)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        bad = self.box.ccm("token", "3", stdin="not-a-token\n", FAKE_TOKEN_GARBLED="3")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("That is not a token", bad.stdout)
        self.assertEqual((path.parent / "3").read_text().strip(), TOKEN3)
        self.assertEqual(self.box.ccm("token", "main").returncode, 2)
        status = self.box.ccm("status")
        self.assertNotIn(TOKEN2, status.stdout + status.stderr)


class AccountsTest(SandboxTest):
    def setUp(self):
        super().setUp()
        self.setup_accounts(3)
        self.save_token("2")
        self.save_token("3")

    def token(self, name):
        path = self.box.home / ".claude-accounts" / "tokens" / name
        return path.read_text().strip() if path.exists() else None

    def logins(self):
        path = Path(str(self.box.log) + ".auth")
        return json.loads(path.read_text())["logins"] if path.exists() else {}

    def login(self, name, answers, **extra):
        return self.box.ccm("login", name, stdin=answers, CCM_WIZARD="1", **extra)

    def test_account_signed_in_to_another_claude_account_gets_a_new_token(self):
        self.box.ccm("check", "2", FAKE_UTIL="2=0.99")
        self.assertIsNotNone(self.box.mark("2"))
        # Enter before the sign-in, Enter before the token.
        result = self.login("2", "\n\n", FAKE_LOGIN_AS="2=five")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("✓ Signed in: five@example.com", result.stdout)
        self.assertEqual(self.token("2"), fake_token("five"))
        # The old account's limit is not the new one's.
        self.assertIsNone(self.box.mark("2"))

    def test_signing_in_to_the_same_account_again_keeps_its_token(self):
        result = self.login("2", "\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Token already saved", result.stdout)
        self.assertEqual(self.logins(), {"2": 1})
        self.assertEqual(self.token("2"), fake_token("2"))

    def test_background_tasks_move_to_the_new_token(self):
        self.box.ccm("check", "main", FAKE_UTIL="main=0.99")
        self.box.ccm("agents")
        background = self.box.home / ".claude" / "ccm-background.json"
        self.assertEqual(json.loads(background.read_text())["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN2)
        self.login("2", "\n\n", FAKE_LOGIN_AS="2=five")
        self.assertEqual(json.loads(background.read_text())["env"]["CLAUDE_CODE_OAUTH_TOKEN"], fake_token("five"))

    def test_main_account_signs_in_again(self):
        # A /login inside a session once signed main in as account 2.
        Path(str(self.box.log) + ".auth").write_text(json.dumps({"emails": {"main": "2@example.com"}, "logins": {}}))
        status = self.box.ccm("status")
        self.assertIn("Sign the wrong one in again: ccm login main or ccm login 2", status.stdout + status.stderr)
        result = self.login("main", "\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("✓ Signed in: main@example.com", result.stdout)
        self.assertNotIn("token", result.stdout.lower())
        self.assertEqual(self.logins(), {"main": 1})
        status = self.box.ccm("status")
        self.assertNotIn("signed in as the same", status.stdout + status.stderr)

    def test_added_account_signs_in_at_once(self):
        result = self.box.ccm("add", "5", stdin="\n\n", CCM_WIZARD="1", FAKE_LOGGED_OUT="5")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("✓ Signed in: 5@example.com", result.stdout)
        self.assertEqual(self.token("5"), fake_token("5"))

    def test_adding_an_account_without_a_terminal_says_how_to_sign_in(self):
        result = self.box.ccm("add", "5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ccm login 5", result.stderr)
        self.assertTrue(self.box.account("5").is_dir())


class WizardTest(SandboxTest):
    def wizard(self, answers, **extra):
        return self.box.ccm("setup", stdin=answers, CCM_WIZARD="1", **extra)

    def token(self, name):
        path = self.box.home / ".claude-accounts" / "tokens" / name
        return path.read_text().strip() if path.exists() else None

    def logins(self):
        path = Path(str(self.box.log) + ".auth")
        return json.loads(path.read_text())["logins"] if path.exists() else {}

    def test_walks_through_every_account_and_explains_usage(self):
        # Enter to start, Enter to install, the count, then Enter before each browser: login and token.
        result = self.wizard("\n\n3\n" + "\n\n" * 2, FAKE_LOGGED_OUT="2,3")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.token("2"), self.token("3")), (fake_token("2"), fake_token("3")))
        self.assertEqual(self.logins(), {"2": 1, "3": 1})
        for text in ("Step 1 of 3", "Claude Code 2.1.335", "Main account: main@example.com", "Step 3 of 3",
                     "✓ Signed in: 2@example.com", "✓ Signed in: 3@example.com", "Done!", "How to use",
                     "Claude Code command: /ccm"):
            self.assertIn(text, result.stdout)
        self.assertTrue(ccm.has_ccm_hook(self.box.settings()))
        self.assertNotIn("statusLine", self.box.settings())

    def test_rerun_skips_accounts_that_are_ready(self):
        self.wizard("\n\n3\n" + "\n\n" * 2, FAKE_LOGGED_OUT="2,3")
        result = self.wizard("\n\n\n", FAKE_LOGGED_OUT="2,3")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.logins(), {"2": 1, "3": 1})
        self.assertEqual(result.stdout.count("Token already saved"), 2)

    def test_asks_again_when_the_browser_signs_in_as_main(self):
        # Login, "sign in again?" (yes by default), login again, then the token.
        result = self.wizard("\n\n2\n" + "\n\n\n\n", FAKE_LOGGED_OUT="2", FAKE_SAME_EMAIL="2")
        self.assertIn("already connected as account main", result.stdout)
        self.assertEqual(self.logins(), {"2": 2})
        self.assertIn("✓ Signed in: 2@example.com", result.stdout)
        self.assertEqual(self.token("2"), fake_token("2"))

    def test_pasted_token_when_the_screen_shows_none(self):
        result = self.wizard(f"\n\n2\n\n\n{fake_token('2')}\n", FAKE_LOGGED_OUT="2", FAKE_TOKEN_GARBLED="2")
        self.assertIn("Claude Code showed no token", result.stdout)
        self.assertEqual(self.token("2"), fake_token("2"))

    def test_puts_ccm_on_path_and_uninstall_takes_it_back(self):
        result = self.wizard("\n\n1\n", PATH=os.environ["PATH"], SHELL="/bin/zsh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rc = self.box.home / ".zshrc"
        self.assertIn(f'export PATH="{self.box.bin}:$PATH"', rc.read_text())
        self.assertIn("Open a new terminal window", result.stdout)
        self.box.ccm("uninstall")
        self.assertNotIn(str(self.box.bin), rc.read_text())


class InstallScriptTest(SandboxTest):
    def test_downloads_ccm_and_runs_setup(self):
        env = self.box.env(CCM_URL=CCM.as_uri())
        result = subprocess.run(["sh", str(ROOT / "install.sh")], env=env, cwd=str(self.box.work),
                                capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = self.box.bin / "ccm"
        self.assertTrue(os.access(installed, os.X_OK))
        self.assertEqual(installed.read_text(), CCM.read_text())
        self.assertIn("Next: ccm login", result.stdout)
        self.assertTrue(ccm.has_ccm_hook(self.box.settings()))


class UpdateTest(SandboxTest):
    def release(self, version):
        path = self.box.home / f"ccm-{version}"
        path.write_text(CCM.read_text().replace(f'VERSION = "{ccm.VERSION}"', f'VERSION = "{version}"'))
        return path.as_uri()

    def test_update_installs_a_newer_version(self):
        self.setup_accounts(2)
        result = self.box.ccm("update", CCM_URL=self.release("99.0.0"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"ccm updated: {ccm.VERSION} → 99.0.0", result.stdout)
        self.assertIn('VERSION = "99.0.0"', (self.box.bin / "ccm").read_text())
        self.assertTrue(ccm.has_ccm_hook(self.box.settings()))

    def test_update_keeps_the_latest_version(self):
        self.setup_accounts(2)
        result = self.box.ccm("update")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"ccm {ccm.VERSION} is the latest version", result.stdout)
        self.assertEqual((self.box.bin / "ccm").read_text(), CCM.read_text())

    def test_update_refuses_a_download_that_is_not_ccm(self):
        self.setup_accounts(2)
        junk = self.box.home / "junk"
        junk.write_text("<html>rate limited</html>")
        result = self.box.ccm("update", CCM_URL=junk.as_uri())
        self.assertEqual(result.returncode, 2)
        self.assertEqual((self.box.bin / "ccm").read_text(), CCM.read_text())

    def test_status_mentions_a_newer_version_found_by_the_daily_check(self):
        self.setup_accounts(2)
        url = self.release("99.0.0")
        self.assertEqual(self.box.ccm("status", CCM_URL=url, CCM_NO_UPDATE_CHECK="0").returncode, 0)
        state = self.box.home / ".claude-accounts" / "state" / "update.json"
        self.assertTrue(wait_for(lambda: "99.0.0" in (state.read_text() if state.exists() else "")))
        status = self.box.ccm("status")
        self.assertIn(f"ccm 99.0.0 is available (you have {ccm.VERSION}): ccm update", status.stdout)
        self.assertIn("99.0.0 is available", self.box.ccm("version").stdout)


class StatuslineTest(SandboxTest):
    LIMITS = {"rate_limits": {"five_hour": {"used_percentage": 42, "resets_at": int(time.time()) + 3600},
                              "seven_day": {"used_percentage": 10, "resets_at": int(time.time()) + 86400}}}

    def write_settings(self, **changes):
        path = self.box.home / ".claude" / "settings.json"
        data = json.loads(path.read_text())
        data.update(changes)
        path.write_text(json.dumps(data))

    def statusline(self, **extra):
        result = self.box.ccm("statusline", stdin=json.dumps(self.LIMITS), **extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [ccm.ANSI_RE.sub("", row) for row in result.stdout.splitlines()]

    def test_runs_under_the_status_line_already_set_up_and_gives_it_back(self):
        mine = {"type": "command", "command": "printf MINE", "padding": 0}
        self.write_settings(statusLine=mine)
        self.setup_accounts(3)
        self.assertEqual(self.box.ccm("statusline", "on").returncode, 0)
        line = self.box.settings()["statusLine"]
        self.assertTrue(ccm.is_ccm_statusline(line))
        self.assertEqual(line["padding"], 0)
        rows = self.statusline()
        self.assertEqual(rows[0], "MINE")
        self.assertIn("● main 42%·10%", rows[1])
        self.assertIn("2 ?", rows[1])
        self.assertIn("42%", self.box.ccm("status").stdout)
        self.assertEqual(self.box.ccm("statusline", "off").returncode, 0)
        self.assertEqual(self.box.settings()["statusLine"], mine)

    def test_marks_the_session_account_and_keeps_its_usage(self):
        self.setup_accounts(3)
        self.box.ccm("statusline", "on")
        rows = self.statusline(CLAUDE_CONFIG_DIR=str(self.box.home / ".claude-accounts" / "accounts" / "2"))
        self.assertEqual(len(rows), 1)
        self.assertIn("● 2 42%·10%", rows[0])
        self.assertIn("main ?", rows[0])

    def test_uninstall_takes_the_line_away(self):
        self.setup_accounts(2)
        self.box.ccm("statusline", "on")
        self.assertIn("statusLine", self.box.settings())
        self.box.ccm("uninstall")
        self.assertNotIn("statusLine", self.box.settings())


class UnitTest(unittest.TestCase):
    def test_carry_flags_drops_prompt_and_session_flags(self):
        arity = dict(ccm.FALLBACK_ARITY, **{"-p": "flag", "--verbose": "flag"})
        args = ["--model", "opus", "-r", "abc", "--add-dir", "a", "b", "--verbose", "--name=x",
                "--permission-mode=plan", "-p", "do it"]
        self.assertEqual(ccm.carry_flags(args, arity),
                         ["--model", "opus", "--add-dir", "a", "b", "--verbose", "--permission-mode=plan", "-p"])

    def test_parse_arity_reads_claude_help(self):
        help_text = (FAKE.read_text().split('HELP = """', 1)[1]).split('"""', 1)[0]
        arity = ccm.parse_arity(help_text)
        self.assertEqual(arity["--add-dir"], "variadic")
        self.assertEqual(arity["--allowed-tools"], "variadic")
        self.assertEqual(arity["-r"], "optional")
        self.assertEqual(arity["--model"], "required")
        self.assertEqual(arity["-p"], "flag")

    def test_exhausted_until_waits_for_every_used_up_window(self):
        info = {"status": "rejected", "unifiedWindows": {
            "five_hour": {"status": "rejected", "resetsAt": 100},
            "seven_day": {"status": "rejected", "resetsAt": 900},
            "opus": {"status": "allowed", "resetsAt": 50},
        }}
        self.assertEqual(ccm.exhausted_until(info, 0.97), 900)
        self.assertIsNone(ccm.exhausted_until({"status": "allowed", "unifiedWindows": {}}, 0.97))
        self.assertEqual(ccm.exhausted_until({"status": "rejected", "resetsAt": 1796325000000}, 0.97), 1796325000)

    def test_exhausted_until_stops_at_switch_point_and_on_extra_usage(self):
        windows = {"five_hour": {"status": "allowed", "utilization": 0.97, "resetsAt": 500},
                   "seven_day": {"status": "allowed", "utilization": 0.4, "resetsAt": 9000},
                   "overage": {"status": "rejected", "utilization": 1.0, "resetsAt": 99999}}
        self.assertEqual(ccm.exhausted_until({"status": "allowed", "unifiedWindows": windows}, 0.97), 500)
        self.assertIsNone(ccm.exhausted_until({"status": "allowed", "unifiedWindows": windows}, 0.98))
        until = ccm.exhausted_until({"status": "allowed", "isUsingOverage": True, "resetsAt": 99999}, 0.97)
        self.assertLess(until, time.time() + ccm.SHORT_COOLDOWN + 5)

    def test_find_token_joins_wrapped_lines(self):
        token = fake_token("7")
        screen = "Your OAuth token (valid for 1 year):\r\n\x1b[33m" + token[:25] + "\r\n" + token[25:] \
            + "\x1b[39m\r\n\r\n\x1b[2mStore this token securely.\x1b[22m"
        self.assertEqual(ccm.find_token(screen), token)
        self.assertIsNone(ccm.find_token("Something went wrong"))

    def test_rotation_puts_current_last(self):
        self.assertEqual(ccm.rotation(["main", "2", "3"], "2"), ["3", "main", "2"])


if __name__ == "__main__":
    unittest.main()
