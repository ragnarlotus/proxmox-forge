#!/usr/bin/env python3
"""Non-mutating preflight availability and conservative skip semantics."""
import importlib.util
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / "lib/preflight"
# Resolve sibling application imports only while loading this test module.
with patch.object(sys, "path", [str(ROOT / "lib/applications"), *sys.path]):
    import legacy
    import mechanisms

    spec = importlib.util.spec_from_file_location(
        "forge_application_releases", ROOT / "lib/applications/releases.py")
    releases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(releases)


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-availability-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        guard = self.root / "guard"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.env = {**os.environ, "FORGE_RUNTIME_GUARD": str(guard),
                    "TEST_CALLS": str(self.root / "calls")}
        self.hooks = self.root / "hooks"
        self.preflight = self.root / "preflight"
        self.preflight.mkdir()
        (self.root / "discovery").symlink_to(ROOT / "lib/discovery")
        apt = self.root / "apt"
        apt.mkdir()
        applications = self.root / "applications"
        applications.mkdir()
        (self.root / "lxc/scripts").mkdir(parents=True)
        (self.root / "lxc/scripts/script-files.sh").symlink_to(ROOT / "lib/lxc/scripts/script-files.sh")
        (self.preflight / "update-availability.sh").symlink_to(
            PREFLIGHT / "update-availability.sh")
        for kind in ("package", "application"):
            helper = (apt / "availability.sh" if kind == "package"
                      else applications / "availability.sh")
            helper.write_text(
                f'#!/bin/bash\nprintf "{kind}\\n" >> "$TEST_CALLS"\n'
                f'if [[ "{kind}" == application ]]; then\n'
                '  printf "%s\\n" "$2" > "$TEST_CALLS.status"\n'
                '  printf "%s\\n" "${TEST_APP_METADATA:-}"\n'
                '  if [[ "${3:-}" == version-only ]]; then exit 0; fi\n'
                'else\n'
                '  printf "%s\\n" "${TEST_APT_METADATA:-}"\n'
                'fi\n'
                f'exit "$TEST_{kind.upper()}_STATUS"\n')

    def gate(self, packages, application, package_status=1, app_status=1, hooks=True,
             metadata="", apt_metadata=""):
        calls = self.root / "calls"
        calls.unlink(missing_ok=True)
        (self.root / "calls.status").unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", str(self.preflight / "update-availability.sh"), "111",
             str(packages).lower(), str(application).lower(), str(hooks).lower(),
             str(self.hooks)], env={**self.env,
                                    "TEST_PACKAGE_STATUS": str(package_status),
                                    "TEST_APPLICATION_STATUS": str(app_status),
                                    "TEST_APP_METADATA": metadata,
                                    "TEST_APT_METADATA": apt_metadata},
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip(), calls.read_text().splitlines() if calls.exists() else []

    def report(self, packages=True, application=True, hooks=True, package_status=0,
               app_status=0, metadata="app_slug=trek app_version=1.0 app_candidate=2.0",
               apt_metadata="apt_upgraded=3 apt_installed=1 apt_removed=0 apt_kept=2"):
        calls = self.root / "calls"
        calls.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
             "_", str(self.root / "discovery/routine.sh"), "111", str(packages).lower(),
             str(application).lower(), str(hooks).lower(), str(self.hooks)],
            env={**self.env, "TEST_PACKAGE_STATUS": str(package_status),
                 "TEST_APPLICATION_STATUS": str(app_status), "TEST_APP_METADATA": metadata,
                 "TEST_APT_METADATA": apt_metadata}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(field.split("=", 1) for field in result.stdout.split()), (
            calls.read_text().splitlines() if calls.exists() else [])

    def test_report_observes_both_conditions_even_with_unconditional_hooks(self):
        hooks = self.hooks / "111" / "update"
        hooks.mkdir(parents=True)
        (hooks / "custom.sh").write_text("exit 99")
        row, calls = self.report()
        self.assertEqual(calls, ["package", "application"])
        self.assertEqual((row["package_status"], row["application_status"], row["hook_status"]),
                         ("pending", "pending", "required"))
        self.assertEqual(row["apt_upgraded"], "3")
        self.assertEqual(row["app_candidate"], "2.0")
        # The protected gate must still short-circuit before either probe.
        self.assertEqual(self.gate(True, True), ("hooks", []))

    def test_report_preserves_unknown_and_disabled_conditions(self):
        row, calls = self.report(package_status=2, app_status=0, apt_metadata="")
        self.assertEqual(calls, ["package", "application"])
        self.assertEqual(row["package_status"], "unknown")
        self.assertNotIn("apt_upgraded", row)
        self.assertEqual(row["application_status"], "pending")
        row, calls = self.report(packages=False, application=False, hooks=False)
        self.assertEqual(calls, [])
        self.assertEqual(row, {"package_status": "disabled", "application_status": "disabled",
                               "hook_status": "disabled"})
        row, _ = self.report(package_status=0, apt_metadata="malformed", app_status=2,
                             metadata="app_slug=trek app_version=1.0 app_candidate=2.0")
        self.assertEqual(row["package_status"], "unknown")
        self.assertEqual(row["application_status"], "unknown")
        self.assertNotIn("app_candidate", row)

    def test_all_condition_combinations_and_unknowns(self):
        for packages, application, ps, aps in itertools.product(
                (False, True), (False, True), (0, 1, 2), (0, 1, 2)):
            with self.subTest(packages=packages, application=application, ps=ps, aps=aps):
                enabled = [s for s, on in ((ps, packages), (aps, application)) if on]
                expected = ("disabled" if not enabled else "pending" if 0 in enabled
                            else "unknown" if 2 in enabled else "current")
                result, calls = self.gate(packages, application, ps, aps)
                self.assertEqual(result, expected)
                self.assertEqual("package" in calls, packages)
                self.assertEqual("application" in calls,
                                 (application and not (packages and ps == 0))
                                 or (packages and not application and ps == 1))
                if "application" in calls:
                    self.assertEqual((self.root / "calls.status").read_text().strip(),
                                     str(ps) if packages else "unchecked")

    def test_availability_carries_only_valid_installed_version_metadata(self):
        metadata = "app_slug=trek app_version=5.2.2"
        for status, name in ((0, "pending"), (1, "current"), (2, "unknown")):
            self.assertEqual(self.gate(True, True, app_status=status, metadata=metadata)[0],
                             name + " " + metadata)
        # Reporting a version in packages-only mode does not enable the
        # application availability condition.
        self.assertEqual(self.gate(True, False, app_status=0, metadata=metadata)[0],
                         "current " + metadata)
        self.assertEqual(self.gate(True, True, metadata="app_slug=trek app_version=bad data")[0],
                         "current")
        self.assertEqual(self.gate(True, True, package_status=0, metadata=metadata),
                         ("pending", ["package"]))

    def test_verified_index_evidence_is_independent_of_availability(self):
        token = "a" * 64 + ":" + "b" * 64
        field = "apt_index=" + token
        self.assertEqual(self.gate(True, True, package_status=0, apt_metadata=field),
                         ("pending " + field, ["package"]))
        self.assertEqual(self.gate(True, True, package_status=1, app_status=0,
                                   metadata="app_slug=trek app_version=5.2.2",
                                   apt_metadata=field)[0],
                         "pending app_slug=trek app_version=5.2.2 " + field)
        self.assertEqual(self.gate(False, True, app_status=2, metadata=field)[0],
                         "unknown " + field)
        self.assertEqual(self.gate(False, True, app_status=0,
                                   metadata="app_slug=plex app_version=1.2 " + field)[0],
                         "pending app_slug=plex app_version=1.2 " + field)
        self.assertEqual(self.gate(True, True, apt_metadata="apt_index=invalid")[0],
                         "current")

    def test_hooks_override_gate_except_conditional_post_update(self):
        post = self.hooks / "111" / "post-update"
        post.mkdir(parents=True)
        (post / "post.sh").touch()
        self.assertEqual(self.gate(True, True)[0], "current")
        for phase in ("pre-update", "update"):
            directory = self.hooks / "111" / phase
            directory.mkdir()
            (directory / "hook.sh").touch()
            self.assertEqual(self.gate(True, True), ("hooks", []))
            self.assertEqual(self.gate(True, True, hooks=False)[0], "current")
            (directory / "hook.sh").unlink()
            (directory / "link.sh").symlink_to(post / "post.sh")
            (directory / "nested.sh").mkdir()
            self.assertEqual(self.gate(True, True)[0], "current")
            (directory / ".hidden.sh").touch()
            self.assertEqual(self.gate(True, True), ("hooks", []))
            (directory / ".hidden.sh").unlink()


class ApplicationProbeIntegrationTests(unittest.TestCase):
    def test_real_wrapper_reuses_primary_marker_across_gate_outcomes(self):
        with tempfile.TemporaryDirectory(prefix="forge-app-preflight-") as tmp:
            directory = Path(tmp)
            guard = directory / "guard"
            guard.write_text("#!/bin/bash\nexit 0\n")
            calls = directory / "calls"
            pct = directory / "pct"
            pct.write_text(
                '#!/usr/bin/env python3\n'
                'import os, sys\n'
                'from pathlib import Path\n'
                'a = sys.argv[1:]\n'
                'if a[:3] != ["exec", "111", "--"]: sys.exit(98)\n'
                'if a[3:5] == ["sh", "-c"] and "head -c 8192" in a[5]:\n'
                '    kind = "launcher"\n'
                '    print("present true false")\n'
                '    print("https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/trek.sh")\n'
                'elif a[3:5] == ["sh", "-c"] and a[-1] == "/root/.trek-binary":\n'
                '    kind = "marker"\n'
                '    print(os.environ["TEST_VERSION"])\n'
                'elif a[3:] == ["cat", "/root/.trek-binary"]:\n'
                '    kind = "duplicate_marker"\n'
                '    print(os.environ["TEST_VERSION"])\n'
                'else: sys.exit(98)\n'
                'with Path(os.environ["TEST_CALLS"]).open("a") as log: log.write(kind + "\\n")\n')
            curl = directory / "curl"
            curl.write_text(
                '#!/usr/bin/env python3\n'
                'import os, sys\n'
                'url = sys.argv[-1]\n'
                'if url.endswith("/ct/trek.sh"):\n'
                '    print(\'if check_for_gh_release "trek-binary" "org/trek"; then\')\n'
                '    print("200")\n'
                'elif url.endswith("/repos/org/trek/releases/latest"):\n'
                '    if os.environ.get("TEST_OFFLINE") == "true": sys.exit(22)\n'
                '    print(\'{"tag_name":"v5.2.2","draft":false,"prerelease":false}\')\n'
                'else: sys.exit(98)\n')
            for executable in (pct, curl):
                executable.chmod(0o755)
            env = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}",
                   "FORGE_RUNTIME_GUARD": str(guard), "TEST_CALLS": str(calls)}
            for version, offline, expected in (
                    ("5.2.2", "false", "current"),
                    ("5.2.1", "false", "pending"),
                    ("5.2.1", "true", "unknown")):
                with self.subTest(version=version, offline=offline):
                    calls.unlink(missing_ok=True)
                    result = subprocess.run(
                        ["bash", str(PREFLIGHT / "update-availability.sh"),
                         "111", "false", "true", "false", str(directory / "hooks")],
                        env={**env, "TEST_VERSION": version, "TEST_OFFLINE": offline},
                        capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(),
                                     f"{expected} app_slug=trek app_version={version}")
                    self.assertEqual(calls.read_text().splitlines(), ["launcher", "marker"])
                    calls.unlink()
                    reused = subprocess.run(
                        ["bash", str(PREFLIGHT / "update-availability.sh"),
                         "111", "false", "true", "false", str(directory / "hooks"),
                         "official true false trek"],
                        env={**env, "TEST_VERSION": version, "TEST_OFFLINE": offline},
                        capture_output=True, text=True, timeout=15)
                    self.assertEqual(reused.returncode, 0, reused.stderr)
                    self.assertEqual(reused.stdout, result.stdout)
                    self.assertEqual(calls.read_text().splitlines(), ["marker"])
                    calls.unlink()
                    report = subprocess.run(
                        ["bash", "-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
                         "_", str(ROOT / "lib/discovery/routine.sh"), "111", "false", "true",
                         "false", str(directory / "hooks"), "official true false trek"],
                        env={**env, "TEST_VERSION": version, "TEST_OFFLINE": offline},
                        capture_output=True, text=True, timeout=15)
                    self.assertEqual(report.returncode, 0, report.stderr)
                    row = dict(field.split("=", 1) for field in report.stdout.split())
                    self.assertEqual(row["application_status"], expected)
                    self.assertEqual(row["app_version"], version)
                    self.assertEqual(row.get("app_candidate"), "v5.2.2" if expected == "pending" else None)
                    self.assertEqual(calls.read_text().splitlines(), ["marker"])
            for record, expected in (("absent false false -", "current"),
                                     ("official false false trek", "current"),
                                     ("official true true trek", "unknown"),
                                     ("unrelated true false -", "unknown"),
                                     ("unreadable true false -", "unknown"),
                                     ("error false false -", "unknown"),
                                     ("malformed true false -", "unknown")):
                calls.unlink(missing_ok=True)
                result = subprocess.run(
                    ["bash", str(PREFLIGHT / "update-availability.sh"),
                     "111", "false", "true", "false", str(directory / "hooks"), record],
                    env=env, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.stdout.strip(), expected)
                self.assertFalse(calls.exists())


class PackageProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-package-probe-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        guard = self.root / "guard"
        guard.write_text("#!/bin/bash\nexit 0\n")
        pct = self.root / "pct"
        pct.write_text(
            '#!/bin/bash\n'
            'printf "%s\\n" "$*" >> "$TEST_CALLS"\n'
            'case "$*" in\n'
            '  *"dpkg --audit") printf "%s" "$TEST_AUDIT";;\n'
            '  *"apt-get -o APT::Update::Error-Mode=any update") exit "$TEST_REFRESH";;\n'
            '  *"apt-get -s dist-upgrade") printf "%s\\n" "$TEST_UPGRADE";;\n'
            '  *"apt-get -s autoremove") printf "%s\\n" "$TEST_REMOVE";;\n'
            '  *) exit 98;;\n'
            'esac\n')
        pct.chmod(0o755)
        self.env = {**os.environ, "FORGE_RUNTIME_GUARD": str(guard),
                    "PATH": f"{self.root}:{os.environ['PATH']}",
                    "TEST_CALLS": str(self.root / "calls")}

    def probe(self, upgrade="0 upgraded, 0 newly installed, 0 to remove and 3 not upgraded.",
              remove="0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.",
              refresh="0", audit=""):
        calls = self.root / "calls"
        calls.unlink(missing_ok=True)
        result = subprocess.run(["bash", str(ROOT / "lib/apt/availability.sh"), "111"],
                                env={**self.env, "TEST_REFRESH": refresh, "TEST_AUDIT": audit,
                                     "TEST_UPGRADE": upgrade, "TEST_REMOVE": remove},
                                capture_output=True, text=True)
        return result.returncode, calls.read_text()

    def test_application_only_refresh_uses_generic_apt_evidence(self):
        script = ('update_script() {\nheader_info\n'
                  'if [[ ! -d /var ]]; then\nmsg_error "missing"\nexit\nfi\n'
                  'apt_update_safe\n$STD apt -y upgrade\nexit\n}\n')
        # Preserve the mock used for APT's real package probes; allow the
        # reviewed adapter's own guest test and optional marker read.
        pct = self.root / "pct"
        pct.write_text(pct.read_text().replace(
            'case "$*" in\n',
            'case "$*" in\n  *"test -d /var") exit 0;;\n'))
        curl = self.root / "curl"
        curl.write_text('#!/bin/bash\n[[ -n "$TEST_DEFINITION" ]] || exit 22\n'
                        'printf "%s\\n200\\n" "$TEST_DEFINITION"\n')
        curl.chmod(0o755)
        current = "0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."
        for definition, package_status, expected_status, refreshes in (
                (script, "unchecked", 1, 1),
                (script, "1", 1, 0),
                (script.replace("header_info", "header_info\nunknown_migration"),
                 "unchecked", 2, 1),
                ("", "unchecked", 2, 0)):
            with self.subTest(package_status=package_status, expected=expected_status):
                calls = self.root / "calls"
                calls.unlink(missing_ok=True)
                result = subprocess.run(
                    ["bash", str(ROOT / "lib/applications/availability.sh"), "111",
                     package_status, "report", "official true false os-example"],
                    env={**self.env, "TEST_DEFINITION": definition, "TEST_REFRESH": "0",
                         "TEST_AUDIT": "", "TEST_UPGRADE": current, "TEST_REMOVE": current},
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, expected_status, result.stderr)
                self.assertEqual(calls.read_text().count("APT::Update::Error-Mode=any update"),
                                 refreshes)

    def test_generic_package_candidate_flows_through_real_guarded_wrapper(self):
        script = ('update_script() {\nheader_info\n'
                  'if [[ ! -f /etc/default/example ]]; then\nmsg_error "missing"\nexit\nfi\n'
                  '$STD apt-get update --allow-releaseinfo-change\n'
                  '$STD apt upgrade -y\nexit\n}\n')
        pct = self.root / "pct"
        pct.write_text(pct.read_text().replace(
            'case "$*" in\n',
            'case "$*" in\n'
            '  *"dpkg-query -W "*"-- example") printf "ii \\texample\\t1.0\\n";;\n'
            '  *"test -f /etc/default/example") exit 0;;\n'
            '  *"apt-get -s --with-new-pkgs upgrade") printf "%s\\n" "$TEST_APP_UPGRADE";;\n'))
        curl = self.root / "curl"
        curl.write_text('#!/bin/bash\nprintf "%s\\n200\\n" "$TEST_DEFINITION"\n')
        curl.chmod(0o755)
        summary = "1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."
        for package_status, refresh, expected_status, refreshes, simulations in (
                ("unchecked", "0", 0, 1, 1), ("0", "0", 0, 0, 1),
                ("unchecked", "100", 2, 1, 0)):
            with self.subTest(package_status=package_status, refresh=refresh):
                calls = self.root / "calls"
                calls.unlink(missing_ok=True)
                result = subprocess.run(
                    ["bash", str(ROOT / "lib/applications/availability.sh"), "111",
                     package_status, "report", "official true false example"],
                    env={**self.env, "TEST_DEFINITION": script, "TEST_REFRESH": refresh,
                         "TEST_AUDIT": "", "TEST_UPGRADE": summary, "TEST_REMOVE": "",
                         "TEST_APP_UPGRADE": "Inst example [1.0] (2.0 repo)\n" + summary},
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, expected_status, result.stderr)
                expected = "app_slug=example app_version=1.0"
                if expected_status == 0:
                    expected += " app_candidate=2.0"
                self.assertEqual(result.stdout.strip(), expected)
                log = calls.read_text()
                self.assertEqual(log.count("dpkg-query -W "), 1)
                self.assertEqual(log.count("APT::Update::Error-Mode=any update"), refreshes)
                self.assertEqual(log.count("apt-get -s --with-new-pkgs upgrade"), simulations)
                self.assertNotIn("--allow-releaseinfo-change", log)

    def test_report_uses_same_refresh_and_upgrade_counts_without_autoremove(self):
        for summary, status, counts in (
                ("7 upgraded, 2 newly installed, 1 to remove and 3 not upgraded.", 0, "7 2 1 3"),
                ("0 upgraded, 0 newly installed, 2 to remove and 4 not upgraded.", 1, "0 0 2 4"),
                ("0 upgraded, 0 newly installed, 0 to remove and 4 not upgraded.", 1, "0 0 0 4"),
                ("malformed", 2, None)):
            with self.subTest(summary=summary):
                calls = self.root / "calls"
                calls.unlink(missing_ok=True)
                result = subprocess.run(
                    ["bash", str(ROOT / "lib/apt/availability.sh"), "111", "report"],
                    env={**self.env, "TEST_REFRESH": "0", "TEST_AUDIT": "",
                         "TEST_UPGRADE": summary, "TEST_REMOVE": "unexpected"},
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, status, result.stderr)
                if counts:
                    row = dict(field.split("=", 1) for field in result.stdout.split())
                    self.assertEqual(" ".join(row[key] for key in
                                              ("apt_upgraded", "apt_installed", "apt_removed", "apt_kept")), counts)
                else:
                    self.assertEqual(result.stdout, "")
                self.assertEqual(calls.read_text().count("APT::Update::Error-Mode=any update"), 1)
                self.assertEqual(calls.read_text().count("apt-get -s dist-upgrade"), 1)
                self.assertNotIn("autoremove", calls.read_text())

    def test_held_only_is_no_change_and_only_simulations_run(self):
        rc, calls = self.probe()
        self.assertEqual(rc, 1)
        self.assertIn("APT::Update::Error-Mode=any update", calls)
        self.assertIn("apt-get -s dist-upgrade", calls)
        self.assertIn("apt-get -s autoremove", calls)

    def test_upgrade_install_remove_and_configuration_actions_are_pending(self):
        for summary in ("1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.",
                        "0 upgraded, 1 newly installed, 0 to remove and 0 not upgraded.",
                        "0 upgraded, 0 newly installed, 1 to remove and 0 not upgraded.",
                        "0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.\nConf pkg (1.0)"):
            self.assertEqual(self.probe(upgrade=summary)[0], 0)
        self.assertEqual(self.probe(remove="0 upgraded, 0 newly installed, 2 to remove and 0 not upgraded.")[0], 0)

    def test_refresh_failure_unknown_summary_and_dpkg_issues_are_not_current(self):
        self.assertEqual(self.probe(refresh="100")[0], 2)
        self.assertEqual(self.probe(upgrade="unexpected output")[0], 2)
        self.assertEqual(self.probe(audit="unfinished dpkg transaction")[0], 2)


class ReleaseProbeTests(unittest.TestCase):
    def test_literal_guards_pins_and_multiple_components(self):
        script = (
            'RELEASE="v3.4.2"\n'
            'if check_for_gh_release "Main App" "org/app" "${RELEASE}" "tested"; then\n'
            '  if check_for_gh_release "dependency" "org/dep"; then\n')
        # Replace the fixture escape (Bash source is data only).
        script = script.replace("\\$", "$")
        checks, unknown = mechanisms.release_checks(script)
        self.assertFalse(unknown)
        self.assertEqual(checks, [("mainapp", "org/app", "v3.4.2", ""),
                                  ("dependency", "org/dep", "", "")])

    def test_unsupported_checks_are_not_evidence_of_current(self):
        for script in ('if check_for_gh_release "app" "$REPO"; then',
                       'if check_for_gh_release "app" "org/repo" "" "" "$PREFIX"; then',
                       'if check_for_gh_release "app" "org/repo" "${RELEASE}"; then',
                       'if check_for_gh_tag "app" "org/repo"; then',
                       'if check_for_gh_release "app" "org/repo"; then\n  git pull'):
            checks, unknown = mechanisms.release_checks(script.replace("\\$", "$"))
            self.assertTrue(unknown)

    def test_unhandled_uv_tool_update_does_not_identify_a_dependency_as_app(self):
        script = ('if check_for_gh_release "dependency" "org/dep"; then\n'
                  '  echo updating\n'
                  'fi\n'
                  '$STD uv tool install --force --python 3.12 example[all]\n')
        evidence = mechanisms.identify("example", script)
        self.assertEqual(evidence.release_guards, (("dependency", "org/dep", "", ""),))
        self.assertTrue(evidence.unsupported)
        self.assertIsNone(evidence.primary_marker)
        self.assertIsNone(evidence.installed_marker)
        self.assertFalse(evidence.requires_apt)
        for candidate in (None, {}):
            observed = {}
            with patch.object(releases, "marker", return_value="1.2.3") as marker, \
                    patch.object(releases, "latest", return_value="v1.2.3"):
                self.assertEqual(releases.inspect("111", "example", observation=observed,
                                                  script=script, candidate=candidate), releases.UNKNOWN)
                marker.assert_called_once_with("111", "dependency")
                self.assertEqual(observed, {"kind": "marker", "version": "-"})
                with self.assertRaises(ValueError):
                    releases.installed_version("111", "example", script)
                self.assertEqual(marker.call_count, 1)
            with patch.object(releases, "marker", return_value="1.2.3"), \
                    patch.object(releases, "latest", return_value="v1.2.4"):
                self.assertEqual(releases.inspect("111", "example", script=script,
                                                  candidate=candidate), releases.PENDING)
                if candidate is not None:
                    self.assertEqual(candidate, {})

    def test_legacy_marker_fallback_requires_no_unhandled_mechanism(self):
        self.assertEqual(mechanisms.identify("example", "# old definition").installed_marker,
                         "example")
        for script in ('uv tool install example', 'git pull',
                       'if check_for_gh_release "$name" "org/example"; then'):
            with self.subTest(script=script):
                self.assertIsNone(mechanisms.identify("example", script).installed_marker)

    def test_current_pending_and_missing_marker(self):
        script = 'if check_for_gh_release "app" "org/app"; then'
        for installed, expected in (("1.2.3", releases.CURRENT),
                                    ("1.2.2", releases.PENDING),
                                    ("pending", releases.PENDING)):
            with patch.object(releases, "marker", return_value=installed), \
                    patch.object(releases, "latest", return_value="v1.2.3"):
                self.assertEqual(releases.inspect("111", "app", script=script), expected)
        with patch.object(releases, "marker", side_effect=ValueError("missing")):
            self.assertEqual(releases.inspect("111", "app", script=script), releases.UNKNOWN)

    def test_release_inspection_exports_only_primary_installed_version(self):
        script = ('if check_for_gh_release "dependency" "org/dep"; then\n'
                  'if check_for_gh_release "app" "org/app"; then')
        for installed, status, version in (("1.2.2", releases.PENDING, "1.2.2"),
                                           ("1.2.3", releases.CURRENT, "1.2.3"),
                                           ("pending", releases.PENDING, "-")):
            observed = {}
            with patch.object(releases, "marker", side_effect=["1.2.3", installed]) as marker, \
                    patch.object(releases, "latest", return_value="v1.2.3"):
                self.assertEqual(releases.inspect("111", "app", observation=observed, script=script), status)
                self.assertEqual(observed, {"kind": "marker", "version": version})
                self.assertEqual(marker.call_count, 2)
        with patch.object(releases, "marker", side_effect=["1.2.3", "1.2.2"]), \
                patch.object(releases, "latest", side_effect=["v1.2.3", ValueError("offline")]):
            observed = {}
            self.assertEqual(releases.inspect("111", "app", observation=observed, script=script), releases.UNKNOWN)
            self.assertEqual(observed, {"kind": "marker", "version": "1.2.2"})

    def test_report_observes_primary_even_when_dependency_is_pending(self):
        script = ('if check_for_gh_release "dependency" "org/dep"; then\n'
                  'if check_for_gh_release "app" "org/app"; then')
        observation, candidate = {}, {}
        with patch.object(releases, "marker", side_effect=["1.0", "2.1"]) as marker, \
                patch.object(releases, "latest", side_effect=["v1.1", "v2.2"]) as latest:
            self.assertEqual(releases.inspect("111", "app", observation=observation,
                                              script=script, candidate=candidate), releases.PENDING)
            self.assertEqual(candidate, {"version": "v2.2"})
            self.assertEqual(observation, {"kind": "marker", "version": "2.1"})
            self.assertEqual(marker.call_count, 2)
            self.assertEqual(latest.call_count, 2)
        with patch.object(releases, "marker", return_value="pending"), \
                patch.object(releases, "latest") as latest:
            self.assertEqual(releases.inspect("111", "app", script=script, candidate={}),
                             releases.UNKNOWN)
            latest.assert_not_called()
        with patch.object(releases, "marker", return_value="1.0") as marker, \
                patch.object(releases, "latest", return_value="v1.1"):
            self.assertEqual(releases.inspect("111", "app", script=script), releases.PENDING)
            self.assertEqual(marker.call_count, 1)

    def test_report_candidate_comes_from_exact_simulated_application_package(self):
        report = ("Inst example-package [2.1] (2.2 repo [amd64])\n"
                  "1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.")
        candidate = {}
        with patch.object(releases, "guest", return_value=report) as guest:
            self.assertEqual(releases.package_state("111", releases.PENDING, "example-package", candidate),
                             releases.PENDING)
            self.assertEqual(candidate, {"version": "2.2"})
            self.assertEqual(guest.call_count, 1)
        candidate = {}
        with patch.object(releases, "guest", return_value=report.replace("example-package", "other")):
            self.assertEqual(releases.package_state("111", releases.PENDING, "example-package", candidate),
                             releases.PENDING)
            self.assertEqual(candidate, {})

    def test_generic_marker_identity_is_shared_and_unambiguous(self):
        for slug, script, expected in (
                ("sample", 'if check_for_gh_release "sample-binary" "org/sample"; then', "sample-binary"),
                ("sample", 'if check_for_gh_release "Sample Binary" "org/sample"; then', "samplebinary"),
                ("sample", 'if check_for_gh_release "dep" "org/dep"; then\n'
                           'if check_for_gh_release "sample" "org/sample"; then', "sample"),
                ("sample", 'if check_for_gh_release "dep" "org/dep"; then\n'
                           'if check_for_gh_release "binary" "org/sample"; then', None),
                ("sample", 'if check_for_gh_release "binary" "org/sample"; then\n'
                           'if check_for_gh_release "$OTHER" "org/other"; then', None),
                ("sample", 'if check_for_gh_release "sample" "org/sample"; then\n'
                           'if check_for_gh_release "sample" "org/other"; then', None)):
            with self.subTest(script=script):
                observed = {}
                with patch.object(releases, "marker", return_value="1.2.3") as marker, \
                        patch.object(releases, "latest", return_value="v1.2.3") as latest:
                    releases.inspect("111", slug, observation=observed, script=script)
                    self.assertEqual(observed, {"kind": "marker",
                                               "version": "1.2.3" if expected else "-"})
                    marker.reset_mock()
                    latest.reset_mock()
                    if expected:
                        self.assertEqual(releases.installed_version("111", slug, script), "1.2.3")
                        marker.assert_called_once_with("111", expected)
                    else:
                        with self.assertRaises(ValueError):
                            releases.installed_version("111", slug, script)
                        marker.assert_not_called()
                    latest.assert_not_called()

    def test_pin_queries_exact_tag_not_latest(self):
        with patch.object(releases, "download",
                          return_value='{"tag_name":"v1.2.3","draft":false,"prerelease":false}') as fetch:
            self.assertEqual(releases.latest("org/repo", "v1.2.3"), "v1.2.3")
            self.assertTrue(fetch.call_args.args[0].endswith("/releases/tags/v1.2.3"))

    def test_malformed_or_prerelease_response_does_not_confirm_current(self):
        for response in ('{}', '{"tag_name":"v1.2.3","draft":false,"prerelease":true}', '<html>'):
            with patch.object(releases, "download", return_value=response):
                with self.assertRaises(ValueError):
                    releases.latest("org/repo", "")


    def test_prefix_uses_filtered_list_and_numeric_order(self):
        script = 'if check_for_gh_release "opengym" "DuarteSantos8/openGym" "" "" "v"; then'
        self.assertEqual(mechanisms.release_checks(script),
                         ([("opengym", "DuarteSantos8/openGym", "", "v")], False))
        def item(tag, pre=False, draft=False):
            return {"tag_name": tag, "prerelease": pre, "draft": draft}
        data = [item("v1.9.0"), item("v1.10.0"), item("v9.0.0", pre=True),
                item("v8.0.0", draft=True), item("other-10.0.0")]
        with patch.object(releases, "download", return_value=json.dumps(data)) as fetch:
            self.assertEqual(releases.latest("org/repo", "", "v"), "v1.10.0")
            self.assertTrue(fetch.call_args.args[0].endswith("/releases?per_page=100"))
        for malformed in ([], [item("v1.2.3-special")], [item("other-1.0")]):
            with patch.object(releases, "download", return_value=json.dumps(malformed)):
                with self.assertRaises(ValueError):
                    releases.latest("org/repo", "", "v")


class ReviewedUpdaterTests(unittest.TestCase):
    def script(self, slug, function="update_script"):
        return function + "() {\n" + legacy.REVIEWED_BODIES[slug] + "\n}\n"

    def test_apt_requirement_preserves_legacy_index_evidence_independent_of_review(self):
        for slug, required in legacy.LEGACY_APT_REQUIRED.items():
            script = self.script(slug)
            for identity, definition, expected, matches in (
                    (slug, script, required, True),
                    (slug, script.replace("header_info", "header_info\nunknown_migration"),
                     required, False),
                    (slug, "", required, False),
                    ("unrelated-app", script, mechanisms.identify("unrelated-app", script).apt.detected, False)):
                with self.subTest(slug=identity, expected=expected, matches=matches):
                    evidence = mechanisms.identify(identity, definition)
                    self.assertEqual(evidence.requires_apt, expected)
                    self.assertEqual(evidence.legacy_matches, matches)
                    result = subprocess.run(
                        ["python3", str(ROOT / "lib/applications/releases.py"),
                         "--requires-apt", identity],
                        input=definition, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0 if expected else 1, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_targeted_package_check_when_only_application_condition_enabled(self):
        current = "0 upgraded, 0 newly installed, 0 to remove and 1 not upgraded."
        pending = "1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."
        for output, expected in ((current, releases.CURRENT), (pending, releases.PENDING),
                                 ("invalid", releases.UNKNOWN)):
            with patch.object(releases, "guest", return_value=output) as guest:
                self.assertEqual(releases.package_state("111", releases.PENDING, "example-package"), expected)
                self.assertIn("--only-upgrade", guest.call_args.args)
        self.assertEqual(releases.package_state("111", releases.PENDING), releases.UNKNOWN)

    def test_pihole_requires_all_three_fresh_stable_components(self):
        lines = []
        for component in ("CORE", "WEB", "FTL"):
            lines += [component + "_BRANCH=master", component + "_VERSION=v6.6",
                      "GITHUB_" + component + "_VERSION=v6.6"]
        data = "\n".join(lines)
        for output, expected in ((data, releases.CURRENT),
                                 (data.replace("GITHUB_WEB_VERSION=v6.6", "GITHUB_WEB_VERSION=v6.7"), releases.PENDING),
                                 (data.replace("FTL_BRANCH=master", "FTL_BRANCH=development"), releases.UNKNOWN),
                                 (data.replace("GITHUB_FTL_VERSION=v6.6", "GITHUB_FTL_VERSION=null"), releases.UNKNOWN)):
            with patch.object(releases, "guest", return_value=output) as guest:
                observed = {}
                self.assertEqual(releases.pihole_state("111", observed), expected)
                self.assertEqual(observed, {"kind": "probe", "version": "v6.6"})
                self.assertIn("updatechecker", guest.call_args.args[-1])
                self.assertNotIn("-up", guest.call_args.args[-1])

    def test_wireguard_dashboard_version_check_is_read_only(self):
        script = self.script("wireguard") + self.script("wireguard_deb", "update_deb_based")
        wgd = self.script("wgdashboard", "update_wgd")
        commit = "a" * 40
        for head, expected in ((commit, releases.CURRENT), ("b" * 40, releases.PENDING)):
            with patch.object(releases, "guest", side_effect=[
                    "dashboard", wgd, head, commit + "\trefs/tags/v4.3.0"]) as guest, \
                    patch.object(releases, "latest", return_value="v4.3.0"):
                observed = {}
                self.assertEqual(releases.wireguard_state("111", script, releases.CURRENT, observed), expected)
                self.assertEqual(observed, {"kind": "probe",
                                           "version": "v4.3.0" if head == commit else "-"})
                self.assertIn("ls-remote", guest.call_args.args)
            with patch.object(releases, "guest", side_effect=[
                    "dashboard", wgd, head, commit + "\trefs/tags/v4.3.0"]), \
                    patch.object(releases, "latest", return_value="v4.3.0"):
                if head == commit:
                    self.assertEqual(releases.installed_version("111", "wireguard", script), "v4.3.0")
                else:
                    with self.assertRaises(ValueError):
                        releases.installed_version("111", "wireguard", script)
        with patch.object(releases, "guest", side_effect=["dashboard", "unknown updater"]), \
                patch.object(releases, "latest") as latest:
            self.assertEqual(releases.wireguard_state("111", script, releases.CURRENT), releases.UNKNOWN)
            latest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
