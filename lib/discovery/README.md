# Advisory update discovery (CHK01)

Shared sourced helpers observe selected, running targets. The runtime owner
validates configuration and selection, holds the global lock, and owns the
guest lifecycle. These helpers do not install updates, run hooks, authorize
resources/migrations, create backups or change guest configuration. APT and
reviewed application metadata refreshes may update local metadata.

`routine.sh` exposes separate package, application and unconditional-hook
observations. The preflight gate consumes them in its existing order and can
short-circuit on a positive observation, retaining the validated installed
application version and reusable guest APT index evidence. Unknown evidence
still prevents skipping a protected update. There is no second APT refresh
when application availability depends on already inspected package evidence.

`forge_discover_routine_report TARGET PACKAGES APPLICATION HOOKS HOOKS_DIR [LAUNCHER]`
is an internal complete report over the same probes. `TARGET` is `host` or a
canonical VMID; the three flags are `true` or `false`. For the host, application
and hook flags must be false. Supply the existing launcher observation when
available. Unlike preflight, one pending or unknown condition does not hide
another enabled condition. The returned space-delimited observation contains:

- `package_status`, `application_status`: `pending`, `current`, `unknown`, or
  `disabled`. A package report counts only simulated upgrades; removal-only
  maintenance does not establish available updates. A failed refresh or
  invalid simulation cannot establish zero pending updates.
- `apt_upgraded`, `apt_installed`, `apt_removed`, `apt_kept`: the validated
  summary of the planned upgrade operation, omitted if not established.
  These are not installed-package results.
- `hook_status`: `required`, `none`, `unknown`, or `disabled`. Required means
  enabled pre-update/update hooks exist; no update is inferred, and none are
  executed. Conditional post-update hooks are not standalone update triggers.
- Optional `app_slug`, `app_version` (or `-` when unknown), and
  `app_candidate` only with verified primary-release evidence and a pending
  application result. Other components can be pending without a primary
  candidate version. No unverified URL or version is invented.

The separate [OS discovery](../lxc/os/README.md) helper `forge_os_discover`
observes installed identity and advisory Debian stable availability once per
selected guest, with an in-memory stable reference reused for the batch.
Migration compatibility/recovery/authorization remain in the OS planner,
not in discovery. A candidate is not an executable migration plan.

CHK02 will own target iteration, stopped-guest lifecycle and public CLI
presentation; CHK03–CHK04 will supply notification and scheduling. There is
no public check command yet, no persistent discovery cache and no change to
existing update result/history records.
