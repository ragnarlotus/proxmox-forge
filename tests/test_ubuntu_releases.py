"""Advisory Ubuntu discovery from Canonical catalog fixtures."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib/lxc/os/releases.py"
sys.path.insert(0, str(SCRIPT.parent))
from ubuntu import releases as ubuntu  # noqa: E402

FULL = """Dist: jammy
Name: Jammy Jellyfish
Version: 22.04.5 LTS
Supported: 1

Dist: noble
Name: Noble Numbat
Version: 24.04.5 LTS
Supported: 1

Dist: oracular
Version: 24.10
Supported: 0

Dist: plucky
Version: 25.04
Supported: 0

Dist: questing
Version: 25.10
Supported: 1

Dist: resolute
Version: 26.04.1 LTS
Supported: 1

Dist: stonking
Version: 26.10
Supported: 0
"""
LTS = "\n\n".join(stanza for stanza in FULL.strip().split("\n\n") if " LTS" in stanza) + "\n"


class UbuntuReleaseTests(unittest.TestCase):
    def reference(self, full=FULL, lts=LTS):
        return ubuntu.Reference(
            ubuntu.Catalog(ubuntu.parse_metadata(full), "metadata_available"),
            ubuntu.Catalog(ubuntu.parse_metadata(lts, True), "metadata_available"))

    def test_lts_and_interim_sequences_and_point_releases(self):
        reference = self.reference()
        for version, state, candidate in (
            ("24.04.5", "available", "26.04"),
            ("26.04", "current", None),
            ("22.04", "intermediate_required", None),
            ("25.10", "available", "26.04"),
            ("24.10", "intermediate_required", None),
            ("26.10", "ahead", None),
            ("27.04", "unknown", None),
        ):
            with self.subTest(version=version):
                status, _, stable, target = ubuntu.observe(version, reference, "metadata_available")
                self.assertEqual(status, state)
                self.assertEqual(target.version if target else None, candidate)

    def test_lts_waits_for_canonical_lts_catalog(self):
        gated = LTS.replace("Version: 26.04.1 LTS\nSupported: 1",
                            "Version: 26.04.1 LTS\nSupported: 0")
        reference = self.reference(lts=gated)
        self.assertEqual(ubuntu.observe("24.04", reference, "metadata_available")[0], "current")
        self.assertEqual(ubuntu.observe("25.10", reference, "metadata_available")[0], "available")

    def test_partial_catalog_failure_and_missing_intermediate(self):
        ref = ubuntu.Reference(ubuntu.Catalog((), "metadata_unavailable"), self.reference().lts)
        self.assertEqual(ubuntu.observe("24.04", ref, "metadata_available")[0], "available")
        self.assertEqual(ubuntu.observe("25.10", ref, "metadata_available")[0], "unknown")
        ref = ubuntu.Reference(self.reference().full, ubuntu.Catalog((), "metadata_unavailable"))
        self.assertEqual(ubuntu.observe("24.04", ref, "metadata_available")[:2],
                         ("unknown", "metadata_unavailable"))
        self.assertEqual(ubuntu.observe("25.10", ref, "metadata_available")[0], "available")
        missing = LTS.replace("Dist: noble\nName: Noble Numbat\nVersion: 24.04.5 LTS\nSupported: 1\n\n", "")
        self.assertEqual(ubuntu.observe("22.04", self.reference(lts=missing), "metadata_available")[0],
                         "intermediate_required")

    def test_malformed_duplicate_and_unverified_metadata_is_unknown(self):
        for text in ("<html>bad</html>", FULL + "\n" + FULL,
                     FULL.replace("Supported: 1", "Supported: 2", 1),
                     FULL.replace("Version: 24.04.5 LTS", "Version: bad"),
                     FULL.replace("Dist: noble", "Dist: jammy"),
                     FULL.replace("Dist: noble", "Dist: noble\nDist: other")):
            with self.subTest(text=text[:40]), self.assertRaises(ValueError):
                ubuntu.parse_metadata(text)
        for error in (subprocess.TimeoutExpired("curl", 12), FileNotFoundError("curl")):
            with patch.object(ubuntu.subprocess, "run", side_effect=error):
                self.assertEqual(ubuntu.fetch_catalog(ubuntu.META_RELEASE).reason, "metadata_unavailable")

    def test_reference_roundtrip_and_conflicting_distribution_identity(self):
        reference = self.reference()
        self.assertEqual(ubuntu.parse_reference(*ubuntu.reference_fields(reference), "metadata_available"),
                         (reference, "metadata_available"))
        with self.assertRaises(ValueError):
            ubuntu.parse_reference("24.04:noble:1:0", "24.04:noble:1:0", "metadata_available")
        ref = self.reference(lts=LTS.replace("Dist: noble", "Dist: conflicting"))
        self.assertEqual(ubuntu.observe("24.04", ref, "metadata_available")[:2],
                         ("unknown", "metadata_invalid"))
        ref = self.reference(lts=LTS.replace("Dist: resolute", "Dist: conflicting"))
        self.assertEqual(ubuntu.observe("24.04", ref, "metadata_available")[:2],
                         ("unknown", "metadata_invalid"))

    def test_mixed_batch_reuses_both_catalogs_and_debian_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "full").write_text(FULL)
            (root / "lts").write_text(LTS)
            (root / "debian").write_text("Origin: Debian\nLabel: Debian\nSuite: stable\nVersion: 13.1\nCodename: trixie\n")
            curl = root / "curl"
            curl.write_text("""#!/bin/bash
printf '%s\n' "${@: -1}" >> "$TEST_CATALOG/calls"
case "${@: -1}" in
  */meta-release-lts) cat "$TEST_CATALOG/lts" ;;
  */meta-release) cat "$TEST_CATALOG/full" ;;
  */stable/Release) cat "$TEST_CATALOG/debian" ;;
  *) exit 98 ;;
esac
""")
            curl.chmod(0o755)
            env = {**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "TEST_CATALOG": tmp}
            result = subprocess.run([sys.executable, str(SCRIPT),
                                     "100", "ubuntu", "24.04", "101", "debian", "12",
                                     "102", "ubuntu", "25.10", "103", "debian", "13"],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [dict(token.split("=", 1) for token in line.split())
                    for line in result.stdout.splitlines()]
            self.assertEqual([r["target_version"] for r in rows], ["26.04", "13", "26.04", "-"])
            self.assertEqual(len((root / "calls").read_text().splitlines()), 3)
            ref = rows[0]
            (root / "calls").unlink()
            result = subprocess.run([sys.executable, str(SCRIPT), "--reference", "ubuntu",
                                     ref["reference_data"], ref["reference_extra"], ref["reference_reason"],
                                     "100", "ubuntu", "25.10"], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("target_version=26.04", result.stdout)
            self.assertFalse((root / "calls").exists())
