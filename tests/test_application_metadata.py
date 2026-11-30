#!/usr/bin/env python3
"""Exercise the static application metadata parser without executing scripts."""

import importlib.util
from pathlib import Path
import subprocess
import unittest

HELPER = Path(__file__).resolve().parents[1] / "lib/results/application-metadata.py"
SPEC = importlib.util.spec_from_file_location("application_metadata", HELPER)
metadata = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metadata)


class ApplicationMetadataTests(unittest.TestCase):
    def invoke(self, mode, script):
        return subprocess.run(["python3", str(HELPER), mode],
                              input=script, capture_output=True, timeout=5)

    def test_launcher_exit_codes_and_duplicate_legacy_urls(self):
        url = b"https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/trek.sh"
        for script, expected_rc, expected_output in (
            (url + b"\n" + url, 0, b"trek\n"),
            (url + b"\n" + url.replace(b"trek", b"plex"), 1, b""),
            (b"community-scripts/ProxmoxVE unsupported layout", 1, b""),
            (b"echo custom", 2, b""),
        ):
            with self.subTest(script=script):
                result = self.invoke("launcher", script)
                self.assertEqual(result.returncode, expected_rc, result.stderr)
                self.assertEqual(result.stdout, expected_output)

    def test_repository_line_boundary_and_first_entries(self):
        source = b"# Source: https://fallback.example/project"
        github = b"# Github: https://github.com/org/project"
        for script, expected in (
            (source + b"\n" + b"# filler\n" * 38 + github, b"https://github.com/org/project"),
            (source + b"\n" + b"# filler\n" * 39 + github, b"https://fallback.example/project"),
            (source + b"\n# Github: https://evil.example/a\\b\n" + github,
             b"https://fallback.example/project"),
            (b"echo 'Github: https://example.org'\n" + source,
             b"https://fallback.example/project"),
            (b"# Source: https://example.net:12345/path?a=b#c", b"https://example.net:12345/path?a=b#c"),
            (b"# Source: https://example.net:123456/path", b"-"),
        ):
            with self.subTest(script=script):
                result = self.invoke("repository", script)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected + b"\n")

    def test_resource_extraction_keeps_literal_bytes_and_boundaries(self):
        block = b'APP="Example"\nvar_ram="4096"\n# Caf\xc3\xa9\n'
        script = b"source /not-executed\n" + block + b'header_info "$APP"\nexit 91\n'
        result = self.invoke("resources", script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, block)
        for invalid in (b"APP=example\nno boundary", b"header_info\n", b" APP=example\nheader_info\n"):
            result = self.invoke("resources", invalid)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    unittest.main()
