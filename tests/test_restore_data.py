#!/usr/bin/env python3
"""Exercise the restore data helper and the guarded Bash restore workflow."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib/backup/restore_data.py"
sys.path.insert(0, str(HELPER.parent))
from restore_data import restore_fields, snapshot_list_safe

VOLUME = "local-lvm:vm-105-disk-1"
BACKUP = "backups:backup/vzdump-lxc-105.tar.zst"
PLAN = {
    "rootfs": "local-lvm:8",
    "current_rootfs_volume": "local-lvm:vm-105-disk-0",
    "mounts": [
        {"key": "mp0", "value": "/mnt/shared data,mp=/data"},
        {"key": "mp1", "value": VOLUME + ",mp=/extra,backup=0"},
    ],
    "preserve": [{"key": "mp1", "volume": VOLUME,
                  "value": VOLUME + ",mp=/extra,backup=0"}],
    "storages": ["local-lvm"],
}
EXPECTED = ["local-lvm:8", "2", "mp0", "/mnt/shared data,mp=/data",
            "mp1", VOLUME + ",mp=/extra,backup=0", "1", VOLUME,
            "1", "local-lvm"]

MOCK = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(os.environ["TEST_ROOT"])
fixture = json.loads((root / "fixture.json").read_text())

if name == "pvesm" and args[0] == "extractconfig":
    print("rootfs: local-lvm:vm-105-disk-0,size=8G")
elif name == "perl":
    if "BACKUP_CONFIG" in os.environ:
        print(json.dumps(fixture["plan"]))
    elif "lock_config(" in args[-1]:
        with (root / "mutations").open("a") as out:
            out.write("mask\n")
    else:
        with (root / "mutations").open("a") as out:
            out.write("verify\n")
elif name == "pvesm" and args[0] in ("status", "path"):
    pass
elif name == "pct" and args[0] == "help":
    print("--rootfs --mp[n] --force")
elif name == "pct" and args[0] == "status":
    print("status: stopped")
elif name == "hostname" and args == ["-s"]:
    print("bv")
elif name == "pvesh" and args == [
        "get", "/nodes/bv/lxc/105/snapshot", "--output-format", "json"]:
    print(json.dumps(fixture["snapshots"]))
elif name == "pct" and args[0] == "restore":
    (root / "restore-args.json").write_text(json.dumps(args))
    with (root / "mutations").open("a") as out:
        out.write("restore\n")
else:
    sys.exit(93)
"""


class RestoreDataTests(unittest.TestCase):
    def invoke_helper(self, mode, data):
        return subprocess.run(
            ["python3", str(HELPER), mode],
            input=json.dumps(data).encode(), capture_output=True,
        )

    def test_exact_ordered_nul_delimited_fields(self):
        self.assertEqual(restore_fields(PLAN), EXPECTED)
        result = self.invoke_helper("plan", PLAN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"\0".join(x.encode() for x in EXPECTED) + b"\0")

    def test_malformed_plans_emit_no_partial_fields(self):
        for bad in (
            None, {}, {**PLAN, "mounts": [None]},
            {**PLAN, "preserve": [{"key": "mp1", "volume": VOLUME}]},
            {**PLAN, "storages": [""]}, {**PLAN, "rootfs": "local-lvm:\0injected"},
        ):
            with self.subTest(bad=bad):
                result = self.invoke_helper("plan", bad)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")

    def test_snapshot_policy_and_malformed_json(self):
        for snapshots in ([], [{"name": "current"}]):
            self.assertTrue(snapshot_list_safe(snapshots))
            self.assertEqual(self.invoke_helper("snapshots", snapshots).returncode, 0)
        for snapshots in (None, {}, [None], [{}], [{"name": "old"}],
                          [{"name": "current"}, {"name": "late"}]):
            self.assertFalse(snapshot_list_safe(snapshots))
            result = self.invoke_helper("snapshots", snapshots)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"persistent LXC snapshots", result.stderr)
        result = subprocess.run(["python3", str(HELPER), "snapshots"],
                                input=b"{", capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"could not parse current LXC snapshot list", result.stderr)

    def run_restore(self, plan, snapshots):
        with tempfile.TemporaryDirectory(prefix="forge-restore-data-") as directory:
            root = Path(directory)
            binary = root / "bin"
            binary.mkdir()
            mock = binary / "mock"
            mock.write_text(MOCK)
            mock.chmod(0o755)
            for name in ("pvesm", "pvesh", "pct", "hostname", "perl"):
                (binary / name).symlink_to(mock)
            config = root / "105.conf"
            config.touch()
            guard = root / "guard.sh"
            guard.write_text("#!/bin/bash\nexit 0\n")
            script = root / "backup/lxc/restore.sh"
            script.parent.mkdir(parents=True)
            (script.parent.parent / "restore_data.py").symlink_to(HELPER)
            source = (ROOT / "lib/backup/lxc/restore.sh").read_text()
            old = '"/etc/pve/lxc/${vmid}.conf"'
            self.assertEqual(source.count(old), 1)
            script.write_text(source.replace(old, '"' + str(config) + '"'))
            (root / "fixture.json").write_text(json.dumps({
                "plan": plan, "snapshots": snapshots,
            }))
            result = subprocess.run(
                ["bash", str(script), "105", BACKUP],
                env={**os.environ, "PATH": f"{binary}:{os.environ['PATH']}",
                     "FORGE_RUNTIME_GUARD": str(guard), "TEST_ROOT": str(root)},
                capture_output=True, text=True, timeout=10,
            )
            mutations = (root / "mutations").read_text().splitlines() if (
                root / "mutations").exists() else []
            args = json.loads((root / "restore-args.json").read_text()) if (
                root / "restore-args.json").exists() else None
            return result, mutations, args

    def test_valid_restore_preserves_exact_command_and_sequence(self):
        result, mutations, args = self.run_restore(PLAN, [{"name": "current"}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mutations, ["mask", "restore", "verify"])
        self.assertEqual(args, ["restore", "105", BACKUP, "--rootfs", "local-lvm:8",
                                "--force", "1", "--mp0", PLAN["mounts"][0]["value"],
                                "--mp1", PLAN["mounts"][1]["value"]])
        self.assertIn("preserved_mounts=1", result.stdout)

    def test_invalid_plan_or_late_snapshot_blocks_every_mutation(self):
        for plan, snapshots in (({**PLAN, "storages": [None]}, []),
                                (PLAN, [{"name": "late"}])):
            with self.subTest(plan=plan, snapshots=snapshots):
                result, mutations, args = self.run_restore(plan, snapshots)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(mutations, [])
                self.assertIsNone(args)


if __name__ == "__main__":
    unittest.main()
