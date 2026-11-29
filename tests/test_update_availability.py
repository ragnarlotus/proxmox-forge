#!/usr/bin/env python3
"""Non-mutating preflight availability and conservative skip semantics."""
import importlib.util
import itertools
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / "lib/preflight"
spec = importlib.util.spec_from_file_location("releases", PREFLIGHT / "application-releases.py")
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
        (self.preflight / "update-availability.sh").symlink_to(
            PREFLIGHT / "update-availability.sh")
        for kind in ("package", "application"):
            (self.preflight / f"{kind}-updates.sh").write_text(
                f'#!/bin/bash\nprintf "{kind}\\n" >> "$TEST_CALLS"\n'
                f'exit "$TEST_{kind.upper()}_STATUS"\n')

    def gate(self, packages, application, package_status=1, app_status=1, hooks=True):
        calls = self.root / "calls"
        calls.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", str(self.preflight / "update-availability.sh"), "111",
             str(packages).lower(), str(application).lower(), str(hooks).lower(),
             str(self.hooks)], env={**self.env,
                                    "TEST_PACKAGE_STATUS": str(package_status),
                                    "TEST_APPLICATION_STATUS": str(app_status)},
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip(), calls.read_text().splitlines() if calls.exists() else []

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
                self.assertEqual("application" in calls, application and not (packages and ps == 0))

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
        result = subprocess.run(["bash", str(PREFLIGHT / "package-updates.sh"), "111"],
                                env={**self.env, "TEST_REFRESH": refresh, "TEST_AUDIT": audit,
                                     "TEST_UPGRADE": upgrade, "TEST_REMOVE": remove},
                                capture_output=True, text=True)
        return result.returncode, calls.read_text()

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
        checks, unknown = releases.release_checks(script)
        self.assertFalse(unknown)
        self.assertEqual(checks, [("mainapp", "org/app", "v3.4.2"),
                                  ("dependency", "org/dep", "")])

    def test_unsupported_checks_are_not_evidence_of_current(self):
        for script in ('if check_for_gh_release "app" "$REPO"; then',
                       'if check_for_gh_release "app" "org/repo" "" "" "v"; then',
                       'if check_for_gh_release "app" "org/repo" "${RELEASE}"; then',
                       'if check_for_gh_tag "app" "org/repo"; then',
                       'if check_for_gh_release "app" "org/repo"; then\n  git pull'):
            checks, unknown = releases.release_checks(script.replace("\\$", "$"))
            self.assertTrue(unknown)

    def test_current_pending_and_missing_marker(self):
        script = 'if check_for_gh_release "app" "org/app"; then'
        for installed, expected in (("1.2.3", releases.CURRENT),
                                    ("1.2.2", releases.PENDING),
                                    ("pending", releases.PENDING)):
            with patch.object(releases, "download", return_value=script), \
                    patch.object(releases, "marker", return_value=installed), \
                    patch.object(releases, "latest", return_value="v1.2.3"):
                self.assertEqual(releases.inspect("111", "app"), expected)
        with patch.object(releases, "download", return_value=script), \
                patch.object(releases, "marker", side_effect=ValueError("missing")):
            self.assertEqual(releases.inspect("111", "app"), releases.UNKNOWN)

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


if __name__ == "__main__":
    unittest.main()
