#!/usr/bin/env python3
"""Compare actual configured rootfs capacity, CPU and RAM without mutation."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ResourceRequirementsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-resource-requirements-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        lxc = self.root / "lxc"
        lxc.mkdir()
        applications = self.root / "applications"
        applications.mkdir()
        resources = lxc / "resources"
        resources.mkdir()
        self.script = resources / "requirements.sh"
        self.script.symlink_to(ROOT / "lib/lxc/resources/requirements.sh")
        (resources / "configuration.sh").symlink_to(ROOT / "lib/lxc/resources/configuration.sh")
        detector = applications / "resources.sh"
        detector.write_text(
            '#!/bin/bash\n'
            '[[ "$1" == 115 && ( $# == 1 || "$2" == "official true false trek" ) ]] || exit 99\n'
            '[[ "${PROBE_EXIT:-0}" == 0 ]] || exit "$PROBE_EXIT"\n'
            'printf "%s\\n" APP_DEFAULT_CPU=2 APP_DEFAULT_RAM=4096 APP_DEFAULT_DISK=8\n'
        )
        tools = self.root / "bin"
        tools.mkdir()
        pct = tools / "pct"
        pct.write_text(
            '#!/bin/bash\n'
            'case "$*" in\n'
            '  "config 115 --current 1") printf "%s\\n" "$PROBE_CONFIG";;\n'
            '  "exec 115 -- nproc") printf "%s\\n" 8;;\n'
            '  *) exit 99;;\n'
            'esac\n'
        )
        pct.chmod(0o755)
        guard = self.root / "guard.sh"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.env = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "FORGE_RUNTIME_GUARD": str(guard),
        }

    def probe(self, config="cores: 2\nmemory: 4096\nrootfs: local-lvm:vm-115-disk-0,size=8G", launcher_record=None, **extra):
        return subprocess.run(
            ["bash", str(self.script), "115"] + ([launcher_record] if launcher_record else []),
            env={**self.env, "PROBE_CONFIG": config, **extra},
            text=True, capture_output=True, check=False,
        )

    def record(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(field.split("=", 1) for field in result.stdout.split())

    def test_equal_and_higher_limits_are_sufficient(self):
        self.assertEqual(self.record(self.probe())["resources"], "sufficient")
        result = self.probe("cores: 4\nmemory: 8192\nrootfs: local-lvm:vm-115-disk-0,size=10G")
        self.assertEqual(self.record(result)["resources"], "sufficient")

    def test_preinspected_launcher_is_forwarded(self):
        self.assertEqual(self.record(self.probe(launcher_record="official true false trek"))["resources"],
                         "sufficient")

    def test_independent_deficits(self):
        for cores, memory, disk in ((1, 4096, "8G"), (2, 2048, "8G"), (2, 4096, "7.5G")):
            with self.subTest(cores=cores, memory=memory, disk=disk):
                row = self.record(self.probe(
                    f"cores: {cores}\nmemory: {memory}\nrootfs: local-lvm:disk,size={disk}"
                ))
                self.assertEqual(row["resources"], "insufficient")
                self.assertEqual(row["current_cores"], str(cores))
                self.assertEqual(row["current_memory_mb"], str(memory))
                self.assertEqual(row["current_disk"], disk)

    def test_rootfs_only_and_units(self):
        row = self.record(self.probe(
            "cores: 2\nmemory: 4096\nrootfs: local-lvm:disk,size=8192M\nmp0: /data,mp=/data,size=100G"
        ))
        self.assertEqual(row["resources"], "sufficient")
        self.assertEqual(row["current_disk_bytes"], str(8 * 1024**3))
        row = self.record(self.probe(
            "cores: 2\nmemory: 4096\nrootfs: local-lvm:disk,size=8191M\nmp0: /data,mp=/data,size=100G"
        ))
        self.assertEqual(row["resources"], "insufficient")

    def test_default_memory_and_unlimited_cpu(self):
        row = self.record(self.probe("rootfs: local-lvm:disk,size=8G"))
        self.assertEqual(row["current_cores"], "8")
        self.assertEqual(row["current_memory_mb"], "512")
        self.assertEqual(row["resources"], "insufficient")

    def test_duplicate_or_invalid_explicit_limits_fail_closed(self):
        for limits in ("cores: 2\ncores: 4\nmemory: 4096",
                       "cores: 2\nmemory: 4096\nmemory: 8192",
                       "cores: 2\ncores: \nmemory: 4096",
                       "cores: 99999999\nmemory: 4096"):
            with self.subTest(limits=limits):
                result = self.probe(limits + "\nrootfs: local-lvm:disk,size=8G")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_invalid_rootfs_capacity_fails_closed(self):
        for rootfs in ("local-lvm:disk", "local-lvm:disk,size=0G", "local-lvm:disk,size=oops",
                       "local-lvm:disk,size=8G,size=9G"):
            with self.subTest(rootfs=rootfs):
                result = self.probe(f"cores: 2\nmemory: 4096\nrootfs: {rootfs}")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")

    def test_noncommunity_and_failed_detection_remain_distinct(self):
        self.assertEqual(self.probe(PROBE_EXIT="2").returncode, 2)
        self.assertEqual(self.probe(PROBE_EXIT="1").returncode, 1)


if __name__ == "__main__":
    unittest.main()
