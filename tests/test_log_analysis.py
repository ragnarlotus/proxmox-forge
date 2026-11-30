#!/usr/bin/env python3
"""Regression tests for stage-scoped streaming log interpretation."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "lib/results/log-analysis.py"
SPEC = importlib.util.spec_from_file_location("forge_log_analysis", HELPER)
analysis = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(analysis)


def stage(name, lines, status="success"):
    return (f"2026 level=INFO event=stage_start stage={name} command=helper\n"
            + "".join(line + "\n" for line in lines)
            + f"2026 level=INFO event=stage_end stage={name} status={status} exit_code=0\n")


class LogAnalysisTests(unittest.TestCase):
    def invoke(self, mode, selector, contents):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "log with spaces.txt"
            log.write_text(contents, encoding="utf-8")
            return subprocess.run(["python3", str(HELPER), mode, str(log), selector],
                                  capture_output=True, text=True, timeout=5)

    def test_versions_require_success_and_matching_deployed_release(self):
        valid = ["Update available: trek 1.0 -> 2.0", "Deployed: trek (2.0)"]
        for log, expected in (
            (stage("application_update", valid), "1.0|2.0\n"),
            (stage("application_update", valid) + stage("health", ["Deployed: trek (9.0)"]), "1.0|2.0\n"),
            (stage("application_update", valid, "failed"), ""),
            (stage("application_update", valid[:1]), ""),
            (stage("application_update", [valid[0], "Deployed: trek (3.0)"]), ""),
            (stage("application_update", valid) + stage("application_update", [], "failed"), ""),
            (stage("application_update", valid).split("2026 level=INFO event=stage_end")[0], ""),
            (stage("application_update", ["Update available: trek bad -> 2.0", valid[1]]), ""),
            (stage("other", valid), ""),
        ):
            with self.subTest(log=log):
                result = self.invoke("versions", "trek", log)
                self.assertEqual(result.returncode, 0 if expected else 1, result.stderr)
                self.assertEqual(result.stdout, expected)

    def test_diagnostic_bounds_for_all_overlap_cases(self):
        for count in (0, 1, 4, 8, 9, 11, 12, 13, 30):
            with self.subTest(count=count):
                errors = [f"ERROR: original {i}" for i in range(count)]
                log = (stage("application_update", ["ERROR: earlier attempt"])
                       + stage("application_update", errors, "failed")
                       + stage("recovery_health", ["ERROR: unrelated recovery"]))
                expected = errors if count <= 12 else [
                    *errors[:4], f"[{count - 12} diagnostic lines omitted; see log]", *errors[-8:]]
                result = self.invoke("diagnostics", "application_update", log)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_resource_evidence_and_unicode_truncation(self):
        long_error = "ERROR: " + "á" * 600
        requirement = "Required: 2 CPU, 4096MB RAM | Current: 2 CPU, 2048MB RAM"
        log = stage("application_update", [requirement, "ERROR: out of memory", long_error], "failed")
        result = self.invoke("diagnostics", "application_update", log)
        self.assertEqual(result.stdout.splitlines(), [
            "ERROR: Insufficient update CPU/RAM: " + requirement,
            "ERROR: out of memory",
            long_error[:500] + " [line truncated; see log]",
        ])
        result = self.invoke("diagnostics", "application_update", stage("application_update", [requirement], "failed"))
        self.assertEqual(result.stdout, "")

    def test_no_diagnostic_or_version_from_other_stages(self):
        log = stage("backup", ["ERROR: backup failure"])
        self.assertEqual(self.invoke("diagnostics", "application_update", log).stdout, "")
        self.assertEqual(self.invoke("versions", "trek", log).returncode, 1)


if __name__ == "__main__":
    unittest.main()
