# APT domain

APT-specific operations and observations are shared by the host and LXC workflows without mixing package management with runtime or result orchestration.

| Component | Responsibility |
| --- | --- |
| `update.sh` | Guarded host/LXC package update entry point, including optional LXC index reuse. |
| `commands.sh` | Target-specific upgrade operation and noninteractive package update sequence. |
| `availability.sh` | Guarded strict index refresh, dpkg audit and dry-run availability decision. |
| `index-fingerprint.sh` | Optional read-only evidence for safe reuse of a refreshed LXC package index. |
| `held-packages.sh` | Guarded read-only inspection of explicitly held packages with newer candidates. |
| `state.sh` | Installed package snapshots, state comparisons and measured upgrade counts. |
| `release_sources.py` | Read-only legacy/deb822 source parsing and reviewed Debian archive layout checks for [distribution migration](../lxc/os/README.md). |

Host and LXC package stages use the same guarded entry point and retain target-specific behavior. New runs record `packages_update`; retained logs keep their original `os_update` identifier and remain readable. Preflight and application availability delegate APT checks here. The separate `../results/apt.sh` observer owns the before/after observation lifecycle, held-package stage reporting, warnings and bulk result publication. See [internal architecture](../README.md) for the calling workflows and [result data](../results/README.md) for final measurements.
