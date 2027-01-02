# Presentation

The UI renders existing authoritative data without deciding update policies.

| Component | Responsibility |
| --- | --- |
| `help.py` | Localized CLI help. |
| `progress.py` | Live progress from the existing event stream. |
| `table.py` | Final result grid, diagnostics, totals and canonical English archive; also reused by email. |
| `check_report.py` | Advisory availability grid and separate warnings from validated discovery records. |
| `history.py` | Read-only history/status command and text or JSON output. |
| `resource-table.py` | Display resource deficits selected by the planner. |
| `formatting.py` | Shared duration formatting. |

`../results/records.py` owns authoritative record parsing and outcome classification. `../results/history_data.py` reads retained logs independently of presentation. The `../i18n/` directory owns translation catalogues and lookup only. See [result data and history](../results/README.md) for the authoritative record model and [notification delivery](../workflows/README.md#email-notifications-f153f237) for email behavior.

## Advisory availability report

`check_report.py` consumes the ephemeral `check_target` snapshot validated
by [shared discovery](../discovery/README.md). Its localized grid includes
only targets with confirmed pending upgrades, application availability or
an adjacent Debian release candidate. Unknown observations and custom hooks with
undetermined availability are displayed separately; the renderer preserves
available evidence even when the overall check is incomplete. No update
result, changelog link or migration authorization is inferred. The check output workflow reuses this renderer for optional plain-text email at 110 columns; the UI itself does not send mail.

## Final results table

The `lib/ui/table.py` read-only renderer consumes the exact `result_target` records already produced by F220–F224. After the current structured output and F147 summary, each supported completed run now emits **one** `Forge final results` table with `VMID | Name | Packages | Application version | Changelog | Result` plus totals of actual records and selections. This is a presentation of the existing authoritative rows, not a second aggregation or notification. A measured 0 differs from unmeasurable `—`; known unchanged application versions appear once, real changes as `before → after`, unknown package counts or unverified version pairs display as `—`, while the Changelog column follows the [application metadata rules](../applications/README.md#changelog-metadata). For the host, the version column instead shows available Proxmox VE, Debian and kernel facts from `host_platform`. An attempted distribution migration adds a localized initial → final OS transition to the existing Result column. The authorized destination is shown for failed or unverified migrations and omitted only when a successful migration's full observed OS identity matches the target. This is separate from application versions and never creates an application changelog link. History and email render the same authoritative observations; an unchanged OS after rollback is not a successful migration.

The display uses a padded six-column grid at every terminal width (minimum 60 columns). Below 166 columns it adjusts column widths and wraps cell content, referencing long source URLs with numeric links in a short `Changelog links:` legend directly below the grid; full URLs remain copyable/clickable and diagnostics are not truncated. Wide terminals retain the original direct-link layout. Literal newline/control/ANSI sequences from source diagnostics cannot change terminal state. Colours are enabled only on interactive terminals by default (honour `NO_COLOR`); redirected logs remain plain. The existing target records are emitted first. Compact live presentation hides the raw global record from the screen, but the canonical English run-log table retains it. If Python/table presentation fails, a warning is emitted but the **original mutating command's exit code and recovery behaviour remain authoritative**. Single host/LXC workflows render after their own record; a bulk run collects the printed records during its existing final trap and renders once after all rows, including preflight/host blockers and empty inventories. No updater is invoked merely to produce a table.

**Acceptance:** The F226 regression matrix covers host/guest success and failure, recovery, terminal width and colours, invalid records, explicitly stopped guests, bulk scope and F157 global consistency. A read-only synthetic mixed-results check was also confirmed on the Proxmox host (2026-10-13).

## Failure and blocked-target digest

The existing F225/F157 renderer prints a compact `Failed and blocked targets (N)` section **only when** one or more authoritative `result_target` rows have `status=ERROR` or `status=NOT_RUN`. Each entry retains the actual host/VMID and name, shows whether the target failed or never ran, and repeats that row's already percent-decoded/sanitized F224 `result_detail`. It therefore carries the known failed stage and original exit code, explicit diagnostic when captured, and recovery result, or the known preflight/host blocking reason. Where no explicit cause was recorded, no new cause is invented.

`SKIPPED` targets, including stopped guests, templates, exclusions and disabled scopes, are **not failures**; warning-only `OK` results also do not appear in the digest. Display wraps long/multiline diagnostics, removes untrusted control sequences and honours existing terminal-colour settings. The same frozen target records are used for the main table, F157 status, this digest and the existing F153/F237 notification integration; the digest is presentation, not a new results store, and emails are only sent when independently enabled by policy. The technical exit code, F147 summary, update selection, recovery policy and operation counts remain unchanged. Regression coverage includes real coordinator fixtures with mocked external operations, individual host/LXC results, multiple errors and preflight blocking.
