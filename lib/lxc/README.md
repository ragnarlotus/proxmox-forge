# LXC update workflow

## Internal structure

- `targets/`: local inventory, canonical target records, exact selection and exclusions.
- `checks/`: environment, guest state, inspection, requirements, readiness and health checks.
- `scripts/`: shared script discovery/execution, update hooks and functional health scripts.
- `resources/`: resource planning, decisions and adjustments.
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
→ APT package update
→ held-package inspection when applicable
→ application update
→ update hooks
→ post-update hooks (only on verified built-in changes)
→ restore temporary CPU/RAM limits to the pre-temporary configuration
  (including any authorized permanent increases)
→ generic health check, then optional functional checks (if enabled and mutation planned)
→ pct fstrim (if mutation planned; failure is a warning)
→ inspect /run/reboot-required inside the running LXC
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

F220: completed individual LXC runs emit one structured `result_target` record with target and authoritative result. Bulk updates suppress nested guest records; the coordinator emits the consolidated records instead.

F221: pre/post read-only dpkg comparison adds `apt_upgraded=N|-` to the final result. If rollback restores the previous packages, the count becomes `0`. The final guest snapshot precedes returning an updated stopped LXC to its original stopped state. Application/hook APT upgrades are included where measurable. The run-wide baseline is captured after backup and resource preparation, immediately before the first package-affecting stage. Its sorted snapshot also serves as the before-state for conditional post-update hooks when no pre-update hook runs. A successful post-built-in snapshot can serve as the final result observation if no update/post-update hook or potentially mutating functional health script intervenes. Forge conservatively obtains a fresh final snapshot when the target has a functional health directory, a subsequent hook executes, an observation fails, or the update fails (including rollback). This shares measurements within the guarded workflow, not a persistent package cache, and does not exclude independent external package managers.

F222: a read-only version probe detects Community Scripts identity from the installed `/usr/bin/update` launcher (without executing it). It first uses supported installed-package/binary probes; for other slugs it reads the standard `/root/.<slug>` installed-release marker used by Community Scripts' `check_for_gh_release`, when present and valid. If neither source exists, a successful updater can provide a version delta only when its captured `application_update` stage explicitly confirms old/new and the exact deployed version (such as Trek). Failed updates/rollback never infer versions from logs; only the final guest state is probed. The final `result_target` contains `app_before` and `app_after` (`-` if unknown). No new network requests or update executions are made.

F223: `app_repository` on the final LXC `result_target` record is obtained from the official Community Scripts definition metadata (`GitHub:` preferred, otherwise `Source:`), or `-` when unavailable. The final Changelog column is shown only for a successful, verified application version change; otherwise it is empty. The URL can be a publisher website rather than a source-code repository. See [application metadata](../applications/README.md) for the shared definition cache and link policy.

F224: each individual LXC emits a human-actionable, percent-escaped `result_detail` alongside `failed_stage` and `recovery` in its final authoritative `result_target`. The detail preserves the primary stage and exit code, optionally an explicit sanitized error from that same stage, secondary recovery outcome and actual nonfatal warnings. When nested in bulk, it is transferred through a private temporary file and printed only by the bulk coordinator. It does not alter update, rollback or exit semantics.

### Resource requirement comparison

`resources/requirements.sh VMID` compares official Community Scripts defaults with current `pct config --current 1` CPU, RAM and rootfs capacity (not free space or additional mount points). It returns one validated `resources=sufficient|insufficient` record on success, exit 2 for an inspected non-Community Scripts updater and exit 1 on detection/configuration errors. It is read-only and internal; the update CLI consumes its results before dispatch. The guest must be running for discovery.

### Resource authorization planning

`resources/plan.sh manual|unattended VMID [VMID...]` accepts only canonical selected VMIDs after backup/recovery conflict checks. It validates the entire target set first. Originally stopped guests are started individually, inspected and returned to stopped state before consent is requested; a restoration failure aborts the plan. The read-only Python renderer `lib/ui/resource-table.py` displays only the deficient columns selected by Bash, using the existing language catalogue and exact resource units. Manual terminal sessions ask once per deficient guest, defaulting to refusal; unattended and noninteractive runs never authorize permanent increases. It emits a machine-readable ready/approved/skip decision with current and required limits where available. Only approved records contain nonzero increase values. No resource limits or application updates are changed here. The caller must discard the entire output on a nonzero planning exit and consume the complete frozen decisions before any updates; the CLI stores the validated plan in the locked run state and checks it again before dispatch.

### Permanent resource application

`resources/permanent.sh VMID REQUIRED_CORES REQUIRED_RAM_MB REQUIRED_DISK_GIB APPROVED_CORES APPROVED_RAM_MB APPROVED_DISK_GIB MIN_HOST_FREE_MB` applies only explicit approved minimums (zero means no authorized increase). It uses the shared `resources/configuration.sh` reader, rechecks all configured resources, blocks new unauthorized deficits, and validates host CPUs, available RAM and backing storage capacity before changing any resource. It uses absolute rootfs growth, never shrinks storage or lowers CPU/RAM, and verifies the resulting configuration. It must only be called inside a recovery-checked run with an applicable authorization record. Preflight failures exit 1 without mutation; possible partial mutations exit 3. The update workflow applies approved changes only after its same-run backup, before temporary floors. Following a successful rollback of a later update failure it reapplies completed authorized increases; failure to reapply is reported as a recovery failure. Temporary resources restore to the newly applied permanent configuration. Both resource adjustment helpers share explicit CPU/RAM configuration reading in `resources/configuration.sh` and host CPU/RAM capacity checks in `resources/capacity.sh`. Temporary adjustments still require explicit original limits for any requested dimension; only requirements/permanent inspection resolves implicit defaults and validates rootfs capacity. Ambiguous or invalid explicit limits block changes. Refused or unreadable requirements skip the entire guest update and appear in the existing final results.

Compact manual updates keep the resource authorization transcript and coordinator preflight in one display; the progress bar follows the completed checks. A persistent worker runs in its own tmux terminal and revalidates the handed-off authorization without prompting again.

### Pending update gate

Before resource authorization, Forge checks each eligible running (or temporarily started) LXC for pending changes according to the two `UPDATE_LXC_IF_*_UPDATE` settings. APT indices are refreshed with strict error handling, then dist-upgrade and autoremove are simulated. No packages are installed in preflight. Application availability reads the official updater identity and explicit GitHub release checks without running downloaded shell code. Literal tag-prefix guards use the first 100 GitHub releases, excluding drafts/prereleases and applying numeric dotted version ordering for the supported tags; unfamiliar version formats remain indeterminate. Reviewed Debian and Audiobookshelf update bodies reuse the APT result; Plex additionally checks repository migrations and legacy updater cleanup. WireGuard checks the Debian updater and, if installed, the reviewed local WGDashboard update method against the current GitHub release tag commit without modifying its checkout. Pi-hole refreshes its version metadata using the installed updatechecker and compares all three stable components; it never runs the potentially mutating `pihole -up --check-only` before backup. Unknown or modified updater bodies, unsupported/dynamic checks, missing markers, API failures and other unknowns retain the protected workflow. An application-only condition refreshes package metadata for package-managed methods and uses a targeted simulation when the general probe reports pending changes; a generic OS updater with no separately identifiable application remains indeterminate in that case. A pending deployment marker requires an update. Only confirmed absence of changes in all enabled categories (and no enabled pre-update/update hook) yields `SKIPPED: no updates available`. Such a target does not reach resource authorization, backup or hooks. Both conditions false disables this gate. Existing safety and stopped-container restoration are preserved.

One read-only inspection of the installed launcher supplies both application availability and Community Scripts resource discovery within preflight. The bounded record distinguishes absence, unreadable or malformed official launchers, unrelated launchers, executability and additional updaters. Resource detection still checks readable non-executable official launchers; additional updaters keep availability indeterminate. The identified application (even if its version is unknown) is carried in the locked plan for result collection. An unrelated executable launcher is recorded as such; it is not parsed a second time. No public command or persistent cache is introduced.

The three official-definition consumers (availability, resource defaults and changelog metadata) share one canonical download per candidate name within the same Forge execution. The CLI owns a private temporary directory under `/run/proxmox-forge/<run_id>/community-scripts/` (directories 0700, files 0600). Successful downloads and negative results are reused; only HTTP 404 permits the existing rename fallback. A network failure remains indeterminate for availability and blocks unknown resource requirements, rather than silently retrying with a different script. GitHub release API requests remain separate. Only the application header may be evaluated, inside its guest, for resource discovery as before; the full cached definition is never sourced or executed by Forge. The official updater continues to retrieve its own script independently.

Verified installed application versions obtained during availability inspection travel with the per-VMID resource plan, including the single-use persistent worker handoff. The release marker, refreshed Pi-hole Core version or installed Plex package version is reused when it is the applicable installed-version source; other supported applications use the existing version adapters, with package/binary observations preferred over release markers. A package-only no-op also collects the installed version without enabling the application availability condition. A target skipped because no updates are available shows that observed version once and has no changelog or measured package count. Missing or unverifiable versions remain unknown. No guest is started just to obtain a version for an excluded or otherwise unselected target.

### LXC transaction composition

The guarded `lib/lxc/update.sh` coordinator loads five internal Bash libraries under `lib/lxc/update/`: `lifecycle.sh` (live identity, startup/readiness and original-state restoration), `protection.sh` (authorization, same-run backup, resources, recovery and cleanup), `stages.sh` (requirements, planned mutations, built-in updates and conditional hooks), `postflight.sh` (health, trim and reboot observations), and `outcome.sh` (target log and final result publication). The coordinator retains the explicit stage order and owns shared transaction state and traps. These libraries are sourced, not executable entry points. The built-in application updater and trim helpers remain guarded stage executables in `update/`; hooks are in `scripts/`, generic checks in `checks/`, and APT operations in `../apt/`. Recovery delegates to `../backup/lxc/` and reuses readiness and health checks. See [internal architecture](../README.md) and [resource management](resources/README.md).
