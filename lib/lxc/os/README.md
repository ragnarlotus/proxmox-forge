# LXC distribution release upgrades

A distribution release upgrade changes the installed OS major version, unlike the existing APT package-update stage. It is independent of the Proxmox host's Debian version.

## OS01: read-only discovery

`releases.py` is an internal observation helper, not a public Forge command. It accepts a batch of `VMID OS_ID OS_VERSION` triples from existing full LXC inspection (`checks/get-info.sh ... all`). Callers own guest selection and lifecycle. The helper does not execute `pct`, start guests, read host OS identity, change APT sources or install packages.

The Debian adapter reads the official HTTPS `https://deb.debian.org/debian/dists/stable/Release` metadata. It checks the origin, label, suite, numeric version and codename and uses the major number, ignoring point-release differences. One invocation fetches metadata at most once, including when a fetch fails; no persistent cache or version mapping exists. Unsupported distributions and unknown installed OS/version do not trigger downloads. This is advisory discovery over HTTPS, not independent archive-signature verification or evidence of migration compatibility.

For each VMID, it emits a space-delimited observation with `vmid`, `os_id`, `os_version`, `os_release_status`, `stable_version`, `stable_codename`, `target_version`, `target_codename` and `reason`. Unavailable fields are `-`; unknown installed evidence is `unknown`.

| Status | Meaning |
| --- | --- |
| `available` | Installed Debian major is exactly one release behind stable; reports candidate version and codename. |
| `current` | Installed major matches stable; point releases remain package updates. |
| `intermediate_required` | Stable is more than one major ahead; no direct migration target is proposed. |
| `ahead` | Installed major is newer than stable; no downgrade is offered. |
| `unsupported` | No adapter exists for the distribution. |
| `unknown` | Installed identity/version, metadata or transport could not be established. Never treated as current or as migration authorization. |

For example, with stable major 13, Debian 12 reports `available`, Debian 13 reports `current`, and Debian 11 reports `intermediate_required`. Only adjacent current-stable candidates are exposed at this stage. Future releases are discovered from metadata, but support for each migration path remains subject to compatibility validation.

## OS02: preliminary compatibility review

`compatibility.sh CANDIDATE INFO MIN_ROOT_DISK_FREE_MB MIN_RAM_AVAILABLE_MB` is a guarded, internal read-only observer. Supply the OS01 candidate record and full existing LXC inspection record for the same running guest, plus the effective existing capacity thresholds. The only reviewed migration path is Debian 12/bookworm to 13/trixie, based on the [Debian 13 release notes](https://www.debian.org/releases/trixie/release-notes/upgrading.html). Future stable detection remains dynamic; migration paths require separate review.

The observer reuses the installed OS, package-manager, dpkg/process and capacity evidence. One bounded guest inspection verifies OS identity, APT paths, holds, pinning, architecture and active source files. Both traditional `.list` and deb822 `.sources` formats are recognized. It accepts a limited, reviewed subset of official Debian archive layouts with the installed codename and security/updates suites. Unsupported options, aliases, backports, mixed releases, nonstandard paths, unverified archives (including third-party repositories), held packages, pinning, multiarch and insufficient or unavailable prerequisites prevent automatic migration. Disabled deb822 paragraphs and commented legacy lines are ignored. No source rewriting, package unholding, index refresh, application updater execution or package changes take place. Repository URLs and raw configuration are not emitted in the result.

The result reports `os_compatibility=blocked|unknown|review_required`, `vmid`, reason codes, held package names and `application_compatibility=unknown`. `review_required` means initial system/package prerequisites passed, not that the migration is safe. An official application installer or target archive alone cannot prove compatibility of an existing application, external data, or services. Application compatibility must be established separately before consent; unknown evidence never authorizes migration. Final package resolution, actual migration-specific capacity, removal review and recovery coverage must also be verified before protected execution.

Existing routine package/application updates remain unaffected. The observer is not yet invoked by the update workflow.

## Approved roadmap

- OS01: release detection (implemented internally; not yet connected to update execution).
- OS02: preliminary migration compatibility observer implemented internally. Application compatibility and migration-specific package resolution must be established before authorization/execution; unsupported or unknown evidence cannot authorize migration.
- OS03: integrate explicit per-target authorization into existing foreground preflight, before the no-update decision and persistent handoff. Decline or unavailable migration must not suppress existing package/application updates.
- OS04: protect approved adjacent-release upgrades with existing same-run backup/recovery. No scheduled or unattended distribution migration.
- OS05: final persisted OS observations, functional verification, integrated tests and documentation.

Until the later phases are implemented and validated, the existing CLI and update workflow remain unchanged. No distribution migration is performed.
