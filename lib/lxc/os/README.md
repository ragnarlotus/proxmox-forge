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

## Approved roadmap

- OS01: release detection (implemented internally; not yet connected to update execution).
- OS02: validate repositories, requirements, supported migration paths and application compatibility. Unknown or unsupported evidence must not authorize migration; never rewrite third-party repositories indiscriminately.
- OS03: integrate explicit per-target authorization into existing foreground preflight, before the no-update decision and persistent handoff. Decline or unavailable migration must not suppress existing package/application updates.
- OS04: protect approved adjacent-release upgrades with existing same-run backup/recovery. No scheduled or unattended distribution migration.
- OS05: final persisted OS observations, functional verification, integrated tests and documentation.

Until the later phases are implemented and validated, the existing CLI and update workflow remain unchanged. No distribution migration is performed.
