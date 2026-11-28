#!/usr/bin/env python3
"""Exercise Community Scripts resource discovery without Proxmox or the network."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib/lxc/community-resources.sh"

LAUNCHER = """#!/usr/bin/env bash
# Community-Scripts update entrypoint (generated - do not edit by hand).
export SCRIPT_SLUG="__SLUG__"
export UPDATE_SCRIPT_NAME="__SLUG__"
export COMMUNITY_SCRIPTS_URL="https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main"
bash -c "$(curl -fsSL "${COMMUNITY_SCRIPTS_URL}/ct/${UPDATE_SCRIPT_NAME}.sh")"
"""

# Representative declaration blocks based on official Trek and Vaultwarden
# scripts (community-scripts/ProxmoxVE, MIT). Deliberately fail if the remote
# bootstrap or any update/install code is evaluated.
PREAMBLE = """#!/usr/bin/env bash
source /must-not-source-this
"""
END = """header_info "$APP"
variables
color
catch_errors
function update_script() { exit 91; }
start
build_container
exit 92
"""
TREK = PREAMBLE + """APP="TREK"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-4096}"
var_disk="${var_disk:-8}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"

""" + END
DUAL_OS = PREAMBLE + """APP="Vaultwarden"
if [[ -z "${var_os:-}" ]] && command -v pveversion >/dev/null 2>&1; then
  var_os=$(msg_menu "Choose the container OS" "debian" "Debian 13" "alpine" "Alpine")
fi
if [[ "${var_os:-}" == "alpine" ]]; then
  var_cpu="${var_cpu:-1}"
  var_ram="${var_ram:-256}"
  var_disk="${var_disk:-1}"
else
  var_cpu="${var_cpu:-4}"
  var_ram="${var_ram:-6144}"
  var_disk="${var_disk:-20}"
fi

""" + END

FAKE_PCT = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with Path(os.environ["PROBE_PCT_CALLS"]).open("a") as f:
    f.write(json.dumps(a[:4]) + "\\n")
if a == ["exec", "115", "--", "head", "-c", "8192", "/usr/bin/update"]:
    print(os.environ["PROBE_LAUNCHER"])
elif a[:4] == ["exec", "115", "--", "env"]:
    # Execute only the probe in a test process, substituting a guest OS fixture.
    a = a[3:]
    index = a.index("-c") + 1
    a[index] = a[index].replace("/etc/os-release", os.environ["PROBE_OS_FILE"])
    if os.environ.get("PROBE_BAD_OUTPUT"):
        print(os.environ["PROBE_BAD_OUTPUT"])
    else:
        os.execvp(a[0], a)
else:
    sys.exit(93)
"""

FAKE_CURL = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
url = sys.argv[-1]
prefix = "https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/"
if not url.startswith(prefix) or not url.endswith(".sh"):
    sys.exit(94)
slug = url[len(prefix):-3]
with Path(os.environ["PROBE_CURL_CALLS"]).open("a") as f:
    f.write(slug + "\\n")
if os.environ.get("PROBE_NETWORK_ERROR"):
    print("\\n000", end="")
    sys.exit(28)
definitions = json.loads(os.environ["PROBE_DEFINITIONS"])
if slug not in definitions:
    print("\\n404", end="")
    sys.exit(22)
print(definitions[slug] + "\\n200", end="")
"""


class CommunityResourcesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-community-resources-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        binary = self.root / "bin"
        binary.mkdir()
        for name, content in (("pct", FAKE_PCT), ("curl", FAKE_CURL)):
            path = binary / name
            path.write_text(content)
            path.chmod(0o755)
        guard = self.root / "guard.sh"
        guard.write_text("#!/bin/sh\nexit 0\n")
        self.os_file = self.root / "os-release"
        self.pct_calls = self.root / "pct-calls"
        self.curl_calls = self.root / "curl-calls"
        self.env = {
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "FORGE_RUNTIME_GUARD": str(guard),
            "PROBE_OS_FILE": str(self.os_file),
            "PROBE_PCT_CALLS": str(self.pct_calls),
            "PROBE_CURL_CALLS": str(self.curl_calls),
        }

    def probe(self, slug="trek", os_id="debian", definitions=None, **extra):
        self.os_file.write_text(f"ID={os_id}\nVERSION_ID=13\n")
        return subprocess.run(
            ["bash", str(SCRIPT), "115"],
            env={
                **self.env,
                "PROBE_LAUNCHER": LAUNCHER.replace("__SLUG__", slug),
                "PROBE_DEFINITIONS": json.dumps(
                    {"trek": TREK} if definitions is None else definitions
                ),
                **extra,
            },
            capture_output=True, text=True, check=False,
        )

    def assert_resources(self, result, cpu, ram, disk):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"APP_DEFAULT_CPU={cpu}\n"
                         f"APP_DEFAULT_RAM={ram}\nAPP_DEFAULT_DISK={disk}\n")

    def test_static_defaults_and_no_update_execution(self):
        self.assert_resources(self.probe(var_cpu="99", var_ram="99"), 2, 4096, 8)
        self.assertEqual([json.loads(line) for line in
                          self.pct_calls.read_text().splitlines()],
                         [["exec", "115", "--", "head"],
                          ["exec", "115", "--", "env"]])

    def test_os_dependent_defaults(self):
        for os_id, expected in (("debian", (4, 6144, 20)),
                                ("alpine", (1, 256, 1))):
            with self.subTest(os_id=os_id):
                self.assert_resources(
                    self.probe("vaultwarden", os_id, {"vaultwarden": DUAL_OS}),
                    *expected,
                )

    def test_legacy_launcher_and_renamed_script(self):
        launcher = ('bash -c "$(curl -fsSL '
                    'https://github.com/tteck/Proxmox/raw/main/ct/alpine-example.sh)"')
        self.assert_resources(
            self.probe(definitions={"example": DUAL_OS}, os_id="alpine",
                       PROBE_LAUNCHER=launcher), 1, 256, 1,
        )
        self.assertEqual(self.curl_calls.read_text().splitlines(),
                         ["alpine-example", "example"])

    def test_unknown_launcher_never_fetches_or_evaluates(self):
        result = self.probe(PROBE_LAUNCHER="https://example.org/ct/trek.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.curl_calls.exists())
        self.assertEqual(len(self.pct_calls.read_text().splitlines()), 1)

    def test_network_error_does_not_try_successor(self):
        result = self.probe("alpine-example", PROBE_NETWORK_ERROR="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.curl_calls.read_text().splitlines(), ["alpine-example"])
        self.assertEqual(len(self.pct_calls.read_text().splitlines()), 1)

    def test_missing_boundary_is_not_evaluated(self):
        result = self.probe(definitions={"trek": TREK.split("header_info")[0]})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported resource declaration layout", result.stderr)
        self.assertEqual(len(self.pct_calls.read_text().splitlines()), 1)

    def test_missing_or_invalid_resources_fail(self):
        for definition in (TREK.replace('var_ram="${var_ram:-4096}"', ""),
                           TREK.replace(":-4096", ":-zero")):
            with self.subTest(definition=definition):
                result = self.probe(definitions={"trek": definition})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_public_cli_queries_only_running_non_template_guests(self):
        worktree = self.root / "cli"
        worktree.mkdir()
        cli = worktree / "forge"
        cli.write_text((ROOT / "forge").read_text().replace(
            'LOCK_FILE="/run/lock/proxmox-forge.lock"',
            f'LOCK_FILE="{self.root / "cli.lock"}"',
        ))
        (worktree / "forge.conf.default").symlink_to(ROOT / "forge.conf.default")
        lib = worktree / "lib"
        lib.mkdir()
        for directory in ("config", "runtime", "i18n", "results"):
            (lib / directory).symlink_to(ROOT / "lib" / directory)
        lxc = lib / "lxc"
        lxc.mkdir()
        (lxc / "community-resources.sh").symlink_to(SCRIPT)
        (lxc / "get-environment.sh").write_text("#!/bin/bash\nexit 0\n")
        (lxc / "get-target.sh").write_text(
            '#!/bin/bash\n[[ "$1" == 115 || "$1" == trek ]] || exit 1\n'
            'printf "type=lxc vmid=115 name=trek state=%s template=%s\\n" '
            '"$PROBE_STATE" "$PROBE_TEMPLATE"\n'
        )
        self.os_file.write_text("ID=debian\nVERSION_ID=13\n")
        for target, state, template, ok in (
            ("trek", "running", "false", True),
            ("115", "running", "false", True),
            ("115", "stopped", "false", False),
            ("115", "running", "true", False),
            ("unknown", "running", "false", False),
        ):
            with self.subTest(target=target, state=state, template=template):
                self.pct_calls.unlink(missing_ok=True)
                result = subprocess.run(
                    ["bash", str(cli), "lxc", "resources", target],
                    env={**self.env,
                         "PROBE_LAUNCHER": LAUNCHER.replace("__SLUG__", "trek"),
                         "PROBE_DEFINITIONS": json.dumps({"trek": TREK}),
                         "PROBE_STATE": state, "PROBE_TEMPLATE": template},
                    capture_output=True, text=True, check=False,
                )
                if ok:
                    self.assert_resources(result, 2, 4096, 8)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(self.pct_calls.exists())

    def test_guest_output_is_validated_not_executed(self):
        result = self.probe(PROBE_BAD_OUTPUT="APP_DEFAULT_CPU=2\n"
                            "APP_DEFAULT_RAM=4096\nAPP_DEFAULT_DISK=8\nextra")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
