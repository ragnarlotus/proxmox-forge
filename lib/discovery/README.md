# Advisory update discovery (CHK01–CHK04)

Shared sourced helpers observe selected, running targets. The runtime owner
validates configuration and selection, holds the global lock, and owns the
guest lifecycle. These helpers do not install updates, run update hooks, authorize
resources/migrations, create backups or change guest configuration. APT and
reviewed application metadata refreshes may update local metadata.

`routine.sh` exposes separate package, application and custom-hook
observations. The preflight always collects local application evidence before
choosing custom hook execution and may then short-circuit on a positive
observation, retaining the installed version, hook execution decision and
reusable guest APT index evidence in the locked plan. Unknown built-in evidence still prevents skipping a protected update;
unknown custom-hook evidence follows the administrator's explicit policy. There is no second APT refresh
when application availability depends on already inspected package evidence. Preflight evaluates additional package maintenance separately from the shared upgrade observation.

`forge_discover_routine_report TARGET PACKAGES APPLICATION HOOKS HOOKS_DIR [LAUNCHER]`
is an internal complete report over the same probes. `TARGET` is `host` or a
canonical VMID; the three flags are `true` or `false`. For the host, application
and hook flags must be false. Supply the existing launcher observation when
available. Unlike preflight, one pending or unknown condition does not hide
another enabled condition. The returned space-delimited observation contains:

- `package_status`, `application_status`: `pending`, `current`, `unknown`, or
  `disabled`. A package report counts only simulated upgrades; removal-only
  maintenance does not establish available updates. A failed refresh or
  invalid simulation cannot establish zero pending updates. Matching
  verified primary application versions are current for both check and
  preflight even if the updater has other maintenance. Missing release
  evidence remains unknown.
- `apt_upgraded`, `apt_installed`, `apt_removed`, `apt_kept`: the validated
  summary of the planned upgrade operation, omitted if not established.
  These are not installed-package results.
- `hook_status`: `pending`, `current`, `undetermined`, `none`, `unknown`, or
  `disabled`. Pending/current use verified paired local version evidence;
  undetermined means hooks exist but the version comparison is unavailable.
  Unknown means hook inspection failed; disabled means the update master is off.
  Neither hook presence nor a report authorizes mutation. Conditional
  post-update hooks are not standalone update triggers.
- Optional `app_slug`, `app_version` (or `-` when unknown), and
  `app_candidate` only with verified primary-release evidence and a pending
  application result. Other components can be pending without a primary
  candidate version. The reserved `@local` identity represents local
  read-only detectors rather than the guest's Community Scripts slug.
  Local detection is independent of the built-in application-stage and update
  hook flags; it never runs the update hook. For Community Scripts, the [versioned detector library](../applications/detectors/README.md) fills missing generic evidence using the verified slug without changing these fields. No unverified URL or version is invented.

The separate [OS discovery](../lxc/os/README.md) helper `forge_os_discover`
observes installed identity and Debian/Ubuntu release availability once per
selected guest, with in-memory references scoped by distribution and reused for the batch.
Migration compatibility/recovery/authorization remain in the OS planner,
not in discovery. A candidate is not an executable migration plan.

## Standalone check workflow (CHK02)

The [check commands](../cli/README.md#checking-available-updates) use
`workflows/check.sh` to validate and resolve the complete scope, inspect
the host and selected guests serially, and restore initially stopped
guests using the same lifecycle helper (`lxc/checks/inspection.sh`) as
resource preflight. It retains a single in-memory snapshot; if restoration
fails it stops inspecting further guests and retries cleanup on exit.
The existing run-local definition cache and stable-reference observation
are shared within the run and discarded on exit.

Each `check_target` record identifies a host or VMID/name and inspection
outcome. Successful inspections carry the routine observations above and
the OS discovery status, installed release, stable major, candidate and
reason; a failed inspection carries its identity and failure state only.
`check_records.py` validates and classifies this advisory evidence;
`workflows/check-output.py` finalizes the snapshot in memory using
`ui/check_report.py` for console and (when explicitly requested) email,
separating confirmed updates from unknown evidence and hook/release notices. Partial evidence yields a
nonzero exit status without discarding other confirmed targets. These
are ephemeral advisory observations, not `result_target` records or a
second persisted results model.

CHK03 optionally emails the same validated snapshot through the shared
root-mail transport when confirmed updates exist. CHK04 supplies optional
daily systemd scheduling using the same check command. There is no persistent
discovery cache and no change to existing update result/history records.
