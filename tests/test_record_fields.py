#!/usr/bin/env python3
"""Shared Bash record parser treats structured observations as data."""

import subprocess
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "lib/runtime/record-fields.sh"


class RecordFieldsTests(unittest.TestCase):
    def test_values_remain_literal_and_previous_fields_are_cleared(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "name=expanded").touch()
            result = subprocess.run(
                ["bash", "-uc", r'''
source "$1"
declare -A fields=([stale]=old)
forge_parse_fields "$2" fields || exit 90
[[ ! -v fields[stale] ]] || exit 91
printf '%s\n' "${fields[name]}" "${fields[empty]}" "${fields[volume]}" "${fields[literal]}"
''', "_", str(HELPER),
                 "name=* empty= volume=storage:backup/a=b literal=$(touch) ignored"],
                cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(),
                             ["*", "", "storage:backup/a=b", "$(touch)"])

    def test_duplicate_or_malformed_keys_are_rejected_without_partial_fields(self):
        for record in ("vmid=111 vmid=222", "name=ok =bad", "a[b]=x"):
            with self.subTest(record=record):
                result = subprocess.run(
                    ["bash", "-uc", r'''
source "$1"
declare -A fields=([stale]=old)
if forge_parse_fields "$2" fields; then exit 91; fi
(( ${#fields[@]} == 0 ))
''', "_", str(HELPER), record],
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_whitespace_and_multiple_records_fields(self):
        result = subprocess.run(
            ["bash", "-uc", r'''
source "$1"
declare -A fields=()
forge_parse_fields "$2" fields || exit 91
printf '%s:%s:%s\n' "${fields[type]}" "${fields[vmid]}" "${fields[state]}"
''', "_", str(HELPER), "type=lxc\tvmid=111\nstate=running"],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "lxc:111:running\n")


if __name__ == "__main__":
    unittest.main()
