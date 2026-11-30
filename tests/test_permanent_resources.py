#!/usr/bin/env python3
"""Permanent resource changes are authorized, capacity-checked and verified."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib/lxc/resources/permanent.sh"
FAKE = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(os.environ["RESOURCE_TEST_ROOT"])
state_file = root / "state.json"
state = json.loads(state_file.read_text())
with (root / "calls").open("a") as out:
    out.write(json.dumps([tool, *args]) + "\n")
if tool == "pct":
    if args == ["config", "115", "--current", "1"]:
        print(f"cores: {state['cores']}\nmemory: {state['memory']}\n"
              f"rootfs: {state['volume']},size={state['disk']}G\n"
              "mp0: local-lvm:other,size=200G,mp=/mnt/other")
    elif args[:2] == ["set", "115"]:
        if os.environ.get("RESOURCE_SET_FAIL"):
            sys.exit(7)
        if not os.environ.get("RESOURCE_SET_NO_CHANGE"):
            for key, value in zip(args[2::2], args[3::2]):
                if key not in ("--cores", "--memory"):
                    sys.exit(98)
                state[key[2:]] = int(value)
            state_file.write_text(json.dumps(state))
    elif args[:3] == ["resize", "115", "rootfs"]:
        if os.environ.get("RESOURCE_RESIZE_FAIL"):
            sys.exit(8)
        if not os.environ.get("RESOURCE_RESIZE_NO_CHANGE"):
            assert args[3].endswith("G") and not args[3].startswith("+")
            state["disk"] = int(args[3][:-1])
            state_file.write_text(json.dumps(state))
    else:
        sys.exit(99)
elif tool == "getconf" and args == ["_NPROCESSORS_ONLN"]:
    print(os.environ.get("RESOURCE_HOST_CORES", "16"))
elif tool == "awk" and args[-1] == "/proc/meminfo":
    print(os.environ.get("RESOURCE_HOST_MEMORY_KB", "16777216"))
elif tool == "hostname" and args == ["-s"]:
    print("bv")
elif tool == "pvesh" and args == ["get", "/nodes/bv/storage/local-lvm/status", "--output-format", "json"]:
    print(os.environ.get("RESOURCE_STORAGE_STATUS", '{"active":1,"enabled":1,"avail":10737418240}'))
else:
    sys.exit(97)
"""


class PermanentResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-permanent-resources-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        tools = self.root / "bin"
        tools.mkdir()
        fake = self.root / "fake.py"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        for name in ("pct", "getconf", "awk", "hostname", "pvesh"):
            (tools / name).symlink_to(fake)
        guard = self.root / "guard.sh"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.state = self.root / "state.json"
        self.log = self.root / "calls"
        self.env = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "FORGE_RUNTIME_GUARD": str(guard),
            "FORGE_LXC_BACKUP_PREFLIGHT_OK": "true",
            "RESOURCE_TEST_ROOT": str(self.root),
        }

    def invoke(self, approved=(2, 4096, 8), required=(2, 4096, 8), current=(1, 2048, 6), volume="local-lvm:vm-115-disk-0", **extra):
        self.state.write_text(json.dumps(dict(zip(("cores", "memory", "disk", "volume"), (*current, volume)))))
        self.log.unlink(missing_ok=True)
        return subprocess.run(
            ["bash", str(SCRIPT), "115", *map(str, required), *map(str, approved), "128"],
            capture_output=True, text=True, env={**self.env, **extra}, timeout=10,
        )

    def mutations(self):
        if not self.log.exists():
            return []
        return [call for call in map(json.loads, self.log.read_text().splitlines())
                if call[0] == "pct" and call[1] in ("set", "resize")]

    def assert_blocked(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.mutations(), [], result.stderr)

    def test_apply_all_and_verify(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.mutations(), [
            ["pct", "set", "115", "--cores", "2", "--memory", "4096"],
            ["pct", "resize", "115", "rootfs", "8G"],
        ])
        self.assertEqual(json.loads(self.state.read_text())["disk"], 8)
        self.assertIn("permanent_resources=applied", result.stdout)

    def test_no_reductions_or_redundant_changes(self):
        result = self.invoke(current=(4, 8192, 12))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.mutations(), [])
        self.assertIn("limits_already_sufficient", result.stdout)

    def test_only_deficient_approved_dimensions_change(self):
        result = self.invoke(current=(4, 2048, 12), approved=(0, 4096, 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.mutations(), [["pct", "set", "115", "--memory", "4096"]])

    def test_new_deficit_not_approved_blocks_all_changes(self):
        for approved in ((0, 4096, 8), (2, 0, 8), (2, 4096, 0)):
            with self.subTest(approved=approved):
                self.assert_blocked(self.invoke(approved=approved))

    def test_invalid_approval_or_missing_recovery_preflight(self):
        self.assert_blocked(self.invoke(approved=(3, 4096, 8)))
        self.assert_blocked(self.invoke(FORGE_LXC_BACKUP_PREFLIGHT_OK="false"))

    def test_host_capacity_checks_before_any_mutation(self):
        for extra in (
            {"RESOURCE_HOST_CORES": "1"},
            {"RESOURCE_HOST_MEMORY_KB": "1024"},
            {"RESOURCE_STORAGE_STATUS": '{"active":1,"enabled":1,"avail":1073741824}'},
            {"RESOURCE_STORAGE_STATUS": '{"active":0,"enabled":1,"avail":10737418240}'},
            {"RESOURCE_STORAGE_STATUS": '{"active":1,"enabled":0,"avail":10737418240}'},
            {"RESOURCE_STORAGE_STATUS": "not JSON"},
        ):
            with self.subTest(extra=extra):
                self.assert_blocked(self.invoke(**extra))

    def test_exact_host_capacity_boundary_and_invalid_observations(self):
        # 2048 MiB additional RAM + 128 MiB host reserve.
        for extra in ({"RESOURCE_HOST_CORES": "invalid"},
                      {"RESOURCE_HOST_MEMORY_KB": "invalid"},
                      {"RESOURCE_HOST_MEMORY_KB": "2228223"}):
            with self.subTest(extra=extra):
                result = self.invoke(**extra)
                self.assert_blocked(result)
                self.assertEqual(result.returncode, 1)
        result = self.invoke(RESOURCE_HOST_CORES="2",
                             RESOURCE_HOST_MEMORY_KB="2228224")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refuse_non_storage_backed_rootfs(self):
        self.assert_blocked(self.invoke(volume="/srv/rootfs"))

    def test_failed_set_or_failed_verification_never_resizes(self):
        for extra in ({"RESOURCE_SET_FAIL": "1"}, {"RESOURCE_SET_NO_CHANGE": "1"}):
            with self.subTest(extra=extra):
                result = self.invoke(**extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.mutations(), [["pct", "set", "115", "--cores", "2", "--memory", "4096"]])

    def test_resize_failure_and_unverified_resize_fail_closed(self):
        for extra in ({"RESOURCE_RESIZE_FAIL": "1"}, {"RESOURCE_RESIZE_NO_CHANGE": "1"}):
            with self.subTest(extra=extra):
                result = self.invoke(**extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(self.mutations()), 2)
                self.assertNotIn("permanent_resources=applied", result.stdout)


if __name__ == "__main__":
    unittest.main()
