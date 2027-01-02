# Forge

**Reliable Update Orchestration for Proxmox VE**

Forge is a command-line tool that checks for available updates and safely updates a local **Proxmox VE 9 / Debian 13** host and its LXC containers. It creates recovery backups, verifies systems after updates and reports the actual outcome, including failures followed by successful recovery.

## Current capabilities

- **System updates:** update APT packages on the host and in LXC containers, with optional removal of unused packages.
- **Application updates:** use the installed Community Scripts updater to update supported LXC applications.
- **Update discovery:** list pending package and application updates and Debian/Ubuntu release candidates without installing them.
- **Distribution upgrades:** upgrade eligible Debian containers to the next supported major release, with explicit authorization and protected recovery.
- **Target selection:** update the host, individual containers or all eligible targets. Explicitly selected stopped containers may be started temporarily and are returned to their original state.
- **Backup and recovery:** create host configuration backups and LXC recovery archives using existing Proxmox backup jobs. Eligible LXC failures can trigger automatic restoration.
- **Safety and verification:** check resources and capacity before updates, prevent concurrent Forge executions, verify guest health and report restart requirements.
- **Custom update hooks:** run your own scripts inside each LXC before built-in updates, in a separate update phase (even when no built-in update is needed), or after a verified built-in change. Use them to maintain applications not covered by Community Scripts, with optional read-only version detectors. See [LXC hooks](hooks.d/README.md).
- **Functional health checks:** verify individual applications and services after updates with optional per-LXC checks. See [functional health checks](health.d/README.md).
- **Reporting:** view live progress, actual package and application version changes, results, errors and retained execution history.
- **Automation:** optionally schedule unattended updates or daily checks, with email notifications via existing Proxmox mail routing.
- **Languages:** English (default) and Spanish.

Forge does not update QEMU VMs, remote hosts or clusters. It does not automatically reboot or roll back the Proxmox host, provide a web interface, run arbitrary host-level hooks, or offer CVE reporting and per-package update selection.

## Installation / checkout

Forge runs directly from its Git checkout; no separate installer or service is required. Run as `root` on the Proxmox host:

```bash
cd /opt
git clone git@github.com:ragnarlotus/proxmox-forge.git
cd /opt/proxmox-forge
./forge validate-config
```

A read-only deploy key is sufficient for Git access on the Proxmox host.

Keep local settings in `/opt/proxmox-forge/forge.conf`, not the tracked defaults file. See [configuration](lib/config/README.md) for available settings.

Optionally make the command available from any directory:

```bash
ln -s /opt/proxmox-forge/forge /usr/local/bin/forge
```

The commands below assume this symlink; otherwise use `./forge` from the checkout.

## Checking available updates

```bash
forge check all
forge host check
forge lxc check all
forge lxc check 103 105
```

Only targets with confirmed available updates appear in the report. Warnings are listed separately, including incomplete observations. Debian release candidates still require compatibility and recovery checks before migration; Ubuntu release discovery is advisory only.

To request an email, use `forge check all --notify` with email notifications enabled. Configure the independent daily [check timer](systemd/README.md#daily-advisory-check-and-notifications-chk04) to receive reports automatically, without installing updates.

## Updating the host and containers

```bash
forge host update
forge lxc update 103 105
forge lxc update all
forge update all
```

For all command options, target selection and result handling, see the [CLI reference](lib/cli/README.md). Separate [scheduled updates](systemd/README.md) can be configured explicitly.

### Community Scripts resource requirements

Forge compares the configured CPU, RAM and root filesystem capacity of eligible Community Scripts-managed containers with official application requirements.

- **Interactive updates:** ask for authorization before permanently increasing insufficient resources.
- **Unattended updates:** skip containers that require authorization to increase their resources.
- **Refused or unavailable requirements:** skip the affected container and continue with other eligible targets.

Approved increases are covered by the backup and recovery workflow. Optional temporary CPU and RAM increases are independent of these requirements. See [LXC resource management](lib/lxc/resources/README.md) for details.

## Updating Forge itself

```bash
forge self-update
forge --version
```

Forge can update to the latest code on `main` or switch to a specific published version while preserving local configuration and scripts. See [self-update options](lib/cli/README.md#forge-self-update-revision).

## Documentation

| Guide | Description |
| --- | --- |
| [CLI](lib/cli/README.md) | Commands, target selection, output and history |
| [Configuration](lib/config/README.md) | Settings and local overrides |
| [Host updates](lib/host/README.md) | Proxmox host updates and reboot notices |
| [LXC updates](lib/lxc/README.md) | Guest selection, lifecycle and updates |
| [Distribution upgrades](lib/lxc/os/README.md) | Debian release migration, authorization and recovery |
| [Backup and recovery](lib/backup/README.md) | Host configuration backup and restore, LXC recovery |
| [LXC resources](lib/lxc/resources/README.md) | Resource requirements and adjustments |
| [Scheduling and notifications](systemd/README.md) | Automated update and check services and timers |
| [Hooks](hooks.d/README.md) | Per-LXC custom update scripts |
| [Functional health checks](health.d/README.md) | Application and service verification |
| [Persistent update sessions](lib/runtime/README.md#persistent-manual-update-sessions-f131) | Reconnect to an active update |
| [Logs](lib/logging/README.md) | Execution logs and retention |

For technical documentation, see the [internal architecture](lib/README.md). The [changelog](CHANGELOG.md) records versioned changes, and the [feature checklist](FEATURE_CHECKLIST.md) tracks development and acceptance history.
