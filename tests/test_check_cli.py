#!/usr/bin/env python3
"""Exercise the real check CLI, discovery, report and guest inspection lifecycle."""
import configparser
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from git_fixture import commit_defaults

ROOT = Path(__file__).resolve().parents[1]
INITIAL = {"100": "running", "101": "running", "102": "stopped",
           "103": "running", "104": "stopped", "105": "stopped"}
NAMES = {"100": "current", "101": "seafile", "102": "offline",
         "103": "excluded", "104": "template", "105": "later"}

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time, subprocess
from pathlib import Path

root = Path(os.environ["CHECK_FIXTURE"])
kind = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / "calls").open("a") as out:
    out.write(json.dumps([kind, *args]) + "\n")

def state():
    return json.loads((root / "states").read_text())

def save(states):
    (root / "states").write_text(json.dumps(states))

def apt(target, args):
    if args == ["-o", "APT::Update::Error-Mode=any", "update"]:
        if target == os.environ.get("CHECK_FAILED"):
            sys.exit(100)
        sys.exit(0)
    expected = ["-s", "full-upgrade" if target == "host" else "dist-upgrade"]
    if args == expected:
        n = {"host": 3, "100": 0, "101": 4, "102": 2, "103": 7, "105": 1}[target]
        print(f"{n} upgraded, 0 newly installed, 0 to remove and 0 not upgraded.")
        sys.exit(0)
    sys.exit(98)

if kind == "hostname":
    print("bv.example")
elif kind == "pveversion":
    print("pve-manager/9.0.0")
elif kind == "dpkg":
    sys.exit(0 if args == ["--audit"] else 98)
elif kind == "apt-get":
    apt("host", args)
elif kind == "sendmail":
    assert args == ["-t", "-oi"]
    assert not Path("/proc/self/fd/200").exists()
    with (root / "mail").open("a") as out:
        out.write(json.dumps(sys.stdin.read()) + "\n")
    sys.exit(int(os.environ.get("CHECK_MAIL_EXIT", "0")))
elif kind == "curl":
    url = args[-1]
    if url.endswith("/debian/dists/stable/Release"):
        print("Origin: Debian\nLabel: Debian\nSuite: stable\nVersion: 13.2\nCodename: trixie")
    elif url.startswith("https://changelogs.ubuntu.com/meta-release"):
        print("Dist: noble\nVersion: 24.04.5 LTS\nSupported: 1\n\n"
              "Dist: resolute\nVersion: 26.04.1 LTS\nSupported: 1")
    elif url.endswith("/ct/trek.sh"):
        print('if check_for_gh_release "trek-binary" "org/trek"; then')
        print("200")
    elif url.endswith("/repos/org/trek/releases/latest"):
        print('{"tag_name":"v5.2.2","draft":false,"prerelease":false}')
    else:
        sys.exit(98)
elif kind == "pct":
    action, vmid, *rest = args
    states = state()
    if action == "status":
        if vmid == os.environ.get("CHECK_CHANGED"):
            count = sum(json.loads(line) == ["pct", "status", vmid]
                        for line in (root / "calls").read_text().splitlines())
            if count > 1:
                states[vmid] = "stopped"
                save(states)
        print("status: " + states[vmid])
    elif action == "start":
        states[vmid] = "running"
        save(states)
        if vmid == os.environ.get("CHECK_START_FAILED"):
            sys.exit(1)
    elif action == "shutdown":
        if vmid == os.environ.get("CHECK_STOP_FAILED"):
            sys.exit(1)
        states[vmid] = "stopped"
        save(states)
    elif action == "exec":
        assert states[vmid] == "running"
        assert not Path("/proc/self/fd/200").exists()
        assert rest[0] == "--"
        command = rest[1:]
        if command == ["sh", "-c", ":"]:
            sys.exit(0)
        if command[:2] == ["env", "FORGE_INFO_MODE=all"]:
            if vmid == os.environ.get("CHECK_SLOW"):
                time.sleep(2)
            version = 12 if vmid == "101" else 13
            os_id = "ubuntu" if vmid in os.environ.get("CHECK_UBUNTU", "").split(",") else "debian"
            if os_id == "ubuntu":
                version = "24.04"
            print(f"os_id={os_id} os_version={version} package_manager=apt dpkg_audit=clean "
                  "package_process=none application_updater=none root_free_kb=4194304 mem_available_kb=524288")
        elif command[:3] == ["env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive"]:
            command = command[3:]
            if command == ["dpkg", "--audit"]:
                sys.exit(0)
            if command[:2] == ["bash", "-c"] and "apt-config shell" in command[2]:
                sys.exit(1)  # Optional APT fingerprint unavailable.
            if command[0] == "apt-get":
                apt(vmid, command[1:])
            sys.exit(98)
        elif command[:7] == ["timeout", "-k", "2", "30", "bash", "-s", "--"]:
            sys.exit(subprocess.run(["bash", "-s", "--", *command[7:]],
                                    input=sys.stdin.buffer.read()).returncode)
        elif command[:2] == ["sh", "-c"] and "head -c 8192" in command[2]:
            if vmid == "101":
                print("present true false")
                print("https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/trek.sh")
            else:
                print("absent false false")
        elif command[:2] == ["sh", "-c"] and command[-1] == "/root/.trek-binary":
            print("5.2.1")
        else:
            sys.exit(98)
    else:
        sys.exit(98)
else:
    (root / "forbidden").write_text(kind)
    sys.exit(98)
'''

class CheckCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-check-cli-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        shutil.copytree(ROOT / "lib", self.repo / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("forge", "forge.conf.default"):
            shutil.copyfile(ROOT / name, self.repo / name)
        commit_defaults(self.repo)
        self.cli = self.repo / "forge"
        self.lock = self.root / "lock"
        self.cache = self.root / "cache"
        self.cli.write_text(self.cli.read_text().replace(
            'LOCK_FILE="/run/lock/proxmox-forge.lock"', f'LOCK_FILE="{self.lock}"').replace(
            'RUN_CACHE_ROOT="/run/proxmox-forge"', f'RUN_CACHE_ROOT="{self.cache}"'))
        persistent = self.repo / "lib/runtime/persistent.sh"
        persistent.write_text(persistent.read_text().replace(
            'FORGE_PERSISTENT_STATE_DIR="/run/lock/proxmox-forge-f131-$uid"',
            f'FORGE_PERSISTENT_STATE_DIR="{self.root / "persistent"}"'))
        configs = self.root / "lxc"
        configs.mkdir()
        for vmid, name in NAMES.items():
            (configs / f"{vmid}.conf").write_text(
                f"hostname: {name}\n" + ("template: 1\n" if vmid == "104" else ""))
        for path in ("lib/lxc/targets/target-records.sh", "lib/lxc/checks/get-environment.sh",
                     "lib/lxc/checks/get-state.sh"):
            script = self.repo / path
            script.write_text(script.read_text().replace("/etc/pve/lxc", str(configs)))

        self.states = self.root / "states"
        self.states.write_text(json.dumps(INITIAL))
        self.calls_file = self.root / "calls"
        self.hooks = self.root / "hooks"
        (self.hooks / "101/update").mkdir(parents=True)
        (self.hooks / "101/update/custom.sh").write_text("exit 99\n")
        self.config = self.repo / "forge.conf"
        self.config.write_text(f'EXCLUDE="excluded"\nHOOKS_DIR="{self.hooks}"\n'
                               f'LOG_DIR="{self.root / "logs"}"\n'
                               "EMAIL_NOTIFICATIONS=true\nPERSISTENT_UPDATE_SESSION=true\n"
                               "CHECK_FORGE_UPDATES_BEFORE_UPDATE=true\n")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for tool in ("pct", "curl", "hostname", "pveversion", "apt-get", "dpkg",
                     "vzdump", "sendmail", "systemctl", "tmux"):
            path = bin_dir / tool
            path.write_text(FAKE)
            path.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "CHECK_FIXTURE": str(self.root)}

    def invoke(self, *args, **extra):
        self.calls_file.unlink(missing_ok=True)
        (self.root / "mail").unlink(missing_ok=True)
        return subprocess.run(["bash", str(self.cli), *args], input="", text=True,
                              capture_output=True, timeout=30, env={**self.env, **extra})

    def calls(self):
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def guest_execs(self):
        return [call for call in self.calls() if call[:2] == ["pct", "exec"]]

    def refreshed(self):
        return [call[2] if call[0] == "pct" else "host" for call in self.calls()
                if call[0] in ("pct", "apt-get") and "APT::Update::Error-Mode=any" in call]

    def messages(self):
        path = self.root / "mail"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def assert_clean(self, mails=0):
        self.assertEqual(len(self.messages()), mails)
        self.assertEqual(json.loads(self.states.read_text()), INITIAL)
        self.assertFalse((self.root / "logs").exists())
        self.assertFalse((self.root / "forbidden").exists())
        self.assertEqual(list(self.cache.iterdir()) if self.cache.exists() else [], [])
        self.assertFalse(any(call[0] == "pct" and call[1] not in
                             ("status", "exec", "start", "shutdown") for call in self.calls()))
        self.assertFalse(any("/usr/bin/update" in call or "autoremove" in call or "-y" in call
                             for call in self.calls()))

    def test_mixed_debian_ubuntu_check_and_notification_use_one_catalog_per_channel(self):
        result = self.invoke("check", "all", "--notify", CHECK_UBUNTU="100")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("Ubuntu 24.04 → 26.04 (resolute)", result.stdout)
        self.assertIn("Debian 12 → 13 (trixie)", result.stdout)
        self.assertIn("Ubuntu 24.04 → 26.04 (resolute)", self.messages()[0])
        self.assertEqual(sum(c[0] == "curl" and "changelogs.ubuntu.com" in c[-1]
                             for c in self.calls()), 2)
        self.assertEqual(sum(c[0] == "curl" and c[-1].endswith("/debian/dists/stable/Release")
                             for c in self.calls()), 1)
        self.assert_clean(mails=1)

    def test_all_selects_host_and_running_eligible_guests_and_reports_only_pending(self):
        result = self.invoke("check", "all")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["host", "100", "101"])
        for expected in ("HOST", "bv.example", "101", "seafile", "5.2.1 → v5.2.2",
                         "Debian 12 → 13 (trixie)", "2 targets", "Custom hooks configured"):
            self.assertIn(expected, result.stdout)
        for omitted in ("current", "offline", "excluded", "template", "later"):
            self.assertNotIn(omitted, result.stdout)
        self.assertEqual(sum(call[0] == "curl" and call[-1].endswith("/debian/dists/stable/Release")
                             for call in self.calls()), 1)
        self.assertEqual(sum(call[0] == "curl" and call[-1].endswith("/ct/trek.sh")
                             for call in self.calls()), 1)
        self.assert_clean()

    def test_custom_detector_reports_pending_without_community_launcher_or_update(self):
        directory = self.hooks / "100/detection"
        directory.mkdir(parents=True)
        (directory / "installed.sh").write_text("echo 1.2.3\n")
        (directory / "available.sh").write_text(
            '[[ "$1" == 1.2.3 ]] || exit 2; echo 1.2.4\n')
        update = self.hooks / "100/update"
        update.mkdir()
        (update / "update.sh").write_text("exit 99\n")
        with self.config.open("a") as fp:
            fp.write("UPDATE_LXC_APPLICATION=false\n")
        result = self.invoke("lxc", "check", "100")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("1.2.3 → 1.2.4", result.stdout)
        self.assertNotIn("Custom hooks configured", result.stdout)
        self.assertEqual(self.refreshed(), ["100"])
        detectors = [call for call in self.guest_execs()
                     if call[4:11] == ["timeout", "-k", "2", "30", "bash", "-s", "--"]]
        self.assertEqual([call[11:] for call in detectors], [[], ["1.2.3"]])
        self.assertFalse(any("head -c 8192" in " ".join(call) for call in self.calls()))
        self.assert_clean()
        with self.config.open("a") as fp:
            fp.write("RUN_UPDATE_HOOKS=false\n")
        result = self.invoke("lxc", "check", "100")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("1.2.3 → 1.2.4", result.stdout)
        self.assertNotIn("Custom hooks configured", result.stdout)
        detectors = [call for call in self.guest_execs()
                     if call[4:11] == ["timeout", "-k", "2", "30", "bash", "-s", "--"]]
        self.assertEqual([call[11:] for call in detectors], [[], ["1.2.3"]])
        self.assert_clean()

    def test_current_custom_application_does_not_report_hook_warning(self):
        directory = self.hooks / "100/detection"
        directory.mkdir(parents=True)
        (directory / "installed.sh").write_text("echo 1.2.3\n")
        (directory / "available.sh").write_text('printf "%s\\n" "$1"; exit 1\n')
        update = self.hooks / "100/update"
        update.mkdir()
        (update / "update.sh").write_text("exit 99\n")
        result = self.invoke("lxc", "check", "100")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("No updates available.", result.stdout)
        self.assertNotIn("Warnings:", result.stdout)
        detectors = [call for call in self.guest_execs()
                     if call[4:11] == ["timeout", "-k", "2", "30", "bash", "-s", "--"]]
        self.assertEqual([call[11:] for call in detectors], [[], ["1.2.3"]])
        self.assert_clean()

    def test_explicit_and_automatic_stopped_targets_restore_original_state(self):
        result = self.invoke("lxc", "check", "offline", "103")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["102", "103"])
        self.assertEqual([call for call in self.calls() if call[:2] in
                          (["pct", "start"], ["pct", "shutdown"])],
                         [["pct", "start", "102"], ["pct", "shutdown", "102"]])
        self.assert_clean()
        with self.config.open("a") as fp:
            fp.write("UPDATE_STOPPED_LXC=true\n")
        result = self.invoke("lxc", "check", "all")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["100", "101", "102", "105"])
        self.assert_clean()

    def test_host_only_and_no_updates_or_no_scope(self):
        result = self.invoke("host", "check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HOST", result.stdout)
        self.assertFalse(any(call[0] == "pct" for call in self.calls()))
        self.assertEqual(self.refreshed(), ["host"])
        result = self.invoke("lxc", "check", "100")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No updates available.", result.stdout)
        self.assertNotIn("current", result.stdout)
        self.assert_clean()

    def test_invalid_entire_selection_fails_before_any_inspection(self):
        for args in (("lxc", "check", "offline", "missing"),
                     ("lxc", "check", "offline", "102"),
                     ("lxc", "check", "offline", "104"),
                     ("lxc", "check", "offline", "all"),
                     ("check", "all", "101"), ("host", "check", "all"), ("lxc", "check")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.guest_execs(), [])
                self.assertEqual(self.refreshed(), [])
                self.assertFalse(any(call[:2] == ["pct", "start"] for call in self.calls()))
        (self.root / "lxc/105.conf").write_text("hostname: current\n")
        result = self.invoke("lxc", "check", "current")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ambiguous", result.stderr)
        self.assert_clean()

    def test_unknown_probe_does_not_hide_other_updates_and_returns_incomplete(self):
        result = self.invoke("check", "all", CHECK_FAILED="100")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("current): Could not determine package update availability", result.stdout)
        self.assertIn("5.2.1 → v5.2.2", result.stdout)
        self.assertIn("check is incomplete", result.stdout.lower())
        self.assert_clean()

    def test_changed_target_and_partial_start_never_inspect_wrong_guest(self):
        result = self.invoke("lxc", "check", "101", "102", CHECK_CHANGED="101", CHECK_START_FAILED="102")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("changed before inspection", result.stdout)
        self.assertIn("Could not temporarily start", result.stdout)
        self.assertEqual(self.refreshed(), [])
        self.assertIn(["pct", "shutdown", "102"], self.calls())
        states = dict(INITIAL, **{"101": "stopped"})
        self.assertEqual(json.loads(self.states.read_text()), states)

    def test_restoration_failure_blocks_remaining_guests(self):
        result = self.invoke("lxc", "check", "102", "105", CHECK_STOP_FAILED="102")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("remaining checks aborted", result.stdout)
        self.assertIn("Not inspected", result.stdout)
        self.assertNotIn(["pct", "start", "105"], self.calls())
        self.assertEqual(self.refreshed(), ["102"])
        self.assertEqual(json.loads(self.states.read_text())["102"], "running")
        self.assertIn("could not restore", result.stderr)

    def test_sigterm_restores_started_guest_and_runtime_state(self):
        process = subprocess.Popen(["bash", str(self.cli), "lxc", "check", "102"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True,
                                   env={**self.env, "CHECK_SLOW": "102"})
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if any(c[:5] == ["pct", "exec", "102", "--", "env"]
                       and "FORGE_INFO_MODE=all" in c for c in self.calls()):
                    break
                time.sleep(0.03)
            else:
                self.fail("inspection never started")
            process.send_signal(signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 143, stderr + stdout)
            self.assertIn(["pct", "shutdown", "102"], self.calls())
            self.assert_clean()
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def test_config_language_stage_flags_and_lock(self):
        with self.config.open("a") as fp:
            fp.write("LANGUAGE=es\nUPDATE_HOST=false\nUPDATE_LXC_PACKAGES=false\n"
                     "UPDATE_LXC_APPLICATION=false\nRUN_UPDATE_HOOKS=false\n")
        result = self.invoke("check", "all")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("Actualizaciones disponibles", result.stdout)
        self.assertIn("Debian 12 → 13", result.stdout)
        self.assertEqual(self.refreshed(), [])
        self.assertFalse(any("head -c 8192" in " ".join(call) for call in self.calls()))
        result = self.invoke("host", "check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("deshabilitadas", result.stderr)
        with self.lock.open("w") as locked:
            fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.invoke("lxc", "check", "100")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("another Forge execution", result.stderr)
            self.assertEqual(self.guest_execs(), [])
        self.assert_clean()

    def test_scheduled_check_execstart_reuses_cli_and_respects_lock(self):
        unit = configparser.ConfigParser(interpolation=None)
        unit.read(ROOT / "systemd/proxmox-forge-check.service")
        executable, *args = shlex.split(unit["Service"]["ExecStart"])
        self.assertEqual(executable, "/opt/proxmox-forge/forge")
        # No authorization to install anything; the automatic check still
        # uses the existing check scope, not the scheduled update allowlist.
        with self.config.open("a") as fp:
            fp.write('SCHEDULED_UPDATE_HOST=false\nSCHEDULED_UPDATE_LXC=""\n')
        result = self.invoke(*args)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["host", "100", "101"])
        self.assert_clean(mails=1)

        # A partial check remains nonzero even when confirmed updates warrant
        # a notification; systemd must not treat it as a complete check.
        result = self.invoke(*args, CHECK_FAILED="100")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assert_clean(mails=1)
        self.assertIn("check is incomplete", self.messages()[0].lower())

        # With no selected targets there is no notification.
        self.config.write_text("UPDATE_HOST=false\nEXCLUDE=100,101,103\nEMAIL_NOTIFICATIONS=true\n")
        result = self.invoke(*args)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("No targets selected", result.stdout)
        self.assertEqual(self.refreshed(), [])
        self.assert_clean()

        # The scheduled check rejects a busy Forge lock without waiting,
        # probing guests, submitting mail or creating update history.
        with self.lock.open("w") as locked:
            fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.invoke(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("another Forge execution", result.stderr)
            self.assertEqual(self.guest_execs(), [])
            self.assertEqual(self.refreshed(), [])
            self.assert_clean()

    def test_notify_all_sends_one_consolidated_report_without_reinspection(self):
        with self.config.open("a") as fp:
            fp.write("NOTIFY_MANUAL=none\nNOTIFY_SCHEDULED=none\n")
        result = self.invoke("check", "all", "--notify")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["host", "100", "101"])
        self.assert_clean(mails=1)
        message = self.messages()[0]
        self.assertTrue(message.startswith("To: root\nSubject: [Proxmox Forge] [CHECK]"))
        headers, body = message.split("\n\n", 1)
        self.assertIn("Content-Type: text/plain; charset=UTF-8", headers)
        for expected in ("bv.example", "seafile", "5.2.1 → v5.2.2",
                         "Debian 12 → 13 (trixie)", "2 targets", "Custom hooks configured"):
            self.assertIn(expected, body)
        self.assertNotIn("current", body)
        self.assertNotIn("Checking available updates (", body)
        self.assertIn("accepted by the local mail transport", result.stderr)
        self.assertEqual(self.calls()[-1], ["sendmail", "-t", "-oi"])

    def test_notify_supported_for_each_scope(self):
        for args, expected in (
                (("host", "check"), ["host"]),
                (("lxc", "check", "all"), ["100", "101"]),
                (("lxc", "check", "offline", "103"), ["102", "103"])):
            with self.subTest(args=args):
                result = self.invoke(*args, "--notify")
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertEqual(self.refreshed(), expected)
                self.assert_clean(mails=1)

    def test_notify_no_confirmed_updates_or_disabled_master_sends_no_mail(self):
        result = self.invoke("lxc", "check", "100", "--notify")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("No updates available.", result.stdout)
        self.assert_clean()
        result = self.invoke("lxc", "check", "100", "--notify", CHECK_FAILED="100")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("No updates confirmed.", result.stdout)
        self.assert_clean()
        self.config.write_text(self.config.read_text().replace(
            "EMAIL_NOTIFICATIONS=true", "EMAIL_NOTIFICATIONS=false"))
        result = self.invoke("check", "all", "--notify")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("disabled by configuration", result.stderr)
        self.assertIn("2 targets", result.stdout)
        self.assert_clean()

    def test_notify_partial_results_preserve_warnings_and_exit_status(self):
        result = self.invoke("check", "all", "--notify", CHECK_FAILED="100")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["host", "100", "101"])
        self.assert_clean(mails=1)
        message = self.messages()[0]
        self.assertIn("bv.example", message)
        self.assertIn("seafile", message)
        self.assertIn("current): Could not determine package update availability.", message)
        self.assertIn("check is incomplete", message.lower())

    def test_notify_mail_failure_is_nonfatal_to_complete_or_incomplete_check(self):
        for failure, expected in (("", 0), ("100", 1)):
            with self.subTest(failure=failure):
                result = self.invoke("check", "all", "--notify", CHECK_FAILED=failure,
                                     CHECK_MAIL_EXIT="75")
                self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
                self.assertIn("notification was not accepted", result.stderr)
                self.assertIn("sendmail exited with status 75", result.stderr)
                self.assertEqual(self.refreshed(), ["host", "100", "101"])
                self.assert_clean(mails=1)

    def test_notify_rejects_duplicate_misplaced_and_invalid_scope_before_inspection(self):
        for args in (("lxc", "check", "101", "--notify", "--notify"),
                     ("lxc", "check", "--notify", "101"),
                     ("lxc", "check", "--notify"),
                     ("lxc", "check", "101", "--unknown", "--notify"),
                     ("lxc", "check", "all", "101", "--notify"),
                     ("lxc", "check", "101", "missing", "--notify"),
                     ("check", "--notify", "all"),
                     ("host", "check", "--notify", "--notify")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.guest_execs(), [])
                self.assertEqual(self.refreshed(), [])
                self.assert_clean()

    def test_notify_uses_configured_language_including_subject(self):
        with self.config.open("a") as fp:
            fp.write("LANGUAGE=es\n")
        result = self.invoke("host", "check", "--notify")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assert_clean(mails=1)
        message = self.messages()[0]
        self.assertIn("Subject: [Proxmox Forge] [CHECK] - actualizaciones disponibles", message)
        self.assertIn("Forge — Actualizaciones disponibles", message)
        self.assertIn("Notificación de actualizaciones aceptada", result.stderr)

    def test_preflight_skip_flags_do_not_disable_check_discovery(self):
        with self.config.open("a") as fp:
            fp.write("UPDATE_LXC_IF_PACKAGES_UPDATE=false\nUPDATE_LXC_IF_APPLICATION_UPDATE=false\n")
        result = self.invoke("lxc", "check", "101")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.refreshed(), ["101"])
        self.assertIn("5.2.1 → v5.2.2", result.stdout)
        self.assertIn("Debian 12 → 13", result.stdout)
        self.assert_clean()

    def test_host_disabled_and_empty_automatic_scope(self):
        self.config.write_text("UPDATE_HOST=false\nEXCLUDE=100,101,103\n")
        result = self.invoke("check", "all")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No targets selected", result.stdout)
        self.assertEqual(self.guest_execs(), [])
        self.assertEqual(self.refreshed(), [])
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
