# APT domain

APT-specific operations and observations are shared by the host and LXC workflows without mixing package management with runtime or result orchestration.

| Component | Responsibility |
| --- | --- |
| `commands.sh` | Target-specific upgrade operation and noninteractive package update sequence. |
| `availability.sh` | Guarded strict index refresh, dpkg audit and dry-run availability decision. |
| `index-fingerprint.sh` | Optional read-only evidence for safe reuse of a refreshed LXC package index. |
| `held-packages.sh` | Guarded read-only inspection of explicitly held packages with newer candidates. |
| `state.sh` | Installed package snapshots, state comparisons and measured upgrade counts. |

Host and LXC OS stages retain their execution guards and target-specific behavior. Preflight and application availability delegate APT checks here. The separate `../results/apt.sh` observer owns the before/after observation lifecycle, held-package stage reporting, warnings and bulk result publication. No cache policy, package command, validation, exit code or lock boundary is changed.
