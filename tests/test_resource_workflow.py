#!/usr/bin/env python3
"""Exercise public CLI authorization and single-use persistent handoff."""
import os
import pty
import select
import time
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ResourceWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-resource-workflow-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        for path in (
            "forge", "forge.conf.default", "lib/config/get.sh",
            "lib/config/load.sh", "lib/config/validate.sh",
            "lib/runtime/require-context.sh", "lib/runtime/persistent.sh",
            "lib/runtime/persistent-worker.sh", "lib/lxc/resource-plan.sh",
            "lib/lxc/resource-decisions.sh", "lib/logging/init.sh",
            "lib/logging/write.sh", "lib/i18n/translate.py",
            "lib/i18n/en.json", "lib/i18n/es.json",
        ):
            dest = self.repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, dest)
        self.cli = self.repo / "forge"
        self.lock = self.root / "lock"
        self.cli.write_text(self.cli.read_text().replace(
            'LOCK_FILE="/run/lock/proxmox-forge.lock"', f'LOCK_FILE="{self.lock}"'))
        persistent = self.repo / "lib/runtime/persistent.sh"
        persistent.write_text(persistent.read_text().replace(
            'FORGE_PERSISTENT_STATE_DIR="/run/lock/proxmox-forge-f131-$uid"',
            f'FORGE_PERSISTENT_STATE_DIR="{self.root / "persistent"}"'))
        self.calls = self.root / "calls"
        self.handoff = self.root / "handoff"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "TEST_CALLS": str(self.calls), "TEST_HANDOFF": str(self.handoff),
                    "TEST_SERVER": str(self.root / "server"),
                    "TEST_ACTIVE": str(self.root / "active"), "FORGE_OUTPUT_MODE": "full"}
        for var in ("FORGE_PERSISTENT_INNER", "FORGE_RESOURCE_HANDOFF", "TMUX",
                    "FORGE_RESOURCE_PLAN_READY", "FORGE_SELF_UPDATE_REEXEC"):
            self.env.pop(var, None)
        def write(path, body):
            dest = self.repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("#!/bin/bash\nset -u\n" + body + "\n")
            dest.chmod(0o755)
        write("lib/lxc/get-environment.sh", "exit 0")
        write("lib/lxc/get-target.sh", r'''
case "$1" in
  100|guest100) id=100 ;;
  111|guest111) id=111 ;;
  *) exit 1 ;;
esac
printf 'type=lxc vmid=%s name=guest%s state=running template=false\n' "$id" "$id"
''')
        write("lib/lxc/get-state.sh", "printf 'running\\n'")
        write("lib/lxc/list-targets.sh", r'''
for id in 100 111; do
  if [[ $# == 3 && ",$3," != *",$id,"* ]]; then continue; fi
  printf 'type=lxc vmid=%s name=guest%s state=running template=false\n' "$id" "$id"
done
''')
        write("lib/config/conflicts.sh", r'''printf 'conflicts:%s\n' "$*" >> "$TEST_CALLS"''')
        write("lib/lxc/resource-requirements.sh", r'''
printf 'probe:%s\n' "$1" >> "$TEST_CALLS"
if [[ -n "${TEST_PROBE_GATE:-}" ]]; then
  while [[ ! -e "$TEST_PROBE_GATE" ]]; do sleep 0.05; done
fi
if [[ "$1" == 100 ]]; then
  printf 'resources=insufficient vmid=100 current_cores=1 required_cores=2 current_memory_mb=2048 required_memory_mb=4096 current_disk=6G current_disk_bytes=6442450944 required_disk_gib=8\n'
else
  exit 2
fi
''')
        workflow = r'''
source "$(dirname "$0")/../lxc/resource-decisions.sh" || exit 1
[[ "$FORGE_RESOURCE_PLAN_READY" == true ]] || exit 90
forge_resource_load_plan || exit 91
printf 'workflow:%s\n' "$*" >> "$TEST_CALLS"
for id in "@{FORGE_PLAN_IDS[@]}"; do
  printf 'decision:%s:%s\n' "$id" "@{FORGE_PLAN_DECISION[$id]}" >> "$TEST_CALLS"
done
'''.replace('@{', '$' + '{')
        write("lib/workflows/update-all.sh", workflow)
        write("lib/lxc/update.sh", workflow)
        write(bin_dir / "tmux", r'''
case " $* " in
  *" has-session "*) [[ -e "$TEST_ACTIVE" ]] ;;
  *" show-options "*) [[ -e "$TEST_SERVER" ]] ;;
  *" new-session "*)
    printf 'session\n' >> "$TEST_CALLS"
    for arg in "$@"; do
      case "$arg" in FORGE_RESOURCE_HANDOFF=*) printf '%s\n' "@{arg#*=}" > "$TEST_HANDOFF";; esac
    done
    touch "$TEST_ACTIVE" ;;
  *" set-option "*) exit 0 ;;
  *" attach-session "*) exit 0 ;;
  *) exit 92 ;;
esac
'''.replace('@{', '$' + '{'))
        write(bin_dir / "systemd-run", r'''
printf 'systemd\n' >> "$TEST_CALLS"
touch "$TEST_SERVER"
''')
        write(bin_dir / "systemctl", r'''
printf 'ActiveState=active\nMainPID=1234\nControlGroup=/system.slice/proxmox-forge-f131-%s.service\n' "$(id -u)"
''')
        write(bin_dir / "grep", r'''
if [[ "$*" == *"/system.slice/proxmox-forge-f131-"* && "$*" == *"/cgroup"* ]]; then
  [[ "@{TEST_WORKER_SCOPE:-}" == true ]]
else
  exec /usr/bin/grep "$@"
fi
'''.replace('@{', '$' + '{'))
        self.config()

    def config(self, persistent=False, extra=""):
        (self.repo / "forge.conf").write_text(
            f'LOG_DIR="{self.root / "logs"}"\n'
            'CHECK_FORGE_UPDATES_BEFORE_UPDATE=false\n'
            f'PERSISTENT_UPDATE_SESSION={str(persistent).lower()}\n'
            'EMAIL_NOTIFICATIONS=false\n' + extra)

    def invoke(self, *args, answers=None, **extra):
        cmd = ["bash", str(self.cli), *args]
        env = {**self.env, **extra}
        if answers is None:
            return subprocess.run(cmd, env=env, input="", text=True, capture_output=True, timeout=30)
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen(cmd, env=env, stdin=slave,
                                    stdout=slave, stderr=subprocess.PIPE, text=True)
            os.write(master, answers.encode())
            _, stderr = proc.communicate(timeout=30)
            return subprocess.CompletedProcess(cmd, proc.returncode, "", stderr)
        finally:
            os.close(slave)
            os.close(master)

    def events(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_preflight_is_visible_before_slow_probe_finishes(self):
        gate = self.root / "probe-gate"
        env = {**self.env, "TEST_PROBE_GATE": str(gate)}
        cmd = ["bash", str(self.cli), "update", "all"]
        with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            seen = bytearray()
            try:
                deadline = time.monotonic() + 10
                marker = b"[1/2] Checking resource requirements: LXC 100 (guest100)"
                while marker not in seen and time.monotonic() < deadline:
                    ready, _, _ = select.select([proc.stderr], [], [], 0.1)
                    if ready:
                        data = os.read(proc.stderr.fileno(), 65536)
                        if not data:
                            break
                        seen.extend(data)
                self.assertIn(b"Preflight checks", seen)
                self.assertIn(b"Selecting LXC targets", seen)
                self.assertIn(b"Checking recovery protection", seen)
                self.assertIn(marker, seen)
                self.assertIsNone(proc.poll())
                self.assertFalse(any(event.startswith("workflow:") for event in self.events()))
            finally:
                gate.touch()
                stdout, stderr = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, (seen + stderr).decode())
            self.assertIn(b"[2/2] Checking resource requirements: LXC 111 (guest111)", seen + stderr)

    def test_legacy_scripts_require_explicit_migration(self):
        directory = self.repo / "scripts.d" / "100"
        directory.mkdir(parents=True)
        (directory / "old.sh").write_text("#!/bin/bash\nexit 0\n")
        result = self.invoke("lxc", "update", "100")
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("migrate legacy scripts.d/100/*.sh", result.stderr)
        self.assertEqual(self.events(), [])
        result = self.invoke("lxc", "update", "111")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("workflow:111", self.events())

    def test_manual_batch_plans_before_workflow(self):
        result = self.invoke("lxc", "update", "guest100", "111", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events(), ["conflicts:100 111", "probe:100", "probe:111",
                                        "workflow:selected 100 111", "decision:100:approved",
                                        "decision:111:ready"])
        self.assertEqual(self.lock.read_text(), "")

    def test_single_name_resolves_canonical_id(self):
        result = self.invoke("lxc", "update", "guest100", answers="n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events(), ["conflicts:100", "probe:100", "workflow:100", "decision:100:skip"])

    def test_scheduled_cannot_authorize(self):
        self.config(extra='SCHEDULED_UPDATE_LXC="100,111"\n')
        result = self.invoke("update", "scheduled", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Authorize the necessary", result.stderr)
        self.assertEqual(self.events(), ["conflicts:100 111", "probe:100", "probe:111",
                                        "workflow:scheduled", "decision:100:skip", "decision:111:ready"])

    def test_persistent_handoff_consumed_once(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events(), ["conflicts:100 111", "probe:100", "probe:111", "systemd", "session"])
        handoff = self.handoff.read_text().strip()
        self.assertIn("resource_plan_complete", self.lock.read_text())
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events().count("probe:100"), 1)
        self.assertEqual(self.events().count("probe:111"), 1)
        self.assertNotIn("Checking resource requirements:", result.stderr)
        self.assertEqual(self.events()[-4:], ["conflicts:100 111", "workflow:all",
                                              "decision:100:approved", "decision:111:ready"])
        self.assertEqual(self.lock.read_text(), "")
        replay = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertNotEqual(replay.returncode, 0)
        self.assertIn("missing or stale persistent resource authorization", replay.stderr)
        self.assertEqual(self.events().count("workflow:all"), 1)

    def test_persistent_handoff_rejects_changed_configuration(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        handoff = self.handoff.read_text().strip()
        self.config(persistent=True, extra="LXC_UPDATE_TEMP_CORES=4\n")
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing or stale persistent resource authorization", result.stderr)
        self.assertNotIn("workflow:all", self.events())


if __name__ == "__main__":
    unittest.main()
