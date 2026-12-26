# Update and advisory-check workflows

## Internal composition

`prepare-lxc.sh` is sourced by the CLI and owns scope preparation and resource authorization before dispatch. `update-all.sh` is the guarded bulk coordinator and sources four transaction libraries from `update-all/`: `scope.sh` (selection, inventory and authorization revalidation), `preflight.sh` (capacity and recovery protection), `execute.sh` (serial host/LXC execution), and `results.sh` (one final inventory and shared result handoffs). The coordinator owns the stage order and exit trap. These modules are not separate public commands. See [internal architecture](../README.md).

## Advisory update checks (CHK02)

`check.sh` owns the non-installing check workflow: shared selection,
live identity/state revalidation, host-first serial inspection, restoration
of initially stopped guests and a single advisory record snapshot for console and optional mail. It never routes
into a protected update transaction. See [shared discovery](../discovery/README.md)
and [CLI scope and exit semantics](../cli/README.md#checking-available-updates).

## Bulk-update failure model

`forge update all` performs the host stage first, followed by the independent
LXC stage. `forge lxc update all` and explicit multi-target updates run only the LXC stage; scheduled runs reuse the same bulk coordinator with their authorized scope.

```text
CLI: resolve and authorize the selected LXC scope
     (availability, recovery conflicts and resource plan)
        │
        ▼
execution owner: initialize run log
        │
        ▼
bulk coordinator: revalidate scope, inventory and plan
check running guests' root space, memory and recovery compatibility
   │
   ├─ blocker → no host/package/application mutations
   ▼
update host (if enabled and selected)
   │
   ├─ failure → preserve host ERROR and original exit code
   ▼
update eligible LXCs serially
   │
   ├─ target failure → recover if eligible, record failure, continue
   ▼
emit authoritative inventory and final result once
```

F247 also reuses this coordinator for `forge lxc update TARGET TARGET...`: it freezes the explicitly named VMIDs in user-supplied order, skips automatic LXC selection and host updates, preserves one final inventory/summary and the existing per-guest failure isolation. Explicitly chosen stopped LXCs are permitted and pass their resource requirements after temporary startup; running selected LXCs are all checked before any mutation. Recovery conflicts for the complete explicit scope remain blocking.

Host backup/requirements/package update failures never turn into success and do not cancel
otherwise eligible LXC updates. A failed host still makes the combined command
exit nonzero (preserving its original failure code); the authoritative result
table shows host `ERROR` and each guest's actual `OK` or `ERROR`, with an
overall `PARTIAL` when at least one guest succeeds. Global selection, execution-capacity,
and recovery preflight blockers prevent protected host/guest updates. Resource refusals and unavailable application requirements instead skip the affected LXC; temporary inspection of a stopped guest can occur during scope preparation. The selected running LXCs are checked for root free space and available memory before any host/guest mutation. One read-only `pct exec` per running LXC collects both measurements using `lib/preflight/lxc-capacity.sh`; the existing independent space and memory validators consume the collected values in their original order. Only in-memory values are retained for this bulk preflight. Missing, invalid or insufficient measurements block mutation. The two validators share decimal KiB normalization and MiB threshold validation in `lib/preflight/capacity-values.sh`; values outside the signed 64-bit integer range are rejected before arithmetic to prevent wraparound. Their independent messages, thresholds, probes and execution order are unchanged. The centralized read-only recovery conflict checker then runs once for the complete scope. Individual LXC requirements repeat both resource checks immediately before mutation. Forge now uses only same-run `vzdump` archives for LXC recovery, regardless of snapshot support. With automatic recovery enabled, old persistent LXC snapshots must be removed manually before an update because forced restore would destroy them. Stopped LXCs enter automatic bulk scope only with `UPDATE_STOPPED_LXC=true`; guest space/memory preflights run after temporary startup, and their original stopped state is restored. Scheduled runs still require an explicitly authorized VMID.

## Final result summary

See [result data and history](../results/README.md) for the shared result contract and module responsibilities.

Forge prints a human-readable summary after individual host or LXC updates and after bulk runs. Bulk summaries include host status, selected/succeeded/failed LXC counts, and individual failed VMIDs with their exit codes. If the host update fails, the summary reports its failure separately from the LXC results and retains a nonzero command exit status. Disabled scopes are distinguished from failed updates.

The readable summary is additional terminal output; existing structured `update=...` and `update_all=...` records, log records, failure aggregation and exit codes retain their previous semantics.

## Validation status

The current critical path has been manually exercised on a live Proxmox system, including:

- complete host-and-LXC bulk-update execution (previous CLI name: `update-all`);
- deliberate LXC systemd health failure detection and recovery;
- real-time carriage-return progress handling;
- sanitized persistent logging;
- terminal scrollback preservation across Community Scripts screen clears;
- host APT `autoremove` after simulation and boot-kernel validation;
- LXC APT `autoremove` simulation;
- real LXC `pct fstrim` execution;
- end-to-end explicit update of an initially stopped LXC, including temporary startup, recovery backup, package/application update, health check, `fstrim`, and restoration to `stopped` state.

The repository now runs an automated unit and integration regression suite from `tests/` via GitHub Actions on pull requests. Live-host checks complement these tests; see [`FEATURE_CHECKLIST.md`](../../FEATURE_CHECKLIST.md) for completed and outstanding acceptance work.

## Final-results inventory (F220)

Bulk runs use one initial shared inventory for name resolution, selection and resource planning. Before mutation, the coordinator uses a fresh classified inventory via `lib/results/inventory.sh` (or the persistent worker’s fresh locked inventory) for both effective selection and reporting, including stopped, excluded, templates and disabled scopes. The eligible scope and identity/state must agree with the authorized resource plan; changes block mutation before updates. Explicit targets retain caller order, automatic updates retain lexical VMID order, and individual LXC updates still revalidate live identity, template and state. Once finished (including blocked preflight or failed host update), the coordinator emits one `result_target` machine-readable line per applicable host/LXC, sorted by numeric VMID. Each record stores ID, name, selected/attempted, `OK`, `ERROR`, `SKIPPED` or `NOT_RUN`, a stable reason and the original exit code on attempted failures. Skip precedence is template, stopped (when disabled), excluded, scheduled not authorized. A host failure no longer blocks eligible guests: they retain their own attempted `OK`/`ERROR` result. Preflight failure before updates still marks them `NOT_RUN reason=preflight_blocked`.

For scheduled runs, the coordinator publishes results only for the authorized host (if enabled) and the resolved LXC allowlist, including authorized targets later skipped or blocked. The complete inventory still validates target selection; out-of-scope targets do not produce final records. Manual runs retain their existing inventory.

These **intermediate structured records feed F225**; they are not a second F157 notification or a finished results table. F147 human summaries and original exit codes are unchanged.

## Actual APT upgrade counts (F221)

See [APT observations](../results/README.md#apt-observations-f221). The bulk coordinator transfers the count from the nested transaction in the private result handoff.

## Verified application versions (F222)

See [application observations](../results/README.md#application-observations-f222) for verified version sources, preflight reuse and the final post-recovery measurement. Bulk execution uses the same private handoff for these observations.

## Application changelog metadata (F223)

See [changelog metadata](../applications/README.md#changelog-metadata) for the source, cache and display rules. Bulk execution transports the recorded URL without a second upstream lookup.

## Actionable final-result details (F224)

See [diagnostic details](../results/README.md#diagnostic-details-f224) for the primary failure, recovery and warning fields. Nested updates transfer these facts through the same private handoff.

## Global result (F157; F226 accepted)

See [global classification](../results/README.md#global-classification-f157). The bulk coordinator publishes the final inventory once; the shared classifier and renderer derive the global result from those rows, not from an independent bulk counter.

## Rich console results (F225; F226 accepted)

See [final results table](../ui/README.md#final-results-table) for formatting, terminal behavior and historical acceptance. Nested updates suppress their table; bulk renders once from the completed inventory.

## Failure and blocked-target digest (F159)

See [failure and blocked-target digest](../ui/README.md#failure-and-blocked-target-digest) for display rules. The same authoritative records feed the bulk summary and optional notification.

## Email notifications (F153/F237)

`EMAIL_NOTIFICATIONS=false` is the master switch. When enabled, `NOTIFY_MANUAL=errors` and `NOTIFY_SCHEDULED=all` are the shipped independent policies; each accepts `none`, `errors` or `all`. `errors` sends for `FAILED`/`PARTIAL` (including preflight-blocked `NOT_RUN`); `all` also sends for `SUCCESS` including zero-selected/all-skipped. F237 supersedes F154's removed `NOTIFY_ONLY_ERRORS` option. See [Configuration](../config/README.md#current-configuration-keys) for migration and defaults.

Once the finalized console rendering succeeds, the separate `lib/notifications/send.py` helper reads those **same** immutable `result_target` records, reuses `lib/results/records.py` for parsing and outcome classification and `lib/ui/table.py` for the plain-text email presentation (110 columns, no colours). It does not re-run or inspect any guest or infer a failure from the CLI exit code. For bulk runs, the nested host/guest workflows suppress their individual render and notification; there is at most **one email per completed Forge invocation**. Standalone host and LXC runs behave the same way.

Messages go to the Proxmox host's **local `root` mailbox** using `sendmail -t -oi`. Proxmox VE's documented system-mail forwarding processes them as `system-mail` events according to the **already configured notification matchers and targets**, including `mail-to-root` with `root@pam`'s email address. Forge does **not** configure an SMTP server, sender, recipients, Proxmox matcher or additional templates. To deliver mail, the host's mail forwarding setup must actually work. Proxmox treats `system-mail` as severity `unknown`, so F237's manual/scheduled policy decides which Forge runs generate email independently of Proxmox's matcher severity rules.

The subject identifies `[MANUAL]` or `[SCHEDULED]` and contains the global F157 status; the body includes the **same plain final-results table, totals and F159 failure/blocked-target digest**. Untrusted diagnostics are sanitised for display and cannot inject mail headers. The sendmail helper is called only after successful final rendering and successful configuration validation, with a 30-second local submission timeout. The subject and presentation headings use the configured language; technical status identifiers and diagnostic content are not translated. SMTP/forwarding delivery failures are nonfatal to the update: the terminal displays a warning, the authoritative records and original update exit code are preserved, and Forge never retries an update merely to send a message. A successful return from sendmail means local acceptance, **not verified delivery to the user's inbox**.

Tests use a fake `sendmail` to cover defaults, policy combinations, host/LXC/bulk results, preflight blocking, failures and controlled sender failure; no test sends real mail.

## Check email notifications (CHK03)

The advisory check workflow passes its single immutable `check_target`
snapshot to `check-output.py`, which validates it and invokes the
shared advisory renderer for the console. With the optional trailing
`--notify` flag and `EMAIL_NOTIFICATIONS=true`, the same parsed records
are rendered at 110 columns and sent through `notifications/root_mail.py`
(the existing update notification helper shares this transport).
The subject identifies `[CHECK]`, and the body retains available package,
application and OS release candidates, the advisory OS note and all
warnings, including an incomplete-check indication. No discovery is
repeated, and no mail is submitted until console rendering succeeds.

Send at most one message per invocation, only when there is a confirmed
pending update. An incomplete report can still contain confirmed updates
and warrant a notification; a warning-only/no-update report does not.
`NOTIFY_MANUAL` and `NOTIFY_SCHEDULED` remain independent update-result
policies. A disabled master switch or failed local mail submission is
reported without changing the check result or exit status; no retries,
new recipient settings, SMTP configuration or persistent results are
introduced. Successful submission is not verified inbox delivery. The optional [daily check timer](../../systemd/README.md#daily-advisory-check-and-notifications-chk04) invokes the same `forge check all --notify` command, retains its exit status in the journal and introduces no alternate check workflow.

## Community Scripts resource policy

See [planning and authorization](../lxc/resources/README.md#planning-and-authorization) and [protected application and recovery](../lxc/resources/README.md#protected-application-and-recovery). The bulk coordinator skips guests refused or blocked by resource authorization and continues eligible targets; the final inventory preserves the skip reason and available current/required limits.

### Unified preflight presentation

Manual compact updates use one presenter from foreground target selection and resource consent through coordinator scope revalidation, free-space and memory checks, and update execution. The preflight transcript is kept readable, including consent tables; the live progress bar starts below it when the update scope is finalized. No second heading or preflight label is rendered. The existing scope, recovery and per-target safety checks are preserved. Persistent updates resolve consent before launching tmux, then the separate worker terminal displays its revalidation and live progress without repeating consent. The same validated single-use handoff retains the original run's private Community Scripts definition cache, even though the worker gets a new run identifier. The owning CLI removes it at exit, including controlled failures; the next locked execution removes abandoned run directories. No definition cache is stored in Git, logs or guest filesystems. Non-TTY, full-output and scheduled execution remain direct.

### Bulk update composition

See [internal composition](#internal-composition) for the coordinator and its four transaction libraries.
