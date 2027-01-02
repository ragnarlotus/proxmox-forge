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
| `os.sh` | Installed OS observations before an authorized migration and after all mutation, health checks or recovery. |
| `log-analysis.py` | Confirmed updater version transitions and bounded failed-stage diagnostics. |
| `records.py` | Parse target records and derive shared outcome classification. |
| `history_data.py` | Read retained run logs and validate their recorded global totals. |

APT observations delegate to [APT](../package-managers/apt/README.md); application observations delegate to [Applications](../applications/README.md). [Presentation](../ui/README.md) and [notifications](../workflows/README.md#email-notifications-f153f237) reuse the results rather than maintaining independent collectors.

## Result contract

`result_target` identifies the target type (`host` or `lxc`), VMID (`HOST` for the host), name, selection and attempted flags, outcome, reason and recorded exit code when available.

Scheduled runs record only the explicitly authorized host and LXCs, even when authorized targets are skipped or blocked. Their table, totals, notifications and history all use those records. The full validation inventory and manual result scope are unchanged; older retained runs are read as recorded.

| Target status | Meaning |
| --- | --- |
| `OK` | Update completed successfully; nonfatal warnings can coexist with success. |
| `ERROR` | An attempted update failed, even if recovery succeeded. |
| `SKIPPED` | The target was intentionally not updated, e.g. exclusion, no available update or denied resource increase. |
| `NOT_RUN` | An eligible target did not run because execution was blocked. |

`apt_upgraded` counts only strictly newer installed packages present in both the initial and final dpkg snapshots. New installs, removals and downgrades do not count. A measured zero is different from an unavailable count (`-`). After recovery, the final persisted state is authoritative.

`app_before` and `app_after` represent verified installed versions; unknown pairs use `-`. `app_repository` is the recorded [changelog metadata](../applications/README.md#changelog-metadata) URL or `-`. The optional historical-compatible `host_platform` field contains encoded host version/kernel observations instead of an application version.

Attempted authorized LXC migrations also carry the optional three-field group `os_before`, `os_after`, `os_target` (identity tokens such as `debian:12:bookworm`). The first and second are actual guest observations, not the source/target assumed from consent or a recovery archive. The third is the authorized destination, not evidence that it was reached. Unknown observations are `-`; older records and ordinary updates omit the group. The JSON history exposes these as optional values (null when absent or unknown). The existing bulk handoff appends the three fields only for migrations; host and routine LXC handoffs retain their four fields. Final verification after application, hooks and health checks must match the destination; a mismatch invokes existing recovery. After recovery, the same observer reads actual persisted OS identity before any stopped-state restoration. No guest is started just to report an OS result.

`failed_stage`, `recovery` and percent-encoded UTF-8 `result_detail` preserve the primary failure, its independently recorded recovery outcome and readable details. Failure excerpts come from the actual failed stage only; they are bounded, not a substitute for full logs. See [logging](../logging/README.md).

The shared classifier produces `SUCCESS` when there are no ERROR or NOT_RUN rows, `PARTIAL` when there are both OK and ERROR/NOT_RUN rows, and `FAILED` when failures or blockers exist but no OK row does. Empty and all-skipped inventories can be successful without installing anything. The CLI exit code remains the actual recorded execution status, independent of presentation.

### APT observations (F221)

Pre/post read-only dpkg comparison adds `apt_upgraded=N|-` to the final result. If rollback restores the previous packages, the count becomes `0`. The final guest snapshot precedes returning an updated stopped LXC to its original stopped state. Application/hook APT upgrades are included where measurable. The run-wide baseline is captured after backup and resource preparation, immediately before the first package-affecting stage. Its sorted snapshot also serves as the before-state for conditional post-update hooks when no pre-update hook runs. A successful post-built-in snapshot can serve as the final result observation if no update/post-update hook or potentially mutating functional health script intervenes. Forge conservatively obtains a fresh final snapshot when the target has a functional health directory, a subsequent hook executes, an observation fails, or the update fails (including rollback). This shares measurements within the guarded workflow, not a persistent package cache, and does not exclude independent external package managers. The host never rolls back; measurable partial upgrades persist and are counted. A measurement failure is informational and does not change the execution status. Bulk runs reuse the private handoff rather than intercepting stage output.

### Application observations (F222)

A read-only version probe detects Community Scripts identity from the installed `/usr/bin/update` launcher (without executing it). It first uses verified generic mechanism evidence, including installed packages, source manifests, Git checkouts and the primary installed-release marker declared by Community Scripts' `check_for_gh_release` (which need not match the launcher slug). See [installed version sources](../applications/README.md#installed-version-sources). If those sources cannot establish an installed version, the [versioned detector library](../applications/detectors/README.md) can supply one for the verified launcher slug. If installed observations remain incomplete, a successful updater can provide a version delta only when its captured `application_update` stage explicitly confirms old/new and the exact deployed version (such as Trek). Failed updates/rollback never infer versions from logs; only the final guest state is probed. The final `result_target` contains `app_before` and `app_after` (`-` if unknown). Version discovery does not execute updates. It reuses the official definition cache; when unavailable, a bounded definition lookup may be needed. The generic Git mechanism can verify an installed commit against its release tag.

Installed versions are checked read-only before mutation and from the final running guest state after any recovery/rollback, before returning a temporarily started stopped LXC to its previous state. An installed version observed in preflight is retained in the validated run plan, reused as the initial version for the same LXC (assuming no out-of-band application changes during the run), and used directly for a no-updates skip. No persistent version cache or second guest query is needed for that skipped target. If the identity was determined but the version was not, the initial version probe reuses that identity without rereading the launcher. If no identity observation is available, the existing initial probe remains the fallback for attempted updates. A pre-update hook may mutate the application, so the separate built-in-stage baseline is refreshed if that hook ran; the final installed-state probe remains authoritative. F225 displays a **single version** when equal or `previous → current` when unequal. Bulk transfer reuses the same private handoff as F221.

DET04A allows [local application version detectors](../../hooks.d/README.md#custom-application-version-detection)
to supply the same before/after fields without an official launcher. A
verified preflight installed version is reused, and the final installed
detector observes the persisted guest after updates or recovery. A local
version is not evidence about the built-in updater: when conditional
post-update hooks need built-in observations, Forge measures that identity
and version separately. Local observations do not use stage-log version
fallbacks or infer a Community Scripts changelog link.


**F222 verification note (2026-10-13):** Installed Community Scripts launchers on LXC 101 and 102 use generated `export SCRIPT_SLUG`, `export UPDATE_SCRIPT_NAME`, and `export COMMUNITY_SCRIPTS_URL` declarations, plus an indirect CT path. F222 recognizes that exact format without sourcing the launcher; legacy direct CT URLs remain supported. The initial detection issue was corrected and verified on the host in October 2026.

Verified installed application versions obtained during availability inspection travel with the per-VMID resource plan, including the single-use persistent worker handoff. The verified primary release marker, matching WGDashboard release tag, refreshed Pi-hole Core version or installed Plex package version is reused when it is the applicable installed-version source; other supported applications use the existing version adapters, with package/binary observations preferred over release markers. A package-only no-op also collects the installed version without enabling the application availability condition. A target skipped because no updates are available shows that observed version once and has no changelog or measured package count. Missing or unverifiable versions remain unknown. No guest is started just to obtain a version for an excluded or otherwise unselected target.

### Diagnostic details (F224)

The same F220 `result_target` records now include `failed_stage=<stage|->`, `recovery=<success|failed:N|disabled|unavailable|->`, and `result_detail=<percent-encoded UTF-8>`. This text supplies F225's **Result** column. Percent-encoding keeps multiword failure messages and console-untrusted characters inside a single parseable record; the table renderer must URL-decode the field rather than displaying its encoded representation. The authoritative `status`, `reason`, `exit_code`, package counts, version and source-repository fields remain unchanged.

`OK`, `SKIPPED: <reason>`, and `NOT RUN: <blocker>` remain distinguishable. Failure details start with the **actual failed stage and original exit code** and include an explicit `ERROR:`/`E:`/`fatal:`-style diagnostic from **that stage's sanitized log span** only, if such a line exists. If the command emits no explicit diagnostic, the stage/exit code alone is shown; no root cause is inferred from held-package inspection, subsequent recovery or unrelated output. Post-failure recovery status is separately recorded and appended, without converting failed updates to OK. An actual recovery failure remains secondary to the original failure; failure restoring a temporarily started stopped guest is surfaced as a warning. Nonfatal failures of held-package checks, fstrim and reboot checks are shown with a WARNING prefix, leaving authoritative success status untouched.

The bulk coordinator receives the encoded details and other observations through the private handoff; missing metadata falls back to confirmed status, reason and exit code. For a known preflight blocker it identifies the failing VMID and category where available.

### Global classification (F157)

The final renderer emits one `result_global status=SUCCESS|FAILED|PARTIAL targets=N selected=N attempted=N succeeded=N failed=N skipped=N not_run=N` record. The presentation adds `(no targets selected)` only when the selected count is zero. A mixed batch still exits nonzero even if its per-target global result is PARTIAL. The F226 regression matrix and historical acceptance are tracked in [FEATURE_CHECKLIST.md](../../FEATURE_CHECKLIST.md).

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

The [six-column table, global result and failure digest](../ui/README.md#final-results-table) are derived from the same rows. The [notification policy](../workflows/README.md#email-notifications-f153f237) controls whether the completed rendering is sent through Proxmox root mail. Warnings about missing metadata, rendering or mail submission do not replace the primary update outcome.
