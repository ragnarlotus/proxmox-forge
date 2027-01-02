#!/usr/bin/env python3
"""DET04B: versioned fallback discovery, precedence and persisted results."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PRIMARY = 'if check_for_gh_release "sample" "org/sample"; then\n  :\nfi\n'
ADDITIONAL = 'if check_for_gh_release "addon" "org/addon"; then\n  :\nfi\n'


class CommunityDetectorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-community-detector-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "lib"
        shutil.copytree(ROOT / "lib", self.lib, ignore=shutil.ignore_patterns("__pycache__"))
        self.app = self.lib / "applications"
        self.library = self.app / "detectors"
        self.detectors = self.library / "sample"
        self.detectors.mkdir()
        self.hooks = self.root / "hooks"
        self.calls_file = self.root / "calls"
        self.version = self.root / "version"
        self.version.write_text("1.0\n")
        guard = self.root / "guard"
        guard.write_text("exit 0\n")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        pct = bin_dir / "pct"
        pct.write_text(r'''#!/usr/bin/env python3
import json, os, sys, subprocess
from pathlib import Path
args = sys.argv[1:]
assert args[:3] == ["exec", "111", "--"], args
assert not Path("/proc/self/fd/200").exists()
def log(kind, *values):
    with Path(os.environ["DETECTOR_CALLS"]).open("a") as out:
        out.write(json.dumps([kind, *values]) + "\n")
if args[3:10] == ["timeout", "-k", "2", "30", "bash", "-s", "--"]:
    body = sys.stdin.buffer.read()
    log("detector", *args[10:], body.decode())
    sys.exit(subprocess.run(["bash", "-s", "--", *args[10:]], input=body).returncode)
elif args[3:5] == ["sh", "-c"] and ".pending" in args[5]:
    name = args[-1].removeprefix("/root/.")
    log("marker", name)
    value = os.environ.get("TEST_MARKER_" + name.upper())
    if not value: sys.exit(1)
    print(value)
elif args[3] == "cat":
    name = args[-1].removeprefix("/root/.")
    log("marker", name)
    value = os.environ.get("TEST_MARKER_" + name.upper())
    if not value: sys.exit(1)
    print(value)
else:
    sys.exit(98)
''')
        curl = bin_dir / "curl"
        curl.write_text(r'''#!/usr/bin/env python3
import json, os, sys
url = sys.argv[-1]
if url.endswith("/ct/sample.sh"):
    if os.environ.get("TEST_OFFLINE"): sys.exit(22)
    print(os.environ["TEST_DEFINITION"])
    print("200")
elif "/releases/latest" in url:
    name = url.split("/")[-3].upper()
    value = os.environ.get("TEST_REMOTE_" + name)
    if not value: sys.exit(22)
    print(json.dumps({"tag_name": value, "draft": False, "prerelease": False}))
else:
    sys.exit(98)
''')
        for script in (pct, curl):
            script.chmod(0o755)
        self.env = {**os.environ, "FORGE_RUNTIME_GUARD": str(guard),
                    "DETECTOR_CALLS": str(self.calls_file), "DETECTOR_VERSION": str(self.version),
                    "TEST_DEFINITION": 'check_for_gitlab_release "sample" "org/sample"',
                    "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        self.script("installed", 'cat "$DETECTOR_VERSION"\n')
        self.script("available", '[[ "$1" == 1.0 ]] || exit 2; printf "2.0\\n"\n')

    def script(self, name, body):
        (self.detectors / (name + ".sh")).write_text(body)

    def invoke(self, *args, **env):
        self.calls_file.unlink(missing_ok=True)
        return subprocess.run(["bash", *map(str, args)], env={**self.env, **env},
                              text=True, capture_output=True, timeout=15)

    def probe(self, mode="availability", launcher="official true false sample",
              package="unchecked", **env):
        return self.invoke(self.app / "availability.sh", "111", package, mode, launcher, **env)

    def calls(self):
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def detector_args(self):
        return [call[1:-1] for call in self.calls() if call[0] == "detector"]

    def gate(self, **env):
        return self.invoke(self.lib / "preflight/update-availability.sh", "111",
                           "false", "true", "false", self.hooks, "true",
                           "official true false sample", **env)

    def test_fallback_shared_by_report_gate_and_installed_only(self):
        result = self.invoke("-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
                             "_", self.lib / "discovery/routine.sh", "111", "false", "true",
                             "false", self.hooks, "official true false sample")
        self.assertEqual(result.returncode, 0, result.stderr)
        row = dict(field.split("=", 1) for field in result.stdout.split())
        self.assertEqual(row["application_status"], "pending")
        self.assertEqual(row["app_slug"], "sample")
        self.assertEqual(row["app_version"], "1.0")
        self.assertEqual(row["app_candidate"], "2.0")
        self.assertEqual(self.detector_args(), [[], ["1.0"]])
        result = self.gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "pending hook_decision=disabled app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [[], ["1.0"]])
        result = self.probe("version-only")
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [[]])

    def test_generic_version_and_candidate_take_precedence(self):
        for remote, rc in (("2.0", 0), ("1.0", 1)):
            with self.subTest(remote=remote):
                result = self.probe(TEST_DEFINITION=PRIMARY, TEST_MARKER_SAMPLE="1.0",
                                    TEST_REMOTE_SAMPLE=remote)
                self.assertEqual(result.returncode, rc, result.stderr)
                expected = "app_slug=sample app_version=1.0"
                if rc == 0:
                    expected += " app_candidate=2.0"
                self.assertEqual(result.stdout.strip(), expected)
                self.assertEqual(self.detector_args(), [])
                self.assertEqual(self.calls(), [["marker", "sample"]])

    def test_report_and_gate_share_verified_version_equality(self):
        definition = """function update_script() {
NODE_VERSION="24" setup_nodejs
if check_for_gh_release "sample" "org/sample"; then
  cd /opt/sample
  npm ci
fi
}
"""
        env = dict(TEST_DEFINITION=definition, TEST_MARKER_SAMPLE="1.0",
                   TEST_REMOTE_SAMPLE="v1.0")
        # No fallback or extra fetch should be needed.
        self.script("available", "exit 2")
        result = self.invoke("-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
                             "_", self.lib / "discovery/routine.sh", "111", "false", "true",
                             "false", self.hooks, "official true false sample", **env)
        self.assertIn("application_status=current", result.stdout)
        self.assertIn("app_version=1.0", result.stdout)
        self.assertEqual(self.detector_args(), [])
        gate = self.gate(**env)
        self.assertEqual(gate.stdout.strip(), "current hook_decision=disabled app_slug=sample app_version=1.0")
        # Failures to query the actual available version remain unknown.
        report = self.probe(**{**env, "TEST_REMOTE_SAMPLE": ""})
        self.assertEqual(report.returncode, 2, report.stdout + report.stderr)

    def test_available_fallback_receives_valid_generic_version(self):
        (self.detectors / "installed.sh").unlink()
        result = self.probe(TEST_DEFINITION=PRIMARY, TEST_MARKER_SAMPLE="1.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0 app_candidate=2.0")
        self.assertEqual(self.detector_args(), [["1.0"]])

    def test_verified_primary_equality_is_not_overridden_by_component_update(self):
        env = dict(TEST_DEFINITION=PRIMARY + ADDITIONAL, TEST_MARKER_SAMPLE="1.0",
                   TEST_REMOTE_SAMPLE="1.0", TEST_MARKER_ADDON="1.0", TEST_REMOTE_ADDON="2.0")
        result = self.probe(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [])
        result = self.gate(**env)
        self.assertEqual(result.stdout.strip(), "pending hook_decision=disabled app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [])
        # If primary release evidence is actually missing, the fallback
        # can supply it without cancelling the component update.
        env["TEST_REMOTE_SAMPLE"] = ""
        result = self.probe(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0 app_candidate=2.0")
        self.assertEqual(self.detector_args(), [["1.0"]])
        self.script("available", 'printf "%s\\n" "$1"; exit 1\n')
        result = self.gate(**env)
        self.assertEqual(result.stdout.strip(), "pending hook_decision=disabled app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [["1.0"]])

    def test_matching_fallback_is_current_for_both_consumers(self):
        self.script("available", 'printf "%s\\n" "$1"; exit 1\n')
        result = self.gate()
        self.assertEqual(result.stdout.strip(), "current hook_decision=disabled app_slug=sample app_version=1.0")
        result = self.probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0")
        result = self.probe(TEST_OFFLINE="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.gate(TEST_OFFLINE="1").stdout.strip(),
                         "current hook_decision=disabled app_slug=sample app_version=1.0")
        apt_definition = "function update_script() {\n  apt-get update\n  apt-get upgrade -y\n}\n"
        for package in ("1", "2", "0"):
            # Independent package evidence does not hide verified version equality.
            result = self.probe(package=package)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            # Both callers confirm equality independently of APT status;
            # the package gate handles its own status separately.
            definition = apt_definition + self.env["TEST_DEFINITION"]
            result = self.probe(package=package, TEST_DEFINITION=definition)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            for actual_definition in (definition, self.env["TEST_DEFINITION"]):
                gate = self.probe("availability", package=package, TEST_DEFINITION=actual_definition)
                self.assertEqual(gate.returncode, 1, gate.stdout + gate.stderr)
        # A known generic no-op remains valid without consulting the fallback.
        gate = self.probe("availability", package="1", TEST_DEFINITION=PRIMARY,
                          TEST_MARKER_SAMPLE="1.0", TEST_REMOTE_SAMPLE="1.0")
        self.assertEqual(gate.returncode, 1, gate.stdout + gate.stderr)
        self.assertEqual(self.detector_args(), [])
        for body in ('printf "2.0\\n"; exit 1\n', 'exit 1\n',
                     'printf "v1.0\\n"\n', 'printf "2.0\\nextra\\n"\n',
                     'printf "2.0\\n"; exit 124\n'):
            self.script("available", body)
            result = self.probe()
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertNotIn("app_candidate", result.stdout)

    def test_optional_detectors_and_unknown_installed_version(self):
        (self.detectors / "available.sh").unlink()
        result = self.probe()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=1.0")
        self.assertEqual(self.detector_args(), [[]])
        (self.detectors / "installed.sh").unlink()
        self.script("available", '[[ "$1" == - ]] || exit 2; printf "2.0\\n"\n')
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=sample app_version=- app_candidate=2.0")
        self.assertEqual(self.detector_args(), [["-"]])
        self.script("available", 'printf "1.0\\n"; exit 1\n')
        self.assertEqual(self.probe().returncode, 2)

    def test_unverified_launcher_and_local_identity_never_use_library(self):
        for record, rc in (("unrelated true false -", 2), ("malformed true false -", 2),
                           ("official true true sample", 2), ("official false false sample", 1),
                           ("official true false another", 2), ("official true false ../sample", 2)):
            with self.subTest(record=record):
                result = self.probe(launcher=record)
                self.assertEqual(result.returncode, rc, result.stderr)
                self.assertEqual(self.detector_args(), [])
        local = self.hooks / "111/detection"
        local.mkdir(parents=True)
        (local / "installed.sh").write_text('printf "9.0\\n"\n')
        result = self.invoke(self.app / "availability.sh", "111", "unchecked", "availability",
                             "official true false sample", local)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout.strip(), "app_slug=@local app_version=9.0")
        self.assertEqual(self.detector_args(), [[]])

    def test_symlink_and_nonfixed_script_names_are_ignored(self):
        real = self.root / "outside.sh"
        real.write_text('printf "9.0\\n"\n')
        (self.detectors / "installed.sh").unlink()
        (self.detectors / "installed.sh").symlink_to(real)
        (self.detectors / "available.sh").rename(self.detectors / "available.sh.pending")
        self.assertEqual(self.probe().returncode, 2)
        self.assertEqual(self.detector_args(), [])
        saved = self.root / "moved"
        self.detectors.rename(saved)
        (saved / "installed.sh").unlink()
        (saved / "installed.sh").write_text('printf "9.0\\n"\n')
        self.detectors.symlink_to(saved, target_is_directory=True)
        self.assertEqual(self.probe().returncode, 2)
        self.assertEqual(self.detector_args(), [])
        for slug in ("../sample", "-", "@local", "SAMPLE", "sample/other"):
            result = self.invoke("-uc", 'source "$1"; forge_app_community_dir "$2"',
                                 "_", self.app / "detectors.sh", slug)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.detector_args(), [])

    def test_final_results_reuse_planned_version_and_observe_persisted_state(self):
        for after in ("2.0", "1.0"):
            self.version.write_text(after + "\n")
            result = self.invoke("-uc", r'''source "$1"
forge_app_begin 111 /usr/bin/update sample 1.0
forge_app_finalize 111 "" false
printf '%s|%s|%s\n' "$FORGE_APP_SLUG" "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER"
''', "_", self.lib / "results/application.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "sample|1.0|" + after)
            self.assertEqual(self.detector_args(), [[]])


if __name__ == "__main__":
    unittest.main()
