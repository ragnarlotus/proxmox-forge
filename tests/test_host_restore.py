#!/usr/bin/env python3
"""Exercise the standalone host restore coordinator without host mutations."""

import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class HostRestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-host-restore-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "lib"
        shutil.copytree(ROOT / "lib/backup/host", self.lib / "backup/host")
        self.script = self.lib / "backup/host/restore.sh"
        runtime = self.lib / "runtime"
        runtime.mkdir()
        self.guard = runtime / "require-context.sh"
        self.guard.write_text("#!/bin/bash\nexit 0\n")
        self.lock = self.root / "forge.lock"
        context = self.script.parent / "restore/context.sh"
        context.write_text(context.read_text().replace(
            "/run/lock/proxmox-forge.lock", str(self.lock)))
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        self.workspaces = self.root / "workspaces"
        self.workspaces.mkdir()
        self.env = {**os.environ,
                    "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "TEST_CALLS": str(self.calls),
                    "TEST_WORKSPACES": str(self.workspaces),
                    "TEST_MKTEMP": shutil.which("mktemp")}
        for key in ("FORGE_CONTEXT", "FORGE_RUNTIME_GUARD", "FORGE_LOCK_FILE",
                    "FORGE_LOCK_FD", "FORGE_RUN_ID"):
            self.env.pop(key, None)

        def fake(name, body):
            path = self.bin / name
            path.write_text("#!/bin/bash\n" + body + "\n")
            path.chmod(0o755)

        fake("mktemp", 'exec "$TEST_MKTEMP" -d "$TEST_WORKSPACES/restore.XXXXXX"')
        for name in ("rsync", "cp", "install", "mv", "systemctl"):
            fake(name, 'printf "%s\\n" "$0 $*" >> "$TEST_CALLS"; exit 97')
        fake("pct", 'printf "VMID Status\\n"; [[ "${TEST_RUNNING:-}" != yes ]] || printf "100 running\\n"')
        fake("qm", 'printf "VMID NAME STATUS\\n"')
        fake("pvecm", 'printf "Nodes: %s\\n" "${TEST_NODES:-1}"')
        fake("mountpoint", "exit 0")
        fake("hostname", "printf 'new-node\\n'")
        fixture = self.root / "fixture"
        for member in ("etc/fstab", "etc/network/interfaces", "etc/passwd",
                       "etc/pve/storage.cfg", "etc/pve/nodes/old-node/lxc/100.conf",
                       "usr/local/bin/custom", "var/lib/pve-cluster/config.db"):
            path = fixture / member
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture\n")
        self.archive = self.root / "bv-config-2026-11-30.tar.gz"
        with tarfile.open(self.archive, "w:gz") as tar:
            for path in fixture.iterdir():
                tar.add(path, arcname=path.name)

    def run_restore(self, answers="", *args, **extra):
        result = subprocess.run(
            ["bash", str(self.script), *args], input=answers,
            env={**self.env, **extra}, text=True, capture_output=True, timeout=15)
        self.assertFalse(list(self.workspaces.iterdir()), "workspace leaked")
        self.assertFalse(self.calls.exists(), "dry run invoked a mutating command")
        return result

    def test_dry_run_standard_subjects_and_declined_network(self):
        result = self.run_restore("2,3,9,14\nyes\nno\nno\n",
                                  "--backup", str(self.archive), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("file: /etc/fstab", result.stdout)
        self.assertIn("directory: /usr/local/bin", result.stdout)
        self.assertIn("Network (declined)", result.stdout)
        self.assertIn("Local users & authentication (declined)", result.stdout)
        self.assertIn("paths absent from backup", result.stderr)
        self.assertIn("dry_run=true", result.stdout)
        self.assertEqual(self.lock.read_text(), "")

    def test_advanced_restore_supersedes_granular_and_runs_last(self):
        result = self.run_restore("1,13,14\nyes\nRESTORE\n",
                                  "--backup", str(self.archive), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("granular Proxmox configuration deselected", result.stdout)
        self.assertNotIn("== Proxmox configuration ==", result.stdout)
        self.assertLess(result.stdout.index("== Local executables"),
                        result.stdout.index("== Proxmox cluster state"))
        self.assertIn("would stop pve-cluster and install config.db mode 0600", result.stdout)
        self.assertIn("Cluster state restored:", result.stdout)

    def test_cluster_safety_checks_precede_confirmation(self):
        for variables, expected in (({"TEST_RUNNING": "yes"}, "guests are running"),
                                    ({"TEST_NODES": "2"}, "multi-node cluster")):
            with self.subTest(variables=variables):
                result = self.run_restore("13\nyes\nRESTORE\n", "--backup",
                                          str(self.archive), "--dry-run", **variables)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
                self.assertNotIn("Type RESTORE", result.stdout)
                self.assertEqual(self.lock.read_text(), "")

    def test_cancel_and_invalid_archive_release_lock(self):
        result = self.run_restore("3\nno\n", "--backup", str(self.archive))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Restore cancelled.", result.stdout)
        self.assertEqual(self.lock.read_text(), "")
        result = self.run_restore("", "--backup", str(self.root / "missing.tar.gz"))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.lock.read_text(), "")

    def test_active_context_guard_and_standalone_lock_contention(self):
        self.guard.write_text("#!/bin/bash\nexit 9\n")
        result = self.run_restore("", "--help", FORGE_CONTEXT="active",
                                  FORGE_RUNTIME_GUARD=str(self.guard))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.lock.exists())
        import fcntl
        with self.lock.open("w+") as handle:
            handle.write("meta\\tpid\\t123\\n".replace("\\t", "\t").replace("\\n", "\n"))
            handle.flush()
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_restore("", "--help")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("another Forge execution is already running", result.stderr)
            self.assertIn("pid=123", result.stderr)
        self.assertIn("123", self.lock.read_text())


if __name__ == "__main__":
    unittest.main()
