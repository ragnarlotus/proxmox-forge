# Logging and terminal output


Default base directory:

```text
/var/log/proxmox-forge
```

Host logs:

```text
LOG_DIR/<PVE_FQDN>/host/common.log
LOG_DIR/<PVE_FQDN>/host/error.log
LOG_DIR/<PVE_FQDN>/host/common_<TIMESTAMP>_<PID>.log
LOG_DIR/<PVE_FQDN>/host/error_<TIMESTAMP>_<PID>.log
```

LXC logs:

```text
LOG_DIR/<PVE_FQDN>/lxc/<VMID>/<TIMESTAMP>.log
```

General update-run logs:

```text
LOG_DIR/<PVE_FQDN>/runs/<FORGE_RUN_ID>.log
```

The actual execution owner creates one general log for each admitted host,
explicit LXC, bulk or scheduled update after CLI scope/resource preparation
and before dispatching the protected update workflow. In persistent mode this
is the worker, not the attaching frontend. Early CLI, configuration or planning
rejection may occur before the run log exists; recorded duration starts at
run-log initialization. `LOG_KEEP`
retains the newest general logs independently of the per-LXC retention.

The general log includes `run_start`/`run_end` (with CLI exit code),
the structured host/LXC events, sanitized stage output, authoritative
`result_target` records and a plain-text copy of the final six-column
table/global status. It does not replace the existing target logs; it does
not duplicate stage execution or intercept the terminal (TTY colours and
progress remain unchanged). Initial log creation failures block the update;
secondary log write failures are warned about without changing the update
result. The logfile has mode 0640 inside a 0750 directory.

`LOG_KEEP` also controls retention of timestamped per-LXC logs and each host log stream independently. Before every host update, Forge archives the previous `common.log` and `error.log` (if present), then creates new active files at the unchanged paths. It keeps up to `LOG_KEEP` files for each stream, counting its active file; previous unrotated logs are preserved as the first archives. Host archive rotation does not affect general run logs or LXC logs.

F228 reads only retained general logs through `forge status [--json]` and `forge history [RUN_ID] [--json]`; it does not create a second results database. `run_end` records the actual CLI exit code; `result_global` and `result_target` remain authoritative for outcomes. The decoder maps recorded `recovery_artifact` (LXC), `backup_artifact` (host) and `reboot_status` events to attempted targets. Missing fields are unknown and inconsistent global counts are rejected. Stage durations are associated with matched start/end events for the active target; incomplete stage pairs are not invented. New package stages use `packages_update`; retained `os_update` identifiers are read as recorded. No guest commands or mutations occur during queries. See [result data and history](../results/README.md#history-and-json).

Forge records structured events with ISO timestamps, event names, fields, exit codes and durations where available. After the APT package stage (or before an application-only update), it captures read-only F022 `held_upgrade_pending` records (package, installed and candidate versions), a pending count, and a warning **only when a newer candidate is blocked by an explicit hold**. Holds with no newer candidates are silent. Query failures are visible warnings, not a clean zero-hold result. Host `ERROR` events are mirrored to `error.log`.

## Human-readable language versus technical records

The validated `LANGUAGE=en|es` option selects Forge-owned presentation
labels. Complete technical logs, event fields, status codes, and JSON remain
language-independent. The archived F225 table in the run log uses English;
only the terminal/email rendering is translated. See [Languages](../i18n/README.md).

## Compact interactive presentation

Manual updates attached to a terminal display only their progress, active
stage, completed targets and relevant warnings/errors. All original stage
output still flows through the existing terminal capture into the target and
run logs before the separate presentation layer filters what appears on
screen. `FORGE_OUTPUT_MODE=full` restores the former detailed terminal view.
Scheduled and non-interactive commands are unchanged.

## Terminal capture behaviour

Update output is streamed live rather than buffered until the command finishes.

The terminal path preserves producer formatting such as:

- ANSI colours;
- carriage-return progress redraws;
- spinner/redraw behaviour;
- normal screen repaint sequences.

Forge filters only the terminal `CSI 3 J` sequence that clears scrollback. This allows Community Scripts headers to repaint without deleting the earlier bulk-update history from the terminal's scrollback buffer.

The persistent log receives a sanitized copy: ANSI control sequences are removed and carriage-return progress is collapsed so the log contains the final visible state instead of a separate fake line for every progress percentage.

Command stdout and stderr are captured as one combined terminal/log stream, while the command's real exit code remains authoritative.

The read-only `lib/results/log-analysis.py` parser extracts confirmed application version transitions and bounded stage diagnostics from sanitized logs. Both consumers share stage-boundary recognition; the result retains the first four and last eight diagnostic lines, with a 500-character limit per line. The original logs and primary update exit code remain authoritative.
