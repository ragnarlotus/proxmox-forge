# LXC update workflow

## Internal structure

- `targets/`: local inventory, canonical target records, exact selection and exclusions.
- `checks/`: environment, guest state, inspection, requirements, readiness and health checks.
- `scripts/`: shared script discovery/execution, update hooks and functional health scripts.
- `resources/`: resource planning, decisions and adjustments.
- [`os/`](os/README.md): major-release discovery, compatibility, authorization and protected migration.
- `update/`: internal stages of a protected LXC update.
- `update.sh` and `recover.sh`: update and recovery coordinators.


The CLI first freezes the selected scope and checks backup/recovery conflicts. The resource planner checks update availability before requesting resource authorization; temporarily started guests return to their initial stopped state before consent. The plan is validated under the global lock before dispatch. For bulk runs, the coordinator also checks running guests' actual free space and available memory before updating the host or any guest. See [resource management](resources/README.md) and [bulk execution](../workflows/README.md).

The protected transaction for one eligible LXC is:

```text
validate configuration and resolve exact target/current state
→ if stopped, start temporarily
→ if Forge started it, wait for pct exec readiness (bounded to 30 seconds)
→ read-only requirements and mutation-stage planning
→ same-run vzdump recovery backup when mutation is planned
→ apply any authorized permanent resource increases
→ optional temporary update CPU/RAM limits
→ pre-update hooks
→ authorized OS release upgrade, or ordinary APT package update
→ held-package inspection when applicable
→ application update
→ update hooks
→ post-update hooks (only on verified built-in changes)
→ restore temporary CPU/RAM limits to the pre-temporary configuration
  (including any authorized permanent increases)
→ generic health check, then optional functional checks (if enabled and mutation planned)
→ pct fstrim (if mutation planned; failure is a warning)
→ inspect /run/reboot-required inside the running LXC
→ verify final installed OS after an authorized migration
→ observe final installed package/application state while still running
→ if originally stopped, stop again
→ publish the target outcome
```

Identity collection and policy classification share `lib/lxc/targets/target-records.sh`. Bulk planning takes one initial inventory (hostname, VMID, state and template); exact name/VMID resolution and automatic selection reuse those records. Single explicit targets read only their own live state (name lookup scans configuration names). The resource planner consumes the locked records and still verifies state before guest inspection. Bulk execution uses a fresh inventory, or the persistent worker's already revalidated inventory, for scope comparison and final results. Each actual LXC update still resolves the target live before mutation. No persistent inventory cache is created.

`UPDATE_STOPPED_LXC` and `EXCLUDE` apply to automatic and scheduled target discovery for `forge lxc list-targets`, `forge lxc update all` and `forge update all` (scheduled updates additionally require positive authorization). `EXCLUDE` accepts comma-separated, case-sensitive exact VMIDs or hostnames and filters before preflights and mutation. Explicit `forge lxc update TARGET [TARGET...]` ignores these automatic-scope settings. Two or more targets are updated sequentially in argument order with one combined result; all identities are resolved and backup recovery policies are checked before the first mutation. The default `UPDATE_STOPPED_LXC=false` excludes stopped LXCs from automatic selection. A selected stopped LXC retains the existing temporary-start and original-state restoration behavior; its root/memory checks run after startup rather than through `pct exec` while stopped.

`lib/backup/lxc/conflicts.sh` checks Proxmox backup-job policy and snapshot compatibility for the selected LXCs before mutation. Bulk updates check every selected running LXC before the host update; `forge validate-config` checks the automatic LXC scope. Stopped LXCs are included automatically only when `UPDATE_STOPPED_LXC=true`, or when explicitly selected by the CLI. Conflicts stop the operation before protected update mutations; a selected stopped guest may subsequently be started temporarily for read-only inspection when protection checks pass.

Forge does not use the LXC snapshot-capability API or create persistent `Update_*` snapshots. Recovery uses the exact same-run `vzdump` archive and guards against pre-existing snapshots that a forced restore could destroy. External bind-mounted data is outside the managed backup/rollback boundary. See [LXC recovery policy](../backup/README.md#lxc-recovery-policy).

F094 reports `reboot_required=yes|no|unknown` after successful updates by checking the Debian `/run/reboot-required` marker inside the guest before restoring its original stopped state. Forge never restarts a guest automatically. The guest shares the Proxmox host kernel, so restarting a container cannot activate a new host kernel. A missing marker is not proof that no restart could ever be useful. Failed detection is a nonfatal warning.

LXC requirements checks always run before backup creation or mutation. A failure stops the LXC update.

When any mutating LXC stage is enabled, `CREATE_BACKUP_BEFORE_LXC_UPDATE=true` is mandatory. Forge creates a same-run `vzdump` recovery archive and uses `pct restore --force` for eligible failures only when `ROLLBACK_ON_FAILURE=true` and no existing persistent snapshots would be destroyed. The restore helper rechecks this safety condition before restoration. Forge never deletes old snapshots or calls `pct rollback`. Backup storage/mode/compression/retention follow the applicable Proxmox job; see [Backup and recovery](../backup/README.md).

## Explicitly held APT packages (F022)

After the LXC APT update stage, Forge queries `apt-mark showhold` inside the guest, checks installed versus APT candidate versions with `apt-cache policy` and `dpkg --compare-versions`, and warns **only** when a held package has a newer candidate. Successful `apt-get update` refreshes the candidate data. If the APT stage fails, results are diagnostic context (the package lists might be stale); Forge retains the original update failure and rollback policy. If package updates are disabled but an application updater is enabled, Forge checks against the current cached APT lists before the application stage. No additional hold check runs when neither package nor application updates are enabled.

This also works for selected stopped LXCs during their temporary running state. It never removes holds or modifies update selection. The existence of a held package with a pending upgrade **does not establish that it caused a Community Scripts application updater failure**; the updater's own output remains authoritative. Holds without newer candidates are silent. This does not identify all packages kept back by dependency resolution.

## Package-manager update strategies

Forge currently supports APT-based LXCs only.

| Package manager | Update sequence |
| --- | --- |
| APT | `apt-get update` → `apt-get dist-upgrade` → `apt-get autoremove` |

APT runs non-interactively and preserves existing local configuration files when package defaults differ. Host and LXC updates share the guarded `lib/apt/update.sh` entry point and APT command policy in `lib/apt/commands.sh`; availability probes use the same target-specific upgrade operation, with independent strict refresh and simulation settings. If preflight completed a strict APT index refresh, Forge can reuse it for its own package update stage. A per-target fingerprint of the effective APT configuration, standard configuration/keyring file contents and index-file identity, size and nanosecond modification/change timestamps is retained in the locked run plan (including persistent handoff). Configuration must match across the initial refresh, and the complete fingerprint must match immediately before the built-in upgrade. No index copies or persistent cache are created. Missing evidence, unsupported layout, unreadable metadata, a changed index/configuration or a pre-update hook causes the regular refresh instead. This optimization applies to LXC APT stages, not host updates or calls made by official application updaters. It does not provide locking against independent external package managers.

A non-APT LXC is rejected by requirements before the update begins.

## Community Scripts application update

For a running LXC, Forge detects an executable `/usr/bin/update`. When present and application updates are enabled, it runs:

```text
env PHS_SILENT=1 /usr/bin/update
```

through `pct exec` with standard input detached.

A non-zero application-updater exit code is authoritative: the target fails and same-run recovery is attempted when enabled and available.


### Community Scripts resource discovery

The internal `lib/applications/resources.sh VMID` helper identifies the official
Community Scripts application from its installed `/usr/bin/update` launcher.
It fetches the current official application script and resolves its declared
CPU, RAM and disk defaults in the target running LXC, using the guest OS from
`/etc/os-release`. It evaluates only the declarations between the top-level
`APP=` and `header_info` statements, not the remote bootstrap or the
update/install functions. Unsupported layouts, fetch failures and invalid or
incomplete resource values return an error rather than guessing. Only the
canonical Community Scripts repository is used; no application code is
evaluated on the Proxmox host. The evaluated declarations have the same
upstream-code trust requirement as Community Scripts updates.
The read-only Python parser `lib/applications/metadata.py` extracts
launcher identity, repository comments and resource declaration boundaries.
Bash retains guest inspection, definition fetching/caching and the existing
guest-only evaluation of the extracted declarations.

On success the helper returns three validated lines: `APP_DEFAULT_CPU`
(vCPU), `APP_DEFAULT_RAM` (MiB) and `APP_DEFAULT_DISK` (GiB). These are
published application defaults, not independently measured runtime/compilation
requirements or the required free disk space. The helper does not start
guests, change Proxmox resource limits, or invoke the updater.

The resource planner consumes this discovery result before dispatch, after the update-availability gate. It compares published defaults with current configured limits and records ready, approved or skip decisions. The discovery helper itself does not apply resource changes.

## Hooks

When `RUN_HOOKS=true`, Forge discovers local regular `.sh` files under `HOOKS_DIR/<VMID>/<phase>/` before backup planning. The phases are `pre-update`, `update`, and `post-update`. Files are executed in lexical order inside the guest via Bash, after the protected same-run backup and permanent/temporary resource setup.

Pre-update and update hooks run even if both built-in update stages are disabled. Post-update hooks run after update hooks only when package state or an application version actually changed during the built-in stages. Changes caused by hooks themselves do not trigger post-update hooks. Unverifiable built-in changes without any confirmed change fail the target when a post-update hook is configured, invoking the existing recovery policy instead of silently omitting a potentially required hook.

A failed hook stops later stages and follows the existing recovery policy. Pre-update or update hooks justify a backup independently; post-update hooks alone do not. Target-specific files are not tracked in Git. See [the hooks guide](../../hooks.d/README.md).

Optional [local application detectors](../../hooks.d/README.md#custom-application-version-detection)
are read-only and separate from these phases. They report the custom
application's versions in check/preflight and final results without
altering update-hook eligibility, backup or rollback policy.


## Health check

The current generic post-update LXC health check verifies that:

- the LXC is still in `running` state;
- `pct exec` succeeds;
- when systemd is active inside the LXC, there are no failed systemd service units.

A mandatory health failure is an update failure and can trigger rollback when configured. After rollback and guest restart, Forge waits up to 30 seconds for `pct exec` readiness and reuses the same `checks/health.sh` check before declaring recovery successful. Update startup, resource planning and recovery share the polling helper in `checks/readiness.sh` (two-second probes, one-second retry intervals); each workflow retains its own logging and failure handling. A failed recovery check is reported separately; the original update failure remains authoritative.

## Functional health checks (F101)

Forge always performs its existing generic checks first. When `HEALTH_CHECK=true` (default), it then runs ordinary regular `.sh` files from `HEALTH_SCRIPTS_DIR/<VMID>/` inside that LXC in lexicographical order, using `pct exec VMID -- bash -s --` with each script streamed from the host. The directory defaults to `/opt/proxmox-forge/health.d` and is optional per VMID; with no checks, the existing generic behavior is preserved. `HEALTH_CHECK=false` skips the post-update health stage entirely.

The first nonzero exit code or unreadable check fails the `health` stage and participates in the existing same-run rollback policy. Checks are rerun through the same `checks/health.sh` during post-rollback verification; a failed recovery check cannot convert the failed update into success. For an updated stopped LXC, checks run while the guest is temporarily started. This feature does not restart containers automatically.

Scripts should **only inspect application functionality**, never mutate files, databases, processes, or services. Forge cannot enforce that policy on arbitrary shell code. Tests should be repeatable, bounded (for HTTP requests, use a timeout) and reliably return nonzero when the check fails. See [health.d](../../health.d/README.md).

## Post-update filesystem trim

After an otherwise successful LXC mutation and health check, Forge runs:

```text
pct fstrim <VMID>
```

This is storage maintenance, not backup pruning. It returns filesystem blocks that are no longer in use to the underlying storage where supported.

A `fstrim` failure is logged and reported as a **warning**. Forge deliberately does not restore an otherwise healthy guest merely because trim failed.

## Result observations

Single LXC updates emit their own result record; nested updates hand observations to the bulk coordinator. See [APT observations](../results/README.md#apt-observations-f221), [application observations](../results/README.md#application-observations-f222), [changelog metadata](../applications/README.md#changelog-metadata) and [diagnostic details](../results/README.md#diagnostic-details-f224). The final guest state is measured before restoring an initially stopped guest to stopped.

### Resource requirement comparison

See [internal requirement comparison](resources/README.md#internal-requirement-comparison).

### Resource authorization planning

See [planning and authorization](resources/README.md#planning-and-authorization) and [internal authorization planning](resources/README.md#internal-authorization-planning).

### Permanent resource application

See [protected application and recovery](resources/README.md#protected-application-and-recovery) for transaction ordering and [internal permanent resource application](resources/README.md#internal-permanent-resource-application) for the internal interface.

Compact manual updates keep the resource authorization transcript and coordinator preflight in one display; the progress bar follows the completed checks. A persistent worker runs in its own tmux terminal and revalidates the handed-off authorization without prompting again.

### Pending update gate

Before resource authorization, Forge checks each eligible running (or temporarily started) LXC for pending changes according to the two `UPDATE_LXC_IF_*_UPDATE` settings. APT indices are refreshed with strict error handling, then dist-upgrade and autoremove are simulated. No packages are installed in preflight. Application availability reads the official updater identity and explicit GitHub release checks without running downloaded shell code. Literal tag-prefix guards use the first 100 GitHub releases, excluding drafts/prereleases and applying numeric dotted version ordering for the supported tags; unfamiliar version formats remain indeterminate. Reviewed Debian and Audiobookshelf update bodies reuse the APT result; Plex additionally checks repository migrations and legacy updater cleanup. WireGuard checks the Debian updater and, if installed, the reviewed local WGDashboard update method against the current GitHub release tag commit without modifying its checkout. Pi-hole refreshes its version metadata using the installed updatechecker and compares all three stable components; it never runs the potentially mutating `pihole -up --check-only` before backup. Unknown or modified updater bodies, unsupported/dynamic checks, missing markers, API failures and other unknowns retain the protected workflow. An application-only condition refreshes package metadata for package-managed methods and uses a targeted simulation when the general probe reports pending changes; a generic OS updater with no separately identifiable application remains indeterminate in that case. A pending deployment marker requires an update. Only confirmed absence of changes in all enabled categories (and no enabled pre-update/update hook) yields `SKIPPED: no updates available`. Such a target does not reach resource authorization, backup or hooks. Both conditions false disables this gate. Existing safety and stopped-container restoration are preserved.

See [shared inspection and definition cache](../applications/README.md#shared-inspection-and-definition-cache) and [application observations](../results/README.md#application-observations-f222) for reuse of launcher identity, cached definitions and installed versions.

### LXC transaction composition

The guarded `lib/lxc/update.sh` coordinator loads five internal Bash libraries under `lib/lxc/update/`: `lifecycle.sh` (live identity, startup/readiness and original-state restoration), `protection.sh` (authorization, same-run backup, resources, recovery and cleanup), `stages.sh` (requirements, planned mutations, built-in updates and conditional hooks), `postflight.sh` (health, trim and reboot observations), and `outcome.sh` (target log and final result publication). The coordinator retains the explicit stage order and owns shared transaction state and traps. These libraries are sourced, not executable entry points. The built-in application updater and trim helpers remain guarded stage executables in `update/`; hooks are in `scripts/`, generic checks in `checks/`, and APT operations in `../apt/`. Recovery delegates to `../backup/lxc/` and reuses readiness and health checks. See [internal architecture](../README.md) and [resource management](resources/README.md).
