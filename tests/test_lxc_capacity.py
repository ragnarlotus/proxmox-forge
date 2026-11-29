#!/usr/bin/env python3
"""Exercise the real two-measurement guest probe and existing validators."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "lib/preflight"


class LxcCapacityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-capacity-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = self.root / "calls"
        guard = self.root / "guard"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.command("pct", r'''#!/bin/bash
printf "%s\n" "$1 $2 $3" >> "$TEST_CALLS"
[[ "$1" == exec && "$2" == 111 && "$3" == -- ]] || exit 98
[[ "@{TEST_PCT_FAILURE:-}" != true ]] || exit 42
shift 3
exec "$@"
'''.replace('@{', '$' + '{'))
        self.command("df", r'''#!/bin/sh
[ "$*" = "-Pk /" ] || exit 98
[ "@{TEST_DF_FAIL:-}" != true ] || exit 42
printf "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/root 4194304 1048576 %s 25%% /\n" "$TEST_SPACE"
'''.replace('@{', '$' + '{'))
        self.command("awk", r'''#!/bin/sh
if [ "$#" = 2 ] && [ "$2" = /proc/meminfo ]; then
  [ "@{TEST_MEM_FAIL:-}" != true ] || exit 42
  printf "%s\n" "$TEST_MEMORY"
else
  exec /usr/bin/awk "$@"
fi
'''.replace('@{', '$' + '{'))
        self.env = {**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}",
                    "FORGE_RUNTIME_GUARD": str(guard), "TEST_CALLS": str(self.calls),
                    "TEST_SPACE": "2097152", "TEST_MEMORY": "262144"}

    def command(self, name, body):
        path = self.root / name
        path.write_text(body)
        path.chmod(0o755)

    def invoke(self, name, *args, **extra):
        return subprocess.run(["bash", str(ROOT / name), *args],
                              env={**self.env, **extra}, capture_output=True, text=True)

    def test_one_guest_call_and_no_requery_by_validators(self):
        result = self.invoke("lxc-capacity.sh", "111")
        self.assertEqual(result.returncode, 0, result.stderr)
        values = dict(x.split("=") for x in result.stdout.split())
        self.assertEqual(values, {"root_free_kb": "2097152", "mem_available_kb": "262144"})
        self.assertEqual(self.invoke("root-space.sh", "111", "1024",
                                     values["root_free_kb"]).returncode, 0)
        self.assertEqual(self.invoke("memory.sh", "111", "128",
                                     values["mem_available_kb"]).returncode, 0)
        self.assertEqual(self.calls.read_text().splitlines(), ["exec 111 --"])

    def test_unknown_values_are_independent_and_not_accepted(self):
        for settings, key, validator in (
                ({"TEST_DF_FAIL": "true"}, "root_free_kb", "root-space.sh"),
                ({"TEST_MEM_FAIL": "true"}, "mem_available_kb", "memory.sh"),
                ({"TEST_SPACE": "bad"}, "root_free_kb", "root-space.sh"),
                ({"TEST_MEMORY": ""}, "mem_available_kb", "memory.sh")):
            with self.subTest(settings=settings):
                result = self.invoke("lxc-capacity.sh", "111", **settings)
                self.assertEqual(result.returncode, 0, result.stderr)
                values = dict(x.split("=") for x in result.stdout.split())
                self.assertEqual(values[key], "unknown")
                other = "root_free_kb" if key == "mem_available_kb" else "mem_available_kb"
                self.assertNotEqual(values[other], "unknown")
                self.assertNotEqual(self.invoke(validator, "111", "128", values[key]).returncode, 0)

    def test_transport_failure_propagates(self):
        result = self.invoke("lxc-capacity.sh", "111", TEST_PCT_FAILURE="true")
        self.assertEqual(result.returncode, 42)
        self.assertEqual(result.stdout, "")

    def test_invalid_vmid_never_queries_guest(self):
        for args in ((), ("bad",), ("0",), ("111", "extra")):
            self.assertNotEqual(self.invoke("lxc-capacity.sh", *args).returncode, 0)
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
