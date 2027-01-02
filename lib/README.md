# Internal architecture

Forge runs from a Git checkout on the local Proxmox VE host. Bash owns the protected execution sequence, exit status, runtime context and interaction with Proxmox/APT. Python handles structured text and metadata parsing, release checks, backup/restore data validation and presentation where appropriate. There is no separate backend, daemon, build step or results database.

## Domain map

| Domain | Ownership |
| --- | --- |
| [cli/](cli/README.md) | Bootstrap, command dispatch, session handling and help entry point. |
| [runtime/](runtime/README.md) | Global lock, validated run state, per-run definition cache and persistent worker handoff. |
| [config/](config/README.md) | Tracked defaults, local overrides, validation and effective configuration. |
| [workflows/](workflows/README.md) | Scope and authorization preparation, serial bulk execution and final inventory. |
| [host/](host/README.md) | Local host update and requirements. |
| [lxc/](lxc/README.md) | Guest transaction, lifecycle, identity, checks, hooks, resources, [distribution-release discovery and protected migration](lxc/os/README.md) with distribution-specific modules and recovery coordination. |
| [package-managers/](package-managers/apt/README.md) | Shared package-manager operations and observations, organized by manager (currently APT). |
| [applications/](applications/README.md) | Community Scripts launcher/definition inspection, version evidence, release availability and resource defaults. |
| [backup/](backup/README.md) | Proxmox job/storage policy, host configuration archive, guest recovery archive and restore operations. |
| [discovery/](discovery/README.md) | Shared routine-update evidence independently of preflight skip or authorization policy; advisory check record validation. |
| `preflight/` | Guest capacity thresholds, shared measurement and combined availability decision. |
| `postflight/` | Read-only reboot-required observations for host and LXC. |
| [logging/](logging/README.md) | Run/target logs, stage capture, event recording and retention. |
| [results/](results/README.md) | Result observations, record validation, shared classification and retained history data. |
| [ui/](ui/README.md) | Help, progress, resource/final tables, text/JSON history and formatting. |
| [i18n/](i18n/README.md) | English/Spanish translation catalogues and lookup. |
| `notifications/` | Shared Proxmox root-mail transport and optional final-results notifications. |
| `self-update.sh`, `version.sh` | Guarded branch updates and exact remote-main revision selection; shared Git tag/version description. |

## Execution and state ownership

The public `forge` entry point resolves the checkout (including launcher symlinks), loads the CLI/runtime libraries, verifies the tracked defaults, handles the persistent frontend, acquires the lock and loads validated configuration. Manual updates may offer a self-update before preparation.

```text
forge
  ├─ utility dispatch → config, target discovery, help, history, version or self-update
  ├─ advisory checks → workflows/check.sh → shared discovery → workflows/check-output.py
  │                                                     ├─ ui/check_report.py
  │                                                     └─ optional root mail
  ├─ back → attach to existing persistent session (no new update)
  └─ update session
       ├─ prepare-lxc: inventory, selection, availability and authorization
       ├─ optional persistent worker handoff
       ├─ initialize general run log in the execution owner
       └─ dispatch
            ├─ host/update.sh
            ├─ lxc/update.sh
            └─ workflows/update-all.sh
                 ├─ revalidate scope and full-scope preflight
                 ├─ host/update.sh when selected
                 └─ lxc/update.sh for each eligible guest, serially
```

Resource planning may temporarily start a selected stopped guest for inspection, returning it to stopped before consent. It must not be confused with the protected update transaction. Preparation can reject a command before a general run log is created. A persistent worker consumes and revalidates the authorized plan under the global lock, rather than prompting again.

Guarded stage executables inherit the runtime context and validate it with `runtime/require-context.sh`. Sourced modules share their coordinator's state, trap handling and stage order; they are not separately runnable public commands. Read-only parsers and renderers process supplied records instead of owning updates or locks. The standalone host restore entry point is the deliberate disaster-recovery exception: it acquires the same global lock and sources the modules in [backup/host/restore/](backup/host/restore/README.md).

The runtime owns the active lock descriptor (200), frozen configuration/authorization records and run-local definition cache. The descriptor must remain available to guarded Forge helpers but be closed at external guest command boundaries. The persistent worker handoff is single-use; no separate persistent authorization or application cache is introduced.

## Protected transactions and shared operations

The host coordinator and LXC coordinator share the guarded APT entry point and operation policy, while preserving local versus `pct exec` execution, full-upgrade versus dist-upgrade and guest-only index reuse. LXC application updates and hooks are independent stages of its protected transaction.

The [LXC resource domain](lxc/resources/README.md) owns inspection, planning, validation of decisions and temporary/permanent adjustment operations; the LXC transaction owns the backup, authorized application of changes, restoration, recovery and cleanup ordering. Backup/restore helpers resolve and validate the actual Proxmox artifacts; a successful guest recovery does not erase the original failure. Host configuration recovery remains manual.

Availability preflight combines the configured APT and application conditions via `preflight/update-availability.sh`. It delegates to shared routine discovery in `discovery/routine.sh`, retaining an indeterminate built-in decision when evidence is insufficient. The independent custom hook execution decision uses local detector evidence and is carried into the locked resource plan; update hook settings do not disable local discovery. Independent report collection uses the same domain probes without short-circuiting. The standalone check workflow shares the LXC resolver, temporary inspection lifecycle and private run-local definition cache, then finalizes validated advisory observations once for console and optional email, separately from update results. Both paths use the shared root-mail transport. The LXC OS planner similarly delegates installed identity and stable-reference discovery to `lxc/os/discovery.sh`; compatibility and consent remain in the protected planning workflow. Capacity uses `preflight/lxc-capacity.sh`, `capacity-values.sh`, `root-space.sh` and `memory.sh` for actual free space and available memory; this is distinct from the LXC resource domain's configured CPU/RAM/rootfs requirements. Postflight `postflight/reboot-required.sh` reports reboot indications without rebooting anything.

## Observation and presentation

Update coordinators and logging retain the primary exit status and the sanitized stage evidence. Shared result observers capture actual installed-package changes and verified application versions, including final post-recovery state. The result domain validates and publishes authoritative `result_target` rows, and its classifier determines the global status once per supplied snapshot.

```text
protected operations → logging + result observations → result_target records
                                                       ├─ final table and totals
                                                       ├─ optional email
                                                       └─ retained run log → history reader → text / JSON
structured live events ──────────────────────────────────→ compact progress
```

Bulk coordinators collect nested results through private temporary handoffs and publish the final inventory once; nested updates do not independently render or send mail. The table, history and notification code reuse the shared result model. Compact progress consumes the existing event stream, not another updater. Translation is a presentation responsibility; technical record names, diagnostics and historical identifiers remain recorded data.

## Source and deployment boundaries

The tracked repository contains the CLI, internal implementation, defaults, documentation, systemd templates and regression tests. Host-local `forge.conf`, `hooks.d/`, `health.d/` and legacy `scripts.d/` contents are ignored by Git (directory README files remain tracked). Do not put host-specific settings or credentials in versioned defaults. Forge's self-update protects local files and does not migrate deployment models. Optional scheduling uses independent shipped service/timer pairs for authorized updates and advisory checks; persistent manual execution uses a transient systemd service and tmux.

Tests in `tests/` exercise real orchestration boundaries with isolated external-command fixtures; the workflow in `.github/workflows/tests.yml` validates the public executable, shell syntax and regression suite. Live Proxmox acceptance is separate; [FEATURE_CHECKLIST.md](../FEATURE_CHECKLIST.md) preserves the feature/acceptance history rather than defining current module locations.
