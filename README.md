# Forge

**Reliable Update Orchestration for Proxmox VE**

Forge is a Bash-based update orchestrator for a local **Proxmox VE 9 / Debian 13** host and its LXC containers. It discovers available updates, updates and verifies systems, creates recovery backups, and reports real failures without hiding them behind a successful rollback.

The [feature checklist](FEATURE_CHECKLIST.md) tracks implemented capabilities, acceptance status and future work. The [changelog](CHANGELOG.md) records changes grouped by Git version.

## Current capabilities

- **Advisory update discovery:** standalone checks for pending host/LXC package upgrades, application updates and Debian release candidates, with separate warnings for incomplete evidence and no update installation.
- **Host and LXC updates:** APT package updates, Community Scripts application updaters (`/usr/bin/update`), optional per-LXC hooks and `apt-get autoremove`.
- **LXC distribution migration:** manual adjacent Debian release upgrades on reviewed paths, explicit per-target consent, installer compatibility evidence, final APT validation and full same-run backup/recovery coverage. See [distribution release upgrades](lib/lxc/os/README.md); disposable-guest migration, refusal and automatic recovery verified; broader combined-output acceptance is pending.
- **Selection and lifecycle:** running LXCs and optionally stopped LXCs in automatic runs; one or several explicit VMIDs/hostnames in a single command (including stopped LXCs with temporary startup and original-state restoration); exclusions and scheduled allowlists.
- **Backup and recovery:** Proxmox-job-based `vzdump` recovery archives for guests, optional automatic restore after eligible LXC failures, and Forge-created host configuration backups. Host rollback is not supported.
- **Preflight and verification:** disk/memory checks, backup/restore safety validation, optional temporary CPU/RAM increases for LXC updates, service and functional health checks, reboot-needed detection and LXC `fstrim`.
- **Results and diagnostics:** per-target and per-run logs, configurable retention, elapsed times, actual APT upgrade counts, detected application versions, actionable errors, and `forge status` / `forge history` (including JSON output).
- **Console experience:** compact live progress for interactive manual updates; `FORGE_OUTPUT_MODE=full` restores detailed terminal output without changing the stored logs.
- **Languages (F246):** English by default, optional Spanish using `LANGUAGE=es` in `forge.conf`, with stable technical records and JSON.
- **Execution safety:** a single global lock, optional reattachable manual update sessions through `tmux` and `forge back`, and protected self-updates from Git.
- **Automation and notifications:** independent opt-in systemd timers for authorized updates and daily availability checks (disabled until installed/enabled), with configurable root-mail notifications through existing Proxmox mail routing.
- **Tests:** automated unit/integration regression tests in `tests/`, executed through GitHub Actions, alongside selected real-host acceptance checks.

## Checking available updates

Inspect all eligible targets or select the host or specific containers:

```bash
forge check all
forge host check
forge lxc check all
forge lxc check 103 105
```

Checks reuse the same discovery probes as update preflight. The report lists only targets with confirmed pending updates and shows unavailable evidence separately. An incomplete check returns a nonzero exit status even when it reports confirmed updates. Debian release candidates are advisory; migration compatibility and recovery prerequisites are evaluated only in the protected update workflow.

Append `--notify` to any check command to send one consolidated availability email when confirmed updates exist and `EMAIL_NOTIFICATIONS=true`. The independent, opt-in [daily check service and timer](systemd/README.md#daily-advisory-check-and-notifications-chk04) run `forge check all --notify` without authorizing or installing updates. The calendar defaults to 08:00 Europe/Madrid and can be overridden locally. See the [CLI reference](lib/cli/README.md#checking-available-updates) for scope, report and exit-status details.

Forge does not provide CVE reporting, per-package selection or an exact pre-authorized update plan.

Not currently supported: QEMU VM updates, remote/SSH host updates, cluster orchestration, a Web UI, automatic Proxmox host rollback/reboot, or arbitrary host-level hooks (LXC phased hooks are supported).

## Repository layout

```text
proxmox-forge/
├── forge                       # Public CLI and runtime entry point
├── forge.conf.default          # Tracked default configuration
├── forge.conf                  # Optional local overrides (Git-ignored)
├── FEATURE_CHECKLIST.md        # Feature and acceptance history
├── CHANGELOG.md                # Versioned changes
├── AGENTS.md                   # Contributor and coding-agent instructions
├── README.md
├── lib/
│   ├── README.md               # Internal architecture and domain boundaries
│   ├── applications/           # Community Scripts identity, definitions and versions
│   ├── apt/                    # Shared host/LXC package management
│   ├── backup/                 # Host/LXC backup and restore, job and storage policy
│   ├── cli/                    # Bootstrap, dispatch, session and help
│   ├── config/                 # Configuration loading and validation
│   ├── host/                   # Local host update coordinator
│   ├── i18n/                   # Translation lookup and language catalogues
│   ├── logging/                # Stream capture, structured events and retention
│   ├── lxc/                    # Guest update/recovery and functional domains
│   │   ├── checks/
│   │   ├── os/                 # Internal distribution-release discovery
│   │   ├── resources/
│   │   ├── scripts/
│   │   ├── targets/
│   │   └── update/
│   ├── notifications/          # Final-result email delivery
│   ├── postflight/             # Reboot indicators
│   ├── discovery/              # Shared routine-update observations
│   ├── preflight/              # Capacity checks and update-availability gate
│   ├── results/                # Observations, records, classification and history data
│   ├── runtime/                # Lock, runtime state and persistent sessions
│   ├── ui/                     # Help, progress, tables and history presentation
│   ├── workflows/              # Scope authorization and bulk orchestration
│   ├── self-update.sh          # Guarded Git checkout revision selection
│   └── version.sh              # Shared annotated-tag version reporting
├── health.d/                   # Local per-LXC functional checks
├── hooks.d/                    # Local per-LXC phased update hooks
├── scripts.d/                  # Legacy migration directory; no new scripts
├── systemd/                    # Independent optional update/check units and timers
├── tests/                      # Automated regression tests
└── .github/workflows/          # CI validation
```

See [internal architecture](lib/README.md) for the execution flow, ownership of shared state, and the division between orchestration, domain operations, and presentation.

Forge runs directly from its checkout; there is no application installer or always-on web service. The optional systemd components only enable explicitly authorized scheduled updates, advisory availability checks or short-lived persistent manual sessions.

## Installation / checkout

The expected checkout location is `/opt/proxmox-forge`. Run as `root` on the Proxmox host:

```bash
cd /opt
git clone git@github.com:ragnarlotus/proxmox-forge.git
cd /opt/proxmox-forge
./forge validate-config
```

The checkout requires Git authentication appropriate for its configured remote. A read-only deploy key is sufficient for updates; Forge does not need Git write access on the Proxmox host.

Put host-specific overrides in the Git-ignored `forge.conf`, not `forge.conf.default`. Inspect the effective configuration with `./forge show-config`.

An optional symlink makes `forge` available on `PATH`:

```bash
ln -s /opt/proxmox-forge/forge /usr/local/bin/forge
```

The launcher resolves this symlink to the real checkout before loading internal files.

## Updating Forge itself

```bash
forge self-update
```

By default this fast-forwards to the latest commit of `main`. Explicit Git branches retain the fast-forward policy; an annotated version tag (`v1.2.0`) or unambiguous commit ID can select an exact older or newer revision in the verified remote `main` history. `forge --version` reports the installed tag or commit. Exact revisions use the local managed `forge-revision` branch, preserving existing branch tips. Tracked local changes, unexpected remotes, divergent local history and local file collisions block the operation. Git-ignored local configuration and scripts remain untouched. See the [CLI reference](lib/cli/README.md#forge-self-update-revision) for details.

With `CHECK_FORGE_UPDATES_BEFORE_UPDATE=true` (the default), interactive manual updates check for a newer Forge `main` revision and ask whether to self-update first, skip that version or cancel. Scheduled and noninteractive updates do not prompt or self-update. The existing global lock prevents self-updating during another Forge execution.

For commands and output modes, see the [CLI reference](lib/cli/README.md). For version numbers and tag publication, see [Release workflow](#release-workflow).

## Release workflow

Forge uses annotated Git tags named `vMAJOR.MINOR.PATCH` as its sole version authority. There is no package manifest, version file, build or ZIP to publish. Choose MAJOR for incompatible changes, MINOR for backward-compatible features and PATCH for backward-compatible fixes. Keep `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) current, move its entries into the selected version heading with the release date, and merge that documentation through the usual PR and CI process. A prepared changelog heading is not a published release until its tag exists.

From a maintainer checkout with write access, on the exact verified `main` commit to be released:

```bash
git switch main
git pull --ff-only
git tag -a v1.0.0 -m "Forge v1.0.0"
git push origin refs/tags/v1.0.0
```

The first version uses `v1.0.0`; later releases choose their number explicitly. Tag only a clean, CI-approved `main` commit matching the changelog entry. Never move or reuse a published tag. GitHub Releases and attached assets are optional and not required for deployment. Proxmox checkouts need only read access.

## Documentation

| Section | Description |
| --- | --- |
| [Architecture](lib/README.md) | Internal domains, execution flow and implementation boundaries |
| [CLI](lib/cli/README.md) | Commands, interactive progress, results and self-update |
| [Configuration](lib/config/README.md) | Defaults, local overrides, validation and options |
| [Languages](lib/i18n/README.md) | English/Spanish presentation, translation catalogues and technical output |
| [Backup and recovery](lib/backup/README.md) | Host backup/restore and the **LXC recovery policy** |
| [Runtime and safety](lib/runtime/README.md) | Global lock and **persistent manual updates (F131)** |
| [Host update](lib/host/README.md) | Local Proxmox host update and reboot notices |
| [LXC](lib/lxc/README.md) | Guest selection, lifecycle, updates and maintenance |
| [Workflows](lib/workflows/README.md) | Full, explicit-target and scheduled bulk runs; failure handling |
| [APT](lib/apt/README.md) | Shared host/LXC package operations and measurements |
| [Applications](lib/applications/README.md) | Community Scripts inspection, version and changelog metadata |
| [LXC resources](lib/lxc/resources/README.md) | Resource planning, authorization and adjustments |
| [Results and history](lib/results/README.md) | Authoritative records, outcomes and history JSON |
| [Presentation](lib/ui/README.md) | Console, history, help and shared renderers |
| [Logging](lib/logging/README.md) | Full logs, retention and console capture |
| [Optional scheduling](systemd/README.md) | Independent authorized-update and daily advisory-check services and timers |
| [Hooks](hooks.d/README.md) | Per-LXC pre-update, update and post-update hooks |
| [Functional health checks](health.d/README.md) | Optional per-LXC service/application verification |
| [Legacy scripts](scripts.d/README.md) | Migration to phased hooks |

### Community Scripts resource requirements

Forge checks CPU, RAM and total rootfs capacity against the official Community Scripts application defaults for every selected guest. Manual interactive updates ask for consent to necessary permanent increases before any update or persistent session begins (default: no). Scheduled and noninteractive updates skip under-provisioned guests without changing their limits. Refusal or failed official requirement discovery skips that guest; other eligible guests continue. Approved increases are protected by the existing backup/recovery workflow, and the temporary resource settings remain independent acceleration floors. The result table and configured notification policy include the resource-based skip reason and available current/required values.
