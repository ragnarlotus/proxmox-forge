# Application domain

Read-only Community Scripts inspection and application metadata are independent of result presentation:

| Component | Responsibility |
| --- | --- |
| `launcher.sh` | Inspect the guest launcher once, validate its identity and parse metadata. |
| `metadata.py` | Parse launcher and official definition text without executing it. |
| `definitions.sh` | Fetch canonical definitions, apply rename fallback, reuse the private run cache and resolve repository URLs. |
| `versions.sh` | Observe installed native package/binary versions and release markers. |
| `mechanisms.py` | Identify literal release guards, the primary installed marker, unsupported mechanisms and transitional APT evidence requirements. Pure definition interpretation. |
| `apt_packages.py` | Identify literal APT update mechanisms and verified installed application packages; observe advisory candidates using the shared refreshed indexes and read-only simulation. |
| `legacy.py` | Existing reviewed application-specific definitions and APT requirements, retained only until replaced. |
| `releases.py` | Observe installed and available releases from shared mechanism evidence; run the existing read-only transitional adapters. |
| `availability.sh` | Guarded application availability, report evidence or installed-version-only inspection. |
| `resources.sh` | Guarded extraction of application resource defaults, evaluating only the existing declaration block inside the guest. |

The LXC resource planner sources only launcher inspection. Application availability uses launcher, definition and version libraries; resource discovery uses launcher and definition libraries. The separate `../results/application.sh` observer uses those libraries to compare before/after versions, interpret successful stage log evidence, and publish results. Actual application updates remain guarded stages in `../lxc/update/application.sh`. The owning runtime retains responsibility for cache creation, authenticated handoff and cleanup. See [internal architecture](../README.md) for the relationship with preflight, LXC resources and results.

## Shared inspection and definition cache

One read-only inspection of the installed launcher supplies both application availability and Community Scripts resource discovery within preflight. The bounded record distinguishes absence, unreadable or malformed official launchers, unrelated launchers, executability and additional updaters. Resource detection still checks readable non-executable official launchers; additional updaters keep availability indeterminate. The identified application (even if its version is unknown) is carried in the locked plan for result collection. An unrelated executable launcher is recorded as such; it is not parsed a second time. No public command or persistent cache is introduced.

The three official-definition consumers (availability, resource defaults and changelog metadata) share one canonical download per candidate name within the same Forge execution. The CLI owns a private temporary directory under `/run/proxmox-forge/<run_id>/community-scripts/` (directories 0700, files 0600). Successful downloads and negative results are reused; only HTTP 404 permits the existing rename fallback. A network failure remains indeterminate for availability and blocks unknown resource requirements, rather than silently retrying with a different script. GitHub release API requests remain separate. Only the application header may be evaluated, inside its guest, for resource discovery as before; the full cached definition is never sourced or executed by Forge. The official updater continues to retrieve its own script independently.

## Mechanism identification

Availability (preflight and check reports) and fresh installed-version observations interpret the same canonical definition through `mechanisms.identify`. Its evidence identifies APT mechanisms and literal release guards (marker, repository, pin and prefix), the unambiguous primary marker, the installed-marker fallback where applicable, unsupported update mechanisms, and any matching transitional reviewed adapter. A marker or repository declaration is not by itself proof of installation; the corresponding guest evidence is still required.

When only the application condition is enabled, the existing guarded APT probe uses the classifier's prerequisite decision. If package availability is already known, reuse that observation. Generic APT discovery requires evidence from the canonical updater definition, so an unavailable definition cannot trigger an APT refresh based on an application name. The remaining mixed legacy adapters still retain their previous prerequisites. The pure classifier never executes a definition and performs no network or guest operations.

A literal `uv tool install` or `uv tool upgrade` is currently identified as an unhandled mechanism: a current GitHub release guard cannot establish that the entire updater is current, and an ambiguous dependency marker cannot establish the primary app version. A confirmed pending component remains pending. Older definitions without release guards retain the canonical marker convention only if no unsupported mechanism was recognized. This is intentionally bounded static inspection, not a complete shell analyser or a Python package update detector.

The existing native and reviewed application-specific adapters are transitional. DET02–DET05 will replace them with installation/update-mechanism probes; DET06 removes the remaining specific adapters. Do not extend the legacy dispatch or body snapshots. See the [detection roadmap](../../FEATURE_CHECKLIST.md#application-detection-roadmap-approved-2026-12-28).

## Generic APT applications (DET02)

A literal top-level package upgrade or install in the canonical update function identifies an APT mechanism. A targeted package must be corroborated by the verified launcher identity or a literal `dpkg -l` installation guard; a global package upgrade can identify a package through a matching literal package guard or the conventional `/etc/default/<slug>` file guard and the exact installed package record. Generic OS guards and unrelated dependencies do not identify an application. Forge verifies the installation guard and a unique installed `dpkg-query` record before publishing a package version; a held package retains its installed version but has indeterminate application availability.

Use the existing strict APT refresh (never automatically accept repository identity changes), and reuse its status/indices. For a known global no-upgrade result, reuse the observation; when further evidence is needed, simulate the actual global upgrade operation (including new dependencies for `apt upgrade`) or the targeted installed-package upgrade. A candidate requires the same installed package/version in the dry-run, coherent action counts and a newer Debian version, compared with `dpkg --compare-versions`. Unrelated upgrades do not establish an application candidate. This is advisory, never authorization or an installation command. Fresh final versions only inspect installed evidence, without refreshing indices.

Only the recognized flat APT command/guard subset can establish a confirmed no-op. Repository migrations, unrecognized commands, ambiguous identities and mixed mechanisms remain unknown unless a verified package upgrade is pending. A global package-only updater without an independently verified application identity may confirm no work but cannot invent an app version. APT commands inside release guards are not independent APT checks. This is bounded interpretation, not a general shell parser. The former Plex, Audiobookshelf and generic Debian-specific adapters and their APT prerequisite mappings have been removed; unresolved mixed/native legacy adapters remain transitional.

## Installed version sources

For an identified APT application, the shared definition and installed package evidence provide the same version source for check, preflight and fresh result observations. The remaining native version adapters include Caddy and Vaultwarden (binary), Pi-hole (Core version), and Docmost and Immich (installed application package metadata). For other supported mechanisms, literal release guards identify the installed-version marker. An exact slug match takes priority; a single unambiguous alternative marker is also supported. Multiple ambiguous or unsupported guards do not justify guessing a version. The same selection is used by availability and fresh before/after observations; a pending or invalid marker is not a verified version. Older definitions without recognized mechanisms retain the canonical marker convention. The existing WGDashboard availability adapter contributes the release tag only when its verified commit matches the installed Git HEAD; fresh observations use the same check. A remote release tag alone is not proof of installation. See [application observations](../results/README.md#application-observations-f222) for observation timing and reuse.

## Changelog metadata

The application observer requests metadata only for a verified application version change that survives a successful update. It uses the official Community Scripts `ct/<slug>.sh` definition, not an application URL supplied by a local updater or inferred from the slug.

- `definitions.sh` uses bounded HTTPS requests (3-second connection timeout, 10-second total timeout, 1 MiB maximum response) and the existing private per-run definition cache. The same definition or recorded fetch failure is reused by availability, resource requirements and result collection. Rename fallback is attempted only after an HTTP 404; other errors stop lookup.
- `metadata.py` examines comment lines in the first 40 lines of the definition. It considers the first `Github:` and `Source:` entries and returns the valid single-token HTTP(S) Github URL first, otherwise the valid Source URL, otherwise `-`. Downloaded header text is not executed for this lookup.
- The resulting `app_repository` is an application metadata link, not a guarantee of release notes, a live URL or a particular repository. A Source link may be a website. Missing metadata is not an update failure.

The final table displays the link only for successful LXC updates with verified unequal application versions; if the link is missing it displays `-`. All other targets leave Changelog empty. See [final results table](../ui/README.md#final-results-table).

The OS migration preflight also uses the same canonical definition cache. The `installer-os` metadata mode recognizes simple literal `var_os`/`var_version` header declarations and distinguishes overridable defaults from fixed selectors; complex layouts remain unknown and are never evaluated on the host. See [OS migration policy](../lxc/os/README.md).

CHK01 adds internal report mode to the same guarded application probe. It does not return early merely because a different component is pending: the primary, unambiguous release guard can supply a verified `app_candidate` when its release differs from the installed marker. Generic APT evidence can supply a primary package candidate; remaining reviewed adapters can provide their existing evidence, such as Pi-hole Core metadata. A dependency-only change can be pending without an app candidate; missing/ambiguous evidence and maintenance-only updater prerequisites remain unknown in reports. Candidate evidence is advisory and not an observed installed-version change. The original availability and version-only modes keep their exit/metadata contracts and early-exit behavior.
