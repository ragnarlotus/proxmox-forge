#!/usr/bin/env python3
"""F220: exercise real full-inventory policy using fake Proxmox configuration and pct."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CompleteLxcInventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="forge-inventory-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.config = self.base / "pve" / "lxc"
        self.config.mkdir(parents=True)

        for id, name, template in (
            (9, "old-stopped", False), (10, "new-running", False),
            (100, "wireguard", False), (111, "share", False),
            (113, "soulsync", False), (115, "trek", False),
            (120, "base-template", True),
        ):
            contents = f"hostname: {name}\n"
            if template:
                contents += "template: 1\n"
            (self.config / f"{id}.conf").write_text(contents, encoding="utf-8")

        target = self.base / "lib" / "results"
        target.mkdir(parents=True)
        self.script = target / "inventory.sh"
        self.script.symlink_to(ROOT / "lib/results/inventory.sh")
        lxc_dir = self.base / "lib" / "lxc" / "targets"
        lxc_dir.mkdir(parents=True)
        (lxc_dir / "exclusions.sh").symlink_to(ROOT / "lib/lxc/targets/exclusions.sh")
        original = (ROOT / "lib/lxc/targets/target-records.sh").read_text(encoding="utf-8")
        (lxc_dir / "target-records.sh").write_text(
            original.replace("/etc/pve/lxc", str(self.config)), encoding="utf-8")

        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        pct = bin_dir / "pct"
        pct.write_text(
            '#!/bin/bash\n'
            '[[ "$1" == status && $# -eq 2 ]] || exit 93\n'
            'printf "%s\\n" "$2" >> "$TEST_STATUS_CALLS"\n'
            'case "$2" in\n'
            '  9|113) echo "status: stopped";;\n'
            '  10|100|111|115|120) echo "status: running";;\n'
            '  *) exit 94;;\n'
            'esac\n', encoding="utf-8"
        )
        pct.chmod(0o755)
        guard = self.base / "guard.sh"
        guard.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        self.status_calls = self.base / "status-calls"
        self.env = {
            **os.environ,
            "TEST_STATUS_CALLS": str(self.status_calls),
            "FORGE_RUNTIME_GUARD": str(guard),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
        }

    def invoke(self, enabled="false", excluded="", **extra):
        return subprocess.run(
            ["bash", str(self.script), enabled, excluded],
            env={**self.env, **extra}, cwd=self.base, text=True, capture_output=True, check=False,
        )

    def records(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [line.split("\t") for line in result.stdout.splitlines()]
        self.assertTrue(all(len(row) == 4 for row in items), items)
        return [(int(id), name, state, policy) for id, name, state, policy in items]

    def test_numeric_order_and_all_guests_including_stopped_and_templates(self):
        self.assertEqual(self.records(self.invoke()), [
            (9, "old-stopped", "stopped", "stopped"),
            (10, "new-running", "running", "eligible"),
            (100, "wireguard", "running", "eligible"),
            (111, "share", "running", "eligible"),
            (113, "soulsync", "stopped", "stopped"),
            (115, "trek", "running", "eligible"),
            (120, "base-template", "running", "template"),
        ])

    def test_worker_reuses_revalidated_snapshot_without_querying_pct(self):
        snapshot = self.base / "lock"
        snapshot.write_text(
            "inventory\ttype=lxc vmid=111 name=share state=running template=false\n"
            "inventory\ttype=lxc vmid=100 name=wireguard state=stopped template=false\n"
            "meta\tlxc_inventory_complete\ttrue\n")
        rows = self.records(self.invoke(FORGE_LXC_SNAPSHOT_READY="revalidated",
                                        FORGE_LOCK_FILE=str(snapshot)))
        self.assertEqual(rows, [(100, "wireguard", "stopped", "stopped"),
                                (111, "share", "running", "eligible")])
        self.assertFalse(self.status_calls.exists())
        snapshot.write_text(snapshot.read_text() + "meta\tlxc_inventory_complete\ttrue\n")
        result = self.invoke(FORGE_LXC_SNAPSHOT_READY="revalidated",
                             FORGE_LOCK_FILE=str(snapshot))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.status_calls.exists())

    def test_excluded_id_and_exact_name(self):
        rows = self.records(self.invoke(excluded="100,share,113,base-template"))
        self.assertEqual({id: policy for id, _, _, policy in rows}, {
            9: "stopped", 10: "eligible", 100: "excluded", 111: "excluded",
            113: "stopped", 115: "eligible", 120: "template"
        })

    def test_enabled_stopped_scope_respects_exclusions_and_templates(self):
        rows = self.records(self.invoke(enabled="true", excluded="111,113"))
        self.assertEqual({id: policy for id, _, _, policy in rows}, {
            9: "eligible", 10: "eligible", 100: "eligible",
            111: "excluded", 113: "excluded", 115: "eligible",
            120: "template"
        })

    def test_case_sensitive_exact_exclusions(self):
        rows = self.records(self.invoke(excluded="Wireguard,1111,sh"))
        self.assertEqual(next(policy for id, _, _, policy in rows if id == 100), "eligible")

    def test_empty_inventory(self):
        for path in self.config.iterdir():
            path.unlink()
        self.assertEqual(self.records(self.invoke()), [])

    def test_invalid_hostname_fails_instead_of_recording_unsafe_name(self):
        (self.config / "100.conf").write_text("hostname: invalid name\n", encoding="utf-8")
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid hostname for LXC 100", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
