import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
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
            FAKE_LOG=str(self.log),
        )
        env.update(extra)
        return env

    def ccm(self, *args, **extra):
        return subprocess.run(
            [sys.executable, str(CCM)] + list(args), env=self.env(**extra), cwd=str(self.work),
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )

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


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)

    def setup_accounts(self, total=3):
        result = self.box.ccm("setup", str(total))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result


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
        groups = settings["hooks"]["StopFailure"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "rate_limit")
        self.assertEqual(groups[0]["hooks"][0]["command"], f"{self.box.bin / 'ccm'} hook")
        backups = list((self.box.home / ".claude").glob("settings.json.bak-ccm-*"))
        self.assertEqual(len(backups), 1)

    def test_uninstall_removes_only_its_hook(self):
        self.setup_accounts(2)
        result = self.box.ccm("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = self.box.settings()
        self.assertNotIn("StopFailure", settings["hooks"])
        self.assertEqual(settings["hooks"]["Stop"][0]["hooks"][0]["command"], "echo other")
        self.assertFalse((self.box.bin / "ccm").exists())
        self.assertTrue(self.box.account("2").is_dir())

    def test_refuses_broken_settings(self):
        (self.box.home / ".claude" / "settings.json").write_text("{broken")
        result = self.box.ccm("setup", "2")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not valid JSON", result.stderr)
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
        self.assertIn("main (main@example.com) hit its usage limit", result.stderr)
        mark = self.box.mark("main")
        self.assertGreater(mark["until"], started + 600)
        state = self.box.home / ".claude-accounts" / "state"
        self.assertEqual((state / "current").read_text().strip(), "2")
        self.assertEqual(list((state / "run").iterdir()), [])
        cfg = json.loads((self.box.account("2") / ".claude.json").read_text())
        self.assertTrue(cfg["projects"][str(self.box.work)]["hasTrustDialogAccepted"])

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
        self.assertIn("All accounts are at their usage limit", result.stderr)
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
        self.assertIn("2@example.com (team)", result.stdout)
        self.assertIn("reached, free at", result.stdout)
        self.assertIn("5h 25%", result.stdout)


class HookTest(SandboxTest):
    PAYLOAD = json.dumps({"session_id": "s1", "error": "rate_limit"})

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

    def fire_hook(self, depth):
        env = self.box.env(CCM_WRAPPER_PID=str(os.getpid()), CCM_ACCOUNT="main")
        subprocess.run([sys.executable, "-c", self.CHAIN, str(depth), str(CCM), self.PAYLOAD, self.CHAIN],
                       env=env, check=True)
        return self.run_dir() / f"{os.getpid()}.json"

    def test_recorded_when_claude_runs_the_hook_through_a_shell(self):
        # wrapper -> claude -> sh -> hook
        record = json.loads(self.fire_hook(1).read_text())
        self.assertEqual(record["session_id"], "s1")

    def test_ignored_for_claude_started_inside_the_session(self):
        # wrapper -> claude -> its Bash tool shell -> nested claude -> hook
        self.assertFalse(self.fire_hook(2).exists())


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

    def test_limit_until_waits_for_every_rejected_window(self):
        info = {"status": "rejected", "unifiedWindows": {
            "five_hour": {"status": "rejected", "resetsAt": 100},
            "seven_day": {"status": "rejected", "resetsAt": 900},
            "opus": {"status": "allowed", "resetsAt": 50},
        }}
        self.assertEqual(ccm.limit_until(info), 900)
        self.assertIsNone(ccm.limit_until({"status": "allowed", "unifiedWindows": {}}))
        self.assertEqual(ccm.limit_until({"status": "rejected", "resetsAt": 1796325000000}), 1796325000)

    def test_rotation_puts_current_last(self):
        self.assertEqual(ccm.rotation(["main", "2", "3"], "2"), ["3", "main", "2"])


if __name__ == "__main__":
    unittest.main()
