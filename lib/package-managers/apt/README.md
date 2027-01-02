# APT domain

APT-specific operations and observations are shared by the host and LXC workflows without mixing package management with runtime or result orchestration.

| Component | Responsibility |
| --- | --- |
| `update.sh` | Guarded host/LXC package update entry point, including optional LXC index reuse. |
| `commands.sh` | Target-specific upgrade operation and noninteractive package update sequence. |
| `availability.sh` | Guarded strict index refresh, dpkg audit and shared dry-run upgrade evidence and independent autoremove simulation. |
| `index-fingerprint.sh` | Optional read-only evidence for safe reuse of a refreshed LXC package index. |
| `held-packages.sh` | Guarded read-only inspection of explicitly held packages with newer candidates. |
| `state.sh` | Installed package snapshots, state comparisons and measured upgrade counts. |
| `release_sources.py` | Read-only legacy/deb822 source syntax parsing; the [Debian module](../../lxc/os/debian/README.md) owns its archive and migration policy. |

Host and LXC package stages use the same guarded entry point and retain target-specific behavior. New runs record `packages_update`; retained logs keep their original `os_update` identifier and remain readable. Preflight and application availability delegate APT checks here. The separate `../../results/apt.sh` observer owns the before/after observation lifecycle, held-package stage reporting, warnings and bulk result publication. See [internal architecture](../../README.md) for the calling workflows and [result data](../../results/README.md) for final measurements.

The shared `availability.sh TARGET` operation performs a strict refresh and the target-specific upgrade simulation, returning 0 for a positive upgraded-package count, 1 for zero upgrades, and 2 for unknown. Its validated summary provides upgraded, newly installed, removed and kept-back counts plus whether the simulation plans any actions. Guest index evidence remains an optional preflight optimization. Check reports only upgrades. Preflight independently considers other planned actions and, when needed, explicitly requests `availability.sh TARGET maintenance` (autoremove simulation on already refreshed indexes). This preserves the protected package-maintenance policy without changing the version observation supplied to application detection. Prospective counts are not actual installed-package result records.

Application discovery reuses the guarded refresh and its index fingerprint. The [generic application mechanism probe](../../applications/README.md#generic-apt-applications-det02) verifies installed package identity and, when needed, simulates the updater's literal package operation against the already-refreshed indexes. It never refreshes independently or installs packages.
