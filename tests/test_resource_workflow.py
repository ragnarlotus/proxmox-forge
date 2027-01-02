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

from git_fixture import commit_defaults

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
            "lib/cli/bootstrap.sh", "lib/cli/commands.sh", "lib/cli/session.sh",
            "lib/runtime/run-context.sh", "lib/logging/run.sh",
            "lib/workflows/prepare-lxc.sh",
            "lib/config/load.sh", "lib/config/validate.sh",
            "lib/runtime/require-context.sh", "lib/runtime/persistent.sh",
            "lib/runtime/persistent-worker.sh", "lib/lxc/resources/plan.sh", "lib/lxc/checks/readiness.sh", "lib/lxc/checks/inspection.sh",
            "lib/lxc/resources/decisions.sh", "lib/lxc/targets/target-records.sh",
            "lib/lxc/os/plan.sh", "lib/lxc/os/discovery.sh", "lib/runtime/record-fields.sh",
            "lib/lxc/targets/exclusions.sh", "lib/logging/init.sh",
            "lib/logging/write.sh", "lib/i18n/translate.py", "lib/ui/formatting.py",
            "lib/ui/resource-table.py",
            "lib/i18n/en.json", "lib/i18n/es.json", "lib/ui/progress.py",
        ):
            dest = self.repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, dest)
        commit_defaults(self.repo)
        self.cli = self.repo / "forge"
        self.lock = self.root / "lock"
        self.cli.write_text(self.cli.read_text().replace(
            'LOCK_FILE="/run/lock/proxmox-forge.lock"', f'LOCK_FILE="{self.lock}"').replace(
            'RUN_CACHE_ROOT="/run/proxmox-forge"', f'RUN_CACHE_ROOT="{self.root / "cache"}"'))
        self.cache = self.root / "cache"
        persistent = self.repo / "lib/runtime/persistent.sh"
        persistent.write_text(persistent.read_text().replace(
            'FORGE_PERSISTENT_STATE_DIR="/run/lock/proxmox-forge-f131-$uid"',
            f'FORGE_PERSISTENT_STATE_DIR="{self.root / "persistent"}"'))
        self.calls = self.root / "calls"
        self.handoff = self.root / "handoff"
        self.inventory_calls = self.root / "inventory-calls"
        self.hostname_calls = self.root / "hostname-calls"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "TEST_CALLS": str(self.calls), "TEST_HANDOFF": str(self.handoff),
                    "TEST_INVENTORY_CALLS": str(self.inventory_calls),
                    "TEST_HOSTNAME_CALLS": str(self.hostname_calls),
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
        write("lib/lxc/checks/get-info.sh", r'''
printf 'type=lxc vmid=%s name=guest%s state=running template=false os_id=ubuntu os_version=24.04\n' "$1" "$1"
''')
        # Model the launcher separately from application availability.
        write("lib/applications/launcher.sh", r'''
forge_app_inspect_launcher() {
  if [[ "${TEST_NO_UPDATES:-}" == "$1" ]]; then
    printf 'official true false caddy\n'
  else
    printf 'absent false false -\n'
  fi
}
forge_app_load_launcher() {
  read -r FORGE_LAUNCHER_KIND FORGE_LAUNCHER_EXECUTABLE FORGE_LAUNCHER_ADDONS FORGE_LAUNCHER_SLUG <<< "$1"
}
''')
        write(bin_dir / "hostname", r'''
[[ "$1" == -f ]] || exit 98
printf '%s\n' "$1" >> "$TEST_HOSTNAME_CALLS"
printf 'bv.deulos.com\n'
''')
        write("lib/lxc/checks/get-environment.sh", "exit 0")
        write("lib/lxc/targets/get-target.sh", r'''
printf '%s\n' "$*" >> "$TEST_INVENTORY_CALLS"
if [[ "$*" == "--inventory all" ]]; then
  printf 'type=lxc vmid=100 name=%s state=running template=false\n' "${TEST_NAME_100:-guest100}"
  printf 'type=lxc vmid=111 name=guest111 state=running template=false\n'
  exit 0
fi
case "$1" in
  100|guest100) id=100 ;;
  111|guest111) id=111 ;;
  ambiguous) printf 'ERROR: ambiguous LXC name\n' >&2; exit 1 ;;
  *) exit 1 ;;
esac
printf 'type=lxc vmid=%s name=guest%s state=running template=false\n' "$id" "$id"
''')
        write("lib/lxc/checks/get-state.sh", "printf 'running\\n'")
        write("lib/lxc/targets/list-targets.sh", "exit 99")
        write("lib/backup/lxc/conflicts.sh", r'''printf 'conflicts:%s\n' "$*" >> "$TEST_CALLS"''')
        write("lib/preflight/update-availability.sh", r'''
if [[ "${TEST_LOCAL_DETECTION:-}" == true ]]; then
  if [[ "$1" == 100 ]]; then printf 'current hook_decision=current app_slug=@local app_version=1.2.3\n'
  else printf 'hooks hook_decision=run app_slug=@local app_version=2.3.4\n'; fi
elif [[ "${TEST_NO_UPDATES:-}" == "$1" ]]; then
  printf 'current hook_decision=none app_slug=caddy app_version=v2.11.6\n'
else
  printf 'pending hook_decision=none%s\n' "${TEST_APT_INDEX:+ apt_index=$TEST_APT_INDEX}"
fi
''')
        write("lib/lxc/resources/requirements.sh", r'''
printf 'probe:%s\n' "$1" >> "$TEST_CALLS"
if [[ "${TEST_CACHE_PROBE:-}" == true ]]; then
  (umask 077; printf 'definition\n' > "$FORGE_DEFINITION_CACHE/trek.sh")
fi
if [[ "${TEST_FAIL_PROBE:-}" == true ]]; then exit 1; fi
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
source "$(dirname "$0")/../lxc/resources/decisions.sh" || exit 1
[[ "$FORGE_RESOURCE_PLAN_READY" == true ]] || exit 90
[[ "$FORGE_HOST_FQDN" == bv.deulos.com ]] || exit 98
forge_resource_load_plan || exit 91
source "$(dirname "$0")/../lxc/targets/target-records.sh" || exit 1
forge_lxc_load_run_snapshot || exit 96
[[ "$FORGE_LXC_SNAPSHOT_READY" == initial || "$FORGE_LXC_SNAPSHOT_READY" == revalidated ]] || exit 97
if [[ "${TEST_CACHE_PROBE:-}" == true ]]; then
  [[ "$(cat "$FORGE_DEFINITION_CACHE/trek.sh")" == definition ]] || exit 95
  printf '%s\n' "$FORGE_DEFINITION_CACHE" > "$TEST_HANDOFF.cache"
fi
if [[ "${TEST_FAIL_WORKFLOW:-}" == true ]]; then exit 42; fi
if [[ "${FORGE_UI_UNIFIED:-}" == true && "$#" -gt 1 ]]; then
  printf 'preflight=check name=revalidate_scope\n'
  printf 'preflight=check name=root_space\n'
  printf 'space=ok target=111 free_kb=12345 minimum_mb=1024\n'
  printf 'preflight=check name=memory\n'
  printf 'memory=ok target=111 available_kb=12345 minimum_mb=128\n'
  printf 'update_all=start mode=selected update_host=false lxc_targets=2\n'
  printf 'update_all_target=start vmid=100\n'
  printf 'update_all_target=success vmid=100 exit_code=0\n'
  printf 'update_all_target=start vmid=111\n'
  printf 'update_all_target=success vmid=111 exit_code=0\n'
  printf 'result_global status=SUCCESS\n'
fi
printf 'workflow:%s\n' "$*" >> "$TEST_CALLS"
for id in "@{FORGE_PLAN_IDS[@]}"; do
  printf 'decision:%s:%s\n' "$id" "@{FORGE_PLAN_DECISION[$id]}" >> "$TEST_CALLS"
  if [[ -n "@{FORGE_PLAN_APT_INDEX[$id]}" ]]; then
    printf 'index:%s:%s\n' "$id" "@{FORGE_PLAN_APT_INDEX[$id]}" >> "$TEST_CALLS"
  fi
  if [[ "@{FORGE_PLAN_APP_VERSION[$id]}" != "-" ]]; then
    printf 'version:%s:%s:%s\n' "$id" "@{FORGE_PLAN_APP_SLUG[$id]}" "@{FORGE_PLAN_APP_VERSION[$id]}" >> "$TEST_CALLS"
  fi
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

    def test_compact_preflight_and_update_share_one_presenter(self):
        gate = self.root / "probe-gate"
        env = {**self.env, "TEST_PROBE_GATE": str(gate), "FORGE_OUTPUT_MODE": "compact",
               "NO_COLOR": "1"}
        cmd = ["bash", str(self.cli), "lxc", "update", "100", "111"]
        master, slave = pty.openpty()
        proc = subprocess.Popen(cmd, env=env, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        output = bytearray()

        def wait_for(marker):
            deadline = time.monotonic() + 15
            while marker not in output and time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        output.extend(os.read(master, 65536))
                    except OSError:
                        break
            self.assertIn(marker, output, output.decode(errors="replace"))

        try:
            wait_for(b"[1/2] Checking resource requirements: LXC 100 (guest100)")
            self.assertIsNone(proc.poll())
            self.assertNotIn(b"Authorize the necessary", output)
            gate.touch()
            wait_for(b"Authorize the necessary permanent resource increases?")
            self.assertFalse(any(event.startswith("workflow:") for event in self.events()))
            os.write(master, b"y\n")
            wait_for(b"100%")
            self.assertEqual(proc.wait(timeout=20), 0)
            while True:
                try:
                    ready, _, _ = select.select([master], [], [], 0.1)
                    if not ready:
                        break
                    output.extend(os.read(master, 65536))
                except OSError:
                    break
            self.assertEqual(output.count(b"Forge \xe2\x80\x94 System update"), 1)
            self.assertEqual(output.count(b"Preflight checks"), 1)
            self.assertIn(b"Checking free disk space", output)
            self.assertIn(b"Checking available memory", output)
            self.assertNotIn(b"space=ok", output)
            self.assertNotIn(b"memory=ok", output)
            self.assertIn(b"Forge run duration:", output)
            self.assertIn(b"forge history", output)
            self.assertEqual(self.events(), ["conflicts:100 111", "probe:100", "probe:111",
                                             "workflow:selected 100 111", "decision:100:approved",
                                             "decision:111:ready"])
            logs = list((self.root / "logs").glob("*/runs/*.log"))
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].read_text().count("event=run_end"), 1)
            self.assertIn("exit_code=0", logs[0].read_text())
            self.assertEqual(self.lock.read_text(), "")
        finally:
            gate.touch()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            os.close(master)

    def test_no_updates_skip_is_frozen_before_persistent_handoff(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="", TEST_NO_UPDATES="100")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("probe:100", self.events())
        self.assertIn("reason=no_updates_available", self.lock.read_text())
        self.assertIn("app_slug=caddy app_version=v2.11.6", self.lock.read_text())
        handoff = self.handoff.read_text().strip()
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("decision:100:skip", self.events())
        self.assertIn("decision:111:ready", self.events())
        self.assertIn("version:100:caddy:v2.11.6", self.events())
        self.assertNotIn("probe:100", self.events())

    def test_local_identity_and_version_survive_persistent_handoff(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="", TEST_LOCAL_DETECTION="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("app_slug=@local app_version=1.2.3 decision=skip", self.lock.read_text())
        self.assertIn("app_slug=@local app_version=2.3.4 decision=ready", self.lock.read_text())
        handoff = self.handoff.read_text().strip()
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("version:100:@local:1.2.3", self.events())
        self.assertIn("version:111:@local:2.3.4", self.events())

    def test_verified_index_evidence_survives_persistent_handoff(self):
        self.config(persistent=True)
        token = "a" * 64 + ":" + "b" * 64
        result = self.invoke("update", "all", answers="y\n", TEST_APT_INDEX=token)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("apt_index=" + token, self.lock.read_text())
        handoff = self.handoff.read_text().strip()
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("index:100:" + token, self.events())
        self.assertIn("index:111:" + token, self.events())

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
                                        "workflow:scheduled 100,111", "decision:100:skip", "decision:111:ready"])

    def test_scheduled_mixed_names_resolved_before_dispatch(self):
        self.config(extra='SCHEDULED_UPDATE_LXC="guest100, 111"\n')
        result = self.invoke("update", "scheduled")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("workflow:scheduled 100,111", self.events())

    def test_scheduled_resolution_errors_block_entire_scope(self):
        for targets in ("100,guest100", "guest111,missing", "ambiguous"):
            with self.subTest(targets=targets):
                self.config(extra=f'SCHEDULED_UPDATE_HOST=true\nSCHEDULED_UPDATE_LXC="{targets}"\n')
                result = self.invoke("update", "scheduled")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no updates started", result.stderr)
                self.assertEqual(self.events(), [])

    def test_cache_lifecycle_direct_failure_and_abandoned_runs(self):
        self.cache.mkdir(mode=0o700)
        stale = self.cache / "20261128T100000-1234"
        stale.mkdir(mode=0o700)
        (stale / "old.sh").write_text("old")
        outside = self.root / "unrelated"
        outside.write_text("keep")
        (stale / "link").symlink_to(outside)
        result = self.invoke("update", "all", TEST_CACHE_PROBE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertEqual(outside.read_text(), "keep")
        result = self.invoke("update", "all", TEST_CACHE_PROBE="true", TEST_FAIL_WORKFLOW="true")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_inventory_collected_once_per_foreground_and_worker(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        handoff = self.handoff.read_text().strip()
        self.assertEqual(self.inventory_calls.read_text().splitlines(), ["--inventory all"])
        self.assertIn("inventory\ttype=lxc vmid=100", self.lock.read_text())
        self.assertFalse(self.hostname_calls.exists())
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.inventory_calls.read_text().splitlines(),
                         ["--inventory all", "--inventory all"])
        self.assertEqual(self.hostname_calls.read_text().splitlines(), ["-f"])
        self.assertEqual(len(list((self.root / "logs" / "bv.deulos.com" / "runs").glob("*.log"))), 1)

    def test_worker_rejects_changed_identity_before_mutation(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        handoff = self.handoff.read_text().strip()
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true",
                             TEST_NAME_100="changed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed identity or state", result.stderr)
        self.assertFalse(any(event.startswith("workflow:") for event in self.events()))

    def test_persistent_worker_reuses_exact_foreground_cache(self):
        self.config(persistent=True)
        result = self.invoke("update", "all", answers="y\n", TEST_CACHE_PROBE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        handoff = self.handoff.read_text().strip()
        directory = self.cache / handoff / "community-scripts"
        self.assertEqual((directory / "trek.sh").read_text(), "definition\n")
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / "trek.sh").stat().st_mode & 0o777, 0o600)
        result = self.invoke("update", "all", FORGE_PERSISTENT_INNER="1",
                             FORGE_RESOURCE_HANDOFF=handoff, TEST_WORKER_SCOPE="true",
                             TEST_CACHE_PROBE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(str(self.handoff) + ".cache").read_text().strip(), str(directory))
        self.assertEqual(list(self.cache.iterdir()), [])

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
