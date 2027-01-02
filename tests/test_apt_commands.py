#!/usr/bin/env python3
"""Verify the shared APT policy through the shared guarded host/guest entry point."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENV = {"DEBIAN_FRONTEND": "noninteractive",
       "APT_LISTCHANGES_FRONTEND": "none", "NEEDRESTART_MODE": "a"}
OPTIONS = ["-y", "-o", "Dpkg::Options::=--force-confdef",
           "-o", "Dpkg::Options::=--force-confold"]

FAKE_APT = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["TEST_APT_CALLS"], "a") as out:
    out.write(json.dumps({
        "args": args,
        "target": os.environ.get("TEST_APT_TARGET", "host"),
        "env": {k: os.environ.get(k) for k in
                ("DEBIAN_FRONTEND", "APT_LISTCHANGES_FRONTEND", "NEEDRESTART_MODE")}
    }) + "\n")
if args[:1] == ["-s"]:
    print("0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.")
sys.exit(23 if args[-1] == os.environ.get("TEST_APT_FAIL") else 0)
'''

class AptCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-apt-policy-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        tools = self.root / "bin"
        tools.mkdir()
        for name, script in (
            ("apt-get", FAKE_APT),
            ("pct", '#!/bin/bash\n[[ "$1" == exec && "$2" == 111 && "$3" == -- ]] || exit 98\n'
                    'export TEST_APT_TARGET="$2"\nshift 3\nexec "$@"\n'),
            ("dpkg", '#!/bin/bash\n[[ "$*" == --audit ]] || exit 98\n'),
        ):
            path = tools / name
            path.write_text(script)
            path.chmod(0o755)
        guard = self.root / "guard"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.calls = self.root / "calls"
        self.env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}",
                    "FORGE_RUNTIME_GUARD": str(guard),
                    "TEST_APT_CALLS": str(self.calls)}
        for key in (*ENV, "TEST_APT_TARGET", "TEST_APT_FAIL"):
            self.env.pop(key, None)

    def invoke(self, script, *args, fail=""):
        self.calls.unlink(missing_ok=True)
        result = subprocess.run(["bash", str(ROOT / script), *args],
                                env={**self.env, "TEST_APT_FAIL": fail},
                                capture_output=True, text=True, timeout=10)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []
        return result, calls

    def test_host_and_lxc_exact_policy_and_first_failure(self):
        for script, args, target, upgrade, label in (
            ("lib/package-managers/apt/update.sh", ("host",), "host", "full-upgrade", "Proxmox host"),
            ("lib/package-managers/apt/update.sh", ("111", "apt"), "111", "dist-upgrade", "LXC 111"),
        ):
            operations = ["update", upgrade, "autoremove"]
            expected = [["update"], OPTIONS + [upgrade], OPTIONS + ["autoremove"]]
            for failed in ("", *operations):
                with self.subTest(target=target, failed=failed):
                    result, calls = self.invoke(script, *args, fail=failed)
                    count = operations.index(failed) + 1 if failed else 3
                    self.assertEqual(result.returncode, 23 if failed else 0, result.stderr)
                    self.assertEqual(calls, [{"args": cmd, "target": target, "env": ENV}
                                             for cmd in expected[:count]])
                    if failed:
                        self.assertIn(f"ERROR: apt-get {failed} failed for {label} (exit code: 23)",
                                      result.stderr)
                        self.assertNotIn("packages_update=success", result.stdout)
                    else:
                        self.assertIn("packages_update=success", result.stdout)

    def test_invalid_targets_and_extra_host_arguments_fail_without_apt(self):
        for args in ((), ("host", "apt"), ("bad",), ("111", "unknown")):
            with self.subTest(args=args):
                result, calls = self.invoke("lib/package-managers/apt/update.sh", *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])
                self.assertNotIn("packages_update=success", result.stdout)

    def test_host_availability_retains_strict_refresh_and_simulation(self):
        result, calls = self.invoke("lib/package-managers/apt/availability.sh", "host")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual([call["args"] for call in calls],
                         [["-o", "APT::Update::Error-Mode=any", "update"],
                          ["-s", "full-upgrade"]])
        self.assertTrue(all(call["env"] == {"DEBIAN_FRONTEND": "noninteractive",
                                          "APT_LISTCHANGES_FRONTEND": None,
                                          "NEEDRESTART_MODE": None} for call in calls))


    def test_shared_host_report_uses_native_full_upgrade_simulation(self):
        result = subprocess.run(
            ["bash", "-uc", 'source "$1"; forge_discover_routine_report host true false false /unused',
             "_", str(ROOT / "lib/discovery/routine.sh")],
            env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         "package_status=current application_status=disabled hook_status=disabled "
                         "apt_upgraded=0 apt_installed=0 apt_removed=0 apt_kept=0")
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual([call["args"] for call in calls],
                         [["-o", "APT::Update::Error-Mode=any", "update"],
                          ["-s", "full-upgrade"]])
        self.assertTrue(all(call["target"] == "host" for call in calls))


if __name__ == "__main__":
    unittest.main()
