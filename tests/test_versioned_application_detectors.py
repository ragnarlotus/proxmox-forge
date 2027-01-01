#!/usr/bin/env python3
"""Exercise real fallback scripts against isolated, read-only guest fixtures."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

DETECTORS = Path(__file__).resolve().parents[1] / "lib/applications/detectors"


class VersionedDetectorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"}

    def command(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)
        return path

    def detect(self, slug, mode="installed", *args, replacements=(), **env):
        script = (DETECTORS / slug / f"{mode}.sh").read_text()
        # Relocate the guest paths, not the detection logic.
        for actual, fixture in replacements:
            script = script.replace(actual, str(fixture))
        return subprocess.run(["bash", "-s", "--", *args], input=script,
                              capture_output=True, text=True, timeout=15,
                              env={**self.env, **env})

    def assert_version(self, result, version):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, version + "\n")

    def assert_unknown(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_caddy_binary(self):
        self.command("caddy", '[[ "$*" == version ]] || exit 99; printf "%s\\n" "$OUTPUT"')
        self.assert_version(self.detect("caddy", OUTPUT="v2.11.4 h1:sum"), "v2.11.4")
        self.assert_unknown(self.detect("caddy", OUTPUT="caddy unknown"))

    def test_vaultwarden_primary_version_and_ambiguous_binary(self):
        first = self.command("first", 'printf "%s\\n" "$OUTPUT"')
        second = self.bin / "second"
        paths = (("/opt/vaultwarden/bin/vaultwarden", first),
                 ("/usr/bin/vaultwarden", second))
        for output in ("Vaultwarden 1.37.4\nWeb-Vault Version file missing",
                       "vaultwarden 1.37.4"):
            self.assert_version(self.detect("vaultwarden", replacements=paths, OUTPUT=output), "1.37.4")
        for output in ("Web-Vault Version file missing", "Vaultwarden 1.37.4 invalid text"):
            self.assert_unknown(self.detect("vaultwarden", replacements=paths, OUTPUT=output))
        self.command("second", 'printf "Vaultwarden 1.35.0\\n"')
        self.assert_unknown(self.detect("vaultwarden", replacements=paths, OUTPUT="Vaultwarden 1.37.4"))
        first.unlink()
        self.assert_version(self.detect("vaultwarden", replacements=paths), "1.35.0")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required by the Immich detector")
    def test_immich_deployed_manifest(self):
        manifest = self.base / "package.json"
        pending = self.base / "pending"
        paths = (("/opt/immich/app/package.json", manifest), ("/root/.immich.pending", pending))
        manifest.write_text(json.dumps({"name": "immich", "version": "3.3.0"}))
        self.assert_version(self.detect("immich", replacements=paths), "3.3.0")
        pending.touch()
        self.assert_unknown(self.detect("immich", replacements=paths))
        pending.unlink()
        for data in ({"name": "dependency", "version": "3.3.0"},
                     {"name": "immich", "version": "bad version"}):
            manifest.write_text(json.dumps(data))
            self.assert_unknown(self.detect("immich", replacements=paths))
        manifest.write_text("invalid json")
        self.assert_unknown(self.detect("immich", replacements=paths))

    def pihole_guest(self):
        checkout = self.base / "checkout"
        checkout.mkdir()
        self.env.update(CHECKOUT=str(checkout), ORIGIN="https://github.com/pi-hole/pi-hole.git",
                        VERSION="v6.6", BRANCH="master")
        self.command("git", '''
[[ "$1" == -C && "$2" == "$CHECKOUT" ]] || exit 99
shift 2
case "$*" in
  'rev-parse --show-toplevel') printf '%s\\n' "$CHECKOUT";;
  'remote get-url origin') printf '%s\\n' "$ORIGIN";;
  'describe --tags --exact-match HEAD') printf '%s\\n' "$VERSION";;
  'symbolic-ref --short HEAD') printf '%s\\n' "$BRANCH";;
  *) exit 99;;
esac
''')
        self.command("curl", '''
[[ "${!#}" == https://api.github.com/repos/pi-hole/pi-hole/releases/latest ]] || exit 99
[[ "$*" == *'--max-time 10'* && "$*" == *"--proto =https"* ]] || exit 99
printf '%s\\n' "$RELEASE"
''')
        return (("/etc/.pihole", checkout),)

    def test_pihole_core_installed_exact_official_tag(self):
        paths = self.pihole_guest()
        self.assert_version(self.detect("pihole", replacements=paths), "v6.6")
        self.assert_unknown(self.detect("pihole", replacements=paths, ORIGIN="https://example.invalid/fork"))
        self.assert_unknown(self.detect("pihole", replacements=paths, VERSION="v6.6-2-gabcdef"))

    @unittest.skipUnless(shutil.which("jq") and shutil.which("dpkg"), "Pi-hole uses jq and Debian version comparison")
    def test_pihole_available_compares_verified_core(self):
        paths = self.pihole_guest()
        def release(tag, **extra):
            return json.dumps({"tag_name": tag, "draft": False, "prerelease": False, **extra})
        def observe(data, **env):
            return self.detect("pihole", "available", "v6.6", replacements=paths, RELEASE=data, **env)
        self.assert_version(observe(release("v6.10")), "v6.10")
        current = observe(release("v6.6"))
        self.assertEqual((current.returncode, current.stdout), (1, "v6.6\n"))
        for data in (release("v6.5"), release("v7.0", prerelease=True),
                     release("v7.0", draft=True), release("v7.0-beta"), "invalid json"):
            self.assert_unknown(observe(data))
        self.assert_unknown(observe(release("v7.0"), BRANCH="development"))
        self.assert_unknown(observe(release("v7.0"), VERSION="v6.5"))
        self.assert_unknown(observe(release("v7.0"), ORIGIN="https://example.invalid/fork"))


if __name__ == "__main__":
    unittest.main()
