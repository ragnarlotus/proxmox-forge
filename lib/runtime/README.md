# Runtime and safety

## Single-run execution model

`forge` is the public CLI. Commands that dispatch work, including read-only queries, acquire the same non-blocking global lock. A competing update is rejected instead of waiting or executing concurrently. The persistent-session frontend (`forge back`) is handled before acquiring a new lock and attaches to the existing worker without launching another update.

Files under `lib/` are implementation components, not additional public CLI commands. Guarded Bash executables validate the inherited runtime context before protected work. Sourced Bash libraries inherit the owning shell's state and are not independently dispatched; read-only Python parsers/renderers operate on supplied data and are not runtime-lock owners.

Each update owner resolves and validates the local host FQDN once before opening
the run log, exports it to its guarded components, and ignores any externally
supplied value. In persistent mode only the actual tmux worker resolves it
after lock handoff; the authorization launcher does not need it. Host identity,
requirements, bulk results and log paths reuse that observation. Host backups
still obtain the distinct short hostname independently.

The shared `runtime/record-fields.sh` parser reads whitespace-delimited
`key=value` records without shell evaluation or pathname expansion. Empty
values and additional equals signs are preserved; bare tokens are ignored.
Malformed keys and repeated fields are rejected. Target identity, required
fields, allowed values and authorization remain the responsibility of the
domain-specific validators.

The active lock is held on file descriptor 200 throughout an invocation.
Forge's internal helpers inherit it to validate the runtime guard. Every `pct exec` boundary closes descriptor 200 **for the
spawned guest command only**, after its owning Forge helper has passed that
guard. Direct `pct start`/`stop`/`shutdown` stages dispatched through the
capture helper close the same descriptor for the `pct` subprocess. This prevents application updaters, custom health scripts and background
daemons started within LXCs (for example Nx) from retaining Forge's lock after
the owning update process exits. Do not close the descriptor before running
an internal Forge helper: that would bypass its guard and break the single-run
safety model. Closing the descriptor for the guest does not release the lock
while Forge is still running.

The sole exception is:

```text
lib/backup/host/restore.sh
```

That script must remain independently runnable for PVE disaster recovery after a clean reinstall. When invoked directly it acquires the same global lock and creates the same runtime context for any internal helpers it uses, so host restoration still cannot overlap another Forge execution.

## Persistent manual update sessions (F131)

Set `PERSISTENT_UPDATE_SESSION=true` in the Git-ignored `forge.conf` to run
manual `forge host update`, `forge lxc update TARGET|all` and
`forge update all` inside a reattachable tmux session hosted by a transient
systemd service. The setting defaults to `false`, in which case those updates
run directly in the invoking terminal.

The terminal displays live progress. If SSH disconnects, the update continues
in its independent systemd-managed tmux session. After reconnecting,
`forge back` reattaches to the **currently active** update without launching
another update or acquiring its already-held global lock. If no update is active
(including after completion), use `forge history` to inspect the saved result.
Completed tmux sessions are not retained.

Each persistent start verifies that tmux can run for the current user under
`system.slice`, outside the SSH login scope, before mutating anything. A
missing dependency or failed independence check blocks the update rather than
silently falling back to a foreground job. A second manual update detects the
active persistent session and directs the operator to `forge back`.

Only manual host/LXC/bulk updates use this mode. Read-only CLI commands,
`forge self-update` and systemd-scheduled updates do not start tmux
sessions. No automatic resume occurs after a host reboot.

The compact interactive progress view also works through `forge back`.
The worker loads validated `LANGUAGE=en|es` from the host-local configuration;
reconnecting does not change the selected language.
Set `FORGE_OUTPUT_MODE=full` when launching a manual update to retain the
detailed terminal stream in its tmux session; both views preserve the same
complete run logs and authoritative exit status.

## Safety properties

Current implementation deliberately enforces these rules:

- only one Forge execution may hold the global runtime lock at a time;
- `forge` is the public CLI; guarded internal executables reject execution without the owning runtime context;
- the standalone PVE restore utility is the sole internal exception and acquires the same global lock itself;
- configuration and the effective LXC VMID scope are frozen before mutation, while each selected LXC's current existence, name, state and template flag are revalidated when its own update begins;
- LXC templates are never update targets;
- automatic stopped-LXC selection follows `UPDATE_STOPPED_LXC`; explicitly selected stopped guests are eligible regardless of that setting. A stopped guest is temporarily started for resource inspection, returned to stopped state before consent, and independently started/restored for its actual update;
- package managers run non-interactively;
- mutating commands are not repeated merely to capture errors;
- synchronous `vzdump` completion and the newly created recovery volume are both validated;
- guest failures remain failures even if recovery succeeds;
- a host failure remains failed but does not prevent independently preflight-approved LXCs from updating in `forge update all`;
- Forge never performs guest-style rollback on the host;
- no automatic host reboot is performed;
- post-update `fstrim` failure is non-destructive and non-rollback-triggering;
- local configuration and hooks are kept outside versioned source state.

### Resource authorization handoff

Before launching a persistent LXC update, the outer CLI resolves the complete target set, checks recovery conflicts and obtains every resource decision while holding the global lock. The validated plan is stored in that same locked run state. The inner worker accepts it only from the verified independent service, with matching launcher run ID, command, effective configuration and selected VMIDs. Missing, changed or already consumed plans fail closed; no authorization is requested inside tmux. The worker revalidates recovery protection, consumes the plan under the lock and records the decisions in its run log. No reusable approval file or new CLI option is introduced.

### CLI composition

The public `forge` entry point resolves the checkout and loads internal Bash libraries in the same owning shell. `lib/cli/bootstrap.sh` handles startup and configuration policy; `lib/runtime/run-context.sh` owns lock acquisition, authenticated handoff, runtime state, cache and cleanup; `lib/logging/run.sh` records run start and completion; `lib/workflows/prepare-lxc.sh` freezes and authorizes the guest scope; `lib/cli/commands.sh` dispatches commands; `lib/cli/session.sh` coordinates the interactive prompt, persistent worker and compact presentation. These are sourced libraries, not independent executable entry points. The existing descriptor, traps, locked records and authoritative exit status are retained. The CLI prepares the LXC scope and resource authorization before launching a persistent worker or initializing its run log. The actual execution owner then opens the general log and dispatches the update; early planning rejection can occur before a run log exists. The worker revalidates the handoff rather than requesting consent again. See [internal architecture](../README.md) for the domain map.
