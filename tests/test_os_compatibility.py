#!/usr/bin/env python3
"""OS02: run the guarded observer with deterministic read-only guest evidence."""

import ast
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib/lxc/os/compatibility.sh"
CANDIDATE = ("vmid=103 os_id=debian os_version=12 os_release_status=available "
             "stable_version=13 stable_codename=trixie target_version=13 "
             "target_codename=trixie reason=next_stable_major")
INFO = ("type=lxc vmid=103 name=guest state=running template=false os_id=debian "
        "os_version=12 package_manager=apt dpkg_audit=clean package_process=none "
        "root_free_kb=4194304 mem_available_kb=524288")
BASE = (
    "deb http://deb.debian.org/debian bookworm main contrib\n"
    "deb http://deb.debian.org/debian bookworm-updates main contrib\n"
    "deb http://security.debian.org bookworm-security main contrib\n"
)
DEB822 = (
    "Types: deb deb-src\n"
    "URIs: https://deb.debian.org/debian\n"
    "Suites: bookworm bookworm-updates\n"
    "Components: main contrib non-free-firmware\n"
    "Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\n"
    "Types: deb\n"
    "URIs: https://deb.debian.org/debian-security\n"
    "Suites: bookworm-security\n"
    "Components: main\n"
    "Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg\n"
)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-os-compatibility-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.calls = base / "calls"
        self.data = base / "evidence"
        guard = base / "guard"
        guard.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        pct = base / "pct"
        pct.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$1 $2 $3 $4 $5" >> "$FORGE_TEST_CALLS"\n'
            '[ "$#" -eq 6 ] && [ "$1 $2 $3 $4 $5" = "exec 103 -- bash -c" ] || exit 90\n'
            '[ "$FORGE_TEST_FAIL" = no ] || exit 42\n'
            'cat "$FORGE_TEST_DATA"\n',
            encoding="utf-8",
        )
        pct.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{base}:{os.environ['PATH']}",
            "FORGE_RUNTIME_GUARD": str(guard),
            "FORGE_TEST_DATA": str(self.data),
            "FORGE_TEST_CALLS": str(self.calls),
            "FORGE_TEST_FAIL": "no",
        }
        self.evidence = {
            "layout": "standard",
            "pins": "absent",
            "architecture": "amd64",
            "foreign_architectures": "",
            "holds": "",
            "os_release": 'ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n',
            "/etc/apt/sources.list": BASE,
        }

    def invoke(self, candidate=CANDIDATE, info=INFO, fail=False, env=None):
        self.calls.unlink(missing_ok=True)
        self.data.write_text("".join(
            f"{key}\t{base64.b64encode(value.encode()).decode()}\n"
            for key, value in self.evidence.items()
        ), encoding="utf-8")
        return subprocess.run(
            ["bash", str(SCRIPT), candidate, info, "1024", "128"],
            env={**self.env, "FORGE_TEST_FAIL": "yes" if fail else "no", **(env or {})},
            capture_output=True, text=True, check=False,
        )

    def row(self, *args, **kwargs):
        result = self.invoke(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(token.split("=", 1) for token in result.stdout.split())

    def test_debian_sources_pass_initial_checks_not_application_compatibility(self):
        row = self.row()
        self.assertEqual(row["os_compatibility"], "review_required")
        self.assertEqual(row["reasons"], "-")
        self.assertEqual(row["application_compatibility"], "unknown")
        self.assertEqual(self.calls.read_text().splitlines(), ["exec 103 -- bash -c"])

    def test_realistic_external_repository_and_holds_are_reported_without_secrets(self):
        self.evidence["/etc/apt/sources.list.d/external.list"] = (
            "deb [arch=amd64 signed-by=/etc/apt/keyrings/vendor.asc] "
            "https://user:secret@vendor.example/linux/debian bookworm stable\n"
        )
        self.evidence["holds"] = "containerd.io\ndocker-ce\ndocker-ce-cli"
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("os_compatibility=blocked", result.stdout)
        self.assertIn("reasons=archive_unverified,held_packages", result.stdout)
        self.assertIn("held_packages=containerd.io,docker-ce,docker-ce-cli", result.stdout)
        self.assertNotIn("secret", result.stdout + result.stderr)

    def test_deb822_enabled_and_disabled_entries(self):
        self.evidence.pop("/etc/apt/sources.list")
        # Disabled stanza with its own paragraph must not affect migration.
        self.evidence["/etc/apt/sources.list.d/debian.sources"] = (
            DEB822 + "\n\nEnabled: no\nURIs: https://vendor.example/\n"
        )
        self.assertEqual(self.row()["os_compatibility"], "review_required")

    def test_alias_backports_mixed_release_and_insecure_options_block(self):
        for line, reason in (
            ("deb https://deb.debian.org/debian stable main", "suite_unreviewed"),
            ("deb https://deb.debian.org/debian bookworm-backports main", "suite_unreviewed"),
            ("deb https://deb.debian.org/debian trixie main", "suite_unreviewed"),
            ("deb [trusted=yes] https://deb.debian.org/debian bookworm main",
             "source_options_unreviewed"),
            ("deb https://deb.debian.org.evil.example/debian bookworm main", "archive_unverified"),
        ):
            with self.subTest(line=line):
                self.evidence["/etc/apt/sources.list"] = BASE + line + "\n"
                row = self.row()
                self.assertEqual(row["os_compatibility"], "blocked")
                self.assertIn(reason, row["reasons"].split(","))

    def test_pinning_nonstandard_layout_multiarch_and_capacity(self):
        self.evidence.update(layout="unreviewed", pins="present",
                             foreign_architectures="i386")
        row = self.row(info=INFO.replace("4194304", "100"))
        self.assertEqual(row["os_compatibility"], "blocked")
        self.assertEqual(set(row["reasons"].split(",")),
                         {"apt_layout_unreviewed", "apt_preferences_present",
                          "multiarch_unreviewed", "root_space_insufficient"})

    def test_unsupported_path_fails_without_guest_probe(self):
        row = self.row(candidate=CANDIDATE.replace("target_version=13", "target_version=14"))
        self.assertEqual(row["reasons"], "migration_path_unreviewed")
        self.assertFalse(self.calls.exists())

    def test_unknown_or_stale_guest_evidence_cannot_be_approved(self):
        self.assertEqual(self.row(fail=True)["os_compatibility"], "unknown")
        self.evidence["os_release"] = self.evidence["os_release"].replace("bookworm", "trixie")
        self.assertEqual(self.row()["reasons"], "installed_evidence_mismatch")
        self.assertEqual(self.row(info=INFO.replace("vmid=103", "vmid=104"))["reasons"],
                         "installed_evidence_mismatch")
        self.assertFalse(self.calls.exists())

    def test_dpkg_and_memory_prerequisites(self):
        row = self.row(info=INFO.replace("dpkg_audit=clean", "dpkg_audit=issues")
                       .replace("package_process=none", "package_process=apt-get")
                       .replace("mem_available_kb=524288", "mem_available_kb=unknown"))
        self.assertEqual(set(row["reasons"].split(",")),
                         {"dpkg_not_clean", "package_manager_busy_or_unknown", "memory_unknown"})

    def test_missing_base_or_security_and_duplicate_fields(self):
        self.evidence["/etc/apt/sources.list"] = BASE.splitlines()[0]
        self.assertEqual(self.row()["reasons"], "security_archive_missing")
        self.evidence["/etc/apt/sources.list.d/duplicate.sources"] = (
            "Types: deb\nTypes: deb\nURIs: https://deb.debian.org/debian\n"
            "Suites: bookworm\nComponents: main\n"
        )
        self.assertIn("source_syntax_unreviewed", self.row()["reasons"])

    def test_empty_deb822_fields_are_not_ignored(self):
        self.evidence["/etc/apt/sources.list.d/empty.sources"] = (
            "Types: deb\nURIs:\nSuites: bookworm\nComponents: main\n"
        )
        self.assertIn("source_syntax_unreviewed", self.row()["reasons"])

    def test_guard_and_invalid_record_fail_before_guest_probe(self):
        self.assertEqual(self.invoke(env={"FORGE_RUNTIME_GUARD": "/nonexistent"}).returncode, 2)
        self.assertEqual(self.invoke(candidate=CANDIDATE + " vmid=103").returncode, 2)
        self.assertFalse(self.calls.exists())


class GuestProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-os-probe-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        apt = self.root / "etc/apt"
        (apt / "sources.list.d").mkdir(parents=True)
        (apt / "preferences.d").mkdir()
        (apt / "sources.list").write_text(BASE, encoding="utf-8")
        (self.root / "etc/os-release").write_text(
            'ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n',
            encoding="utf-8")
        module = ast.parse((SCRIPT.parent / "debian/compatibility.py").read_text())
        self.probe = next(ast.literal_eval(node.value) for node in module.body
                          if isinstance(node, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "PROBE"
                                  for t in node.targets))
        # Execute the real payload with only absolute filesystem paths
        # relocated to an isolated fixture; native tools are test doubles.
        self.probe = self.probe.replace("/etc/apt", str(apt)).replace(
            "/etc/os-release", str(self.root / "etc/os-release"))
        self.env = {**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}",
                    "FORGE_TEST_FOREIGN_RC": "0"}
        self.env.pop("APT_CONFIG", None)
        paths = "\n".join(
            f"{key}='{apt}/{value}'" for key, value in (
                ("ETC", ""), ("SOURCES", "sources.list"),
                ("PARTS", "sources.list.d/"), ("PREF", "preferences"),
                ("PREFPARTS", "preferences.d/"))
        )
        self.command("apt-config", (
            "#!/bin/bash\ncase \"$1\" in\n"
            "shell) cat <<'PATHS'\n" + paths + "\nPATHS\n;;\n"
            'dump) printf \'Acquire::AllowInsecureRepositories "0";\\n\' ;;\n'
            "*) exit 90 ;;\nesac\n"
        ))
        self.command("dpkg", (
            '#!/bin/sh\ncase "$1" in\n'
            '--print-architecture) printf "amd64\\n" ;;\n'
            '--print-foreign-architectures) exit "$FORGE_TEST_FOREIGN_RC" ;;\n'
            '*) exit 90 ;;\nesac\n'
        ))
        self.command("apt-mark", '#!/bin/sh\n[ "$1" = showhold ] || exit 90\nprintf "docker-ce\\n"\n')

    def command(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def invoke(self, **env):
        return subprocess.run(
            ["bash", "-c", self.probe], env={**self.env, **env},
            capture_output=True, text=True, check=False)

    def test_real_probe_collects_files_and_holds(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = {key: base64.b64decode(value).decode()
                    for key, value in (line.split("\t", 1)
                                       for line in result.stdout.splitlines())}
        self.assertEqual(evidence["layout"], "standard")
        self.assertEqual(evidence["architecture"], "amd64")
        self.assertEqual(evidence["foreign_architectures"], "")
        self.assertEqual(evidence["holds"], "docker-ce")
        self.assertEqual(evidence[str(self.root / "etc/apt/sources.list")], BASE)

    def test_failed_foreign_architecture_query_is_not_empty_success(self):
        result = self.invoke(FORGE_TEST_FOREIGN_RC="1")
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
