#!/usr/bin/env python3
"""F207: verify single execution of mutating stages by the real LXC orchestrator."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

# The real update.sh is symlinked into an isolated layout. All of its normal
# relative helper paths point to test doubles; no host or guest can be changed.
HELPER = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import sys

name = sys.argv[1]
args = sys.argv[2:]
calls = Path(os.environ["FORGE_TEST_CALLS"])

def record(component, arguments=None):
    with calls.open("a") as handle:
        handle.write(json.dumps({"component": component, "args": arguments or []}) + "\n")

if name == "get-target.sh":
    state = os.environ.get("FORGE_TEST_INITIAL_STATE", "running")
    print(f"type=lxc vmid=111 name=share state={state} template=false")
elif name == "get-state.sh":
    path = Path(os.environ["FORGE_TEST_STATE_FILE"])
    print(path.read_text().strip() if path.exists() else
          os.environ.get("FORGE_TEST_INITIAL_STATE", "running"))
elif name == "init.sh":
    path = Path(os.environ["FORGE_TEST_LOG"])
    path.touch()
    print(path)
elif name == "write.sh":
    pass
elif name == "capture.sh":
    if len(args) < 4 or args[2] != "--" or args[3] not in ("bash", "pct"):
        sys.exit("invalid simulated capture command")
    record("capture", [args[1]])
    sys.exit(subprocess.run(args[3:], check=False).returncode)
elif name == "check-requirements.sh":
    record("requirements")
    print("requirements=ok vmid=111 name=share state=running "
          "template=false package_manager=apt application_updater=/usr/bin/update")
elif name == "temporary.sh":
    operation,vmid,state_path=args[:3]
    record("resource_"+operation, args)
    state=Path(state_path)
    if operation == "apply":
        state.write_text("111 2 1024 4 4096\\n")
        if os.environ.get("FORGE_TEST_RESOURCE_APPLY_FAIL") == "true":
            sys.exit(42)
    elif operation == "restore":
        state.write_text("")
    else:
        sys.exit(96)
else:
    components = {
        "create.sh": "backup",
        "update.sh": "os",
        "application.sh": "application",
        "hooks.sh": "custom",
        "health.sh": "health",
        "fstrim.sh": "fstrim",
        "reboot-required.sh": "reboot",
        "held-packages.sh": "held",
        "recover.sh": "recover",
        "permanent.sh": "permanent",
        "migrate.sh": "migration",
        "migration-coverage.sh": "migration_coverage",
    }
    if name not in components:
        print(f"unexpected helper: {name}", file=sys.stderr)
        sys.exit(99)

    component = components[name]
    if name == "hooks.sh":
        component = {"pre-update": "pre-hook", "update": "custom", "post-update": "post-hook"}[args[2]]
    record(component, args)
    if os.environ.get("FORGE_TEST_PACKAGE_STATE"):
        changes = json.loads(os.environ.get("FORGE_TEST_PACKAGE_CHANGES", "{}"))
        if component in changes:
            Path(os.environ["FORGE_TEST_PACKAGE_STATE"]).write_text(changes[component])
    identity_path = os.environ.get("FORGE_TEST_OS_IDENTITY")
    if identity_path:
        version = None
        if component == "migration":
            version = "13"
        elif component == "application":
            version = os.environ.get("FORGE_TEST_POST_APP_OS")
        elif component == "recover" and os.environ.get("FORGE_TEST_FAIL_RECOVERY") != "true":
            version = "12"
        if version:
            codename = {"12": "bookworm", "13": "trixie"}.get(version, "unknown")
            Path(identity_path).write_text(
                f'ID=debian\nVERSION_ID="{version}"\nVERSION_CODENAME={codename}\n')
    if component == os.environ.get("FORGE_TEST_FAIL_STAGE") or (
        component == "recover" and os.environ.get("FORGE_TEST_FAIL_RECOVERY") == "true"
    ):
        sys.exit(int(os.environ.get("FORGE_TEST_FAIL_CODE", "42")))

    if component == "backup":
        print("backup=success vmid=111 storage=backups "
              "volume=backups:backup/vzdump-lxc-111-test.tar.zst")
    elif component == "reboot":
        print("reboot_required=yes type=lxc vmid=111 marker=yes")
    elif component == "held":
        pass
"""


class ExactlyOnceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge-once-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bin_path = self.root / "bin"
        bin_path.mkdir()
        pct = bin_path / "pct"
        pct.write_text(
            '#!/usr/bin/env python3\n'
            'import json,os,sys\n'
            'from pathlib import Path\n'
            'args=sys.argv[1:]\n'
            'if not args: sys.exit(91)\n'
            'action=args[0]\n'
            'state=Path(os.environ["FORGE_TEST_STATE_FILE"])\n'
            'log=Path(os.environ["FORGE_TEST_CALLS"])\n'
            'with log.open("a") as out:\n'
            '    out.write(json.dumps({"component":"pct","args":args}) + "\\n")\n'
            'if action=="start": state.write_text("running")\n'
            'elif action=="shutdown": state.write_text("stopped")\n'
            'elif action=="exec":\n'
            '    if args[3:] == ["cat", "/etc/os-release"]:\n'
            '        print(Path(os.environ["FORGE_TEST_OS_IDENTITY"]).read_text(), end="")\n'
            '    elif args[3:4] == ["dpkg-query"] and os.environ.get("FORGE_TEST_PACKAGE_STATE"):\n'
            '        print(Path(os.environ["FORGE_TEST_PACKAGE_STATE"]).read_text(), end="")\n'
            'else: sys.exit(92)\n',
            encoding="utf-8",
        )
        pct.chmod(0o755)
        lib = self.root / "lib"

        paths = [
            "lxc/update.sh", "config/get.sh", "lxc/targets/get-target.sh", "runtime/record-fields.sh", "lxc/checks/readiness.sh",
            "lxc/update/lifecycle.sh", "lxc/update/protection.sh", "lxc/update/stages.sh",
            "lxc/update/postflight.sh", "lxc/update/outcome.sh", "lxc/os/migrate.sh",
            "lxc/os/identity.py", "results/os.sh",
            "lxc/checks/get-state.sh", "lxc/checks/check-requirements.sh",
            "backup/lxc/create.sh", "backup/lxc/migration-coverage.sh",
            "lxc/recover.sh", "lxc/resources/temporary.sh", "lxc/resources/permanent.sh", "lxc/resources/decisions.sh", "postflight/reboot-required.sh", "package-managers/apt/held-packages.sh", "package-managers/apt/update.sh",
            "lxc/update/application.sh", "lxc/scripts/hooks.sh", "lxc/scripts/script-files.sh",
            "lxc/update/fstrim.sh", "lxc/checks/health.sh",
            "logging/init.sh", "logging/capture.sh", "logging/write.sh",
            "results/record.sh", "results/log-analysis.py", "ui/table.py", "results/apt.sh", "results/application.sh",
            "notifications/send.py",
        ]
        for path in paths:
            target = lib / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if path in ("lxc/os/identity.py", "results/os.sh",
                        "lxc/update/lifecycle.sh", "lxc/update/protection.sh", "lxc/update/stages.sh",
                        "lxc/update/postflight.sh", "lxc/update/outcome.sh", "lxc/update.sh", "lxc/checks/readiness.sh", "runtime/record-fields.sh", "lxc/resources/decisions.sh", "lxc/scripts/script-files.sh", "results/record.sh", "results/log-analysis.py", "ui/table.py", "notifications/send.py"):
                target.symlink_to(ROOT / "lib" / path)
            elif path == "results/application.sh":
                target.write_text(
                    'FORGE_APP_BEFORE="-"; FORGE_APP_AFTER="-"; FORGE_APP_REPOSITORY="-"; FORGE_APP_FINISHED=false\n'
                    'forge_app_begin() {\n'
                    '  if [[ -n "${FORGE_TEST_APP_CALLS:-}" ]]; then printf "%s|%s\\n" "${3:-}" "${4:--}" >> "$FORGE_TEST_APP_CALLS"; fi\n'
                    '  FORGE_APP_BEFORE="${4:--}"\n'
                    '  if [[ "$FORGE_APP_BEFORE" == "-" ]]; then FORGE_APP_BEFORE="${FORGE_TEST_APP_BEFORE:-1.0}"; fi\n'
                    '  FORGE_APP_REPOSITORY="${FORGE_TEST_APP_REPOSITORY:-https://github.com/pi-hole/pi-hole}"\n'
                    '}\n'
                    'forge_app_builtin_changed() {\n'
                    '  [[ "${FORGE_TEST_APP_AFTER:-2.0}" != "-" && "$2" != "-" ]] || return 2\n'
                    '  [[ "${FORGE_TEST_APP_AFTER:-2.0}" != "$2" ]]\n'
                    '}\n'
                    'forge_app_finalize() {\n'
                    '  [[ "$FORGE_APP_FINISHED" == true ]] && return 0\n'
                    '  FORGE_APP_FINISHED=true\n'
                    '  FORGE_APP_AFTER="${FORGE_TEST_APP_AFTER:-2.0}"\n'
                    '  if [[ -n "${FORGE_TEST_FAIL_STAGE:-}" && "${FORGE_TEST_FAIL_RECOVERY:-}" != true && "${FORGE_TEST_FAIL_STAGE}" != fstrim && "${FORGE_TEST_FAIL_STAGE}" != held && "${FORGE_TEST_FAIL_STAGE}" != reboot ]]; then\n'
                    '    FORGE_APP_AFTER="$FORGE_APP_BEFORE"\n'
                    '  fi\n'
                    '  if [[ "${FORGE_RESULTS_AGGREGATE:-}" == bulk && -n "${FORGE_APP_RESULT_FILE:-}" ]]; then\n'
                    '    printf "%s\\t%s\\t%s\\n" "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY" > "$FORGE_APP_RESULT_FILE"\n'
                    '  fi\n'
                    '}\n', encoding="utf-8",
                )
            elif path == "results/apt.sh":
                target.write_text(
                    f'source "{ROOT / "lib/results/apt.sh"}"\n'
                    'FORGE_APT_DIR=""; FORGE_APT_ACTIVE=false\n'
                    'FORGE_APT_COUNT="-"; FORGE_APT_FINISHED=false\n'
                    'forge_apt_snapshot_sorted() { printf "package\\t1.0\\n" > "$2"; }\n'
                    'forge_apt_state_changed() { return "${FORGE_TEST_BUILTIN_APT_STATUS:-0}"; }\n'
                    'forge_apt_begin() { :; }\n'
                    'forge_apt_cleanup() { :; }\n'
                    'forge_apt_finalize() {\n'
                    '  [[ "$FORGE_APT_FINISHED" == true ]] && return 0\n'
                    '  FORGE_APT_FINISHED=true\n'
                    '  if [[ "$FORGE_APT_ACTIVE" == true ]]; then\n'
                    '    FORGE_APT_COUNT="${FORGE_TEST_APT_COUNT:-2}"\n'
                    '    if [[ -n "${FORGE_TEST_FAIL_STAGE:-}" && "${FORGE_TEST_FAIL_RECOVERY:-}" != true && "${FORGE_TEST_FAIL_STAGE}" != fstrim && "${FORGE_TEST_FAIL_STAGE}" != held && "${FORGE_TEST_FAIL_STAGE}" != reboot ]]; then\n'
                    '      FORGE_APT_COUNT="${FORGE_TEST_ROLLED_BACK_APT_COUNT:-0}"\n'
                    '    fi\n'
                    '  fi\n'
                    '  if [[ "${FORGE_RESULTS_AGGREGATE:-}" == bulk && -n "${FORGE_APT_RESULT_FILE:-}" ]]; then\n'
                    '    printf "%s\\n" "$FORGE_APT_COUNT" > "$FORGE_APT_RESULT_FILE"\n'
                    '  fi\n'
                    '}\n', encoding="utf-8",
                )
            elif path == "config/get.sh":
                target.write_text(
                    'config_get() {\n'
                    '  declare -gA CONFIG=(\n'
                    '    [EMAIL_NOTIFICATIONS]="${FORGE_TEST_EMAIL_NOTIFICATIONS:-false}"\n'
                    '    [NOTIFY_MANUAL]="${FORGE_TEST_NOTIFY_MANUAL:-errors}"\n'
                    '    [NOTIFY_SCHEDULED]="${FORGE_TEST_NOTIFY_SCHEDULED:-all}"\n'
                    '    [LOG_DIR]="$FORGE_TEST_LOG_DIR"\n'
                    '    [LOG_KEEP]=8\n'
                    '    [HOOKS_DIR]="$FORGE_TEST_SCRIPTS"\n'
                    '    [RUN_UPDATE_HOOKS]="$FORGE_TEST_CUSTOM_SCRIPTS"\n'
                    '    [UPDATE_STOPPED_LXC]="${FORGE_TEST_UPDATE_STOPPED_LXC:-false}"\n'
                    '    [UPDATE_LXC_PACKAGES]="$FORGE_TEST_OS"\n'
                    '    [UPDATE_LXC_APPLICATION]="$FORGE_TEST_APPLICATION"\n'
                    '    [CREATE_BACKUP_BEFORE_LXC_UPDATE]=true\n'
                    '    [ROLLBACK_ON_FAILURE]=true\n'
                    '    [HEALTH_CHECK]=true\n'
                    '    [HEALTH_SCRIPTS_DIR]="$FORGE_TEST_HEALTH_DIR"\n'
                    '    [MIN_RAM_AVAILABLE_MB]=128\n'
                    '    [LXC_UPDATE_TEMP_CORES]="${FORGE_TEST_TEMP_CORES:-0}"\n'
                    '    [LXC_UPDATE_TEMP_MEMORY_MB]="${FORGE_TEST_TEMP_MEMORY_MB:-0}"\n'
                    '  )\n'
                    '}\n', encoding="utf-8",
                )
            else:
                target.write_text(
                    '#!/bin/bash\n'
                    'exec python3 "$FORGE_TEST_HELPER" "$(basename "$0")" "$@"\n',
                    encoding="utf-8",
                )

        self.helper = self.root / "helper.py"
        self.helper.write_text(HELPER, encoding="utf-8")
        guard = self.root / "guard.sh"
        guard.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        script_dir = self.root / "custom" / "111" / "update"
        script_dir.mkdir(parents=True)
        (script_dir / "01-example.sh").write_text(
            "#!/bin/bash\nexit 0\n", encoding="utf-8"
        )
        self.calls_path = self.root / "calls.jsonl"
        self.env = os.environ.copy()
        self.env.update({
            "FORGE_RUNTIME_GUARD": str(guard),
            "PATH": f"{bin_path}:{os.environ['PATH']}",
            "FORGE_TEST_STATE_FILE": str(self.root / "guest-state"),
            "FORGE_LXC_BACKUP_PREFLIGHT_OK": "true",
            "FORGE_TEST_HELPER": str(self.helper),
            "FORGE_TEST_CALLS": str(self.calls_path),
            "FORGE_TEST_LOG": str(self.root / "update.log"),
            "FORGE_TEST_LOG_DIR": str(self.root),
            "FORGE_TEST_SCRIPTS": str(self.root / "custom"),
            "FORGE_TEST_HEALTH_DIR": str(self.root / "health"),
            "FORGE_TEST_OS": "true",
            "FORGE_TEST_APPLICATION": "true",
            "FORGE_TEST_CUSTOM_SCRIPTS": "true",
        })

    def invoke(self, selection_mode="explicit", **overrides):
        env = {**self.env, **{key: str(value) for key, value in overrides.items()}}
        if not any(key in overrides for key in ("FORGE_RUNTIME_CONFIG_READY", "FORGE_RESOURCE_PLAN_READY")):
            plan = self.root / "default-resource-plan"
            state = env.get("FORGE_TEST_INITIAL_STATE", "running")
            hook = "run" if env["FORGE_TEST_CUSTOM_SCRIPTS"] == "true" else "disabled"
            plan.write_text(
                f"plan\tresource_plan vmid=111 name=share initial_state={state} "
                f"hook_decision={hook} decision=ready reason=not_community_scripts\n"
                "meta\tresource_plan_complete\ttrue\n")
            env.update(FORGE_RESOURCE_PLAN_READY="true", FORGE_LOCK_FILE=str(plan))
        result = subprocess.run(
            ["bash", str(self.root / "lib/lxc/update.sh"), "111", selection_mode],
            cwd=self.root, env=env, capture_output=True, text=True, check=False,
        )
        calls = [
            json.loads(line)
            for line in self.calls_path.read_text().splitlines()
        ] if self.calls_path.exists() else []
        steps = [c["component"] for c in calls
                 if c["component"] not in ("capture", "requirements")]
        return result, steps, calls

    def resource_plan(self, decision="approved", state="running"):
        plan = self.root / "resource-plan"
        reason = "permanent_increase_authorized" if decision == "approved" else "insufficient_resources"
        inc = ("2", "4096", "8") if decision == "approved" else ("0", "0", "0")
        row = (f"resource_plan vmid=111 name=share initial_state={state} hook_decision=run decision={decision} reason={reason} "
               "current_cores=1 required_cores=2 current_memory_mb=2048 required_memory_mb=4096 "
               "current_disk=6G current_disk_bytes=6442450944 required_disk_gib=8 "
               f"increase_cores={inc[0]} increase_memory_mb={inc[1]} increase_disk_gib={inc[2]}")
        plan.write_text(f"plan\t{row}\nmeta\tresource_plan_complete\ttrue\n")
        return {"FORGE_RESOURCE_PLAN_READY": "true", "FORGE_LOCK_FILE": str(plan)}

    def migration_plan(self):
        plan = self.root / "migration-plan"
        identity = self.root / "os-release"
        identity.write_text('ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n')
        self.env["FORGE_TEST_OS_IDENTITY"] = str(identity)
        plan.write_text(
            "plan\tresource_plan vmid=111 name=share initial_state=running hook_decision=run "
            "os_decision=approved os_from=12 os_target=13 os_codename=trixie "
            "os_reasons=installer_target_declared decision=ready reason=not_community_scripts\n"
            "meta\tresource_plan_complete\ttrue\n")
        return {"FORGE_RESOURCE_PLAN_READY": "true", "FORGE_LOCK_FILE": str(plan)}

    def test_migration_uses_one_backup_replaces_package_stage_and_precedes_app(self):
        result, steps, calls = self.invoke(**self.migration_plan())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("backup"), 1)
        self.assertEqual(steps.count("migration"), 1)
        self.assertNotIn("os", steps)
        self.assertLess(steps.index("backup"), steps.index("migration"))
        self.assertLess(steps.index("migration"), steps.index("application"))
        self.assertLess(steps.index("application"), steps.index("health"))
        call = next(c for c in calls if c["component"] == "migration")
        self.assertEqual(call["args"][:2], ["111", "backups:backup/vzdump-lxc-111-test.tar.zst"])
        self.assertIn("os_before=debian:12:bookworm os_after=debian:13:trixie os_target=debian:13:trixie", result.stdout)
        probes = [i for i, c in enumerate(calls)
                  if c["component"] == "pct" and c["args"][3:] == ["cat", "/etc/os-release"]]
        self.assertEqual(len(probes), 2)
        self.assertLess(probes[0], next(i for i, c in enumerate(calls) if c["component"] == "backup"))
        self.assertGreater(probes[1], next(i for i, c in enumerate(calls) if c["component"] == "health"))

    def test_migration_coverage_failure_prevents_all_protected_mutations(self):
        result, steps, _ = self.invoke(**self.migration_plan(), FORGE_TEST_FAIL_STAGE="migration_coverage")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual([s for s in steps if s != "pct"], ["backup", "migration_coverage"])
        self.assertIn("failed_stage=backup", result.stdout)

    def test_migration_failure_recovers_once_and_preserves_exit(self):
        result, steps, _ = self.invoke(**self.migration_plan(), FORGE_TEST_FAIL_STAGE="migration")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps.count("migration"), 1)
        self.assertEqual(steps.count("recover"), 1)
        self.assertNotIn("application", steps)
        self.assertIn("failed_stage=os_release_upgrade", result.stdout)
        self.assertIn("os_before=debian:12:bookworm os_after=debian:12:bookworm os_target=debian:13:trixie", result.stdout)

    def test_final_os_mismatch_after_application_recovers_once(self):
        result, steps, _ = self.invoke(**self.migration_plan(), FORGE_TEST_POST_APP_OS="12")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(steps.count("migration"), 1)
        self.assertEqual(steps.count("recover"), 1)
        self.assertIn("failed_stage=os_release_verify recovery=success", result.stdout)
        self.assertIn("os_after=debian:12:bookworm os_target=debian:13:trixie", result.stdout)

    def test_failed_recovery_reports_persisted_release_not_backup_release(self):
        result, steps, _ = self.invoke(**self.migration_plan(),
                                       FORGE_TEST_FAIL_STAGE="application",
                                       FORGE_TEST_FAIL_RECOVERY="true")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps.count("recover"), 1)
        self.assertIn("recovery=failed:42", result.stdout)
        self.assertIn("os_before=debian:12:bookworm os_after=debian:13:trixie os_target=debian:13:trixie", result.stdout)

    def test_scheduled_migration_is_refused_before_backup(self):
        result, steps, _ = self.invoke(**self.migration_plan(), FORGE_SCHEDULED_MODE="scheduled")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("backup", steps)
        self.assertNotIn("migration", steps)

    def test_permanent_resources_after_backup_and_before_temporary_floor(self):
        result, steps, calls = self.invoke(
            **self.resource_plan(), FORGE_TEST_TEMP_CORES="4", FORGE_TEST_TEMP_MEMORY_MB="8192")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(steps.index("backup"), steps.index("permanent"))
        self.assertLess(steps.index("permanent"), steps.index("resource_apply"))
        self.assertLess(steps.index("resource_restore"), steps.index("health"))
        self.assertEqual(steps.count("permanent"), 1)
        self.assertEqual([c["args"] for c in calls if c["component"] == "permanent"],
                         [["111", "2", "4096", "8", "2", "4096", "8", "128"]])

    def test_authorized_resources_reapplied_after_successful_rollback(self):
        result, steps, calls = self.invoke(
            **self.resource_plan(), FORGE_TEST_TEMP_CORES="4",
            FORGE_TEST_TEMP_MEMORY_MB="8192", FORGE_TEST_FAIL_STAGE="application")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps.count("backup"), 1)
        self.assertEqual(steps.count("recover"), 1)
        self.assertEqual(steps.count("permanent"), 2)
        self.assertLess(steps.index("resource_restore"), steps.index("recover"))
        self.assertEqual(steps[steps.index("recover") + 1], "permanent")
        self.assertIn("recovery=success", result.stdout)

    def test_partial_permanent_failure_recovers_without_updating(self):
        result, steps, _ = self.invoke(
            **self.resource_plan(), FORGE_TEST_FAIL_STAGE="permanent", FORGE_TEST_FAIL_CODE="3")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(steps, ["backup", "permanent", "recover"])
        self.assertIn("failed_stage=permanent_resources", result.stdout)

    def test_resource_preflight_refusal_never_restores_backup(self):
        result, steps, _ = self.invoke(
            **self.resource_plan(), FORGE_TEST_FAIL_STAGE="permanent", FORGE_TEST_FAIL_CODE="1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(steps, ["backup", "permanent"])

    def test_single_declined_target_never_updates_or_starts(self):
        result, steps, _ = self.invoke(
            **self.resource_plan("skip", "stopped"), FORGE_TEST_INITIAL_STATE="stopped")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, [])
        self.assertIn("selected=false attempted=false status=SKIPPED reason=insufficient_resources", result.stdout)
        self.assertIn("2048/4096 MiB", result.stdout)

    def test_no_updates_plan_never_starts_guest_or_creates_backup(self):
        plan = self.root / "no-updates-plan"
        plan.write_text(
            "plan\tresource_plan vmid=111 name=share initial_state=stopped hook_decision=none "
            "app_slug=trek app_version=5.2.2 decision=skip reason=no_updates_available\n"
            "meta\tresource_plan_complete\ttrue\n")
        result, steps, _ = self.invoke(FORGE_RESOURCE_PLAN_READY="true",
                                       FORGE_LOCK_FILE=str(plan),
                                       FORGE_TEST_INITIAL_STATE="stopped")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, [])
        self.assertIn("selected=false attempted=false status=SKIPPED reason=no_updates_available", result.stdout)
        self.assertIn("no updates available", result.stdout)
        self.assertIn("app_before=5.2.2 app_after=5.2.2 app_repository=-", result.stdout)

    def test_index_evidence_reaches_os_stage_only_without_pre_update_hook(self):
        plan = self.resource_plan()
        lock = Path(plan["FORGE_LOCK_FILE"])
        token = "a" * 64 + ":" + "b" * 64
        lock.write_text(lock.read_text().replace(" decision=", f" apt_index={token} decision="))
        result, _, calls = self.invoke(**plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c["args"] for c in calls if c["component"] == "os"],
                         [["111", "apt", token]])
        self.add_hook("pre-update")
        self.calls_path.unlink()
        result, _, calls = self.invoke(**plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c["args"] for c in calls if c["component"] == "os"],
                         [["111", "apt"]])
        lock.write_text(lock.read_text().replace(token, "invalid"))
        self.calls_path.unlink()
        result, steps, _ = self.invoke(**plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("backup", steps)
        self.assertNotIn("os", steps)

    def test_initial_version_is_reused_for_update_and_post_hook_baseline(self):
        self.add_hook("post-update")
        plan = self.resource_plan()
        lock = Path(plan["FORGE_LOCK_FILE"])
        lock.write_text(lock.read_text().replace(
            " decision=", " app_slug=trek app_version=5.2.1 decision="))
        calls = self.root / "app-probes"
        result, _, _ = self.invoke(**plan, FORGE_TEST_APP_CALLS=str(calls),
                                  FORGE_TEST_APP_AFTER="5.2.2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("app_before=5.2.1 app_after=5.2.2", result.stdout)
        self.assertEqual(calls.read_text().splitlines(), ["trek|5.2.1"])
        self.add_hook("pre-update")
        calls.unlink()
        result, _, _ = self.invoke(**plan, FORGE_TEST_APP_CALLS=str(calls),
                                  FORGE_TEST_APP_AFTER="5.2.2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls.read_text().splitlines(), ["trek|5.2.1", "|-"])

    def test_runtime_update_requires_resource_plan(self):
        result, steps, _ = self.invoke(FORGE_RUNTIME_CONFIG_READY="true")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(steps, [])
        self.assertIn("resource authorization missing", result.stderr)

    def add_hook(self, phase):
        path = self.root / "custom" / "111" / phase
        path.mkdir(parents=True, exist_ok=True)
        (path / "01-hook.sh").write_text("#!/bin/bash\nexit 0\n")

    def test_all_hook_phases_follow_protected_order(self):
        self.add_hook("pre-update")
        self.add_hook("post-update")
        result, steps, calls = self.invoke(FORGE_TEST_TEMP_MEMORY_MB="4096")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, ["backup", "resource_apply", "pre-hook", "os",
                                 "held", "application", "custom", "post-hook",
                                 "resource_restore", "health", "fstrim", "reboot"])
        for phase in ("pre-update", "update", "post-update"):
            self.assertEqual(sum(c["args"][-1:] == [phase] for c in calls
                                 if c["component"] in ("pre-hook", "custom", "post-hook")), 1)

    def test_current_or_indeterminate_disabled_custom_hooks_do_not_run_with_packages(self):
        self.add_hook("pre-update")
        self.add_hook("post-update")
        for decision in ("current", "unknown_disabled"):
            with self.subTest(decision=decision):
                self.calls_path.unlink(missing_ok=True)
                plan = self.resource_plan()
                lock = Path(plan["FORGE_LOCK_FILE"])
                lock.write_text(lock.read_text().replace(
                    "hook_decision=run",
                    f"hook_decision={decision} app_slug=@local app_version=1.0"))
                result, steps, _ = self.invoke(**plan)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("pre-hook", steps)
                self.assertNotIn("custom", steps)
                self.assertEqual(steps.count("os"), 1)
                self.assertEqual(steps.count("backup"), 1)
                self.assertEqual(steps.count("post-hook"), 1)

    def test_master_disables_all_update_phases_even_when_packages_change(self):
        self.add_hook("pre-update")
        self.add_hook("post-update")
        result, steps, _ = self.invoke(FORGE_TEST_CUSTOM_SCRIPTS="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("os"), 1)
        self.assertNotIn("pre-hook", steps)
        self.assertNotIn("custom", steps)
        self.assertNotIn("post-hook", steps)

    def test_invalid_hook_decision_never_reaches_mutation(self):
        plan = self.resource_plan()
        lock = Path(plan["FORGE_LOCK_FILE"])
        original = lock.read_text()
        for change in ("", "hook_decision=invalid ", "hook_decision=current "):
            with self.subTest(change=change):
                lock.write_text(original.replace("hook_decision=run ", change))
                self.calls_path.unlink(missing_ok=True)
                result, steps, _ = self.invoke(**plan)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("backup", steps)
                self.assertNotIn("custom", steps)

    def real_package_observations(self):
        # Replace just the package-measurement mock; the real orchestrator,
        # helper and fake pct now exercise the actual dpkg snapshot count.
        helper = self.root / "lib/results/apt.sh"
        helper.unlink()
        helper.symlink_to(ROOT / "lib/results/apt.sh")
        (self.root / "lib/package-managers/apt/state.sh").symlink_to(ROOT / "lib/package-managers/apt/state.sh")
        self.add_hook("post-update")
        state = self.root / "packages"
        state.write_text("package\t1.0\tii \n")
        return state

    def package_run(self, state, changes=None, **extra):
        self.calls_path.unlink(missing_ok=True)
        state.write_text("package\t1.0\tii \n")
        result, steps, calls = self.invoke(
            FORGE_TEST_PACKAGE_STATE=str(state),
            FORGE_TEST_PACKAGE_CHANGES=json.dumps(changes or {}),
            FORGE_TEST_APP_BEFORE="1.0", FORGE_TEST_APP_AFTER="1.0", **extra)
        reads = [i for i, c in enumerate(calls)
                 if c["component"] == "pct" and c["args"][3:4] == ["dpkg-query"]]
        return result, steps, calls, reads

    def test_package_snapshots_shared_when_no_intervening_mutation(self):
        state = self.real_package_observations()
        (self.root / "custom/111/update/01-example.sh").unlink()
        result, steps, calls, reads = self.package_run(state)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(reads), 2)
        self.assertNotIn("post-hook", steps)
        self.assertIn("apt_upgraded=0", result.stdout)
        backup = next(i for i, c in enumerate(calls) if c["component"] == "backup")
        packages_update = next(i for i, c in enumerate(calls) if c["component"] == "os")
        self.assertLess(backup, reads[0])
        self.assertLess(reads[0], packages_update)

    def test_package_snapshots_refresh_after_hooks_and_custom_health(self):
        state = self.real_package_observations()
        # A pre-hook gets its own before-state; a later hook and a custom
        # health script can both change the final upgrade count.
        self.add_hook("pre-update")
        result, steps, calls, reads = self.package_run(
            state, {"pre-hook": "package\t2.0\tii \n"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(reads), 4)
        self.assertNotIn("post-hook", steps)
        self.assertIn("apt_upgraded=1", result.stdout)
        (self.root / "custom/111/pre-update/01-hook.sh").unlink()
        (self.root / "custom/111/update/01-example.sh").unlink()
        result, steps, calls, reads = self.package_run(
            state, {"os": "package\t2.0\tii \n", "post-hook": "package\t1.0\tii \n"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(reads), 3)
        self.assertIn("post-hook", steps)
        self.assertIn("apt_upgraded=0", result.stdout)
        health_dir = self.root / "health/111"
        health_dir.mkdir(parents=True)
        (health_dir / "check.sh").touch()
        result, steps, calls, reads = self.package_run(
            state, {"health": "package\t2.0\tii \n"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(reads), 3)
        self.assertNotIn("post-hook", steps)
        self.assertIn("apt_upgraded=1", result.stdout)

    def test_package_snapshot_after_recovery_never_reuses_pre_recovery_state(self):
        state = self.real_package_observations()
        result, steps, calls, reads = self.package_run(
            state, {"os": "package\t2.0\tii \n", "recover": "package\t1.0\tii \n"},
            FORGE_TEST_FAIL_STAGE="health")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(len(reads), 3)
        self.assertIn("recover", steps)
        self.assertIn("apt_upgraded=0", result.stdout)

    def test_post_update_requires_confirmed_builtin_change(self):
        self.add_hook("post-update")
        for apt_status, before, after, expected in (
            ("1", "1.0", "1.0", False),
            ("0", "1.0", "1.0", True),
            ("1", "1.0", "2.0", True),
            ("2", "1.0", "2.0", True),
            ("0", "-", "-", True),
        ):
            with self.subTest(apt_status=apt_status, before=before, after=after):
                self.calls_path.unlink(missing_ok=True)
                result, steps, _ = self.invoke(FORGE_TEST_BUILTIN_APT_STATUS=apt_status,
                                               FORGE_TEST_APP_BEFORE=before,
                                               FORGE_TEST_APP_AFTER=after)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("post-hook" in steps, expected)
                self.assertIn("custom", steps)
                if not expected:
                    self.assertIn("stage=skipped name=hooks_post_update reason=no_builtin_changes", result.stdout)

    def test_unverifiable_post_update_uses_recovery(self):
        self.add_hook("post-update")
        result, steps, _ = self.invoke(FORGE_TEST_BUILTIN_APT_STATUS="2",
                                       FORGE_TEST_APP_BEFORE="-", FORGE_TEST_APP_AFTER="-")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("recover", steps)
        self.assertNotIn("post-hook", steps)
        self.assertNotIn("health", steps)
        self.assertIn("built-in update changes could not be verified", result.stdout)

    def test_hooks_alone_and_post_only_do_not_create_unneeded_backup(self):
        self.add_hook("pre-update")
        self.add_hook("post-update")
        result, steps, _ = self.invoke(FORGE_TEST_OS="false", FORGE_TEST_APPLICATION="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, ["backup", "pre-hook", "custom", "health", "fstrim", "reboot"])
        for phase in ("pre-update", "update"):
            for path in (self.root / "custom" / "111" / phase).glob("*.sh"):
                path.unlink()
        self.calls_path.unlink(missing_ok=True)
        result, steps, _ = self.invoke(FORGE_TEST_OS="false", FORGE_TEST_APPLICATION="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, ["reboot"])

    def test_each_hook_failure_recovers_once_and_stops_later_phases(self):
        self.add_hook("pre-update")
        self.add_hook("post-update")
        for phase, stage in (("pre-hook", "hooks_pre_update"),
                             ("custom", "hooks_update"),
                             ("post-hook", "hooks_post_update")):
            with self.subTest(phase=phase):
                self.calls_path.unlink(missing_ok=True)
                result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE=phase)
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertEqual(steps.count("backup"), 1)
                self.assertEqual(steps.count("recover"), 1)
                self.assertEqual(steps[-2:], [phase, "recover"])
                self.assertIn(f"stage={stage} exit_code=42", result.stdout)

    def test_success_runs_each_mutating_stage_exactly_once(self):
        result, steps, _ = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            steps, ["backup", "os", "held", "application",
                    "custom", "health", "fstrim", "reboot"],
        )
        self.assertIn("update=success", result.stdout)
        self.assertIn("reboot_required=yes", result.stdout)
        self.assertEqual(steps.count("reboot"), 1)
        self.assertIn("Forge update summary: LXC 111 SUCCESS (final state: running).", result.stdout)
        self.assertIn("result_target type=lxc vmid=111 name=share selected=true attempted=true status=OK reason=completed apt_upgraded=2", result.stdout)


    def test_skipped_lxc_stages_emit_progress_markers(self):
        result, steps, _ = self.invoke(
            FORGE_TEST_OS="false",
            FORGE_TEST_APPLICATION="false",
            FORGE_TEST_CUSTOM_SCRIPTS="false",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("type=lxc vmid=111 name=share state=running", result.stdout)
        for stage in (
            "lifecycle_start", "backup", "snapshot", "resource_apply",
            "packages_update", "held_packages", "application_update",
            "hooks_pre_update", "hooks_update", "hooks_post_update", "resource_restore", "health", "fstrim",
            "lifecycle_stop",
        ):
            with self.subTest(stage=stage):
                self.assertEqual(result.stdout.count(f"stage=skipped name={stage} "), 1)
        self.assertEqual(result.stdout.count("stage=completed name=reboot_check"), 1)
        self.assertEqual(steps.count("reboot"), 1)

    def test_f234_temp_resources_surround_mutation_not_backup_or_health(self):
        result, steps, _ = self.invoke(FORGE_TEST_TEMP_CORES="4",
                                       FORGE_TEST_TEMP_MEMORY_MB="4096")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(steps.index("backup"), steps.index("resource_apply"))
        self.assertLess(steps.index("resource_apply"), steps.index("os"))
        self.assertLess(steps.index("custom"), steps.index("resource_restore"))
        self.assertLess(steps.index("resource_restore"), steps.index("health"))
        self.assertEqual(steps.count("resource_apply"), 1)
        self.assertEqual(steps.count("resource_restore"), 1)

    def test_f234_temp_resources_restore_before_rollback_and_preserve_error(self):
        result, steps, _ = self.invoke(FORGE_TEST_TEMP_CORES="4",
                                       FORGE_TEST_FAIL_STAGE="application")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertLess(steps.index("resource_restore"), steps.index("recover"))
        self.assertEqual(steps.count("resource_restore"), 1)
        self.assertIn("update=failed vmid=111 stage=application_update exit_code=42",
                      result.stdout)

    def test_f234_failed_apply_restores_partial_change_without_update(self):
        result, steps, _ = self.invoke(FORGE_TEST_TEMP_CORES="4",
                                       FORGE_TEST_RESOURCE_APPLY_FAIL="true")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertLess(steps.index("backup"), steps.index("resource_apply"))
        self.assertEqual(steps.count("resource_restore"), 1)
        self.assertNotIn("os", steps)
        self.assertNotIn("recover", steps)
        self.assertIn("stage=resource_apply exit_code=42", result.stdout)

    def test_f153_individual_lxc_sends_only_on_error_by_default(self):
        sender = self.root / "bin" / "sendmail"
        sender.write_text('#!/bin/sh\ncat > "$FORGE_TEST_MAIL_LOG"\n', encoding="utf-8")
        sender.chmod(0o755)
        mail = self.root / "lxc-mail.txt"
        enabled = {"FORGE_TEST_EMAIL_NOTIFICATIONS": "true",
                   "FORGE_TEST_MAIL_LOG": str(mail)}
        success, _, _ = self.invoke(**enabled)
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertFalse(mail.exists())
        failed, _, _ = self.invoke(FORGE_TEST_FAIL_STAGE="application", **enabled)
        self.assertEqual(failed.returncode, 42, failed.stderr)
        self.assertIn("Subject: [Proxmox Forge] [MANUAL] FAILED",
                      mail.read_text(encoding="utf-8"))
        self.assertIn("Failed and blocked targets (1):",
                      mail.read_text(encoding="utf-8"))
        self.assertEqual(failed.stdout.count("Forge final results"), 1)

    def test_f225_individual_lxc_success_or_failure_has_one_table(self):
        for stage, code in [("", 0), ("application", 42)]:
            with self.subTest(stage=stage):
                self.calls_path.unlink(missing_ok=True)
                result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE=stage)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(result.stdout.count("Forge final results"), 1)
                self.assertRegex(result.stdout, r"(?m)^111\s+\|\s+share\s+\|")
                self.assertIn("Totals: targets=1 selected=1 attempted=1", result.stdout)
                self.assertIn(f"ERROR={int(code != 0)} ", result.stdout)
                global_status = "FAILED" if code else "SUCCESS"
                self.assertIn(
                    f"result_global status={global_status} targets=1 selected=1 "
                    f"attempted=1 succeeded={int(code == 0)} failed={int(code != 0)} "
                    "skipped=0 not_run=0",
                    result.stdout,
                )
                self.assertEqual(result.stdout.count("result_global "), 1)
                self.assertEqual(steps.count("application"), 1)

    def test_f226_explicit_stopped_lxc_returns_to_stopped_once(self):
        self.calls_path.unlink(missing_ok=True)
        result, steps, calls = self.invoke(FORGE_TEST_INITIAL_STATE="stopped")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.root.joinpath("guest-state").read_text(), "stopped")
        self.assertEqual(result.stdout.count("Forge final results"), 1)
        self.assertRegex(result.stdout, r"(?m)^111\s+\|\s+share\s+\|")
        self.assertIn("final state: stopped", result.stdout)
        pct_actions = [call["args"][0] for call in calls
                       if call["component"] == "pct"]
        self.assertEqual(pct_actions.count("start"), 1)
        self.assertEqual(pct_actions.count("shutdown"), 1)
        self.assertEqual(steps.count("backup"), 1)
        self.assertEqual(steps.count("application"), 1)

    def test_automatic_stopped_lxc_allowed_only_when_enabled(self):
        result, steps, calls = self.invoke(
            selection_mode="scope", FORGE_TEST_INITIAL_STATE="stopped",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UPDATE_STOPPED_LXC is disabled", result.stderr)
        self.assertNotIn("backup", steps)
        self.assertFalse(any(c["component"] == "pct" and c["args"][0] == "start"
                             for c in calls))
        self.calls_path.unlink(missing_ok=True)
        result, steps, calls = self.invoke(
            selection_mode="scope", FORGE_TEST_INITIAL_STATE="stopped",
            FORGE_TEST_UPDATE_STOPPED_LXC="true",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.root.joinpath("guest-state").read_text(), "stopped")
        pct_actions = [call["args"][0] for call in calls
                       if call["component"] == "pct"]
        self.assertEqual(pct_actions.count("start"), 1)
        self.assertEqual(pct_actions.count("shutdown"), 1)
        self.assertEqual(steps.count("backup"), 1)
        self.assertEqual(steps.count("application"), 1)

    def test_bulk_execution_suppresses_nested_result_record(self):
        result, steps, _ = self.invoke(FORGE_RESULTS_AGGREGATE="bulk")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("result_target ", result.stdout)
        self.assertNotIn("Forge final results", result.stdout)

    def test_failure_stops_later_stages_and_recovers_only_once(self):
        stages = ["backup", "os", "application", "custom", "health"]
        for stage in stages:
            with self.subTest(stage=stage):
                self.calls_path.unlink(missing_ok=True)
                result, steps, calls = self.invoke(FORGE_TEST_FAIL_STAGE=stage)
                self.assertEqual(result.returncode, 42, result.stderr)
                expected = stages[:stages.index(stage) + 1]
                if stage in ("os", "application", "custom", "health"):
                    expected.insert(expected.index("os") + 1, "held")
                if stage in ("os", "application", "custom", "health"):
                    expected.append("recover")
                    recover = [c for c in calls if c["component"] == "recover"]
                    self.assertEqual(len(recover), 1)
                    self.assertEqual(len(recover[0]["args"]), 6)
                    self.assertEqual(recover[0]["args"][1],
                                     "backups:backup/vzdump-lxc-111-test.tar.zst")
                    self.assertEqual(recover[0]["args"][-1], "42")
                self.assertEqual(steps, expected)
                self.assertNotIn("reboot", steps)
                self.assertIn("update=failed", result.stdout)
                self.assertIn(
                    "result_target type=lxc vmid=111 name=share selected=true attempted=true status=ERROR reason=update_failed exit_code=42",
                    result.stdout,
                )
                reported_stage = {"os": "packages_update", "application": "application_update",
                                  "custom": "hooks_update"}.get(stage, stage)
                self.assertIn(
                    f"Forge update summary: LXC 111 FAILED at {reported_stage} (exit code 42).",
                    result.stdout,
                )

    def test_all_updates_use_one_backup_no_snapshot_and_one_restore_attempt(self):
        result, steps, calls = self.invoke(FORGE_TEST_FAIL_STAGE="custom")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(
            steps, ["backup", "os", "held", "application", "custom", "recover"]
        )
        self.assertNotIn("snapshot", steps)
        recover = [c for c in calls if c["component"] == "recover"]
        self.assertEqual(len(recover), 1)
        self.assertEqual(len(recover[0]["args"]), 6)
        self.assertEqual(recover[0]["args"][1],
                         "backups:backup/vzdump-lxc-111-test.tar.zst")
        self.assertEqual(recover[0]["args"][-1], "42")

    def test_failed_recovery_does_not_repeat_primary_mutation(self):
        result, steps, _ = self.invoke(
            FORGE_TEST_FAIL_STAGE="os", FORGE_TEST_FAIL_RECOVERY="true",
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps, ["backup", "os", "held", "recover"])

    def test_application_versions_before_and_after_shared_result(self):
        result, _, _ = self.invoke(FORGE_TEST_APP_BEFORE="1.2", FORGE_TEST_APP_AFTER="1.3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("app_before=1.2 app_after=1.3", result.stdout)

    def test_f223_repository_survives_success_and_rollback(self):
        for stage, code in [("", 0), ("application", 42)]:
            with self.subTest(stage=stage):
                result, _, _ = self.invoke(
                    FORGE_TEST_FAIL_STAGE=stage,
                    FORGE_TEST_APP_REPOSITORY="https://github.com/pi-hole/pi-hole",
                )
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(
                    "app_repository=https://github.com/pi-hole/pi-hole",
                    result.stdout,
                )

    def test_f223_unknown_repository_is_separate_from_known_version(self):
        result, _, _ = self.invoke(FORGE_TEST_APP_REPOSITORY="-")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("app_before=1.0 app_after=2.0 app_repository=-", result.stdout)

    def test_f224_primary_failure_has_stage_and_recovery_success(self):
        result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE="application")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps.count("recover"), 1)
        self.assertIn("failed_stage=application_update", result.stdout)
        self.assertIn("recovery=success", result.stdout)
        self.assertIn(
            "result_detail=ERROR%3A%20application_update%20%28exit%2042%29%3B%20recovery%20succeeded",
            result.stdout,
        )

    def test_f224_failed_recovery_does_not_mask_primary_failure(self):
        result, steps, _ = self.invoke(
            FORGE_TEST_FAIL_STAGE="os", FORGE_TEST_FAIL_RECOVERY="true",
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(steps.count("recover"), 1)
        self.assertIn("failed_stage=packages_update recovery=failed:42", result.stdout)
        self.assertIn("recovery%20failed%20%28exit%2042%29", result.stdout)

    def test_f224_nonfatal_warning_does_not_change_success(self):
        result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE="fstrim")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("fstrim"), 1)
        self.assertIn("status=OK", result.stdout)
        self.assertIn("WARNING%3A%20fstrim%20failed%20%28exit%2042%29", result.stdout)

    def test_f224_bulk_handoff_preserves_result_without_second_record(self):
        handoff = self.root / "result-handoff"
        result, steps, _ = self.invoke(
            FORGE_RESULTS_AGGREGATE="bulk",
            FORGE_RESULT_DETAIL_FILE=str(handoff),
            FORGE_TEST_FAIL_STAGE="application",
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertNotIn("result_target ", result.stdout)
        self.assertEqual(steps.count("recover"), 1)
        parts = handoff.read_text(encoding="utf-8").strip().split("\t")
        self.assertEqual(parts[1:], ["application_update", "success", "-"])
        self.assertIn("ERROR%3A%20application_update", parts[0])

    def test_app_version_after_rollback_matches_before(self):
        result, _, _ = self.invoke(
            FORGE_TEST_FAIL_STAGE="application", FORGE_TEST_APP_BEFORE="1.2",
            FORGE_TEST_APP_AFTER="1.3",
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("app_before=1.2 app_after=1.2", result.stdout)

    def test_application_versions_unknown_if_unidentifiable(self):
        result, _, _ = self.invoke(
            FORGE_TEST_APP_BEFORE="-", FORGE_TEST_APP_AFTER="-"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("app_before=- app_after=-", result.stdout)

    def test_success_without_apt_changes_reports_zero(self):
        result, _, _ = self.invoke(FORGE_TEST_APT_COUNT="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("apt_upgraded=0", result.stdout)

    def test_failure_after_successful_rollback_has_zero_persisted_upgrades(self):
        result, _, _ = self.invoke(FORGE_TEST_FAIL_STAGE="custom")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("exit_code=42 apt_upgraded=0", result.stdout)

    def test_failed_rollback_preserves_partial_upgrade_count(self):
        result, _, _ = self.invoke(
            FORGE_TEST_FAIL_STAGE="os", FORGE_TEST_FAIL_RECOVERY="true"
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("exit_code=42 apt_upgraded=2", result.stdout)

    def test_nonfatal_fstrim_failure_is_not_retried(self):
        result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE="fstrim")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            steps, ["backup", "os", "held", "application",
                    "custom", "health", "fstrim", "reboot"],
        )
        self.assertIn("WARNING: post-update fstrim failed", result.stderr)

    def test_held_packages_failure_is_nonfatal_and_not_retried(self):
        result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE="held")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("held"), 1)
        self.assertEqual(steps.count("os"), 1)
        self.assertIn("WARNING: could not inspect held APT packages", result.stderr)

    def test_reboot_detection_failure_is_nonfatal(self):
        result, steps, _ = self.invoke(FORGE_TEST_FAIL_STAGE="reboot")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("reboot"), 1)
        self.assertIn("reboot_required=unknown", result.stdout)
        self.assertIn("WARNING: could not determine reboot requirement", result.stderr)

    def test_application_only_checks_held_packages_once(self):
        result, steps, _ = self.invoke(FORGE_TEST_OS="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("held"), 1)
        self.assertLess(steps.index("held"), steps.index("application"))
        self.assertNotIn("os", steps)

    def test_application_only_held_package_failure_is_nonfatal(self):
        result, steps, _ = self.invoke(FORGE_TEST_OS="false", FORGE_TEST_FAIL_STAGE="held")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps.count("held"), 1)
        self.assertLess(steps.index("held"), steps.index("application"))
        self.assertNotIn("os", steps)
        self.assertIn("WARNING: could not inspect held APT packages for LXC 111", result.stderr)
        self.assertIn("held-package inspection failed", result.stdout)

    def test_application_only_still_reports_installed_package_changes(self):
        result, steps, _ = self.invoke(FORGE_TEST_OS="false", FORGE_TEST_APT_COUNT="5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("os", steps)
        self.assertIn("apt_upgraded=5", result.stdout)

    def test_no_mutations_when_all_update_stages_disabled(self):
        result, steps, _ = self.invoke(
            FORGE_TEST_OS="false",
            FORGE_TEST_APPLICATION="false",
            FORGE_TEST_CUSTOM_SCRIPTS="false",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(steps, ["reboot"])
        self.assertIn("apt_upgraded=-", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
