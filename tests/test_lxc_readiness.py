#!/usr/bin/env python3
"""Exercise shared readiness polling without real guests or delays."""

import subprocess
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "lib/lxc/checks/readiness.sh"

SCRIPT = r'''
source "$1"
trace="$2"
mode="$3"
shift 3
exec 200>"$trace.lock"
attempts=0
timeout() {
    # The guest command must not inherit the lock or caller stdin.
    [[ ! -e /proc/$$/fd/200 ]] || return 90
    if IFS= read -r line; then return 91; fi
    printf '%s\n' "$*" >> "$trace"
    printf 'probe output\n'
    printf 'probe error\n' >&2
    attempts=$((attempts + 1))
    [[ "$mode" == ready && "$attempts" == 2 ]]
}
sleep() {
    printf 'sleep %s\n' "$1" >> "$trace"
    if [[ "$mode" == expired ]]; then SECONDS=30; fi
}
SECONDS=0
forge_lxc_wait_ready 111 "$SECONDS" "$@"
rc=$?
[[ -e /proc/$$/fd/200 ]] || exit 92
exit "$rc"
'''


class LxcReadinessTests(unittest.TestCase):
    def run_probe(self, mode, *command):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trace"
            result = subprocess.run(
                ["bash", "-uc", SCRIPT, "_", str(HELPER), str(trace), mode, *command],
                input="caller input\n", capture_output=True, text=True, timeout=5,
            )
            return result, trace.read_text().splitlines()

    def test_retry_then_success_preserves_probe_command_and_lock(self):
        for command in (("sh", "-c", ":"), ("true",)):
            with self.subTest(command=command):
                result, calls = self.run_probe("ready", *command)
                self.assertEqual(result.returncode, 0, result.stderr)
                probe = "2 pct exec 111 -- " + " ".join(command)
                self.assertEqual(calls, [probe, "sleep 1", probe])
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "")

    def test_deadline_returns_failure_without_extra_probe(self):
        result, calls = self.run_probe("expired", "true")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(calls, ["2 pct exec 111 -- true", "sleep 1"])


if __name__ == "__main__":
    unittest.main()
