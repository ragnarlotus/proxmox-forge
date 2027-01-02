#!/usr/bin/env python3
"""Exercise real resource decisions and stopped guest restoration with test doubles."""
import json
import os
import pty
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FAKE = r"""#!/usr/bin/env python3
import base64, json, os, sys
from pathlib import Path

kind, *args = sys.argv[1:]
root = Path(os.environ["PLAN_ROOT"])
states_file = root / "states.json"
states = json.loads(states_file.read_text())
with (root / "calls.jsonl").open("a") as f:
    f.write(json.dumps([kind, *args]) + "\n")
if kind == "target":
    vmid = args[0]
    if vmid not in states:
        sys.exit(1)
    template = str(vmid == os.environ.get("PLAN_TEMPLATE")).lower()
    print(f"type=lxc vmid={vmid} name=guest{vmid} state={states[vmid]} template={template}")
elif kind == "state":
    print(states[args[0]])
elif kind == "info":
    vmid = args[0]
    if states[vmid] != "running" or args[1] != "all":
        sys.exit(98)
    os_id = os.environ.get("PLAN_OS_ID", "alpine")
    version = os.environ.get("PLAN_OS_VERSION", "24.04")
    print(f"type=lxc vmid={vmid} name=guest{vmid} state=running template=false "
          f"os_id={os_id} os_version={version} package_manager=apt dpkg_audit=clean "
          "package_process=none root_free_kb=4194304 mem_available_kb=524288")
elif kind == "curl":
    if args[-1].startswith("https://raw.githubusercontent.com/"):
        if os.environ.get("PLAN_DEFINITION_FAIL") == "yes":
            print("404")
            sys.exit(22)
        print(os.environ.get("PLAN_DEFINITION", 'APP="Example"\nvar_os="${var_os:-debian}"\nvar_version="${var_version:-13}"\nheader_info "$APP"'))
        print("200")
        sys.exit(0)
    if os.environ.get("PLAN_METADATA_FAIL") == "yes":
        sys.exit(22)
    if args[-1].startswith("https://changelogs.ubuntu.com/meta-release"):
        print("Dist: noble\nVersion: 24.04.5 LTS\nSupported: 1\n\n"
              "Dist: resolute\nVersion: 26.04.1 LTS\nSupported: 1")
        sys.exit(0)
    print("Origin: Debian\nLabel: Debian\nSuite: stable\nVersion: 13.2\nCodename: trixie")
elif kind == "requirements":
    vmid = args[0]
    if states[vmid] != "running":
        sys.exit(99)
    if len(args) != 2 or not args[1].startswith(("official ", "unrelated ")):
        sys.exit(98)
    if vmid == os.environ.get("PLAN_FAILED"):
        print("ERROR: upstream unavailable", file=sys.stderr)
        sys.exit(1)
    if vmid == os.environ.get("PLAN_NONCOMMUNITY"):
        sys.exit(2)
    if vmid == os.environ.get("PLAN_MALFORMED"):
        print("bad record")
        sys.exit(0)
    if vmid in os.environ.get("PLAN_DEFICIENT", "").split(","):
        fields = os.environ.get("PLAN_RESOURCE_FIELDS",
            "current_cores=1 required_cores=2 current_memory_mb=2048 required_memory_mb=4096 "
            "current_disk=7.5G current_disk_bytes=8053063680 required_disk_gib=8")
        print(f"resources=insufficient vmid={vmid} {fields}")
    else:
        print(f"resources=sufficient vmid={vmid} current_cores=4 required_cores=2 "
              "current_memory_mb=8192 required_memory_mb=4096 current_disk=12G "
              "current_disk_bytes=12884901888 required_disk_gib=8")
elif kind == "pct":
    action, vmid, *rest = args
    if action == "start":
        states[vmid] = "running"
        states_file.write_text(json.dumps(states))
        if vmid == os.environ.get("PLAN_START_FAILED"):
            sys.exit(1)
    elif action == "shutdown":
        if vmid == os.environ.get("PLAN_STOP_FAILED"):
            sys.exit(1)
        states[vmid] = "stopped"
        states_file.write_text(json.dumps(states))
    elif action == "exec" and rest == ["--", "sh", "-c", ":"]:
        sys.exit(0 if states[vmid] == "running" else 1)
    elif action == "exec" and rest[:3] == ["--", "sh", "-c"] and "head -c 8192" in rest[3]:
        if states[vmid] != "running":
            sys.exit(99)
        print("present true false")
        if vmid == os.environ.get("PLAN_NONCOMMUNITY"):
            print("echo custom updater")
        else:
            slug = os.environ.get("PLAN_LAUNCHER_SLUG", "trek")
            print(f"https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/{slug}.sh")
    elif action == "exec" and rest[:3] == ["--", "bash", "-c"] and "apt-config shell" in rest[3]:
        if states[vmid] != "running":
            sys.exit(99)
        evidence = {
            "layout": "standard", "pins": "absent", "architecture": "amd64",
            "foreign_architectures": "", "holds": os.environ.get("PLAN_HOLDS", ""),
            "os_release": 'ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n',
            "/etc/apt/sources.list": ("deb https://deb.debian.org/debian bookworm main\n"
                                      "deb https://deb.debian.org/debian-security bookworm-security main\n"),
        }
        if os.environ.get("PLAN_EXTERNAL") == "yes":
            evidence["/etc/apt/sources.list.d/vendor.list"] = (
                "deb https://vendor.example/debian bookworm stable\n")
        for key, value in evidence.items():
            print(key + "\t" + base64.b64encode(value.encode()).decode())
    else:
        sys.exit(98)
else:
    sys.exit(97)
"""


class ResourcePlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-resource-plan-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        lxc = self.root / "lib" / "lxc"
        lxc.mkdir(parents=True)
        (lxc / "checks").mkdir()
        (lxc / "targets").mkdir()
        resources = lxc / "resources"
        resources.mkdir()
        self.script = resources / "plan.sh"
        self.script.symlink_to(ROOT / "lib/lxc/resources/plan.sh")
        (lxc / "checks/readiness.sh").symlink_to(ROOT / "lib/lxc/checks/readiness.sh")
        (lxc / "checks/inspection.sh").symlink_to(ROOT / "lib/lxc/checks/inspection.sh")
        (lxc.parent / "i18n").symlink_to(ROOT / "lib/i18n")
        (lxc.parent / "ui").symlink_to(ROOT / "lib/ui")
        (lxc.parent / "config").symlink_to(ROOT / "lib/config")
        (lxc.parent / "applications").symlink_to(ROOT / "lib/applications")
        (lxc / "os").symlink_to(ROOT / "lib/lxc/os")
        (lxc.parent / "runtime").symlink_to(ROOT / "lib/runtime")
        (lxc.parent / "package-managers").symlink_to(ROOT / "lib/package-managers")
        backup = lxc.parent / "backup/lxc"
        backup.mkdir(parents=True)
        (backup / "migration-coverage.sh").write_text(
            '#!/bin/bash\n[[ "${PLAN_COVERAGE_FAIL:-}" != yes ]]\n')
        (lxc / "targets/target-records.sh").symlink_to(ROOT / "lib/lxc/targets/target-records.sh")
        (self.root / "forge.conf.default").symlink_to(ROOT / "forge.conf.default")
        self.config = self.root / "forge.conf"
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=false\n"
                               "UPDATE_LXC_IF_APPLICATION_UPDATE=false\n")
        preflight = lxc.parent / "preflight"
        preflight.mkdir()
        (preflight / "update-availability.sh").write_text(
            '#!/bin/bash\n'
            '[[ "$7" == "official true false "* || "$7" == "unrelated true false -" ]] || exit 98\n'
            'availability="${PLAN_AVAILABILITY:-pending}"\n'
            'if [[ "$2" == false && "$3" == false && -z "${PLAN_AVAILABILITY:-}" ]]; then availability=disabled; fi\n'
            'status="${availability%% *}"; rest="${availability#"$status"}"\n'
            'hook=none; [[ "$status" != hooks ]] || hook=run\n'
            'printf "%s hook_decision=%s%s\\n" "$status" "$hook" "$rest"\n')
        fake = self.root / "fake.py"
        fake.write_text(FAKE)
        tools = self.root / "bin"
        tools.mkdir()
        for path, kind in (
            (lxc / "targets/get-target.sh", "target"),
            (lxc / "checks/get-state.sh", "state"),
            (lxc / "checks/get-info.sh", "info"),
            (tools / "curl", "curl"),
            (resources / "requirements.sh", "requirements"),
            (tools / "pct", "pct"),
        ):
            path.write_text(f'#!/bin/bash\nexec python3 "{fake}" {kind} "$@"\n')
            path.chmod(0o755)
        self.guard = self.root / "guard.sh"
        self.guard.write_text("#!/bin/bash\nexit 0\n")
        cache = self.root / "definitions"
        cache.mkdir(mode=0o700)
        self.states_file = self.root / "states.json"
        self.calls_file = self.root / "calls.jsonl"
        self.initial = {"100": "running", "111": "stopped", "115": "running"}
        self.env = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "FORGE_RUNTIME_GUARD": str(self.guard),
            "FORGE_LXC_BACKUP_PREFLIGHT_OK": "true",
            "FORGE_LANGUAGE": "en",
            "PLAN_ROOT": str(self.root),
            "FORGE_DEFINITION_CACHE": str(cache),
        }

    def invoke(self, *ids, mode="manual", answers=None, **extra):
        self.states_file.write_text(json.dumps(self.initial))
        self.calls_file.unlink(missing_ok=True)
        for file in Path(self.env["FORGE_DEFINITION_CACHE"]).iterdir():
            file.unlink()
        cmd = ["bash", str(self.script), mode, *ids]
        env = {**self.env, **extra}
        if answers is None:
            return subprocess.run(cmd, input="", env=env, text=True, capture_output=True, timeout=15)
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen(cmd, stdin=slave, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, text=True)
            os.write(master, answers.encode())
            stdout, stderr = proc.communicate(timeout=15)
            return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
        finally:
            os.close(slave)
            os.close(master)

    def calls(self):
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()] if self.calls_file.exists() else []

    def decisions(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return [dict(field.split("=", 1) for field in row.split()[1:]) for row in result.stdout.splitlines()]

    def assert_restored(self):
        self.assertEqual(json.loads(self.states_file.read_text()), self.initial)
        self.assertFalse(any(c[0] == "pct" and c[1] not in ("start", "shutdown", "exec") for c in self.calls()))

    def test_initial_inventory_reused_but_state_is_revalidated(self):
        lock = self.root / "lock"
        lock.write_text(
            "inventory\ttype=lxc vmid=100 name=guest100 state=running template=false\n"
            "inventory\ttype=lxc vmid=111 name=guest111 state=stopped template=false\n"
            "meta\tlxc_inventory_complete\ttrue\n")
        result = self.invoke("100", "111", FORGE_LXC_SNAPSHOT_READY="initial",
                             FORGE_LOCK_FILE=str(lock))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] == "target" for call in self.calls()))
        self.assertIn(["state", "100"], self.calls())
        self.assertIn(["state", "111"], self.calls())
        lock.write_text(lock.read_text().replace("name=guest100 state=running",
                                                "name=guest100 state=stopped"))
        result = self.invoke("100", FORGE_LXC_SNAPSHOT_READY="initial",
                             FORGE_LOCK_FILE=str(lock))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed state before inspection", result.stderr)
        self.assertFalse(any(call[0] == "requirements" for call in self.calls()))

    def test_current_target_skips_resource_inspection_and_restores_stopped_guest(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n"
                               "UPDATE_LXC_IF_APPLICATION_UPDATE=true\n")
        result = self.invoke("111", "100", PLAN_DEFICIENT="111,100",
                             PLAN_AVAILABILITY="current app_slug=trek app_version=5.2.2")
        rows = self.decisions(result)
        self.assertEqual([r["app_version"] for r in rows], ["5.2.2"] * 2)
        self.assertEqual([r["app_slug"] for r in rows], ["trek"] * 2)
        self.assertEqual([(r["decision"], r["reason"]) for r in rows],
                         [("skip", "no_updates_available")] * 2)
        self.assertNotIn("Authorize", result.stderr)
        self.assertFalse(any(c[0] == "requirements" for c in self.calls()))
        self.assert_restored()

    def test_shared_os_discovery_reports_candidates_without_authorization_or_resource_checks(self):
        self.states_file.write_text(json.dumps(self.initial))
        script = self.root / "lib/lxc/os/discovery.sh"
        command = ["bash", "-uc",
                   'source "$1"; for id in 100 115; do '
                   'forge_os_discover "$id" "guest$id" || exit 1; '
                   'printf "%s %s %s %s\n" "$forge_os_status" "$forge_os_from" '
                   '"$forge_os_target" "$forge_os_reason"; done', "_", str(script)]
        for failed, expected in (("no", "available 12 13 next_stable_major"),
                                 ("yes", "unknown 12 - metadata_unavailable")):
            self.calls_file.unlink(missing_ok=True)
            result = subprocess.run(command, env={**self.env, "PLAN_OS_ID": "debian",
                                                  "PLAN_OS_VERSION": "12", "PLAN_METADATA_FAIL": failed},
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [expected, expected])
            self.assertEqual([call[0] for call in self.calls()], ["info", "curl", "info"])

    def test_ubuntu_advisory_retains_routine_noop_and_never_authorizes_migration(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
        result = self.invoke("100", "111", PLAN_OS_ID="ubuntu", PLAN_OS_VERSION="24.04",
                             PLAN_AVAILABILITY="current")
        rows = self.decisions(result)
        self.assertEqual([r["decision"] for r in rows], ["skip", "skip"])
        self.assertFalse(any(r.get("os_decision") == "approved" for r in rows))
        self.assertIn("Ubuntu 24.04 → 26.04 (resolute) available", result.stderr)
        self.assertIn("Forge does not perform Ubuntu release upgrades", result.stderr)
        self.assertNotIn("Authorize", result.stderr)
        self.assertFalse(any(c[0] == "pct" and c[1] == "exec" and
                             "apt-config shell" in c[-1] for c in self.calls()))
        self.assertEqual(sum(c[0] == "curl" and "changelogs.ubuntu.com" in c[-1]
                             for c in self.calls()), 2)
        self.assert_restored()
        result = self.invoke("100", "111", PLAN_OS_ID="ubuntu", PLAN_OS_VERSION="24.04",
                             PLAN_AVAILABILITY="current", PLAN_METADATA_FAIL="yes")
        self.assertEqual([r["decision"] for r in self.decisions(result)], ["skip", "skip"])
        self.assertIn("Could not determine Ubuntu release availability", result.stderr)
        self.assertNotIn("Authorize", result.stderr)
        self.assertEqual(sum(c[0] == "curl" and "changelogs.ubuntu.com" in c[-1]
                             for c in self.calls()), 2)
        self.assert_restored()

    def test_os_approval_bypasses_routine_skip_and_reuses_stable(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
        result = self.invoke("111", "100", answers="y\nn\n", PLAN_OS_ID="debian",
                             PLAN_OS_VERSION="12", PLAN_AVAILABILITY="current")
        rows = self.decisions(result)
        self.assertEqual([r["decision"] for r in rows], ["ready", "skip"])
        self.assertEqual([r["os_decision"] for r in rows], ["approved", "declined"])
        self.assertEqual([r["os_target"] for r in rows], ["13", "13"])
        self.assertEqual([r["os_reasons"] for r in rows],
                         ["installer_target_declared"] * 2)
        self.assertEqual(sum(c[0] == "curl" and "deb.debian.org" in c[-1] for c in self.calls()), 1)
        self.assertEqual(sum(c[0] == "curl" and "raw.githubusercontent.com" in c[-1] for c in self.calls()), 1)
        self.assertIn("  A backup and automatic rollback are required for OS migration.\n"
                      "  Authorize Debian 12 → 13 migration for LXC 111 (guest111)? "
                      "[y]es/[n]o (default: no):   OS migration authorized.", result.stderr)
        self.assertIn("  A backup and automatic rollback are required for OS migration.\n"
                      "  Authorize Debian 12 → 13 migration for LXC 100 (guest100)? "
                      "[y]es/[n]o (default: no):   OS migration declined", result.stderr)
        self.assertIn("OS migration declined", result.stderr)
        self.assertNotIn("Authorize the necessary", result.stderr)
        self.assert_restored()
        self.assertLess(self.calls().index(["pct", "start", "111"]),
                        next(i for i, c in enumerate(self.calls()) if c[:2] == ["info", "111"]))
        self.assertLess(next(i for i, c in enumerate(self.calls()) if c[:3] == ["pct", "exec", "111"] and "apt-config shell" in c[-1]),
                        self.calls().index(["pct", "shutdown", "111"]))

    def test_os_blocked_external_holds_preserve_routine_update_and_metadata(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
        index = "a" * 64 + ":" + "b" * 64
        result = self.invoke("100", PLAN_OS_ID="debian", PLAN_OS_VERSION="12",
                             PLAN_EXTERNAL="yes", PLAN_HOLDS="docker-ce\ncontainerd.io",
                             PLAN_AVAILABILITY="pending app_slug=trek app_version=5.2.2 apt_index=" + index)
        row = self.decisions(result)[0]
        self.assertEqual(row["decision"], "ready")
        self.assertEqual(row["os_decision"], "blocked")
        self.assertEqual(row["os_reasons"], "archive_unverified,held_packages")
        self.assertEqual(row["app_version"], "5.2.2")
        self.assertEqual(row["apt_index"], index)
        self.assertIn("  LXC 100 (guest100): Debian 12 → 13 (trixie) blocked:\n"
                      "  - Could not verify package repository compatibility.\n"
                      "  - Held packages: containerd.io, docker-ce.\n"
                      "  - Routine package and application updates remain unaffected.\n",
                      result.stderr)
        self.assertNotIn("archive_unverified", result.stderr)
        self.assertNotIn("held_packages", result.stderr)
        self.assertNotIn("Authorize Debian", result.stderr)
        spanish = self.invoke("100", PLAN_OS_ID="debian", PLAN_OS_VERSION="12",
                              PLAN_EXTERNAL="yes", PLAN_HOLDS="docker-ce\ncontainerd.io",
                              PLAN_AVAILABILITY="hooks", FORGE_LANGUAGE="es")
        self.assertEqual(self.decisions(spanish)[0]["os_reasons"], row["os_reasons"])
        self.assertEqual(self.decisions(spanish)[0]["decision"], "ready")
        self.assertIn("  LXC 100 (guest100): Debian 12 → 13 (trixie) bloqueado:\n"
                      "  - No se ha podido verificar la compatibilidad de los repositorios de paquetes.\n"
                      "  - Paquetes retenidos: containerd.io, docker-ce.\n"
                      "  - Las actualizaciones habituales de paquetes y aplicaciones no se ven afectadas.\n",
                      spanish.stderr)
        self.assertIn("No se pudo determinar si hay actualizaciones para los hooks personalizados; la política requiere actualizar.",
                      spanish.stderr)
        self.assertNotIn("archive_unverified", spanish.stderr)
        self.assertNotIn("held_packages", spanish.stderr)
        self.assert_restored()

    def test_os_failed_metadata_reused_and_unattended_does_not_inspect(self):
        result = self.invoke("100", "115", PLAN_OS_ID="debian", PLAN_OS_VERSION="12",
                             PLAN_METADATA_FAIL="yes")
        self.assertEqual([r["decision"] for r in self.decisions(result)], ["ready", "ready"])
        self.assertEqual(sum(c[0] == "curl" for c in self.calls()), 1)
        self.assertIn("  LXC 100 (guest100): OS migration not authorized:\n"
                      "  - Could not retrieve OS release metadata.\n"
                      "  - Routine package and application updates remain unaffected.\n",
                      result.stderr)
        self.assertNotIn("metadata_unavailable", result.stderr)
        result = self.invoke("100", mode="unattended", answers="y\n",
                             PLAN_OS_ID="debian", PLAN_OS_VERSION="12")
        self.assertNotIn("os_decision", self.decisions(result)[0])
        self.assertFalse(any(c[0] in ("info", "curl") for c in self.calls()))

    def test_os_uncovered_storage_does_not_prompt_or_stop_routine_updates(self):
        result = self.invoke("100", answers="y\n", PLAN_OS_ID="debian",
                             PLAN_OS_VERSION="12", PLAN_COVERAGE_FAIL="yes")
        row = self.decisions(result)[0]
        self.assertEqual(row["os_decision"], "blocked")
        self.assertEqual(row["os_reasons"], "migration_recovery_coverage_unverified")
        self.assertEqual(row["decision"], "ready")
        self.assertNotIn("Authorize Debian 12 → 13 migration", result.stderr)

    def test_os_reason_rendering_covers_all_known_codes_and_unknown_fallback(self):
        # Exercise the actual notice helper and both translation catalogues.
        codes = (
            "archive_unverified", "held_packages", "migration_path_unreviewed",
            "installed_evidence_mismatch", "package_manager_unverified", "dpkg_not_clean",
            "package_manager_busy_or_unknown", "root_space_unknown", "root_space_insufficient",
            "memory_unknown", "memory_insufficient", "inspection_unavailable",
            "apt_layout_unreviewed", "apt_preferences_present", "architecture_unreviewed",
            "multiarch_unreviewed", "source_syntax_unreviewed", "suite_unreviewed",
            "source_options_unreviewed", "base_archive_missing", "security_archive_missing",
            "migration_protection_disabled", "migration_recovery_coverage_unverified",
            "installer_target_excluded", "compatibility_unverified", "installed_version_unknown",
            "installed_os_unknown", "metadata_unavailable", "metadata_invalid", "invalid_candidate",
        )
        for lang in ("en", "es"):
            with self.subTest(lang=lang):
                catalogue = json.loads((ROOT / "lib/i18n" / f"{lang}.json").read_text())
                result = subprocess.run(
                    ["bash", "-c", 'source "$1"; shift; '
                     'tr() { python3 "$TRANSLATE" "$@"; }; '
                     'forge_os_plan_notice blocked 100 guest100 12 13 trixie "$1" -',
                     "_", str(ROOT / "lib/lxc/os/plan.sh"), ",".join((*codes, "future_reason"))],
                    env={**self.env, "FORGE_LANGUAGE": lang,
                         "TRANSLATE": str(ROOT / "lib/i18n/translate.py")},
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stderr.splitlines()
                self.assertEqual(lines[1:-1],
                                 ["  - " + catalogue["os.plan.reason." + code]
                                  for code in (*codes, "fallback")])
                self.assertEqual(lines[-1], catalogue["os.plan.routine_unaffected"])
                self.assertEqual(result.stdout, "")
                for code in (*codes, "future_reason"):
                    self.assertNotIn(code, result.stderr)

    def test_os_frozen_plan_validates_authorization_evidence(self):
        result = self.invoke("100", PLAN_OS_ID="debian", PLAN_OS_VERSION="12")
        row = result.stdout.strip()
        self.assertEqual(self.decisions(result)[0]["os_decision"], "deferred")
        lock = self.root / "plan-lock"
        for record, expected in (
            (row, 0), (row.replace("os_decision=deferred", "os_decision=approved"), 0),
            (row.replace("os_target=13", "os_target=14"), 1),
            (row.replace("os_reasons=installer_target_declared",
                         "os_reasons=verified"), 1),
        ):
            with self.subTest(record=record):
                lock.write_text(f"plan\t{record}\nmeta\tresource_plan_complete\ttrue\n")
                check = subprocess.run(
                    ["bash", "-c", 'source "$1"; forge_resource_load_plan && '
                     '[[ "${FORGE_PLAN_OS_DECISION[100]}" =~ ^(deferred|approved)$ && '
                     '"${FORGE_PLAN_OS_TARGET[100]}" == 13 ]]',
                     "_", str(ROOT / "lib/lxc/resources/decisions.sh")],
                    env={**self.env, "FORGE_LOCK_FILE": str(lock)},
                    capture_output=True, text=True)
                self.assertEqual(check.returncode, expected, check.stderr)

    def test_os_installer_defaults_mismatch_unknown_and_fixed_exclusion(self):
        for definition, evidence, decision in (
            ('APP="Example"\nvar_os="${var_os:-debian}"\nvar_version="${var_version:-12}"\nheader_info "$APP"',
             "application_compatibility_unverified", "approved"),
            ('APP="Example"\nvar_os="${var_os:-debian}"\nvar_version="12"\nheader_info "$APP"',
             "installer_target_excluded", "blocked"),
            ('APP="Example"\nif true; then\nvar_os="debian"\nvar_version="13"\nfi\nheader_info "$APP"',
             "application_compatibility_unverified", "approved"),
        ):
            with self.subTest(definition=definition):
                result = self.invoke("100", answers="y\n", PLAN_OS_ID="debian",
                                     PLAN_OS_VERSION="12", PLAN_DEFINITION=definition)
                row = self.decisions(result)[0]
                self.assertEqual(row["os_reasons"], evidence)
                self.assertEqual(row["os_decision"], decision)
                self.assertEqual("Authorize Debian 12 → 13 migration" in result.stderr,
                                 decision == "approved")
                self.assertEqual(row["decision"], "ready")
        result = self.invoke("100", answers="sí\n", PLAN_OS_ID="debian",
                             PLAN_OS_VERSION="12", PLAN_NONCOMMUNITY="100",
                             FORGE_LANGUAGE="es")
        self.assertEqual(self.decisions(result)[0]["os_decision"], "approved")
        self.assertIn("compatibilidad de aplicaciones desconocida", result.stderr)
        self.assertIn("  La migración del SO requiere un backup y restauración automática.\n"
                      "  ¿Autorizar la migración de Debian 12 → 13 del LXC 100 (guest100)? "
                      "[s]í/[n]o (por defecto: no):   Migración del SO autorizada.", result.stderr)

    def test_os_consent_unified_preflight_separates_notice_and_question(self):
        result = self.invoke("100", answers="y\n", PLAN_OS_ID="debian",
                             PLAN_OS_VERSION="12", FORGE_UI_UNIFIED="true")
        self.assertEqual(self.decisions(result)[0]["os_decision"], "approved")
        self.assertIn("  A backup and automatic rollback are required for OS migration.\n"
                      "  Authorize Debian 12 → 13 migration for LXC 100 (guest100)? "
                      "[y]es/[n]o (default: no):\n"
                      "  OS migration authorized.\n", result.stderr)

    def test_unknown_availability_and_unconditional_hooks_keep_resource_planning(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
        for availability in ("unknown", "hooks", "pending", "invalid"):
            with self.subTest(availability=availability):
                result = self.invoke("100", PLAN_DEFICIENT="100", answers="y\n",
                                     PLAN_AVAILABILITY=availability)
                self.assertEqual(self.decisions(result)[0]["decision"], "approved")
                self.assertIn(["requirements", "100", "official true false trek"], self.calls())
                if availability == "hooks":
                    self.assertIn("Custom hook version availability is undetermined; update required by policy.",
                                  result.stderr)
                self.assert_restored()

    def test_version_metadata_preserved_for_pending_target(self):
        self.config.write_text("UPDATE_LXC_IF_APPLICATION_UPDATE=true\n")
        result = self.invoke("100", PLAN_LAUNCHER_SLUG="caddy",
                             PLAN_AVAILABILITY="pending app_slug=caddy app_version=v2.11.6")
        row = self.decisions(result)[0]
        self.assertEqual((row["decision"], row["app_slug"], row["app_version"]),
                         ("ready", "caddy", "v2.11.6"))

    def test_index_evidence_survives_plan_without_changing_availability(self):
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
        token = "a" * 64 + ":" + "b" * 64
        result = self.invoke("100", PLAN_AVAILABILITY="pending apt_index=" + token)
        row = self.decisions(result)[0]
        self.assertEqual(row["apt_index"], token)
        self.assertEqual(row["decision"], "ready")
        result = self.invoke("100", PLAN_AVAILABILITY="unknown apt_index=invalid")
        row = self.decisions(result)[0]
        self.assertNotIn("apt_index", row)
        self.assertEqual(row["decision"], "ready")

    def test_unknown_installed_version_keeps_confirmed_status_and_index(self):
        self.config.write_text("UPDATE_LXC_IF_APPLICATION_UPDATE=true\n")
        token = "a" * 64 + ":" + "b" * 64
        for status, expected in (("current", "skip"), ("pending", "ready"), ("unknown", "ready")):
            with self.subTest(status=status):
                row = self.decisions(self.invoke(
                    "100", PLAN_AVAILABILITY=f"{status} app_slug=trek app_version=- apt_index={token}"))[0]
                self.assertEqual(row["decision"], expected)
                self.assertEqual(row["app_version"], "-")
                self.assertEqual(row["apt_index"], token)

    def test_one_launcher_read_for_pending_and_unconditional_paths(self):
        for availability in ("pending", "unknown", "hooks", "current"):
            with self.subTest(availability=availability):
                self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=true\n")
                result = self.invoke("100", PLAN_AVAILABILITY=availability)
                row = self.decisions(result)[0]
                self.assertEqual((row["app_slug"], row["app_version"]), ("trek", "-"))
                reads = [call for call in self.calls()
                         if call[:3] == ["pct", "exec", "100"] and "head -c 8192" in call[-1]]
                self.assertEqual(len(reads), 1)
                self.assertEqual(any(call[0] == "requirements" for call in self.calls()),
                                 availability != "current")
        self.config.write_text("UPDATE_LXC_IF_PACKAGES_UPDATE=false\n"
                               "UPDATE_LXC_IF_APPLICATION_UPDATE=false\n")
        row = self.decisions(self.invoke("100"))[0]
        self.assertEqual((row["app_slug"], row["app_version"]), ("trek", "-"))

    def test_manual_accept_and_refuse_in_order_with_no_resource_mutation(self):
        result = self.invoke("111", "100", "115", answers="y\nn\n",
                             PLAN_DEFICIENT="100,111")
        rows = self.decisions(result)
        self.assertEqual([(r["vmid"], r["decision"]) for r in rows],
                         [("111", "approved"), ("100", "skip"), ("115", "ready")])
        self.assertEqual([rows[0][key] for key in ("increase_cores", "increase_memory_mb", "increase_disk_gib")],
                         ["2", "4096", "8"])
        self.assertEqual([rows[1][key] for key in ("increase_cores", "increase_memory_mb", "increase_disk_gib")],
                         ["0", "0", "0"])
        self.assertEqual(result.stderr.count("Authorize the necessary permanent resource increases?"), 2)
        for position, vmid in enumerate(("111", "100", "115"), 1):
            self.assertIn(f"[{position}/3] Checking resource requirements: LXC {vmid} (guest{vmid})", result.stderr)
        self.assert_restored()
        calls = self.calls()
        self.assertLess(calls.index(["pct", "start", "111"]), calls.index(["requirements", "111", "official true false trek"]))
        self.assertLess(calls.index(["requirements", "111", "official true false trek"]), calls.index(["pct", "shutdown", "111"]))
        self.assertLess(calls.index(["pct", "shutdown", "111"]), calls.index(["requirements", "100", "official true false trek"]))

    def test_default_no_and_invalid_answer_reprompt(self):
        result = self.invoke("100", answers="maybe\n\n", PLAN_DEFICIENT="100")
        row = self.decisions(result)[0]
        self.assertEqual((row["decision"], row["reason"]), ("skip", "insufficient_resources"))
        self.assertIn("Please answer y or n.", result.stderr)
        self.assertEqual(result.stderr.count("Authorize the necessary permanent resource increases?"), 2)
        self.assert_restored()

    def test_scheduled_never_prompts_even_with_terminal(self):
        result = self.invoke("111", "100", "115", mode="unattended", answers="y\n",
                             PLAN_DEFICIENT="111", PLAN_NONCOMMUNITY="100")
        rows = self.decisions(result)
        self.assertEqual([(r["decision"], r["reason"]) for r in rows],
                         [("skip", "insufficient_resources"), ("ready", "not_community_scripts"),
                          ("ready", "resources_sufficient")])
        self.assertNotIn("Authorize the necessary", result.stderr)
        self.assertIn("Current   1    2 GB  7.5 GB", result.stderr)
        self.assertIn("Required  2    4 GB  8 GB", result.stderr)
        self.assert_restored()

    def test_deficit_table_all_resource_combinations(self):
        from itertools import combinations
        for count in (1, 2, 3):
            for deficit in combinations(("CPU", "RAM", "Storage"), count):
                with self.subTest(deficit=deficit):
                    cores = 1 if "CPU" in deficit else 4
                    ram = 2048 if "RAM" in deficit else 8192
                    disk = 6 if "Storage" in deficit else 12
                    fields = (f"current_cores={cores} required_cores=2 "
                              f"current_memory_mb={ram} required_memory_mb=4096 "
                              f"current_disk={disk}G current_disk_bytes={disk * 1073741824} required_disk_gib=8")
                    result = self.invoke("100", PLAN_DEFICIENT="100", PLAN_RESOURCE_FIELDS=fields)
                    self.assertEqual(self.decisions(result)[0]["decision"], "skip")
                    lines = result.stderr.splitlines()
                    self.assertEqual(lines.pop(0), "[1/1] Checking resource requirements: LXC 100 (guest100)")
                    self.assertEqual(lines[0], "LXC 100 (guest100) has insufficient resources")
                    self.assertEqual(lines[1], "")
                    self.assertEqual(lines[2].split(), list(deficit))
                    current = {"CPU": "1", "RAM": "2 GB", "Storage": "6 GB"}
                    required = {"CPU": "2", "RAM": "4 GB", "Storage": "8 GB"}
                    self.assertEqual(lines[3].split(), ("Current " + " ".join(current[k] for k in deficit)).split())
                    self.assertEqual(lines[4].split(), ("Required " + " ".join(required[k] for k in deficit)).split())
                    # Each column is aligned in both rows.
                    for label, value in zip(deficit, (current[k] for k in deficit)):
                        self.assertEqual(lines[2].index(label), lines[3].index(value, len("Current")))
                    self.assert_restored()

    def test_sub_gigabyte_ram_and_fractional_storage_remain_exact(self):
        result = self.invoke("100", PLAN_DEFICIENT="100", PLAN_RESOURCE_FIELDS=
            "current_cores=2 required_cores=2 current_memory_mb=512 required_memory_mb=1024 "
            "current_disk=7.5G current_disk_bytes=8053063680 required_disk_gib=8")
        self.assertEqual(self.decisions(result)[0]["decision"], "skip")
        self.assertIn("512 MB", result.stderr)
        self.assertIn("7.5 GB", result.stderr)
        self.assertNotIn("CPU", result.stderr)

    def test_spanish_table_preserves_exact_alignment_and_decision(self):
        fields = ("current_cores=1 required_cores=2 current_memory_mb=1536 required_memory_mb=4096 "
                  "current_disk=7.5G current_disk_bytes=8053063680 required_disk_gib=8")
        en = self.invoke("100", PLAN_DEFICIENT="100", PLAN_RESOURCE_FIELDS=fields)
        es = self.invoke("100", PLAN_DEFICIENT="100", PLAN_RESOURCE_FIELDS=fields, FORGE_LANGUAGE="es")
        self.assertEqual(self.decisions(en), self.decisions(es))
        self.assertIn(
            "El LXC 100 (guest100) tiene recursos insuficientes\n\n"
            "           CPU  RAM      Almacenamiento\n"
            "Actual     1    1536 MB  7.5 GB\n"
            "Requerido  2    4 GB     8 GB\n\n",
            es.stderr,
        )
        self.assert_restored()

    def test_renderer_keeps_storage_units_and_rejects_invalid_columns(self):
        renderer = ROOT / "lib/ui/resource-table.py"
        for value, expected in (("512", "512 B"), ("512K", "512 KB"),
                                ("512M", "512 MB"), ("7.5G", "7.5 GB"),
                                ("1.25T", "1.25 TB")):
            with self.subTest(value=value):
                result = subprocess.run(
                    ["python3", str(renderer), "100", "guest100", "storage", value, "2048"],
                    env=self.env, text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
        for columns in ([], ["unknown", "1", "2"], ["cpu", "1"],
                        ["cpu", "1", "2", "cpu", "1", "2"]):
            result = subprocess.run(
                ["python3", str(renderer), "100", "guest100", *columns],
                env=self.env, text=True, capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")

    def test_noninteractive_manual_cannot_authorize(self):
        result = self.invoke("100", PLAN_DEFICIENT="100")
        self.assertEqual(self.decisions(result)[0]["decision"], "skip")
        self.assertNotIn("Authorize the necessary", result.stderr)
        self.assert_restored()

    def test_discovery_failures_skip_and_continue(self):
        result = self.invoke("111", "100", "115", PLAN_FAILED="111", PLAN_MALFORMED="100")
        rows = self.decisions(result)
        self.assertEqual([(r["decision"], r["reason"]) for r in rows],
                         [("skip", "resource_inspection_failed"), ("skip", "resource_inspection_failed"),
                          ("ready", "resources_sufficient")])
        self.assert_restored()

    def test_failed_start_restores_partial_start(self):
        result = self.invoke("111", "100", PLAN_START_FAILED="111")
        rows = self.decisions(result)
        self.assertEqual(rows[0]["reason"], "resource_inspection_failed")
        self.assertEqual(rows[1]["decision"], "ready")
        self.assertNotIn(["requirements", "111", "official true false trek"], self.calls())
        self.assert_restored()

    def test_failed_shutdown_aborts_plan(self):
        result = self.invoke("111", "100", PLAN_STOP_FAILED="111")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not restore initially stopped LXC 111", result.stderr)
        self.assertNotIn(["requirements", "100", "official true false trek"], self.calls())
        self.assertEqual(result.stdout, "")

    def test_all_targets_validated_before_start(self):
        for ids, extra in ((("111", "999"), {}), (("111", "111"), {}),
                           (("111", "100"), {"PLAN_TEMPLATE": "100"}),
                           (("111", "guest100"), {}),
                           (("111",), {"FORGE_LXC_BACKUP_PREFLIGHT_OK": "false"})):
            with self.subTest(ids=ids, extra=extra):
                result = self.invoke(*ids, **extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(c[0] == "pct" for c in self.calls()))
                self.assert_restored()

    def test_spanish_prompt(self):
        result = self.invoke("100", answers="sí\n", PLAN_DEFICIENT="100", FORGE_LANGUAGE="es")
        self.assertEqual(self.decisions(result)[0]["decision"], "approved")
        self.assertIn("¿Autorizar los incrementos permanentes", result.stderr)
        self.assertIn("[1/1] Comprobando requisitos de recursos: LXC 100 (guest100)", result.stderr)
        self.assertIn("Almacenamiento", result.stderr)
        self.assertIn("Actual", result.stderr)
        self.assertIn("Requerido", result.stderr)


if __name__ == "__main__":
    unittest.main()
