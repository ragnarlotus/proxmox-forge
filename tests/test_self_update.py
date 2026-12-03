#!/usr/bin/env python3
"""F238: real Git repositories with isolated Forge CLI and fake SSH remote URL."""

import fcntl
import os
from pathlib import Path
import pty
import shutil
import subprocess
import tempfile
import termios
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
REAL_GIT = shutil.which("git")
LOCK_MARKER = 'LOCK_FILE="/run/lock/proxmox-forge.lock"'


class ForgeSelfUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="forge-self-update-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / "forge-checkout"
        self.checkout.mkdir()
        self.remote = self.root / "remote.git"
        self.writer = self.root / "writer"

        self.git("init", "--bare", str(self.remote), cwd=self.root)
        self.git("init", "-b", "main", cwd=self.checkout)
        self.git("config", "user.email", "forge-ci@example.invalid")
        self.git("config", "user.name", "Forge CI")
        self.git("remote", "add", "origin", str(self.remote))

        forge = (ROOT / "forge").read_text()
        self.assertIn(LOCK_MARKER, forge)
        forge = forge.replace(
            LOCK_MARKER, f'LOCK_FILE="{self.root / "forge.lock"}"', 1
        ).replace('RUN_CACHE_ROOT="/run/proxmox-forge"', f'RUN_CACHE_ROOT="{self.root / "cache"}"')
        (self.checkout / "forge").write_text(forge)
        (self.checkout / "forge").chmod(0o755)
        (self.checkout / "forge.conf.default").write_bytes(
            (ROOT / "forge.conf.default").read_bytes()
        )
        (self.checkout / ".gitignore").write_text("forge.conf\n")
        for path in (
            "lib/self-update.sh", "lib/version.sh", "lib/runtime/require-context.sh",
            "lib/cli/bootstrap.sh", "lib/cli/commands.sh", "lib/cli/session.sh",
            "lib/runtime/run-context.sh", "lib/logging/run.sh",
            "lib/workflows/prepare-lxc.sh",
            "lib/runtime/persistent.sh", "lib/runtime/persistent-worker.sh",
            "lib/config/get.sh", "lib/config/load.sh",
            "lib/config/validate.sh", "lib/cli/help.sh",
            "lib/ui/help.py", "lib/i18n/translate.py", "lib/ui/formatting.py",
            "lib/i18n/en.json", "lib/i18n/es.json", "lib/ui/progress.py",
        ):
            output = self.checkout / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes((ROOT / path).read_bytes())
        self.git("add", ".")
        self.git("commit", "-m", "initial")
        self.git("push", "-u", "origin", "main")
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.remote)
        self.git("clone", str(self.remote), str(self.writer), cwd=self.root)
        self.git("config", "user.email", "forge-ci@example.invalid", cwd=self.writer)
        self.git("config", "user.name", "Forge CI", cwd=self.writer)

        # Only URL inspection is overridden: all fetch, history and worktree
        # operations use the actual git executable against a real bare remote.
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        fake_git = bin_dir / "git"
        fake_git.write_text(
            '#!/usr/bin/env python3\n'
            'import os,sys\n'
            'a=sys.argv[1:]\n'
            'if len(a)>=4 and a[-3:]==["remote","get-url","origin"]:\n'
            ' print(os.environ.get("FORGE_TEST_FAKE_URL",'
            '"github-proxmox-forge:ragnarlotus/proxmox-forge.git"))\n'
            'else:\n'
            ' os.execv(os.environ["FORGE_REAL_GIT"],'
            ' [os.environ["FORGE_REAL_GIT"],*a])\n'
        )
        fake_git.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FORGE_REAL_GIT": REAL_GIT,
        }
        guard = self.root / "stub-guard.sh"
        guard.write_text("#!/bin/bash\nexit 0\n")
        self.helper_env = {**self.env, "FORGE_RUNTIME_GUARD": str(guard)}

    def git(self, *args, cwd=None):
        return subprocess.run(
            [REAL_GIT, *args], cwd=cwd or self.checkout, check=True,
            capture_output=True, text=True,
        ).stdout.strip()

    def push_update(self, branch="main"):
        if branch != "main":
            self.git("switch", "-c", branch, cwd=self.writer)
        file = self.writer / "forge.conf.default"
        with file.open("a") as handle:
            handle.write("\n# remote update\n")
        self.git("add", "forge.conf.default", cwd=self.writer)
        self.git("commit", "-m", "remote update", cwd=self.writer)
        self.git("push", "-u", "origin", branch, cwd=self.writer)

    def run_helper(self, mode, branch="main", **env):
        return subprocess.run(
            ["bash", str(self.checkout / "lib/self-update.sh"),
             mode, str(self.checkout), branch],
            cwd=self.checkout, env={**self.helper_env, **env},
            capture_output=True, text=True,
        )

    def run_cli(self, *args, **env):
        return subprocess.run(
            [str(self.checkout / "forge"), *args], cwd=self.checkout,
            env={**self.env, **env}, capture_output=True, text=True,
        )

    def test_default_main_fast_forward_and_preserves_local_configuration(self):
        original = self.git("rev-parse", "HEAD")
        (self.checkout / "forge.conf").write_text("UPDATE_HOST=false\n")
        self.push_update()
        check = self.run_helper("check")
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn("self_update=available branch=main", check.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), original)
        updated = self.run_cli("self-update")
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn("self_update=success branch=main", updated.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"),
                         self.git("rev-parse", "origin/main"))
        self.assertEqual((self.checkout / "forge.conf").read_text(),
                         "UPDATE_HOST=false\n")
        again = self.run_helper("check")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("self_update=up_to_date", again.stdout)

    def test_explicit_branch_changes_only_with_ancestry(self):
        initial = self.git("rev-parse", "HEAD")
        self.push_update("experimental")
        res = self.run_cli("self-update", "experimental")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.git("branch", "--show-current"), "experimental")
        self.assertEqual(self.git("rev-parse", "HEAD"),
                         self.git("rev-parse", "origin/experimental"))
        self.assertEqual(self.git("rev-parse", "main"), initial)

    def test_dirty_tracked_files_still_block(self):
        self.push_update()
        file = self.checkout / "forge.conf.default"
        file.write_text(file.read_text() + "\n# local edit\n")
        original = self.git("rev-parse", "HEAD")
        result = self.run_helper("update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changes to tracked files", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), original)

        self.git("checkout", "--", "forge.conf.default")
        staged = self.checkout / "new-staged-file"
        staged.write_text("must not silently commit or overwrite")
        self.git("add", "new-staged-file")
        result = self.run_helper("update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changes to tracked files", result.stderr)
        self.assertEqual(staged.read_text(), "must not silently commit or overwrite")
        self.assertEqual(self.git("rev-parse", "HEAD"), original)

    def test_untracked_and_ignored_local_files_survive_fast_forward(self):
        original = self.git("rev-parse", "HEAD")
        (self.checkout / "forge.conf").write_text("EMAIL_NOTIFICATIONS=true\n")
        (self.checkout / "forge.conf~").write_text("local joe backup\n")
        (self.checkout / "new-unknown-file").write_text("keep me")
        self.push_update()
        checked = self.run_helper("check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn("self_update=available", checked.stdout)
        updated = self.run_cli("self-update")
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), original)
        self.assertEqual(self.git("rev-parse", "HEAD"),
                         self.git("rev-parse", "origin/main"))
        self.assertEqual((self.checkout / "forge.conf").read_text(),
                         "EMAIL_NOTIFICATIONS=true\n")
        self.assertEqual((self.checkout / "forge.conf~").read_text(),
                         "local joe backup\n")
        self.assertEqual((self.checkout / "new-unknown-file").read_text(),
                         "keep me")

    def test_untracked_path_becoming_tracked_is_never_overwritten(self):
        # Git refuses this collision by default, and Forge checks before merge.
        local = self.checkout / "new-unknown-file"
        local.write_text("my local content\n")
        self.push_update()
        incoming = self.writer / "new-unknown-file"
        incoming.write_text("incoming tracked content\n")
        self.git("add", "new-unknown-file", cwd=self.writer)
        self.git("commit", "-m", "add incoming path", cwd=self.writer)
        self.git("push", "origin", "main", cwd=self.writer)
        previous = self.git("rev-parse", "HEAD")

        result = self.run_helper("update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("would overwrite local untracked or ignored file", result.stderr)
        self.assertIn("new-unknown-file", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), previous)
        self.assertEqual(local.read_text(), "my local content\n")

    def test_ignored_path_becoming_tracked_is_never_overwritten(self):
        # Git can silently overwrite ignored files during ff-only merges.
        # Protect local forge.conf even if a future commit starts tracking it.
        local = self.checkout / "forge.conf"
        local.write_text("my local configuration\n")
        self.push_update()
        incoming = self.writer / "forge.conf"
        incoming.write_text("upstream configuration\n")
        self.git("add", "-f", "forge.conf", cwd=self.writer)
        self.git("commit", "-m", "add ignored path upstream", cwd=self.writer)
        self.git("push", "origin", "main", cwd=self.writer)
        previous = self.git("rev-parse", "HEAD")

        result = self.run_helper("update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("would overwrite local untracked or ignored file", result.stderr)
        self.assertIn("forge.conf", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), previous)
        self.assertEqual(local.read_text(), "my local configuration\n")

    def test_divergence_blocks_without_switching_or_rewriting(self):
        self.push_update()
        with (self.checkout / "forge.conf.default").open("a") as handle:
            handle.write("\n# local commit\n")
        self.git("add", ".")
        self.git("commit", "-m", "local ahead")
        before = self.git("rev-parse", "HEAD")
        result = self.run_helper("update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("divergent", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)

    def test_unknown_source_and_bad_branch_are_rejected(self):
        self.git("remote", "set-url", "origin", "https://example.net/other")
        result = self.run_helper("update",
                                 FORGE_TEST_FAKE_URL="https://example.net/other")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not the approved", result.stderr)
        result = self.run_helper("update", "--bad")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid Git branch", result.stderr)

    def tag(self, name, revision="HEAD"):
        self.git("tag", "-a", name, revision, "-m", name, cwd=self.writer)
        self.git("push", "origin", "refs/tags/" + name, cwd=self.writer)

    def test_version_labels_and_exact_upgrade_downgrade(self):
        initial = self.git("rev-parse", "HEAD")
        self.assertEqual(self.run_cli("--version").stdout.strip(), "Forge " + initial[:7])
        self.tag("v1.0.0")
        self.push_update()
        middle = self.git("rev-parse", "HEAD", cwd=self.writer)
        self.push_update()
        latest = self.git("rev-parse", "HEAD", cwd=self.writer)
        self.tag("v1.1.0")
        (self.checkout / "forge.conf").write_text("UPDATE_HOST=false\n")
        res = self.run_cli("self-update", "v1.1.0")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Forge updated: v1.0.0 → v1.1.0", res.stdout)
        self.assertEqual(self.run_cli("--version").stdout.strip(), "Forge v1.1.0")
        self.assertEqual(self.git("branch", "--show-current"), "forge-revision")
        self.assertEqual(self.git("rev-parse", "main"), initial)

        res = self.run_cli("self-update", "v1.0.0")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Forge downgraded: v1.1.0 → v1.0.0", res.stdout)
        self.assertIn("direction=downgrade", res.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), initial)
        self.assertEqual(self.run_cli("--version").stdout.strip(), "Forge v1.0.0")

        res = self.run_cli("self-update", middle[:7])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Forge updated: " + initial[:7] + " → " + middle[:7], res.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), middle)
        self.assertEqual(self.run_cli("--version").stdout.strip(),
                         "Forge v1.0.0-1-g" + middle[:7])
        res = self.run_cli("self-update", initial)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("direction=downgrade", res.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), initial)

        res = self.run_cli("self-update")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertEqual(self.git("rev-parse", "HEAD"), latest)
        self.assertEqual((self.checkout / "forge.conf").read_text(), "UPDATE_HOST=false\n")

    def test_tag_selection_requires_remote_annotated_main_history(self):
        original = self.git("rev-parse", "HEAD")
        self.git("tag", "-a", "v1.0.0", "-m", "local only")
        res = self.run_cli("self-update", "v1.0.0")
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), original)
        self.git("tag", "v1.0.1", cwd=self.writer)
        self.git("push", "origin", "refs/tags/v1.0.1", cwd=self.writer)
        res = self.run_cli("self-update", "v1.0.1")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not an annotated tag", res.stderr)
        self.push_update("experimental")
        self.tag("v1.0.2")
        res = self.run_cli("self-update", "v1.0.2")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("outside the verified remote main history", res.stderr)
        foreign = self.git("rev-parse", "HEAD", cwd=self.writer)
        res = self.run_cli("self-update", foreign)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("outside the verified remote main history", res.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), original)

    def test_explicit_revision_preserves_local_history_and_reserved_branch(self):
        initial = self.git("rev-parse", "HEAD")
        self.tag("v1.0.0")
        self.git("branch", "forge-revision")
        res = self.run_cli("self-update", "v1.0.0")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not managed by Forge", res.stderr)
        self.git("branch", "-d", "forge-revision")
        self.push_update()
        (self.checkout / "local-file").write_text("unpublished")
        self.git("add", "local-file")
        self.git("commit", "-m", "local work")
        local = self.git("rev-parse", "HEAD")
        res = self.run_cli("self-update", initial)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("divergent", res.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), local)
        self.assertEqual((self.checkout / "local-file").read_text(), "unpublished")

    def test_downgrade_does_not_overwrite_newly_ignored_local_file(self):
        legacy = self.writer / "forge.conf"
        legacy.write_text("tracked in old revision\n")
        self.git("add", "-f", "forge.conf", cwd=self.writer)
        self.git("commit", "-m", "legacy tracked configuration", cwd=self.writer)
        self.tag("v1.0.0")
        self.git("rm", "forge.conf", cwd=self.writer)
        self.git("commit", "-m", "stop tracking configuration", cwd=self.writer)
        self.git("push", "origin", "main", cwd=self.writer)
        self.tag("v1.1.0")
        res = self.run_cli("self-update")
        self.assertEqual(res.returncode, 0, res.stderr)
        current = self.git("rev-parse", "HEAD")
        local = self.checkout / "forge.conf"
        local.write_text("UPDATE_HOST=false\n")
        res = self.run_cli("self-update", "v1.0.0")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("would overwrite local untracked or ignored file", res.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), current)
        self.assertEqual(local.read_text(), "UPDATE_HOST=false\n")

    def test_version_command_does_not_require_valid_local_config(self):
        (self.checkout / "forge.conf").write_text("INVALID_CONFIG=yes\n")
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Forge "))
        self.assertNotEqual(self.run_cli("--version", "extra").returncode, 0)

    def test_explicit_command_is_independent_of_invalid_forge_config(self):
        (self.checkout / "forge.conf").write_text("INVALID_CONFIG=yes\n")
        self.push_update()
        result = self.run_cli("self-update")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("self_update=success", result.stdout)

    def test_no_version_check_when_flag_disabled(self):
        result = self.run_cli("help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("self-update [BRANCH|VERSION|COMMIT]", result.stdout)

    def test_obsolete_nested_command_and_extra_args_are_rejected(self):
        old = self.run_cli("update", "self-update")
        self.assertNotEqual(old.returncode, 0)
        self.assertIn("usage: forge update all|scheduled", old.stderr)

        extra = self.run_cli("self-update", "main", "unexpected")
        self.assertNotEqual(extra.returncode, 0)
        self.assertIn("usage: forge self-update [BRANCH|VERSION|COMMIT]", extra.stderr)

    def test_accept_default_prompt_reexecutes_under_same_lock(self):
        self.push_update()
        # No local override: the default must prompt on interactive manual runs.
        master, slave = pty.openpty()

        def controlling_tty():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [str(self.checkout / "forge"), "host", "update"],
            cwd=self.checkout, env=self.env, stdin=slave,
            stdout=slave, stderr=slave, preexec_fn=controlling_tty,
        )
        os.close(slave)
        output = b""
        try:
            for _ in range(100):
                import select
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        output += os.read(master, 32768)
                    except OSError:
                        break
                    if b"Update Forge first?" in output:
                        os.write(master, b"y\n")
                        break
            proc.wait(timeout=15)
            output += self.read_remaining(master)
            self.assertIn(b"self_update=success", output)
            self.assertIn(b"restarting the requested command", output)
            self.assertNotIn(b"another Forge execution is already running", output)
            # No fake host updater installed: the second command fails before
            # mutation, proving re-exec reached normal CLI dispatch.
            self.assertIn(b"run logging helpers are unavailable", output)
            self.assertEqual(self.git("rev-parse", "HEAD"),
                             self.git("rev-parse", "origin/main"))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            os.close(master)

    def test_prompt_can_cancel_system_update_before_any_mutation(self):
        self.push_update()
        (self.checkout / "forge.conf").write_text(
            "CHECK_FORGE_UPDATES_BEFORE_UPDATE=true\n"
        )
        master, slave = pty.openpty()

        def controlling_tty():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [str(self.checkout / "forge"), "host", "update"],
            cwd=self.checkout, env=self.env, stdin=slave,
            stdout=slave, stderr=slave, preexec_fn=controlling_tty,
        )
        os.close(slave)
        output = b""
        try:
            # Send cancellation only once prompt appears.
            for _ in range(100):
                try:
                    import select
                    ready, _, _ = select.select([master], [], [], 0.1)
                    if ready:
                        data = os.read(master, 32768)
                        output += data
                        if b"Update Forge first?" in output:
                            os.write(master, b"c\n")
                            break
                except OSError:
                    break
            proc.wait(timeout=15)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"System update cancelled", output +
                          self.read_remaining(master))
            self.assertEqual(self.git("rev-parse", "HEAD"),
                             self.git("rev-parse", "main"))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            os.close(master)

    @staticmethod
    def read_remaining(master):
        import select
        chunks = []
        while select.select([master], [], [], 0)[0]:
            try:
                chunks.append(os.read(master, 8192))
            except OSError:
                break
        return b"".join(chunks)


if __name__ == "__main__":
    unittest.main()
