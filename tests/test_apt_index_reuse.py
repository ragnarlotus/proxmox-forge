#!/usr/bin/env python3
"""Exercise real guest fingerprints and both APT stages without a network or mutations."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AptIndexReuseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-apt-index-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.etc = self.root / "etc/apt"
        self.etc.mkdir(parents=True)
        self.sources = self.etc / "sources.list"
        self.sources.write_text("deb https://example.invalid/debian stable main\n")
        self.lists = self.root / "var/lib/apt/lists"
        (self.lists / "partial").mkdir(parents=True)
        self.index = self.lists / "example_Packages"
        self.index.write_text("package index\n")
        (self.lists / "lock").touch()
        self.keys = self.root / "usr/share/keyrings"
        self.keys.mkdir(parents=True)
        self.key = self.keys / "archive.gpg"
        self.key.write_text("key")
        preflight = self.root / "lib/preflight"
        preflight.mkdir(parents=True)
        apt = self.root / "lib/package-managers/apt"
        apt.mkdir(parents=True)
        (apt / "commands.sh").symlink_to(ROOT / "lib/package-managers/apt/commands.sh")
        self.probe = apt / "availability.sh"
        self.probe.symlink_to(ROOT / "lib/package-managers/apt/availability.sh")
        self.fingerprint = apt / "index-fingerprint.sh"
        source = (ROOT / "lib/package-managers/apt/index-fingerprint.sh").read_text()
        # Redirect only the actual guest paths, including expected resolved
        # apt-config paths, to a synthetic filesystem.
        for path in ("/etc/apt", "/var/lib/apt/lists", "/usr/share/keyrings"):
            source = source.replace(path, str(self.root) + path)
        self.fingerprint.write_text(source)
        self.packages = self.root / "lib/package-managers/apt/update.sh"
        self.packages.symlink_to(ROOT / "lib/package-managers/apt/update.sh")
        (self.root / "lib/results").symlink_to(ROOT / "lib/results")
        (self.root / "lib/runtime").symlink_to(ROOT / "lib/runtime")
        (self.root / "lib/applications").symlink_to(ROOT / "lib/applications")
        (self.root / "lib/discovery").symlink_to(ROOT / "lib/discovery")
        (self.root / "lib/lxc").symlink_to(ROOT / "lib/lxc")
        (preflight / "update-availability.sh").symlink_to(ROOT / "lib/preflight/update-availability.sh")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        guard = self.root / "guard"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.command("pct", r'''#!/bin/bash
[[ "$1" == exec && "$2" == 111 && "$3" == -- ]] || exit 98
shift 3
[[ "$1" == env ]] || exit 98
exec "$@"
''')
        self.command("apt-config", r'''#!/bin/bash
case "$1" in
  shell)
    printf "ETC='%s/'\nLISTS='%s/'\nSOURCES='%s/sources.list'\nPARTS='%s/sources.list.d/'\n" \
      "$TEST_ETC" "@{TEST_CUSTOM_LISTS:-$TEST_LISTS}" "$TEST_ETC" "$TEST_ETC"
    ;;
  dump)
    [[ "@{TEST_CONFIG_FAILURE:-}" != true ]] || exit 1
    printf 'APT::Architecture "amd64";\n%s\n' "@{TEST_APT_SETTINGS:-}"
    ;;
  *) exit 99 ;;
esac
'''.replace('@{', '$' + '{'))
        self.command("dpkg", '#!/bin/bash\n[[ "$1" == --audit ]] || exit 99\n')
        self.command("apt-get", r'''#!/bin/bash
printf '%s\n' "$*" >> "$TEST_CALLS"
case "$*" in
  "-o APT::Update::Error-Mode=any update")
    [[ "@{TEST_REFRESH_FAIL:-}" != true ]] || exit 100
    if [[ "@{TEST_CHANGE_DURING_REFRESH:-}" == true ]]; then
      printf '# changed\n' >> "$TEST_ETC/sources.list"
    fi
    ;;
  "-s dist-upgrade") printf '1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.\n' ;;
  update|*" dist-upgrade"|*" autoremove") ;;
  *) exit 99 ;;
esac
'''.replace('@{', '$' + '{'))
        self.command("curl", "#!/bin/bash\nprintf '\\n404'; exit 22\n")
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "FORGE_RUNTIME_GUARD": str(guard), "TEST_ETC": str(self.etc),
                    "TEST_LISTS": str(self.lists), "TEST_CALLS": str(self.calls)}
        self.env.pop("APT_CONFIG", None)
        self.env.pop("FORGE_DEFINITION_CACHE", None)

    def command(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def invoke(self, path, *args, **extra):
        return subprocess.run(["bash", str(path), *args],
                              env={**self.env, **extra}, text=True, capture_output=True,
                              timeout=15)

    def refresh(self, **extra):
        result = self.invoke(self.probe, "111", **extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        first, counts = result.stdout.splitlines()
        self.assertRegex(first, r"^apt_index=[0-9a-f]{64}:[0-9a-f]{64}$")
        self.assertIn("apt_upgraded=1", counts)
        return first.split("=", 1)[1]

    def updates(self):
        return [line for line in self.calls.read_text().splitlines()
                if line == "update" or line.endswith(" update")]

    def test_one_strict_refresh_then_real_upgrade_and_autoremove(self):
        token = self.refresh()
        # APT's lock file is not package data.
        (self.lists / "lock").write_text("ignored")
        result = self.invoke(self.packages, "111", "apt", token)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("apt_index_refresh=reused", result.stdout)
        self.assertEqual(self.updates(), ["-o APT::Update::Error-Mode=any update"])
        self.assertTrue(any(line.startswith("-y ") and line.endswith(" dist-upgrade")
                            for line in self.calls.read_text().splitlines()))
        self.assertTrue(any(line.startswith("-y ") and line.endswith(" autoremove")
                            for line in self.calls.read_text().splitlines()))

    def test_changed_index_config_key_or_effective_settings_refreshes_again(self):
        for change, env in (
                (lambda: self.index.write_text("another index"), {}),
                (lambda: self.sources.write_text("deb https://other.invalid stable main\n"), {}),
                (lambda: self.key.write_text("new key"), {}),
                (lambda: None, {"TEST_APT_SETTINGS": 'APT::Default-Release "stable";'}),
                (lambda: None, {"TEST_CUSTOM_LISTS": "/different/lists"}),
                (lambda: None, {"TEST_CONFIG_FAILURE": "true"}),
                (lambda: (self.lists / "partial" / "unfinished").touch(), {}),
        ):
            with self.subTest(env=env, change=change):
                self.calls.unlink(missing_ok=True)
                token = self.refresh()
                change()
                result = self.invoke(self.packages, "111", "apt", token, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("apt_index_refresh=reused", result.stdout)
                self.assertEqual(self.updates(), ["-o APT::Update::Error-Mode=any update", "update"])

    def test_no_evidence_on_refresh_failure_or_changed_config_during_refresh(self):
        failed = self.invoke(self.probe, "111", TEST_REFRESH_FAIL="true")
        self.assertEqual(failed.returncode, 2)
        self.assertEqual(failed.stdout, "")
        changed = self.invoke(self.probe, "111", TEST_CHANGE_DURING_REFRESH="true")
        self.assertEqual(changed.returncode, 0)
        self.assertNotIn("apt_index=", changed.stdout)
        unsupported = self.invoke(self.probe, "111", TEST_CUSTOM_LISTS="/different/lists")
        self.assertEqual(unsupported.returncode, 0)
        self.assertNotIn("apt_index=", unsupported.stdout)

    def test_no_or_invalid_evidence_preserves_existing_refresh(self):
        for args in ((), ("invalid",)):
            self.calls.unlink(missing_ok=True)
            result = self.invoke(self.packages, "111", "apt", *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.updates(), ["update"])

    def test_application_only_probe_propagates_refresh_even_if_release_is_unknown(self):
        # A literal APT mechanism exists, but an extra migration keeps the
        # availability decision unknown; retain the strict index evidence.
        self.command("curl", """#!/bin/bash
cat <<'EOF'
update_script() {
  apt_update_safe
  $STD apt upgrade -y
  unknown_migration
}
200
EOF
""")
        result = self.invoke(self.root / "lib/preflight/update-availability.sh", "111",
                             "false", "true", "false", str(self.root / "hooks"), "true",
                             "official true false example-os")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.strip(), r"^unknown hook_decision=disabled app_slug=example-os app_version=- apt_index=[0-9a-f]{64}:[0-9a-f]{64}$")
        token = result.stdout.strip().rsplit("apt_index=", 1)[1]
        result = self.invoke(self.packages, "111", "apt", token)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.updates(), ["-o APT::Update::Error-Mode=any update"])


    def test_report_collects_package_and_application_evidence_with_one_refresh(self):
        result = subprocess.run(
            ["bash", "-uc", 'source "$1"; shift; forge_discover_routine_report "$@"',
             "_", str(self.root / "lib/discovery/routine.sh"),
             "111", "true", "true", "false", str(self.root / "hooks"),
             "official true false debian"],
            env=self.env, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = dict(field.split("=", 1) for field in result.stdout.split())
        self.assertEqual(row["package_status"], "pending")
        self.assertEqual(row["apt_upgraded"], "1")
        self.assertEqual(row["application_status"], "unknown")
        self.assertEqual(self.updates(), ["-o APT::Update::Error-Mode=any update"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
