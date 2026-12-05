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

The result reports `os_compatibility=blocked|unknown|review_required`, `vmid`, reason codes, held package names and `application_compatibility=unknown`. `review_required` means initial system/package prerequisites passed, not that the migration is safe. An official application installer or target archive alone cannot prove compatibility of an existing application, external data, or services. Application compatibility is classified separately in OS03 using the maintainer-approved installer evidence policy; unknown application evidence requires an administrator warning and explicit consent. Unknown system/package prerequisites remain blockers. Final package resolution, actual migration-specific capacity, removal review and recovery coverage must also be verified before protected execution.

Existing routine package/application updates remain unaffected. OS03 invokes the observer only for a discovered adjacent-release candidate in manual preflight.

## OS03: preflight eligibility and authorization boundary

The existing foreground resource planner calls `plan.sh` after the selected guest is running and before the routine availability gate. It reuses the full guest inspection for OS02 and holds one stable reference (including a failed lookup) in memory throughout the planning invocation. Initially stopped guests use the existing lifecycle; no second guest start or independent cache is introduced. Scheduled runs do not inspect distribution releases or solicit migration consent.

Adjacent candidates are shown in English or Spanish with their compatibility evidence and any held package names. An OS02 `review_required` outcome permits the application review. The canonical official Community Scripts definition is obtained using the existing run-local definition cache and inspected as data. Literal top-level `var_os` and `var_version` defaults matching the target are sufficient installer evidence to offer migration, not a guarantee of in-place compatibility. A fixed selector explicitly excluding the target blocks migration; a different overridable default, unrecognized/dynamic header, additional updater or absent official definition means unknown application compatibility. Unknown application compatibility is explicitly warned about and requires administrator consent. Technical blockers remain mandatory. No application-name mapping or host-side script evaluation is introduced.

The existing locked resource-plan row retains `os_decision=blocked|deferred|unknown|approved|declined`, `os_from`, `os_target`, `os_codename` and `os_reasons`. A manual interactive terminal can record explicit conditional consent, default refusal, after the original stopped state is restored. The loader validates adjacent versions and accepted evidence; scheduled execution rejects approval. The persistent worker consumes the same plan without prompting again. OS04 consumes explicit per-run consent. An approved release candidate can override a routine no-update result, but never a resource refusal. Backup, rollback and health checks must be enabled. Declined, blocked, noninteractive and unattended migrations do not override the routine gate. No consent persists across runs. No new public command or configuration key is added.

## OS04: protected migration

The authorized Debian 12→13 migration is a distinct built-in stage, after the exact same-run vzdump archive, approved resources and pre-update hooks, before the application updater. The normal package-update stage is replaced (not repeated); post-update hooks see the verified distribution change. Failure follows the existing recovery path and preserves the original exit code. The stage requires backup, rollback and health verification, a reviewed migration path and current OS02 prerequisites. The native Proxmox configuration reader checks that the actual archive covers the rootfs and all additional mount volumes. External/excluded mounts, unused volumes, device mappings, custom raw LXC configuration, pending configuration and snapshots block migration authorization. The current configuration is checked before consent; the actual archive is bound to the active locked run and checked before protected changes and immediately before migration.

The adapter refreshes official source-release indexes strictly and updates the installed release before rewriting only validated active suite tokens, preserving comments, disabled paragraphs, components, source paths and permissions. It never rewrites third-party entries or removes package holds. The target release uses a minimal APT upgrade followed by a full upgrade. Each operation is simulated, downloaded without installation, checked for disk growth plus reserve on the root filesystem, then simulated again before one no-download execution. The initial and minimal upgrades forbid removals. During the target full upgrade a removal is allowed only if a package in the actual simulated install plan explicitly Provides and Replaces the removed name. Unreviewed removals, packages kept back in full upgrades, changed APT plans, unavailable disk estimates, non-root package filesystems and unexpected sources/policy block the transaction. No autoremove or forced essential-package removal is performed. This conservative policy may refuse legitimate paths needing additional administrator review; it is not a general-purpose Debian upgrade repair engine.

The adapter verifies the installed Debian ID, version and codename, clean dpkg state, dependency consistency and no remaining full-upgrade changes before returning success. Existing application/hook/health stages then run with the new distribution. No automatic reboot is added. APT's size estimate and simulation are evidence rather than a guarantee against runtime failures; the same-run recovery archive remains mandatory.

## OS05: final persisted release and acceptance

An authorized migration observes the installed identity before the backup, checks that the installed source matches the authorized version, and observes the actual final release after all application/hook/health stages. The final installed identity must match the authorized destination or the transaction fails and attempts recovery. Failed transactions observe the actual post-recovery identity before restoring the original stopped state. Missing evidence is unknown; no extra guest is started for reporting. The existing final result, bulk handoff, history JSON/text and notification table share the optional migration identity triple described in [result data](../../results/README.md#result-contract).

Automated tests isolate Proxmox, APT and network boundaries and cover release detection, source parsing, technical blockers, consent, protected stage ordering, failed backup coverage, APT simulation changes, replacement evidence, final release mismatch, rollback and result presentation. Real acceptance is separate: first confirm the deployed commit and exercise routine/blocked/declined paths on the existing host; then use an explicitly authorized disposable Debian 12 LXC with an applicable backup job, full recovery coverage and no external archives or holds. Verify the actual installed Debian 13, functional health, final record and original guest lifecycle. Do not remove holds or rewrite a third-party source merely to make a production LXC eligible. Exercise destructive recovery only on a disposable guest with explicit approval.

## Approved roadmap

- OS01: release detection (connected to manual preflight by OS03).
- OS02: preliminary migration compatibility observer implemented internally. System/package prerequisites remain mandatory; application evidence follows OS03 policy and migration-specific checks remain required before execution.
- OS03: preflight discovery, compatibility gate, installer evidence and explicit consent integrated. Unavailable or declined migration does not suppress existing package/application updates.
- OS04: protected adjacent-release migration implemented for reviewed Debian 12→13 paths, with final APT validation and same-run archive recovery. No scheduled or unattended distribution migration. Live acceptance pending.
- OS05: final persisted OS observations, post-application/health verification, integrated tests and documentation implemented. Live functional and visual acceptance remains pending.

No live migration has been accepted yet.
