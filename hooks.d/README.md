# Forge LXC hooks

The default directory is `/opt/proxmox-forge/hooks.d`. Set `HOOKS_DIR` to another absolute path if needed. `RUN_UPDATE_HOOKS=false` disables all three update phases, but not read-only version detection.

```text
hooks.d/
  <VMID>/
    pre-update/
    update/
    post-update/
```

- **pre-update**: run when the custom update policy selects the hooks, before built-in package/application updates.
- **update**: run when the custom update policy selects the hooks, after built-in updates even if neither built-in stage was needed. Use for application updates not provided by Community Scripts.
- **post-update**: run after the update phase only if the built-in stages made a verified installed package or application-version change. A successful no-op or changes made by hooks themselves do not qualify. If no change can be confirmed and the evidence is incomplete, the workflow fails and follows the configured recovery policy rather than silently skipping a required hook.

All hooks run inside the guest using Bash, only regular files ending in `.sh` (including hidden names, excluding symlinks), in lexical order within each phase. Discovery and guest execution use the shared internal script helper. The guest's original running/stopped state, target selection, resource authorization and recovery rules are preserved. Any planned pre-update or update hook requires the same-run backup; a post-update hook alone does not justify a backup. Hook failure stops later stages and invokes the existing recovery policy.

## Custom application version detection

For an application maintained outside Community Scripts, or when the
administrator wants to define its own version detection, optionally add:

```text
hooks.d/
  <VMID>/
    detection/
      installed.sh
      available.sh
    update/
      01-application.sh
```

The two fixed detector filenames are independent of update-hook phases.
Either regular, non-symlink detector selects the local application identity
instead of the Community Scripts launcher, independently of update settings.
A missing or failing counterpart remains unknown; Forge must not mistake
a base OS launcher's version for the custom application's version.
Editor backups and other filenames are ignored. These files are local,
Git-ignored and included in the existing hooks backup/restore coverage.

Detectors run as Bash **inside the guest**, with a 30-second guest timeout
and a 35-second host timeout (with a short forced-termination grace).
They require Bash and `timeout` in the guest. They are read-only probes,
not update scripts: do not install packages, fetch Git objects, build or
restart services, change files or invoke an updater. Read-only behavior is
a contract the administrator must enforce; arbitrary Bash cannot be
sandboxed by Forge. Do not write credentials or diagnostics to stdout.
Only a single version token matching `v?[0-9][A-Za-z0-9._+~:-]{0,127}`
(with an optional final newline) is accepted as evidence.

| Detector | Arguments | stdout and exit status |
| --- | --- | --- |
| `installed.sh` | None | A verified installed version and exit 0. Failure, missing or malformed evidence is unknown. |
| `available.sh` | Installed version, or `-` when unknown | A distinct compatible candidate and exit 0 for pending updates; the matching installed version and exit 1 for confirmed current; exit 2 for unknown. Other failures, timeouts, empty or contradictory responses are unknown. |

The available detector determines ordering and compatibility for its
application; Forge does not assume that a different remote version is
necessarily an upgrade. It may independently confirm a candidate when
the installed detector is unavailable, but cannot establish equality
without verified installed evidence. Exit 1 alone is not evidence that
the application is current.

`forge check` reports confirmed custom application updates even when the
built-in Community Scripts application stage is disabled. Preflight
retains the installed observation where possible, and final results
read `installed.sh` again from the persisted guest, including after
rollback. No Community Scripts changelog link is inferred for a custom app.

### Custom update eligibility

Discovery does not run update hooks or authorize installation. The preflight
uses the same version evidence as `forge check` to decide whether to run
the pre-update and update phases, independently of package and OS updates:

| Version evidence | `RUN_UPDATE_HOOKS=true` |
| --- | --- |
| Verified installed and distinct compatible candidate | Run |
| Verified installed and matching available version | Skip |
| Missing detector, unknown or invalid installed/available evidence | Run only if `RUN_UPDATE_HOOKS_IF_VERSION_UNDETERMINED=true` |

Both settings default to true. A generic Community Scripts observation cannot
prove that unrelated custom hooks are current. If custom update hooks have no
local detector pair, their availability is indeterminate. The master switch
disables all three update phases even when a candidate is available; local
detectors still run and report the versions. A detector-only override with no
custom update hooks remains application evidence for the built-in updater.

A confirmed current custom application does not force the update transaction
or run its pre-update/update hooks merely because package updates are pending.
The decision is retained in the locked resource plan. The post-update phase
remains independent: when the master switch is enabled, it runs only after a
verified built-in change, as described above. All executed hooks retain the
existing backup, failure and recovery protections.

## Migration

Target-specific scripts are ignored by Git. Move existing files from `scripts.d/<VMID>/` to the appropriate phase under `hooks.d/<VMID>/`; inspect their purpose rather than blindly moving them all to the same phase. Rename any explicit `RUN_HOOKS` override to `RUN_UPDATE_HOOKS`; replace older `RUN_CUSTOM_SCRIPTS` / `CUSTOM_SCRIPTS_DIR` overrides with `RUN_UPDATE_HOOKS` / `HOOKS_DIR`. Existing defaults need no override. The old layout is not executed. Forge blocks affected selected targets with unmigrated legacy scripts when hooks are enabled. The host backup/restore retains the legacy path and new hook directory. A non-default `HOOKS_DIR` should be added to `HOST_BACKUP_EXTRA_PATHS`.
