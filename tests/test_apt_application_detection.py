"""Generic APT identity, installed versions and strict advisory candidates."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# Keep the application releases module separate from lib/lxc/os/releases.py
# when unittest discovers both domains in the same process.
with patch.object(sys, "path", [str(ROOT / "lib/applications"), *sys.path]):
    import mechanisms

    spec = importlib.util.spec_from_file_location(
        "forge_application_releases", ROOT / "lib/applications/releases.py")
    releases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(releases)


def body(*lines):
    return "function update_script() {\n" + "\n".join(lines) + "\n}\n"


def broad(extra=(), operation="$STD apt upgrade -y"):
    return body("header_info", "check_container_storage", "check_container_resources",
                "if [[ ! -f /etc/default/example ]]; then", 'msg_error "missing"', "exit", "fi",
                "$STD apt-get update --allow-releaseinfo-change", *extra, operation,
                'msg_ok "Updated $APP"', "exit")


def targeted(extra=()):
    return body("header_info", "if ! dpkg -l example-server &>/dev/null; then",
                'msg_error "missing"', "exit", "fi", *extra, "apt_update_safe",
                "$STD apt install -y example-server", "exit")


ZERO = "0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."
ONE = "1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."


class AptApplicationDetectionTests(unittest.TestCase):
    def test_generic_identity_uses_verified_definition_not_lxc_or_package_list_guess(self):
        for script, package, complete in (
                (broad(), "example", True),
                (targeted(), "example-server", True),
                (targeted(("unknown_migration",)), "example-server", False),
                (body("apt_update_safe", "apt upgrade -y"), None, True),
                (body("apt install -y dependency"), None, False),
                (body('apt install "$APP"'), None, False),
                (body("if [[ ! -d /opt/example ]]; then", 'msg_error "missing"', "exit", "fi",
                      "apt upgrade -y"), None, True)):
            with self.subTest(script=script):
                evidence = mechanisms.identify("example", script)
                self.assertTrue(evidence.requires_apt)
                self.assertEqual(evidence.apt.package, package)
                self.assertEqual(evidence.apt.complete, complete)
        self.assertFalse(mechanisms.identify("example", "").requires_apt)
        self.assertFalse(mechanisms.identify("example", body("run_os_update")).requires_apt)

    def test_global_upgrade_reuses_indexes_and_actual_operation(self):
        for command, args in (("apt upgrade -y", ("--with-new-pkgs", "upgrade")),
                              ("apt-get -y upgrade", ("upgrade",)),
                              ("apt full-upgrade -y", ("dist-upgrade",))):
            with self.subTest(command=command), patch.object(releases, "guest", side_effect=[
                    "ii \texample\t2:1.0-1", "", "example:\n  Installed: 2:1.0-1\n  Candidate: 2:1.1-1",
                    "Inst example [2:1.0-1] (2:1.1-1 repo)\n" + ONE]) as guest:
                result = releases.inspect("111", "example", releases.PENDING, script=broad(operation=command))
                self.assertEqual(result, releases.VersionObservation(releases.PENDING, "2:1.0-1", "2:1.1-1"))
                self.assertEqual(guest.call_args_list[-1].args[-len(args):], args)
                self.assertEqual(guest.call_count, 4)

    def test_current_package_does_not_inherit_unrelated_global_updates(self):
        calls = []
        for status in (releases.PENDING, releases.CURRENT):
            with patch.object(releases, "guest", side_effect=[
                    "ii \texample\t2.1", "", "example:\n  Installed: 2.1\n  Candidate: 2.1"]) as guest:
                result = releases.inspect("111", "example", status, script=broad())
                self.assertEqual(result, releases.VersionObservation(releases.CURRENT, "2.1", "2.1"))
                calls.append(guest.call_args_list)
        self.assertEqual(calls[0], calls[1])

    def test_targeted_package_comparison_is_independent_of_migration_commands(self):
        for extra in ((), ("unknown_migration",)):
            with patch.object(releases, "guest", side_effect=[
                    "ii \texample-server\t2.1", "example-server:\n  Installed: 2.1\n  Candidate: 2.1"]) as guest:
                result = releases.inspect("111", "example", releases.CURRENT, script=targeted(extra))
                self.assertEqual(result, releases.VersionObservation(releases.CURRENT, "2.1", "2.1"))
                self.assertEqual(guest.call_args.args[-4:], ("apt-cache", "policy", "--", "example-server"))
        with patch.object(releases, "guest", side_effect=[
                "ii \texample-server\t2.1", "example-server:\n  Installed: 2.1\n  Candidate: 2.2",
                "Inst example-server [2.1] (2.2 repo)\n" + ONE]) as guest:
            result = releases.inspect("111", "example", releases.PENDING, script=targeted(("unknown_migration",)))
            self.assertEqual(result, releases.VersionObservation(releases.PENDING, "2.1", "2.2"))
            self.assertEqual(guest.call_args.args[-4:], ("install", "--only-upgrade", "--", "example-server"))

    def test_package_equality_requires_affirmative_policy(self):
        script = targeted(("unknown_migration",))
        policy = "example-server:\n  Installed: 2.1\n  Candidate: 2.1\n  Version table:"
        for response, expected in ((policy, releases.CURRENT),
                                   (policy.replace("Candidate: 2.1", "Candidate: 2.2"), releases.UNKNOWN),
                                   (policy.replace("Candidate: 2.1", "Candidate: (none)"), releases.UNKNOWN),
                                   (policy.replace("Installed: 2.1", "Installed: 1.0"), releases.UNKNOWN),
                                   (policy + "\n  Candidate: 2.1", releases.UNKNOWN)):
            with self.subTest(response=response), patch.object(releases, "guest", side_effect=[
                    "ii \texample-server\t2.1", response, ZERO]) as guest:
                result = releases.inspect("111", "example", releases.CURRENT, script=script)
                self.assertEqual(result.status, expected)
                self.assertEqual(result.installed, "2.1")
                self.assertEqual(result.available, "2.1" if expected == releases.CURRENT else "-")
                self.assertEqual(guest.call_args_list[1].args[-4:], ("apt-cache", "policy", "--", "example-server"))

    def test_missing_failed_held_or_ambiguous_evidence_is_not_current(self):
        for installed in ("rc \texample-server\t2.1", "ii \tother\t2.1",
                          "ii \texample-server\t2.1\nii \texample-server\t2.2"):
            with patch.object(releases, "guest", return_value=installed):
                with self.assertRaises(ValueError):
                    releases.installed_version("111", "example", targeted())
        for installed, status, responses in (
                ("hi \texample-server\t2.1", releases.PENDING, ["example-server:\n  Installed: 2.1\n  Candidate: 2.2"]),
                ("ii \texample-server\t2.1", releases.UNKNOWN, [])):
            with patch.object(releases, "guest", side_effect=[installed, *responses]) as guest:
                result = releases.inspect("111", "example", status, script=targeted())
                self.assertEqual(result, releases.VersionObservation(installed="2.1"))
                self.assertEqual(guest.call_count, 1 + len(responses))
        with patch.object(releases, "guest", side_effect=["ii \texample\t2.1",
                subprocess.CalledProcessError(1, ["test"])]):
            with self.assertRaises(ValueError):
                releases.installed_version("111", "example", broad())

    def test_simulation_rejects_mismatched_downgrade_and_dependency_only_candidates(self):
        for raw in ("Inst example-server [1.0] (2.2 repo)\n" + ONE,
                    "Inst example-server [2.1] (2.0 repo)\n" + ONE,
                    "Inst example-server:arm64 [2.1] (2.2 repo)\n" + ONE,
                    "Inst dependency [1.0] (2.0 repo)\n" + ONE,
                    ONE, "broken output"):
            with self.subTest(raw=raw), patch.object(releases, "guest", side_effect=[
                    "ii \texample-server\t2.1", "example-server:\n  Installed: 2.1\n  Candidate: 2.2", raw]):
                result = releases.inspect("111", "example", releases.PENDING, script=targeted())
                self.assertEqual(result, releases.VersionObservation(installed="2.1"))

    def test_apt_inside_release_guard_is_not_an_independent_apt_mechanism(self):
        guarded = body('if check_for_gh_release "example" "org/example"; then',
                       "apt install -y dependency", "fi")
        self.assertFalse(mechanisms.identify("example", guarded).apt.detected)
        mixed = body('if check_for_gh_release "dependency" "org/dep"; then', "echo update", "fi",
                     "apt upgrade -y")
        evidence = mechanisms.identify("example", mixed)
        self.assertTrue(evidence.unsupported)
        self.assertIsNone(evidence.primary_marker)
        with patch.object(releases, "marker", return_value="1.0"), \
                patch.object(releases, "latest", return_value="v1.0"):
            self.assertEqual(releases.inspect("111", "example", releases.CURRENT, script=mixed).status, releases.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
