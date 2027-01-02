#!/usr/bin/env python3
"""DET04A: local read-only detection, protected gate and persisted observations."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "lib/applications"
ROUTINE = ROOT / "lib/discovery/routine.sh"
GATE = ROOT / "lib/preflight/update-availability.sh"
RESULT = ROOT / "lib/results/application.sh"


class LocalDetectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-local-detection-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hooks = self.root / "hooks"
        self.detectors = self.hooks / "131/detection"
        self.detectors.mkdir(parents=True)
        self.calls_file = self.root / "calls"
        self.version = self.root / "version"
        self.version.write_text("0.2.15+arch.abc123\n")
        guard = self.root / "guard"
        guard.write_text("exit 0\n")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        pct = bin_dir / "pct"
        pct.write_text(r'''#!/usr/bin/env python3
import json, os, sys, subprocess
from pathlib import Path
args = sys.argv[1:]
assert args[:10] == ["exec", "131", "--", "timeout", "-k", "2", "30", "bash", "-s", "--"], args
assert not Path("/proc/self/fd/200").exists()
body = sys.stdin.buffer.read()
with Path(os.environ["DETECTOR_CALLS"]).open("a") as out:
    out.write(json.dumps({"args": args[10:], "body": body.decode()}) + "\n")
sys.exit(subprocess.run(["bash", "-s", "--", *args[10:]], input=body).returncode)
''')
        pct.chmod(0o755)
        self.env = {**os.environ, "FORGE_RUNTIME_GUARD": str(guard),
                    "DETECTOR_CALLS": str(self.calls_file), "DETECTOR_VERSION": str(self.version),
                    "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        self.installed('cat "$DETECTOR_VERSION"\n')

    def installed(self, body):
        (self.detectors / "installed.sh").write_text(body)

    def available(self, body):
        (self.detectors / "available.sh").write_text(body)

    def calls(self):
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def invoke(self, *args, **env):
        self.calls_file.unlink(missing_ok=True)
        return subprocess.run(["bash", *map(str, args)], env={**self.env, **env},
                              text=True, capture_output=True, timeout=10)

    def probe(self, mode="availability"):
        return self.invoke(APP / "availability.sh", "131", "unchecked", mode,
                           "official true false debian", self.detectors)

    def gate(self, hooks=True, packages=False, application=True, hooks_if_unknown=True):
        return self.invoke(GATE, "131", str(packages).lower(), str(application).lower(),
                           str(hooks).lower(), self.hooks, str(hooks_if_unknown).lower(),
                           "official true false debian")

    def report(self, hooks=True, application=True):
        result = self.invoke("-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
                             "_", ROUTINE, "131", "false", str(application).lower(),
                             str(hooks).lower(), self.hooks, "official true false debian")
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(field.split("=", 1) for field in result.stdout.split())

    def test_local_identity_and_compatible_candidate_before_base_launcher(self):
        self.available('[[ "$1" == 0.2.15+arch.abc123 ]] || exit 2\nprintf "0.2.15+arch.def456\\n"\n')
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         "app_slug=@local app_version=0.2.15+arch.abc123 app_candidate=0.2.15+arch.def456")
        self.assertEqual([call["args"] for call in self.calls()], [[], ["0.2.15+arch.abc123"]])
        row = self.report(application=False)
        self.assertEqual(row["application_status"], "pending")
        self.assertEqual(row["app_slug"], "@local")
        self.assertEqual(row["app_candidate"], "0.2.15+arch.def456")

    def test_no_current_claim_without_explicit_valid_matching_version(self):
        cases = [
            ('printf "%s\\n" "$1"; exit 1\n', 1),
            ('exit 1\n', 2),
            ('printf "1.0\\n"; exit 1\n', 2),
            ('printf "%s\\n" "$1"\n', 2),
            ('printf "1.0\\nextra\\n"\n', 2),
            ('printf "1\\000.0\\n"\n', 2),
            ('printf "1.0\\n\\n"\n', 2),
            ('printf "1.0\\n"; exit 124\n', 2),
            ('printf "1.0\\n"; exit 2\n', 2),
            ('printf "1.%0130d\\n" 0\n', 2),
        ]
        for body, rc in cases:
            with self.subTest(body=body):
                self.available(body)
                result = self.probe()
                self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
                self.assertNotIn("app_candidate", result.stdout)

    def test_missing_installed_is_independent_but_cannot_establish_noop(self):
        (self.detectors / "installed.sh").unlink()
        self.available('[[ "$1" == - ]] || exit 2; printf "2.0\\n"\n')
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=@local app_version=- app_candidate=2.0")
        self.assertEqual([call["args"] for call in self.calls()], [["-"]])
        self.available('printf "2.0\\n"; exit 1\n')
        self.assertEqual(self.probe().returncode, 2)

    def test_version_only_does_not_query_candidate_but_hook_gate_does(self):
        self.available("exit 99\n")
        update = self.hooks / "131/update"
        update.mkdir()
        (update / "update.sh").write_text("exit 98\n")
        result = self.gate(packages=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         "hooks hook_decision=run app_slug=@local app_version=0.2.15+arch.abc123")
        self.assertEqual(len(self.calls()), 2)
        result = self.probe("version-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls()), 1)
        row = self.report()
        self.assertEqual(row["application_status"], "unknown")
        self.assertEqual(row["hook_status"], "undetermined")
        self.assertEqual(len(self.calls()), 2)

    def test_gate_pending_current_unknown_and_disabled_detectors(self):
        for body, decision in (('printf "2.0\\n"\n', "pending"),
                               ('printf "%s\\n" "$1"; exit 1\n', "current"),
                               ("exit 1\n", "unknown")):
            with self.subTest(decision=decision):
                self.available(body)
                result = self.gate()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(),
                                 f"{decision} hook_decision=none app_slug=@local app_version=0.2.15+arch.abc123")
        row = self.report(hooks=False, application=False)
        self.assertEqual(row["application_status"], "unknown")
        self.assertEqual(row["hook_status"], "disabled")
        self.assertEqual(len(self.calls()), 2)

    def test_custom_hooks_use_verified_versions_and_master_policy(self):
        update = self.hooks / "131/update"
        update.mkdir()
        (update / "update.sh").write_text("exit 98\n")
        for body, status, fallback, enabled, expected, hook in (
            ('printf "%s\\n" "$1"; exit 1\n', "current", True, True, "current", "current"),
            ('printf "2.0\\n"\n', "pending", False, True, "pending", "run"),
            ('exit 2\n', "undetermined", True, True, "hooks", "run"),
            ('exit 2\n', "undetermined", False, True, "current", "unknown_disabled"),
            ('printf "2.0\\n"\n', "pending", True, False, "current", "disabled"),
        ):
            with self.subTest(status=status, fallback=fallback, enabled=enabled):
                self.available(body)
                result = self.gate(hooks=enabled, hooks_if_unknown=fallback)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(),
                                 f"{expected} hook_decision={hook} app_slug=@local app_version=0.2.15+arch.abc123")
                self.assertEqual(len(self.calls()), 2)
                row = self.report(hooks=enabled, application=False)
                self.assertEqual(row["hook_status"], status if enabled else "disabled")
                self.assertEqual(len(self.calls()), 2)
        # A known candidate without a verified installed version does not
        # bypass the administrator's unknown-version execution policy.
        (self.detectors / "installed.sh").unlink()
        self.available('printf "2.0\\n"\n')
        result = self.gate(hooks_if_unknown=False)
        self.assertEqual(result.stdout.strip(),
                         "current hook_decision=unknown_disabled app_slug=@local app_version=-")
        self.assertEqual(self.report()["hook_status"], "undetermined")
        # Disabling the built-in application availability gate does not
        # disable independent local custom update policy.
        self.installed('cat "$DETECTOR_VERSION"\n')
        result = self.gate(application=False, hooks_if_unknown=False)
        self.assertEqual(result.stdout.strip(),
                         "pending hook_decision=run app_slug=@local app_version=0.2.15+arch.abc123")

    def test_symlinks_pending_files_and_missing_counterpart(self):
        (self.detectors / "installed.sh").unlink()
        outside = self.root / "outside.sh"
        outside.write_text("printf '9.9\\n'\n")
        (self.detectors / "installed.sh").symlink_to(outside)
        (self.detectors / "available.sh.pending").write_text("exit 99\n")
        # No valid fixed files: do not discover a custom identity.
        result = self.invoke("-uc", 'source "$1"; forge_app_local_dir 131 "$2"',
                             "_", APP / "detectors.sh", self.hooks)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])
        self.available('printf "2.0\\n"\n')
        row = self.report()
        self.assertEqual(row["app_version"], "-")
        self.assertEqual(row["app_candidate"], "2.0")
        self.assertEqual(len(self.calls()), 1)

    def test_result_reuses_plan_and_observes_persisted_version_without_changelog(self):
        self.available("exit 99\n")
        prior = "0.2.15+arch.abc123"
        for final, success in (("0.2.15+arch.def456", "true"), (prior, "false")):
            with self.subTest(final=final, success=success):
                self.version.write_text(final + "\n")
                result = self.invoke("-uc", r'''source "$1"
forge_app_begin 131 /usr/bin/update @local "$3" "$2"
forge_app_finalize 131 "" "$4"
printf '%s|%s|%s\n' "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY"
''', "_", RESULT, self.hooks, prior, success)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f"{prior}|{final}|-")
                self.assertEqual(len(self.calls()), 1)

    def test_result_with_no_launcher_and_unknown_final_observation(self):
        self.available("exit 99\n")
        result = self.invoke("-uc", r'''source "$1"
forge_app_begin 131 none "" - "$2"
printf '%s\n' "$FORGE_APP_BEFORE"
printf 'invalid\n' > "$DETECTOR_VERSION"
forge_app_finalize 131
printf '%s|%s\n' "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER"
''', "_", RESULT, self.hooks)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "0.2.15+arch.abc123\n-|-")
        self.assertEqual(len(self.calls()), 2)

    def test_builtin_post_update_comparison_is_not_local_app_comparison(self):
        result = self.invoke("-uc", r'''source "$1"
forge_app_read_version() { [[ "$2" == debian ]] && printf '2.0\n'; }
forge_app_begin 131 /usr/bin/update @local 1.0 "$2"
forge_app_builtin_changed 131 2.0 "" debian; printf 'unchanged=%s\n' "$?"
forge_app_builtin_changed 131 1.0 "" debian; printf 'changed=%s\n' "$?"
forge_app_builtin_changed 131 1.0 "" -; printf 'unknown=%s\n' "$?"
printf '%s|%s\n' "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER"
''', "_", RESULT, self.hooks)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "unchanged=1\nchanged=0\nunknown=2\n1.0|-")
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
