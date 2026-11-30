#!/usr/bin/env python3
"""Regression coverage for the shared read-only backup job policy."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from io import StringIO
from unittest.mock import patch

HELPER = Path(__file__).resolve().parents[1] / "lib/backup/backup-jobs.py"
sys.path.insert(0, str(HELPER.parent))
SPEC = importlib.util.spec_from_file_location("forge_backup_jobs", HELPER)
jobs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(jobs)
USAGE = "\n".join("  --" + name + " value" for name in (
    "storage", "mode", "compress", "prune-backups", "fleecing", "job-id",
    "enabled", "all", "vmid", "exclude", "notes-template",
))


class BackupJobsTests(unittest.TestCase):
    def test_enabled_node_and_exact_guest_selection(self):
        explicit = {"vmid": "105, 110", "all": 1, "exclude": "105",
                    "storage": "explicit", "node": "bv"}
        all_guests = {"all": 1, "exclude": "105,111", "storage": "general"}
        node_only = {"storage": "host-only", "node": "bv"}
        fixture = [
            explicit, all_guests, node_only,
            {"all": 1, "node": "other", "storage": "remote"},
            *({"all": 1, "enabled": disabled, "storage": "disabled"}
              for disabled in (0, False, None, "", "0")),
            None,
        ]
        self.assertEqual(jobs.matching_jobs(fixture, "bv", "105"), [explicit])
        self.assertEqual(jobs.matching_jobs(fixture, "bv", "110"), [explicit, all_guests])
        self.assertEqual(jobs.matching_jobs(fixture, "bv", "111"), [])
        self.assertEqual(jobs.matching_jobs(fixture, "bv", "10"), [all_guests])
        self.assertEqual(jobs.node_storages(fixture, "bv"), ["explicit", "general", "host-only"])

    def test_plan_preserves_installed_cli_options_and_literal_values(self):
        job = {"id": "job-1", "vmid": "105", "storage": "backups",
               "mode": "snapshot", "compress": "zstd", "fleecing": True,
               "prune-backups": {"keep-last": 3, "keep-daily": 7},
               "notes-template": "literal \"quote\"; $(not-executed)",
               "future-option": "ignored"}
        expected = ["backups", "--job-id", "job-1", "--compress", "zstd",
                    "--mode", "snapshot", "--notes-template", job["notes-template"],
                    "--prune-backups", "keep-daily=7,keep-last=3",
                    "--storage", "backups"]
        self.assertEqual(jobs.backup_parameters([job], "bv", "105", USAGE), expected)
        result = subprocess.run(["python3", str(HELPER), "plan", "bv", "105"],
                                input=json.dumps([job]).encode(),
                                env={**os.environ, "USAGE_TEXT": USAGE},
                                capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"\0".join(x.encode() for x in expected) + b"\0")

    def test_missing_ambiguous_and_malformed_policy_fails(self):
        job = {"all": 1, "storage": "backups"}
        for fixture in ([], [job, job], [{"all": 1}],
                        [{"all": 1, "storage": "a\0b"}],
                        [{**job, "prune-backups": {"nested": []}}]):
            with self.subTest(fixture=fixture):
                with self.assertRaises(ValueError):
                    jobs.backup_parameters(fixture, "bv", "105", USAGE)
                result = subprocess.run(["python3", str(HELPER), "plan", "bv", "105"],
                                        input=json.dumps(fixture).encode(),
                                        env={**os.environ, "USAGE_TEXT": USAGE},
                                        capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
        for payload in ("{}", "null", "{"):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    jobs.load_jobs(StringIO(payload))

    def test_conflict_policy_keeps_non_recovery_path_read_only(self):
        job = {"all": 1, "storage": "backups", "exclude": "111"}
        with patch.object(jobs.subprocess, "run") as run:
            self.assertEqual(jobs.check_conflicts([job], "bv", True, False, ["105"]), 0)
            self.assertEqual(jobs.check_conflicts([job], "bv", True, False, ["111"]), 1)
            self.assertEqual(jobs.check_conflicts([job, job], "bv", True, False, ["105"]), 1)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
