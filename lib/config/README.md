# Configuration model


Forge uses a versioned-defaults plus local-overrides model:

```text
/opt/proxmox-forge/forge.conf.default   # tracked by Git
/opt/proxmox-forge/forge.conf           # optional, host-local, ignored by Git
```

`forge.conf.default` is the complete source of default values and should not be edited for host-specific customization. `forge.conf`, when present, is loaded afterwards and only needs to contain values that differ from the defaults.

Every CLI invocation (including help, back and self-update) verifies the default file against the installed Git commit before loading configuration or dispatching commands. Local working-tree or staged changes, a missing or replaced file, or an unavailable Git baseline stop execution with an error. No remote access or automatic restoration is performed. Review changes, transfer intended overrides to `forge.conf`, and restore the default file from `HEAD` before retrying.

Example local override:

```bash
UPDATE_HOST=false
HOST_BACKUP_EXTRA_PATHS="/opt/custom,/srv/config"
LOG_KEEP=12
LANGUAGE=es
```

Rules:

- keys must use the supported uppercase configuration schema;
- duplicate keys inside the same file are errors;
- a key in `forge.conf` may override the same key from `forge.conf.default`;
- unknown keys are errors;
- required keys must exist in the merged configuration;
- booleans must be exactly `true` or `false`;
- `NOTIFY_MANUAL` and `NOTIFY_SCHEDULED` accept only `none`, `errors` or `all`; the obsolete `NOTIFY_ONLY_ERRORS` key is no longer accepted;
- `HOOKS_DIR`, `HEALTH_SCRIPTS_DIR` and `LOG_DIR` must be absolute paths;
- each non-empty `HOST_BACKUP_EXTRA_PATHS` entry must be an absolute path;
- `EXCLUDE` must be empty or comma-separated exact VMIDs/hostnames. Spaces around entries are accepted; empty entries, wildcards and spaces inside names are rejected;
- `SCHEDULED_UPDATE_LXC` follows the same list syntax, rejects duplicate entries and numeric VMIDs with leading zeros or more than nine digits, and validates resolved target uniqueness and existence before scheduled updates;
- `LOG_KEEP` must be a positive integer;
- `MIN_ROOT_DISK_FREE_MB` and `MIN_RAM_AVAILABLE_MB` must each be integers from 1 to 1048576 MiB.

Run `forge show-config` to print the validated effective settings (defaults merged with local overrides) in alphabetical order. Each line is a shell-escaped `KEY=value` assignment followed by `# source=default` or `# source=override`. An override is marked even if it repeats the default value. Sensitive-looking keys (passwords, tokens, secrets and credentials) are redacted. This read-only command does not query Proxmox guest state or run the `validate-config` LXC recovery-policy preflight; it only validates configuration syntax and values.

Because `forge.conf` is Git-ignored, normal `git pull --ff-only` updates do not replace local overrides. Target-specific contents below `hooks.d/` and `health.d/` are also ignored except for their README files.

## Current configuration keys

`UPDATE_LXC_OS` has been renamed to `UPDATE_LXC_PACKAGES`. Rename any local
override in `forge.conf`, keeping its value. The old key is rejected; there
is no compatibility alias. The package update stage remains independent of
`UPDATE_LXC_IF_PACKAGES_UPDATE`, which controls workflow availability.

`MIN_ROOT_FREE_MB` and `MIN_MEM_AVAILABLE_MB` have been renamed to
`MIN_ROOT_DISK_FREE_MB` and `MIN_RAM_AVAILABLE_MB` respectively. Rename any
local overrides in `forge.conf`, keeping their values. The previous keys are
rejected (including when the new keys are also present); there are no aliases.

`UPDATE_RUNNING_LXC` has been removed. If it was set in local `forge.conf`,
remove that override before using this release. The default
`UPDATE_STOPPED_LXC=false` preserves automatic running-only selection.
An old `UPDATE_RUNNING_LXC=false` override is not equivalent to the new
setting: review automatic selection explicitly before running updates.
Forge rejects the obsolete key rather than silently widening the scope.

LXC requirements checks are mandatory before backup or mutation.
`forge validate-config` checks backup-policy and backup-only recovery
compatibility for the LXCs selected in automatic scope. With automatic
recovery enabled, selected guests retaining persistent snapshots block
updates because `pct restore --force` could destroy those snapshots. Forge
never removes them. Bulk and explicit LXC updates perform the same check;
stopped LXCs are checked when explicitly selected or included by `UPDATE_STOPPED_LXC=true`. Backup creation is
required before LXC mutation even if automatic rollback is disabled.
`validate-config` is read-only.

The table below lists all supported keys and their shipped defaults. Local overrides belong in `forge.conf`.

| Key | Default | Type / accepted value | Purpose |
| --- | --- | --- | --- |
| `LANGUAGE` | `en` | `en` or `es` | Language for Forge-owned terminal presentations and email messages. Stable technical logs and JSON are unaffected; see [Languages](../i18n/README.md). |
| `UPDATE_HOST` | `true` | Boolean: `true` or `false` | Enable local Proxmox host updates. |
| `SCHEDULED_UPDATE_HOST` | `false` | Boolean | Allow host updates in the separate scheduled workflow. |
| `SCHEDULED_UPDATE_LXC` | `""` | Empty string or comma-separated exact VMIDs/hostnames | Positive allowlist for scheduled LXC updates, independent of manual discovery. Mixed names and IDs are accepted; missing, ambiguous or duplicate resolved targets abort before updates. |
| `PERSISTENT_UPDATE_SESSION` | `false` | Boolean | Opt into systemd-managed tmux sessions for **manual updates only**. Requires a working independent systemd service and tmux for the executing user; otherwise updates fail before mutation. Use `forge back` while running or `forge history` after completion. |
| `CHECK_FORGE_UPDATES_BEFORE_UPDATE` | `true` | Boolean | Before manual interactive host/LXC/bulk updates, check whether a newer Forge `main` revision exists and ask whether to update Forge first. Set `false` in local `forge.conf` to disable. Scheduled and noninteractive runs never prompt or automatically self-update. |
| `EMAIL_NOTIFICATIONS` | `false` | Boolean | Master switch for all Proxmox root-mail notifications, including explicitly requested `check ... --notify`. The manual/scheduled result policies do not govern checks. |
| `NOTIFY_MANUAL` | `errors` | `none`, `errors` or `all` | Notifications for manual host, LXC and bulk updates. `errors` mails only `FAILED`/`PARTIAL`; `all` also mails `SUCCESS` (including all-skipped/no-selected); `none` disables. |
| `NOTIFY_SCHEDULED` | `all` | `none`, `errors` or `all` | Same policy for `forge update scheduled`. Requires `EMAIL_NOTIFICATIONS=true` and an independently authorized scheduled update; never enables a timer or target selection. |
| `UPDATE_STOPPED_LXC` | `false` | Boolean | Also include stopped LXCs in automatic and authorized scheduled updates. Running eligible LXCs are included in automatic manual selection; scheduled runs also require explicit authorization. Explicit CLI targets ignore this setting. |
| `EXCLUDE` | `""` | Empty string or comma-separated VMIDs/exact LXC names | Remove matching LXCs from automatic listing and automatic manual/scheduled update scopes **before** preflight, backup or update. Case-sensitive; no partial or wildcard matching. Does not affect explicit `forge lxc update TARGET` or host updates. Entries for absent LXCs are inactive. Example: `EXCLUDE="108,share"`. |
| `UPDATE_LXC_PACKAGES` | `true` | Boolean: `true` or `false` | Run the LXC package update stage. |
| `UPDATE_LXC_APPLICATION` | `true` | Boolean: `true` or `false` | Run the detected Community Scripts application updater. |
| `UPDATE_LXC_IF_PACKAGES_UPDATE` | `true` | Boolean: `true` or `false` | Let pending package changes trigger the entire LXC workflow (default true). |
| `UPDATE_LXC_IF_APPLICATION_UPDATE` | `true` | Boolean: `true` or `false` | Let pending application releases trigger the entire LXC workflow (default true). |
| `RUN_UPDATE_HOOKS` | `true` | Boolean: `true` or `false` | Master switch for all local update hook phases. Read-only application version detection is independent. |
| `RUN_UPDATE_HOOKS_IF_VERSION_UNDETERMINED` | `true` | Boolean: `true` or `false` | Allow pre-update/update hooks when their local installed or available version cannot be determined (including absent detectors). |
| `LXC_UPDATE_TEMP_CORES` | `0` | Integer 0–8192 | Temporarily raise an LXC's configured core limit to this minimum during its update; `0` disables this adjustment. |
| `LXC_UPDATE_TEMP_MEMORY_MB` | `0` | Integer 0–1048576 | Temporarily raise an LXC's configured RAM limit to this minimum in MiB; `0` disables this adjustment. |
| `HOOKS_DIR` | `"/opt/proxmox-forge/hooks.d"` | Absolute path | Absolute directory containing per-target hook phases and detection scripts. |
| `CREATE_BACKUP_BEFORE_HOST_UPDATE` | `true` | Boolean: `true` or `false` | Create and validate a host configuration backup before host package changes. |
| `HOST_BACKUP_EXTRA_PATHS` | `""` | Empty string or comma-separated absolute paths | Optional paths appended to the fixed host-backup path set. Example: `/opt/custom,/srv/config`. |
| `CREATE_BACKUP_BEFORE_LXC_UPDATE` | `true` | Boolean: `true` or `false` | Must be `true` for LXC updates; create a same-run Proxmox recovery backup before mutation. |
| `ROLLBACK_ON_FAILURE` | `true` | Boolean: `true` or `false` | Attempt same-run guest recovery after eligible update/health failures. |
| `HEALTH_CHECK` | `true` | Boolean: `true` or `false` | Verify target health after mutation, including optional functional scripts. |
| `HEALTH_SCRIPTS_DIR` | `"/opt/proxmox-forge/health.d"` | Absolute path | Directory containing optional `<VMID>/*.sh` guest functional checks (default `/opt/proxmox-forge/health.d`). Missing per-target directory means generic health checks only. |
| `MIN_ROOT_DISK_FREE_MB` | `1024` | Integer from 1 to 1048576 | Minimum free space on `/` before updating host or LXC. |
| `MIN_RAM_AVAILABLE_MB` | `128` | Integer from 1 to 1048576 | Minimum `MemAvailable` in MiB before host or LXC updates; fail closed when unavailable. |
| `LOG_DIR` | `"/var/log/proxmox-forge"` | Absolute path | Base Forge log directory. |
| `LOG_KEEP` | `8` | Positive integer (`>= 1`) | Number of timestamped logs retained independently per LXC, per-run logs and each host `common`/`error` log stream (active file included). |

Migration: remove any `NOTIFY_ONLY_ERRORS` override. To preserve its former errors-only behavior, set both `NOTIFY_MANUAL` and `NOTIFY_SCHEDULED` to `errors`; to preserve notifications for all outcomes, set both to `all`. The shipped policies intentionally differ between manual and scheduled runs. The master switch remains `EMAIL_NOTIFICATIONS`.

Migration: rename explicit `RUN_HOOKS` overrides to `RUN_UPDATE_HOOKS`. Replace any older `RUN_CUSTOM_SCRIPTS`/`CUSTOM_SCRIPTS_DIR` overrides with `RUN_UPDATE_HOOKS`/`HOOKS_DIR` and classify each old script according to [the hooks guide](../../hooks.d/README.md). Old config keys are rejected rather than silently ignored.

The two `UPDATE_LXC_IF_*_UPDATE` conditions are ORed, independently of which built-in stages are enabled. Both false preserves unconditional selection. Eligible custom pre-update/update hooks independently trigger the protected workflow. Known current custom versions skip those hooks; indeterminate custom versions follow `RUN_UPDATE_HOOKS_IF_VERSION_UNDETERMINED` and do not affect package or built-in application policy. Indeterminate enabled built-in checks still retain the protected update. The gate is for LXCs, not the host. The application detector reuses a completed package-availability check for reviewed package-managed updaters and checks additional native update or migration conditions before declaring them current. See [LXC update availability](../lxc/README.md).

## Operational semantics

The complete configuration and selected target identities are validated before
the update workflows proceed. Unknown keys and invalid values are rejected.
Target names must match exactly; partial, prefix and fuzzy matching is not
supported. Ambiguous names are rejected. Templates are never update targets:
they are clone/template sources, not application-update helpers. See
[CLI target selection](../cli/README.md).

Manual terminal commands may request decisions during preflight, including
resource authorization and the optional Forge self-update. The update stages
themselves use noninteractive package-manager and updater options. Unresolved
requirements prevent updates rather than prompting during a mutating stage.
A failed LXC is reported as failed, with eligible recovery attempted before
continuing to subsequent targets. Automatic host rollback is unsupported.
See [LXC updates](../lxc/README.md) and [bulk workflows](../workflows/README.md).

Scheduled updates require their own explicit authorization and never widen
scope based on manual settings. Empty scheduled settings authorize nothing.
Neither systemd timer is installed or enabled automatically. The independent
[daily check timer](../../systemd/README.md#daily-advisory-check-and-notifications-chk04)
uses automatic check scope, not the scheduled update allowlist. Its local
calendar is configured through systemd rather than a new Forge setting.
See [scheduled execution](../../systemd/README.md). Manual persistent sessions
can be reattached with `forge back`; unsupported persistence aborts before
updates. Scheduled updates and other CLI commands do not use tmux.

The temporary CPU/RAM settings specify minimums, never reductions of existing
limits. A zero value leaves that resource unchanged. Temporary increases are
restored before health checks or rollback and on normal exit; permanently
authorized increases remain in place. See [LXC resource management](../lxc/README.md).

Host backup storage is derived from the single distinct applicable Proxmox
backup storage. Archives are written under its `pve/` directory; failure to
create and validate the required backup prevents the host update. Mandatory
backup paths, optional local configuration, legacy scripts when present,
and the handling of missing additional paths are documented in
[Backup and recovery](../backup/README.md). LXC backup settings remain
authoritative in Proxmox; Forge uses only the exact same-run recovery archive,
does not create persistent update snapshots and does not destroy existing
snapshots to enable rollback.

Functional health scripts run inside the guest after generic checks and during
post-rollback validation when applicable. A missing target directory adds no
checks. Disabling `HEALTH_CHECK` disables generic and functional checks during
the regular update health stage. See [functional checks](../../health.d/README.md)
and [update hooks](../../hooks.d/README.md).

Final notifications use the host's existing Proxmox root-mail routing and
notification matchers, without Forge-managed SMTP credentials or recipients.
The master switch overrides both notification policies. The manual update
version-check switch does not disable the independent explicit
`forge self-update [BRANCH]` command. See [CLI documentation](../cli/README.md).

`LOG_KEEP` applies independently to timestamped LXC logs, general run logs,
and each host common/error stream (active file included). File locations,
rotation and language-independent technical records are described in
[Logging](../logging/README.md).
