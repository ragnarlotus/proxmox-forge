# Changelog

Changes to Forge are recorded here. Versions use semantic versioning and immutable annotated Git tags. A prepared version heading becomes a published version only when its matching tag exists. See the [release workflow](MAINTAINERS.md#release-workflow).

## [Unreleased]

### Added

- Advisory Ubuntu release discovery from Canonical’s full and LTS release catalogs. Share validated distribution references across checks and manual preflight; report Ubuntu candidates in console/email without authorizing Ubuntu migration or altering routine update policy.
- Versioned Community Scripts detector library (DET04B): optional slug-based installed/available scripts fill missing generic evidence using the shared read-only detector contract, without overriding local identity, verified versions or pending work.
- Optional per-LXC read-only application version detectors (DET04A): local installed and compatible-candidate scripts take priority over a base Community Scripts launcher, share version evidence between advisory checks, preflight and final/recovered results, with custom hook eligibility now governed by the conditional policy below.

### Changed

- Separate local version detection from update hooks. Rename `RUN_HOOKS` to `RUN_UPDATE_HOOKS`, add `RUN_UPDATE_HOOKS_IF_VERSION_UNDETERMINED`, skip custom pre-update/update hooks for verified current applications, and carry the decision through the locked plan. Package/OS updates and conditional post-update hooks retain their independent behavior. Rename explicit legacy overrides before using this release.

- Separate shared LXC OS discovery and Debian-specific release, archive, compatibility and migration logic under `lib/lxc/os/debian/`. Keep APT source syntax parsing in the package-manager domain and retain existing discovery and recovery policy.
- Organize shared APT operations under `lib/package-managers/apt/` (PKG01), preserving host and LXC behavior, package observations and protected Debian migration.
- Remove remaining hardcoded application probes and reviewed updater snapshots (DET06). Move necessary Caddy, Vaultwarden, Immich and Pi-hole evidence to the isolated fallback library, preserve generic Docmost discovery, and avoid Pi-hole cache-writing version checks. The isolated Pi-hole fallback compares verified Core versions.
- Discover Node.js application versions and advisory npm candidates from literal global registry targets and verified installed metadata (DET05). Read source-project manifests without executing builds; preserve release-marker precedence and do not infer application updates from project dependency upgrades.
- Discover Python distribution versions and advisory candidates from literal pip/uv update targets and verified guest environments (DET04). Reuse installed metadata, query package-manager outdated evidence without installing or upgrading, and retain unknown for unresolved constraints or sources.
- Discover Git release-based application updates from literal updater and checkout evidence (DET03), replacing the WireGuard/WGDashboard-specific adapter. Verify exact release tag commits and reject conflicting Community Scripts marker identities; unresolved Git release evidence remains indeterminate.
- Identify APT application packages and candidates from verified updater and installed-package evidence (DET02), without Plex, Audiobookshelf or Debian-specific detectors. Reuse strict APT indexes and simulate the applicable package operation; unsupported maintenance/migration logic remains indeterminate.
- Share application mechanism identification across installed-release observations, availability and guarded APT prerequisite selection (DET01). Isolate reviewed application-specific definitions for phased replacement; treat an unhandled literal uv tool update as incomplete evidence instead of concluding the application is current from a release guard alone.

### Fixed

- Confirm current uv-managed application versions (DET07) by resolving a single primary distribution in its verified Python environment when the outdated listing omits it; require a matching pin without dependency resolution, installation or source builds. Conflicting or failed observations remain unknown.
- Unify application version observations across check and preflight (DET07): all mechanisms and local/versioned detectors share installed, available and comparison evidence; verified equality is current for both, including Pi-hole Core. Keep unknown evidence on the protected update path and independent package maintenance and required hooks in preflight policy. Preserve verified primary equality when separate components are pending.
- Verify Git release versions against the updater repository's exact tag commits without requiring identical local origin URLs (DET07), preserving discovery after repository transfers or renames.
- Limit scheduled update results, totals, email and history to the explicitly authorized host and LXCs, retaining authorized skips and failures. Manual reports and update selection are unchanged.

## [1.2.0] - 2026-12-21

### Added

- Optional daily availability check timer (CHK04): separate systemd oneshot and disabled-by-default timer invoking `forge check all --notify`, daily at 08:00 Europe/Madrid by default with a local calendar override. Uses the existing check scope, lock, email policy and journal; does not authorize or install updates.
- Optional availability emails (CHK03): append `--notify` to any check command to send one consolidated report when confirmed updates exist and `EMAIL_NOTIFICATIONS=true`. Reuse existing Proxmox root-mail delivery and the same advisory snapshot, including incomplete-check warnings.
- Advisory update discovery CLI (CHK02): `forge check all`, `forge host check`, `forge lxc check all` and explicit LXC targets. Report confirmed available package, application and Debian release updates separately from warnings, using shared selection, inspection and metadata probes without installing updates.

### Changed

- Separate shared package, application, hook and Debian release discovery from preflight update policy (CHK01), with advisory upgrade counts and verified candidate versions where available. Existing update behavior is preserved.
- Present OS migration blockers and unavailable evidence as localized, descriptive reasons rather than internal codes; list held packages once and clarify that routine updates remain unaffected. Clarify the unconditional custom-hook notice. Migration criteria and structured plan fields are unchanged.

## [1.1.0] - 2026-12-06

### Added

- Internal Debian major-release discovery (OS01) from official stable metadata, independent of host OS version.
- Preliminary Debian 12→13 migration compatibility review (OS02): read-only APT source, package hold, pinning, architecture, existing capacity and installed identity checks. Unknown or unreviewed evidence never authorizes a migration.
- Manual preflight integration (OS03): one stable reference per run, compatibility diagnostics, official installer OS evidence and explicit conditional consent. Unknown application compatibility requires a warning and administrator consent. Declined or unavailable migration preserves ordinary update behavior.
- Protected Debian major release migration (OS04): exact same-run archive coverage, final prerequisites, controlled APT suite changes, minimal/full upgrade, reviewed package replacements and installed-release verification. Existing recovery handles failures; no unattended migration.

- Persisted LXC distribution migration results (OS05): independently observed initial/final identity and authorized target in shared final records, history and notifications; final verification after application/hook/health stages and observation after recovery. Live blocked/routine, approved, declined and successful rollback paths verified on 2026-12-05/06, including final OS observations and stopped-state restoration; broader combined-output acceptance remains pending.

### Changed

- Separate the mandatory backup/automatic rollback notice from the concise, version-specific OS migration consent question and shorten the authorization confirmation (English and Spanish). All technical and recovery checks remain mandatory.
- Omit the redundant OS destination from successful migration result tables when the observed installed identity matches the authorized target; retain it for failures and mismatches. Structured results and history remain unchanged.

## [1.0.0] - 2026-12-03

Initial versioned baseline of the existing Forge project. Earlier development is recorded in Git history and the [feature checklist](FEATURE_CHECKLIST.md); no retrospective release numbers are assigned.

### Added

- Protected local Proxmox host and LXC package/application updates, individual and bulk selection, optional scheduled allowlists and temporary lifecycle handling for stopped guests.
- Same-run guest backup and recovery using Proxmox backup jobs, host configuration backups, preflight capacity and availability checks, permanent resource consent, temporary resource floors, phased hooks and health verification.
- Authoritative final results, actual package upgrade counts, application version evidence and changelog metadata; retained execution history, optional JSON, compact live progress, bilingual presentation and configurable final notifications.
- Shared application release-marker detection from official Community Scripts definitions, including dynamic marker names and reuse of verified preflight version evidence.
- Guarded Git self-update with exact annotated-version and commit selection, upgrades and downgrades, and offline `forge --version`. No package or build artifact is required.
- Contributor instructions, consolidated domain documentation and automated regression tests.

### Security and compatibility

- Preserve the global execution lock, approved remote, local configuration, hooks and health scripts during self-update. Ordinary branch updates remain fast-forward-only; exact revisions use the managed local branch.
- Recovery failure or success never hides a failed update. Unknown evidence remains unknown; updates do not automatically reboot the host.
