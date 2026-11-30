# Result data and history

Forge records the outcome of each applicable host or LXC once. The result domain owns observations, validation and classification; UI and email consume the same authoritative facts. Neither history nor presentation repeats an update or probes a guest.

## Internal responsibilities

| Component | Responsibility |
| --- | --- |
| `record.sh` | Validate and publish target records, encode result details, coordinate final rendering and optional notification. |
| `inventory.sh` | Classify LXC inventory for selection and reporting. |
| `apt.sh` | Before/final installed-package observations, measured upgrade count and held-package warnings. |
| `application.sh` | Verified application version pair and successful-change metadata URL. |
| `host-software.sh` | Local Proxmox VE, Debian and kernel observations. |
| `log-analysis.py` | Confirmed updater version transitions and bounded failed-stage diagnostics. |
| `records.py` | Parse target records and derive shared outcome classification. |
| `history_data.py` | Read retained run logs and validate their recorded global totals. |

APT observations delegate to [APT](../apt/README.md); application observations delegate to [Applications](../applications/README.md). [Presentation](../ui/README.md) and [notifications](../workflows/README.md#email-notifications-f153f237) reuse the results rather than maintaining independent collectors.

## Result contract

`result_target` identifies the target type (`host` or `lxc`), VMID (`HOST` for the host), name, selection and attempted flags, outcome, reason and recorded exit code when available.

| Target status | Meaning |
| --- | --- |
| `OK` | Update completed successfully; nonfatal warnings can coexist with success. |
| `ERROR` | An attempted update failed, even if recovery succeeded. |
| `SKIPPED` | The target was intentionally not updated, e.g. exclusion, no available update or denied resource increase. |
| `NOT_RUN` | An eligible target did not run because execution was blocked. |

`apt_upgraded` counts only strictly newer installed packages present in both the initial and final dpkg snapshots. New installs, removals and downgrades do not count. A measured zero is different from an unavailable count (`-`). After recovery, the final persisted state is authoritative.

`app_before` and `app_after` represent verified installed versions; unknown pairs use `-`. `app_repository` is the recorded [changelog metadata](../applications/README.md#changelog-metadata) URL or `-`. The optional historical-compatible `host_platform` field contains encoded host version/kernel observations instead of an application version.

`failed_stage`, `recovery` and percent-encoded UTF-8 `result_detail` preserve the primary failure, its independently recorded recovery outcome and readable details. Failure excerpts come from the actual failed stage only; they are bounded, not a substitute for full logs. See [logging](../logging/README.md).

The shared classifier produces `SUCCESS` when there are no ERROR or NOT_RUN rows, `PARTIAL` when there are both OK and ERROR/NOT_RUN rows, and `FAILED` when failures or blockers exist but no OK row does. Empty and all-skipped inventories can be successful without installing anything. The CLI exit code remains the actual recorded execution status, independent of presentation.

## History and JSON

Use `forge status [--json]` for the newest retained run, `forge history [--json]` for all retained runs (newest first), or `forge history RUN_ID [--json]` for one run. The data source is the general run log, not the live system or the archived human-readable table. The global CLI lock applies.

JSON for one run is an object; the full history is an array of these objects. With no retained runs, status returns JSON `null` and history returns `[]`. An explicitly requested run that is no longer retained is an error.

| Run field | Meaning |
| --- | --- |
| `run_id`, `log_path` | Retained run identifier and file path. |
| `started_at`, `finished_at`, `duration_seconds`, `command` | Recorded execution facts. |
| `status`, `complete`, `exit_code` | Recorded global status, presence of a valid run-end event, and actual CLI exit code. |
| `totals` | Recorded global status and target/selected/attempted/succeeded/failed/skipped/not_run counts, validated against target rows. |
| `targets` | Recorded target facts, including selection, attempts, outcome, package count, versions, application URL, failure and recovery details. |

Each target also exposes `reboot_required`, `backup`, `duration_seconds` and `stages`. For attempted targets these are populated only from the associated recorded events; a backup path is not a fresh integrity check. Each completed stage entry has `name`, `status` and `duration_seconds`; incomplete pairs and skipped stages are not synthesized. Missing scalar facts use JSON `null` (or `UNKNOWN` for an unrecorded global status); a run without a valid run-end event is incomplete even if some results exist. Unattempted targets have no measured target duration or stage entries. New runs use `packages_update`; older stage names such as `os_update` remain unchanged. The history reader does not migrate or rewrite logs.

Human-readable history uses translated labels; JSON keys and technical identifiers are stable. Retention is governed by `LOG_KEEP`. See [CLI](../cli/README.md#forge-status-and-forge-history) and [logging](../logging/README.md) for usage and paths.

## Final presentation

The [six-column table, global result and failure digest](../workflows/README.md#rich-console-results-f225-f226-accepted) are derived from the same rows. The [notification policy](../workflows/README.md#email-notifications-f153f237) controls whether the completed rendering is sent through Proxmox root mail. Warnings about missing metadata, rendering or mail submission do not replace the primary update outcome.
