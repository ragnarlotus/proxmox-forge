# Forge CLI


```text
forge validate-config
forge show-config
forge status [--json]
forge history [RUN_ID] [--json]
forge host update
forge host check [--notify]
forge lxc check TARGET [TARGET...] [--notify]
forge lxc check all [--notify]
forge check all [--notify]
forge lxc list-targets
forge lxc update TARGET [TARGET...]
forge lxc update all
forge update all
forge update scheduled
forge self-update [BRANCH|VERSION|COMMIT]
forge --version
forge back
forge help
```

`forge -h` and `forge --help` are aliases for `forge help`. Every command first verifies the tracked defaults against the installed Git commit. System-update, advisory-check and configuration/history commands load validated merged configuration; help, version reporting and explicit self-update remain available independently of invalid local overrides. See [Configuration](../config/README.md).

`TARGET` may be either:

- an exact numeric Proxmox VMID; or
- an exact LXC hostname.

Partial, prefix and fuzzy matching are deliberately forbidden. An unknown target fails, and an ambiguous exact hostname also fails.

## `forge validate-config`

Loads `forge.conf.default`, then optional local `forge.conf`, validates the merged result, and checks backup-policy and persistent-snapshot compatibility for eligible LXCs selected under `UPDATE_STOPPED_LXC` and `EXCLUDE`. It reports all detected conflicts and performs no updates. LXC recovery uses same-run `vzdump` backups; existing persistent snapshots that would make a forced restore unsafe block eligible updates.

## `forge show-config`

Loads and validates `forge.conf.default` and optional `forge.conf`, printing the effective values in stable key order. The end of each line indicates `source=default` or `source=override` (even when an override matches the default). Values use Bash-safe quoting and sensitive-looking keys are redacted. This read-only command does not query LXC state or run the snapshot/backup recovery-policy preflight.

## Notification policies (F237)

`EMAIL_NOTIFICATIONS=false` by default disables all mail. With mail enabled,
`NOTIFY_MANUAL=errors` (default) sends one final root-mail notification only
for `FAILED` or `PARTIAL` manual host/LXC/bulk updates, while
`NOTIFY_SCHEDULED=all` (default) sends a final mail for every completed
authorized `forge update scheduled`, including `SUCCESS`. Either policy can
be set independently to `none`, `errors` or `all`. Subjects identify
`[MANUAL]` or `[SCHEDULED]` and include the global result. Mail is sent
through existing Proxmox system-mail routing, using the same F225 final
records, never individual per-target messages or Forge-managed SMTP.
`NOTIFY_ONLY_ERRORS` has been replaced and is no longer a valid config key. See [notification delivery](../workflows/README.md#email-notifications-f153f237) for routing and failure handling.

## `forge status` and `forge history`

Read-only access to existing general run logs under `LOG_DIR/<PVE_FQDN>/runs/`. `forge status` displays the newest retained run; `forge history` lists retained runs newest first; `forge history RUN_ID` displays one run. Append `--json` for machine-readable output.

Only authoritative `result_target`, `result_global`, `run_start`/`run_end`, `target_update_start`/`target_update_end`, `stage_start`/`stage_end`, `recovery_artifact`/`backup_artifact` and `reboot_status` records are used. Results, actual APT upgrade counts, application versions, failed stage/recovery, reboot indicator and exact backup reference are reported only when present. Missing or interrupted run data are unknown/incomplete; a backup reference is **not** proof of archive integrity. `LOG_KEEP` (8 by default) limits history. Queries do not inspect/update packages, contact guests or create logs. The global CLI lock still applies to these queries; F131's persistent sessions do not allow concurrent Forge runs. See [history and JSON](../results/README.md#history-and-json) for response fields, incomplete runs and retained stage identifiers.

## Elapsed time reporting (F146)

Each completed update prints the total measured execution duration in a human-readable format (for example, `33 m 16 s` or `1 h 2 m 3 s`).
The run log records `duration_seconds` on `run_end`. Existing `stage_end`
and `target_update_end` records already contain measured stage and host/LXC
durations; these are now available through `forge status [--json]` and
`forge history [RUN_ID] [--json]`.

JSON exposes `duration_seconds` on the run and each attempted target, plus
each completed entry in `targets[].stages` (`name`, `status`,
`duration_seconds`). Human output shows elapsed time for the run, targets
and captured stages. Times can include failures and recovery. Skipped or
unattempted targets, old logs without recorded timings, and interrupted runs
without end events report unknown duration rather than estimating it from
wall-clock timestamps. Stage durations need not sum to total target duration
because preflight and other work can occur between captured stages.

## Language selection (F246)

Forge displays its own help, progress, final result headings and readable
status/history in English by default. Set `LANGUAGE=es` in the local
`forge.conf` for Spanish. The user-facing presentation does not translate
technical status identifiers, machine-readable output, command names or
external tool diagnostics. See [Languages](../i18n/README.md).

## Interactive update progress

Interactive manual host, single-LXC and bulk updates show a compact live dashboard:
completed targets, a stage-based progress percentage, current stage, elapsed time
and relevant warnings/errors. Each LXC contributes 17 fixed stage milestones:
executed and explicitly skipped stages count as completed work exactly once.
The host contributes five milestones: requirements, backup, packages_update,
held_packages and health. Each target contributes its completed stage fraction,
counting failed stages once; recovery-only activities are excluded. The percent
reflects completed work, not remaining time. The host and each LXC count as
one full target upon completion. After the dashboard finishes, the original six-column
final-results table is displayed, including application version changes, warnings,
changelog links and the failure/blocked-target digest. See [final results table](../ui/README.md#final-results-table) and [changelog metadata](../applications/README.md#changelog-metadata) for display rules. Totals are separated from
the table/links by a blank line; the machine-readable `result_global` record
remains available to the dashboard and run logs but is hidden in the compact
table. All authoritative result records, full stage output, the same final
table and exact exit statuses remain in the retained run/target logs. The
dashboard is presentation-only and can be
reattached through `forge back` when persistent sessions are enabled.

To see the original verbose output for one invocation, run
`FORGE_OUTPUT_MODE=full forge update all` (or another manual update command).
The mode is also carried into the F131 tmux worker. Non-interactive output and
scheduled updates retain the existing full output without the dashboard.
The display does not run an update again and never replaces `forge history`.

## Checking available updates

| Command | Scope |
| --- | --- |
| `forge check all [--notify]` | Enabled Proxmox host, then eligible LXCs |
| `forge host check [--notify]` | Proxmox host only; requires `UPDATE_HOST=true` |
| `forge lxc check all [--notify]` | Eligible LXCs only |
| `forge lxc check TARGET [TARGET...] [--notify]` | Exact requested VMIDs or hostnames, in argument order |

Automatic LXC selection matches `forge lxc list-targets`, respecting
`UPDATE_STOPPED_LXC` and `EXCLUDE`. Explicit selection ignores those filters
and permits stopped guests; invalid, ambiguous, duplicate or template
targets prevent all inspection. An initially stopped guest is temporarily
started, checked for readiness and shut down again before moving to the
next guest. The selected identity and state are revalidated before inspection.

Checks refresh APT metadata, simulate package operations and inspect
application/release availability without installing or removing anything.
They respect the built-in package/application stage flags. Local detectors
run independently of `RUN_UPDATE_HOOKS` and the preflight skip flags.
A verified matching application release is current for this report, even
if the updater can still perform other maintenance. A missing or
unverified release comparison remains unknown.
Only targets with confirmed package upgrades, application updates or an
adjacent Debian release candidate enter the table. Candidate counts are
not installed-package results. A release candidate requires separate
migration compatibility review and authorization during an actual update.
Unknown evidence appears as warnings. Hooks without verified installed and
available versions do not establish an available update; verified local
versions suppress the generic hook-availability warning.

Exit status is zero for a completed check (with or without available
updates), nonzero for invalid scope, incomplete observations, failed
startup/restoration or report errors. Known unsupported release discovery
and configured hooks are warnings, not check failures. Known positive
observations are retained in a partially completed report where inspection
and state restoration succeeded.

Checks take the global lock but do not invoke update preflight authorization,
backups, resource changes, hooks, health scripts, self-update, persistent
sessions or update history. See [shared discovery](../discovery/README.md).

### Availability notifications (CHK03)

Append the optional `--notify` flag once at the end of any check command:

```bash
forge check all --notify
forge host check --notify
forge lxc check all --notify
forge lxc check 103 105 --notify
```

With `EMAIL_NOTIFICATIONS=true`, Forge sends exactly one consolidated
plain-text report when at least one package, application or OS release
update is confirmed. Unknown-only, warning-only and no-update checks do
not send mail. A partially completed check with confirmed updates includes
its warnings and incomplete status. `NOTIFY_MANUAL` and `NOTIFY_SCHEDULED`
apply to update results only, not these explicit check requests. Without
`--notify`, checks never send mail; if the master switch is disabled, an
explicit request produces a notice and the check still runs.

Email uses the existing Proxmox root-mail routing, the same discovery
snapshot and report renderer, with a `[CHECK]` subject. Local mail
submission is best effort; failures are reported without changing the
check exit status or repeating discovery. Successful submission does not
prove delivery to the inbox. See [notifications](../workflows/README.md#check-email-notifications-chk03).
The optional CHK04 [daily systemd check timer](../../systemd/README.md#daily-advisory-check-and-notifications-chk04) invokes `forge check all --notify` with the same scope and lock; it is separate from the scheduled update service and remains disabled until explicitly installed and enabled.

## `forge host update`

Runs the protected local Proxmox host update when `UPDATE_HOST=true`. Host rollback is intentionally unsupported. Host requirements are checked internally before mutation.

## `forge lxc list-targets`

Lists running non-template containers and, when `UPDATE_STOPPED_LXC=true`, stopped non-template containers, excluding those specified in `EXCLUDE`. Listing does not start guests.

## `forge lxc update TARGET [TARGET...]`

One `TARGET` runs the existing protected single-LXC transaction. Two or more exact VMIDs/hostnames update those specific guests **sequentially, in argument order**, with one combined summary and final-results table. Forge resolves every target and rejects missing, ambiguous, template, duplicate or mixed `all` targets before starting updates; an invalid selection never updates only a subset. Multiple targets ignore `UPDATE_STOPPED_LXC` and `EXCLUDE`, just like a single explicit `TARGET`; stopped guests are allowed. Running guests receive preflight root-space, memory and backup-recovery checks for the entire selected set before any update; stopped guests cannot be probed using `pct exec` until they start, so their resource checks run in the existing per-LXC requirements phase after temporary startup. Recovery-policy conflicts block the entire selection. If one guest update fails, Forge attempts its existing same-run recovery and continues to the next, reporting a nonzero global command exit code.

For any selected stopped LXC, Forge starts it temporarily, waits up to 30 seconds for a minimal `pct exec` readiness probe, performs the update, and returns it to stopped state afterwards. Guests already running do not use this startup-readiness phase.

## `forge lxc update all`

Updates the LXC targets selected by `forge lxc list-targets` serially, without updating the Proxmox host. Respects `UPDATE_STOPPED_LXC`. Eligible stopped guests are temporarily started and returned to stopped state.

## `forge update all`

Validates configuration and freezes the automatically selected LXC scope: running non-template guests, plus stopped non-template guests if `UPDATE_STOPPED_LXC=true`, excluding exact VMIDs/hostnames in `EXCLUDE`. It updates the Proxmox host first if `UPDATE_HOST=true`, then processes the selected LXCs serially. Availability and resource planning may skip individual guests before mutation. Selected stopped LXCs are temporarily started and returned to their original state. There is no `UPDATE_RUNNING_LXC` switch; use `EXCLUDE` or explicit target selection to narrow the LXC scope.

Successful host/LXC updates include `reboot_required=yes|no|unknown` in structured results and logs. Forge does not automatically reboot hosts or restart guests. The host check covers the Debian marker and newer installed Proxmox kernels.

Both bulk commands apply `EXCLUDE` by exact VMID or hostname during automatic selection, before any preflight, backup or guest update. The Proxmox host is not affected by `EXCLUDE`.

Both bulk commands check selected running LXCs for free root filesystem space and available memory, and the entire selected scope for recovery conflicts **before starting the host or any guest update**. If any LXC conflicts, the whole operation aborts before mutation. Selected stopped LXCs receive their space and memory checks after startup. LXC recovery always uses an approved same-run `vzdump` backup, not a persistent `Update_*` snapshot.

In either bulk command, any failed LXC is recorded as failed regardless of its exit code. Forge attempts eligible guest recovery and continues with later LXC targets. In `forge update all`, a host failure is preserved but the already-preflight-approved LXC targets are still processed; the combined command remains failed.

Target inspection, host requirements and LXC requirements are internal workflows, not public CLI commands.

## `forge self-update REVISION`

With no argument, updates to the latest remote `main` commit. A named branch keeps the fast-forward-only rule: its remote tip must contain the installed commit and any existing local tip. Explicit version or commit selectors install an exact revision, allowing both upgrades and downgrades:

| Command | Destination |
| --- | --- |
| `forge self-update` | Latest remote main |
| `forge self-update main` | Latest remote main |
| `forge self-update v1.2.0` | Exact commit of the remote annotated version tag |
| `forge self-update abc1234` | Exact unambiguous commit ID (7–40 hexadecimal characters) |

Stable version tags and commit-shaped arguments are reserved selectors, not branch names. Both the installed and requested exact commits must belong to the verified remote main history. The helper fetches the branch and version tags atomically, rejects missing, moved or non-annotated version tags and refuses unapproved remotes, dirty tracked files and divergent local commits. An exact selection uses the reserved local `forge-revision` branch, tracking remote main, without detaching HEAD or rewinding ordinary branches. An unrelated local branch with that name blocks the operation. No forced worktree reset is used. Ignored and untracked files are preserved; any conflicting path blocks checkout, including on downgrade. The global lock still applies. No host or LXC update is run.

Branch/commit transitions report short commit IDs; version transitions report the previous Git-described version (or commit if untagged) and requested version tag. The structured result also retains exact commit IDs and direction. An explicit downgrade changes only Forge code, not host/guest packages, backups or local configuration. Older code may reject newer local configuration keys or lack newer CLI features; adjust local overrides only after review. Do not expect old releases to contain features introduced later.

To return to current main, run `forge self-update` with no argument.

Before an **interactive manual** `forge host update`, `forge lxc update`
or `forge update all`, `CHECK_FORGE_UPDATES_BEFORE_UPDATE=true` (default)
checks for a newer Forge `main` revision. If found, Forge asks whether to
update itself first, skip this version or cancel the system update.
A local `CHECK_FORGE_UPDATES_BEFORE_UPDATE=false` disables this prompt.
Scheduled and noninteractive runs never prompt or update Forge automatically.

## `forge --version`

Reports the installed annotated semantic version, or a Git description such as `v1.0.0-3-gabc1234` for commits after a tagged version. Without a reachable version tag, shows the abbreviated commit ID. Uses locally available tags; no network request or guest action is performed. Self-update synchronizes remote version tags. Version numbers are not duplicated in a separate file.

## `forge back`

Reattaches to the currently active persistent manual update started with `PERSISTENT_UPDATE_SESSION=true`. It does not start another update or acquire the existing worker's lock. After the run completes, its tmux session is not retained; use `forge status` or `forge history RUN_ID` to inspect the saved result. See [Persistent manual update sessions](../runtime/README.md#persistent-manual-update-sessions-f131).

## `forge help`

Displays the supported public commands in the configured language. Internal scripts are not additional public CLI commands.

## `forge update scheduled`

Executes only explicitly authorized targets: `SCHEDULED_UPDATE_HOST=true`
for the local host, and/or exact VMIDs or hostnames in `SCHEDULED_UPDATE_LXC` (mixed lists accepted).
Both settings default to no authorization; an empty scheduled scope fails before
any updates. `EXCLUDE` and `UPDATE_STOPPED_LXC` still apply; templates are always skipped.
Missing, ambiguous or duplicate resolved targets fail before host or LXC mutation. Manual selection
flags do not expand this scope. Same preflights, backups, recovery and global lock as manual bulk updates; scheduled output remains verbose, whereas interactive manual updates use the compact view.

The final table, totals, email and retained history cover only authorized
targets, including authorized containers skipped by the stopped, exclusion or
availability policies. Unauthorized targets do not appear in these results.

The optional systemd service/timer definitions are shipped in
[`systemd/`](../../systemd/README.md) but are not installed or enabled by Git
updates. Interactive `forge update all` remains unchanged.

## Operational checks

Useful read-only public CLI commands before an update:

```bash
forge validate-config
forge show-config
forge lxc list-targets
```

Host requirements, LXC inspection and LXC requirements remain internal workflows invoked as needed by updates.

For update failures, use the target log path printed by Forge. The primary log is intended to contain the complete stage sequence and the real result, rather than requiring the mutating command to be executed a second time for diagnosis.
