#!/usr/bin/env python3
"""OS01: exercise the release discovery CLI with isolated HTTPS metadata."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib/lxc/os/releases.py"
sys.path.insert(0, str(SCRIPT.parent))
from debian import releases  # noqa: E402


STABLE = """Origin: Debian
Label: Debian
Suite: stable
Version: 13.8
Codename: trixie
Date: Sat, 21 Nov 2026 10:00:00 UTC
MD5Sum:
  0123456789abcdef 123 main/binary-amd64/Packages
"""


class ReleaseParsingTests(unittest.TestCase):
    def test_reads_major_not_point_release(self):
        release = releases.parse_debian_release(STABLE)
        self.assertEqual((release.major, release.codename), (13, "trixie"))

    def test_rejects_ambiguous_or_nonstable_metadata(self):
        for text in (
            STABLE.replace("Suite: stable", "Suite: testing"),
            STABLE.replace("Suite: stable", "Suite: oldstable"),
            STABLE.replace("Origin: Debian", "Origin: Other"),
            STABLE.replace("Label: Debian", "Label: Other"),
            STABLE.replace("Version: 13.8", "Version: 14~rc1"),
            STABLE.replace("Codename: trixie", "Codename: stable"),
            STABLE.replace("Codename: trixie\n", ""),
            STABLE + "Version: 14\n",
            "<html>error</html>",
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    releases.parse_debian_release(text)

    def test_timeout_and_missing_transport(self):
        for failure in (subprocess.TimeoutExpired("curl", 12),
                        FileNotFoundError("curl")):
            with patch.object(releases.subprocess, "run", side_effect=failure):
                self.assertEqual(releases.fetch_stable(),
                                 (None, "metadata_unavailable"))


class ReleaseDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge-os-releases-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.calls = base / "calls"
        self.metadata = base / "Release"
        self.metadata.write_text(STABLE, encoding="utf-8")
        curl = base / "curl"
        curl.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$*" >> "$FORGE_TEST_CALLS"\n'
            'if [ "$FORGE_TEST_CURL_FAIL" = yes ]; then exit 22; fi\n'
            'cat "$FORGE_TEST_METADATA"\n',
            encoding="utf-8",
        )
        curl.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{base}:{os.environ['PATH']}",
            "FORGE_TEST_CALLS": str(self.calls),
            "FORGE_TEST_METADATA": str(self.metadata),
            "FORGE_TEST_CURL_FAIL": "no",
        }

    def invoke(self, *args, fail=False):
        self.calls.unlink(missing_ok=True)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env={**self.env, "FORGE_TEST_CURL_FAIL": "yes" if fail else "no"},
            capture_output=True, text=True, check=False,
        )

    def rows(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return {
            row["vmid"]: row
            for line in result.stdout.splitlines()
            for row in [dict(token.split("=", 1) for token in line.split())]
        }

    def assert_one_fetch(self):
        calls = self.calls.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 1)
        self.assertIn(releases.DEBIAN_STABLE_URL, calls[0])
        self.assertIn("--proto =https --proto-redir =https", calls[0])
        self.assertIn("--max-time 10", calls[0])

    def test_batch_fetches_once_and_distinguishes_major_states(self):
        rows = self.rows(self.invoke(
            "100", "debian", "12", "101", "debian", "13",
            "102", "debian", "11", "103", "debian", "14",
            "104", "debian", "13.1", "105", "ubuntu", "24.04",
            "106", "debian", "unknown", "107", "unknown", "unknown",
        ))
        self.assert_one_fetch()
        self.assertEqual(rows["100"]["os_release_status"], "available")
        self.assertEqual(rows["100"]["target_version"], "13")
        self.assertEqual(rows["100"]["target_codename"], "trixie")
        expected = {
            "101": "current", "102": "intermediate_required", "103": "ahead",
            "104": "current", "105": "unsupported",
            "106": "unknown", "107": "unknown",
        }
        for vmid, status in expected.items():
            with self.subTest(vmid=vmid):
                self.assertEqual(rows[vmid]["os_release_status"], status)
                self.assertEqual(rows[vmid]["target_version"], "-")
                self.assertEqual(rows[vmid]["target_codename"], "-")
        self.assertEqual(rows["102"]["stable_version"], "13")
        self.assertEqual(rows["105"]["stable_version"], "-")

    def test_run_local_reference_avoids_network_even_when_failed(self):
        rows = self.rows(self.invoke("--reference", "debian", "13", "trixie", "metadata_available",
                                     "100", "debian", "12", "101", "ubuntu", "24.04"))
        self.assertEqual(rows["100"]["target_version"], "13")
        self.assertEqual(rows["101"]["os_release_status"], "unsupported")
        self.assertEqual(rows["101"]["stable_version"], "-")
        self.assertFalse(self.calls.exists())
        rows = self.rows(self.invoke("--reference", "debian", "-", "-", "metadata_unavailable",
                                     "100", "debian", "12"))
        self.assertEqual(rows["100"]["reason"], "metadata_unavailable")
        self.assertFalse(self.calls.exists())
        result = self.invoke("--reference", "debian", "13", "stable", "metadata_available",
                             "100", "debian", "12")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.calls.exists())
        result = self.invoke("--reference", "ubuntu", "24.04", "noble", "metadata_available",
                             "100", "debian", "12")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_future_stable_discovered_without_version_mapping(self):
        self.metadata.write_text(
            STABLE.replace("13.8", "14.0").replace("trixie", "forky"),
            encoding="utf-8",
        )
        rows = self.rows(self.invoke("100", "debian", "13"))
        self.assertEqual(rows["100"]["target_version"], "14")
        self.assertEqual(rows["100"]["target_codename"], "forky")
        self.assert_one_fetch()

    def test_unsupported_or_invalid_evidence_does_not_contact_remote(self):
        rows = self.rows(self.invoke("100", "ubuntu", "24.04",
                                     "101", "debian", "testing",
                                     "102", "bad id", "13"))
        self.assertFalse(self.calls.exists())
        self.assertEqual(rows["100"]["os_release_status"], "unsupported")
        self.assertEqual(rows["101"]["reason"], "installed_version_unknown")
        self.assertEqual(rows["102"]["os_id"], "unknown")

    def test_failed_or_invalid_fetch_is_unknown_for_entire_batch(self):
        for invalid, reason in ((False, "metadata_unavailable"),
                                (True, "metadata_invalid")):
            with self.subTest(invalid=invalid):
                self.metadata.write_text("invalid" if invalid else STABLE,
                                         encoding="utf-8")
                rows = self.rows(self.invoke("100", "debian", "12",
                                             "101", "debian", "13",
                                             fail=not invalid))
                self.assert_one_fetch()
                for row in rows.values():
                    self.assertEqual(row["reason"], reason)
                    self.assertEqual(row["os_release_status"], "unknown")
                    self.assertEqual(row["target_version"], "-")

    def test_invalid_or_duplicate_target_fails_before_network(self):
        for args in ((), ("100", "debian"), ("--bad", "debian", "12"),
                     ("100", "debian", "12", "100", "debian", "13")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
