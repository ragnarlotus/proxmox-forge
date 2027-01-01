# Application domain

Read-only local and Community Scripts inspection and application metadata are independent of result presentation:

| Component | Responsibility |
| --- | --- |
| `launcher.sh` | Inspect the guest launcher once, validate its identity and parse metadata. |
| `metadata.py` | Parse launcher and official definition text without executing it. |
| `definitions.sh` | Fetch canonical definitions, apply rename fallback, reuse the private run cache and resolve repository URLs. |
| `versions.sh` | Observe installed versions from mechanism evidence and the versioned fallback library. |
| `detectors.sh` | Locate local and versioned fallback detectors and validate the shared, bounded guest-script contract. |
| [`detectors/`](detectors/README.md) | Contributable Community Scripts detectors, keyed by verified launcher slug. |
| `mechanisms.py` | Identify literal release guards, APT, Git, Python and Node.js mechanisms, the primary installed marker, unsupported release selectors and independent updater operations. Pure definition interpretation. |
| `apt_packages.py` | Identify literal APT update mechanisms and verified installed application packages; observe advisory candidates using the shared refreshed indexes and read-only simulation. |
| `git_releases.py` | Identify literal release-target Git operations and guarded local updater delegation; verify installed checkout and remote tag commits with read-only operations. |
| `definition_shell.py` | Shared bounded shell-definition line inspection; discard literal heredoc payloads without executing definitions. |
| `python_packages.py` | Identify literal pip/uv distribution targets; observe installed package metadata and read-only registry candidates in the verified guest environment. |
| `node_packages.py` | Identify literal global npm registry targets and source-project manifests; observe installed versions and advisory npm candidates. |
| `releases.py` | Observe installed and available releases from shared mechanism evidence; distinguish advisory versions from the protected no-op decision. |
| `availability.sh` | Guarded application availability, report evidence or installed-version-only inspection. |
| `resources.sh` | Guarded extraction of application resource defaults, evaluating only the existing declaration block inside the guest. |

The LXC resource planner sources only launcher inspection. Application availability uses launcher, definition and version libraries; resource discovery uses launcher and definition libraries. The separate `../results/application.sh` observer uses those libraries to compare before/after versions, interpret successful stage log evidence, and publish results. Actual application updates remain guarded stages in `../lxc/update/application.sh`. The owning runtime retains responsibility for cache creation, authenticated handoff and cleanup. See [internal architecture](../README.md) for the relationship with preflight, LXC resources and results.

## Shared inspection and definition cache

One read-only inspection of the installed launcher supplies both application availability and Community Scripts resource discovery within preflight. The bounded record distinguishes absence, unreadable or malformed official launchers, unrelated launchers, executability and additional updaters. Resource detection still checks readable non-executable official launchers; additional updaters keep availability indeterminate. The identified application (even if its version is unknown) is carried in the locked plan for result collection. An unrelated executable launcher is recorded as such; it is not parsed a second time. No public command or persistent cache is introduced.

The three official-definition consumers (availability, resource defaults and changelog metadata) share one canonical download per candidate name within the same Forge execution. The CLI owns a private temporary directory under `/run/proxmox-forge/<run_id>/community-scripts/` (directories 0700, files 0600). Successful downloads and negative results are reused; only HTTP 404 permits the existing rename fallback. A network failure remains indeterminate for availability and blocks unknown resource requirements, rather than silently retrying with a different script. GitHub release API requests remain separate. Only the application header may be evaluated, inside its guest, for resource discovery as before; the full cached definition is never sourced or executed by Forge. The official updater continues to retrieve its own script independently.

## Mechanism identification

Availability (preflight and check reports) and fresh installed-version observations interpret the same canonical definition through `mechanisms.identify`. Its evidence identifies APT, Git, Python and Node.js mechanisms and literal release guards (marker, repository, pin and prefix), the unambiguous primary marker, the installed-marker fallback where applicable, and unsupported update mechanisms. A marker or repository declaration is not by itself proof of installation; the corresponding guest evidence is still required.

When only the application condition is enabled, the existing guarded APT probe uses the classifier's prerequisite decision. If package availability is already known, reuse that observation. Generic APT discovery requires evidence from the canonical updater definition, so an unavailable definition cannot trigger an APT refresh based on an application name. The pure classifier never executes a definition and performs no network or guest operations.

The report and protected preflight consume the same verified version evidence, but answer different questions: a confirmed primary application version match is current for `forge check`, while the preflight may skip execution only when the whole updater is known to have no work. Independent runtime setup, reinstalls or other maintenance do not invalidate a verified release comparison. Missing, ambiguous or conflicting primary release evidence still remains unknown. Confirmed independent component updates remain pending without replacing the application's version; an unverified secondary component is not an unverified primary version. Older definitions without release guards retain the canonical marker convention only if no unsupported mechanism was recognized. This is intentionally bounded static inspection, not a complete shell analyser.

DET02–DET05 provide installation/update-mechanism probes; DET04A adds explicit administrator-defined detection and DET04B adds a repository-backed fallback library. DET06 removes the remaining application-specific dispatch and exact updater snapshots. Keep necessary application-specific observations in the [detector library](detectors/README.md), never in the generic classifier. See the [detection roadmap](../../FEATURE_CHECKLIST.md#application-detection-roadmap-approved-2026-12-28).

## Local application detection (DET04A)

An enabled local `HOOKS_DIR/<VMID>/detection/installed.sh` or
`available.sh` explicitly selects the custom application, even without
an official executable launcher. The guarded availability probe uses
the shared detector contract before generic Community Scripts discovery.
The internal reserved identity `@local` is carried in the existing
advisory and resource-plan records; it is not a Community Scripts slug
and is never used to look up an official definition or changelog.
A missing counterpart or failed/invalid observation remains unknown,
not a reason to fall back to the base OS's version.

Installed observations can be reused in the locked plan even when
preflight short-circuits on an unconditional hook or package update.
Only the installed detector is needed for final results; a separate
built-in observation is retained where post-update hooks require it.
See the [local detector contract](../../hooks.d/README.md#custom-application-version-detection)
for script paths, output, exit statuses, timeouts and policy.

## Community Scripts fallback library (DET04B)

The versioned [detector library](detectors/README.md) uses the same guest
execution and validation contract as local detectors. It is selected by
the verified Community Scripts launcher slug, never the hostname. It
does not override explicit local identity, known generic installed
versions or established generic candidates. The installed fallback is
shared by preflight, check and fresh final results. The available
fallback can fill unknown availability or a missing primary candidate in
a pending report. A matching fallback release settles the advisory version
comparison even when canonical definition or APT prerequisite evidence
is unavailable.
The fallback compares application versions only; it cannot cancel
confirmed pending work or convert an indeterminate protected preflight
into a confirmed updater no-op. The generic preflight probe retains that
decision. The local detector contract and update-hook policy are
unchanged. No additional updater execution, configuration or result model
is introduced.

## Generic APT applications (DET02)

A literal top-level package upgrade or install in the canonical update function identifies an APT mechanism. A targeted package must be corroborated by the verified launcher identity or a literal `dpkg -l` installation guard; a global package upgrade can identify a package through a matching literal package guard or the conventional `/etc/default/<slug>` file guard and the exact installed package record. Generic OS guards and unrelated dependencies do not identify an application. Forge verifies the installation guard and a unique installed `dpkg-query` record before publishing a package version; a held package retains its installed version but cannot establish a protected no-op.

Use the existing strict APT refresh (never automatically accept repository identity changes), and reuse its status/indices. For a known global no-upgrade result, reuse the observation; when further evidence is needed, simulate the actual global upgrade operation (including new dependencies for `apt upgrade`) or the targeted installed-package upgrade. A candidate requires the same installed package/version in the dry-run, coherent action counts and a newer Debian version, compared with `dpkg --compare-versions`. Unrelated upgrades do not establish an application candidate. This is advisory, never authorization or an installation command. Fresh final versions only inspect installed evidence, without refreshing indices.

For a report with no verified package upgrade, require matching installed and candidate versions from `apt-cache policy` using the already refreshed indexes. This verifies version equality even when the updater includes repository migration or other maintenance; a missing or different candidate without an applicable simulated upgrade remains unknown. Only the recognized flat APT command/guard subset can establish a protected no-op. Repository migrations, unrecognized commands, ambiguous identities and mixed mechanisms retain protection unless the package/app gate independently confirms pending work. A global package-only updater without an independently verified application identity may confirm no work but cannot invent an app version. APT commands inside release guards are not independent APT checks. This is bounded interpretation, not a general shell parser. The former application-specific APT adapters and prerequisite mappings have been removed.

## Generic Git and release evidence (DET03)

A literal `git pull` with an explicit HTTPS GitHub repository and a release tag identifies a release-based Git mechanism. Forge also recognizes a literal guarded local script update with a fixed checkout directory, and the script's explicit `update` entry function selecting the GitHub latest release with a supported Python JSON/urllib expression. Community Scripts' `run_os_update` Debian branch is inspected only when the running guest is in that OS family; literal APT evidence in that branch participates in the shared prerequisite check. Forge interprets text, never executes the local updater or release selector. Unrecognized or ambiguous layouts, other Git providers/selectors and dynamic paths remain unknown.

The checkout root and HEAD must be verified against releases selected by the explicit updater repository. The local Git origin is not required to match that repository's URL: repository transfers, renames and alternative origins do not invalidate corroborated commit evidence. Only the updater's identified HTTPS repository is queried; the checkout's configured remote is not used. A local version tag is accepted only when its exact remote tag commit matches HEAD; annotated tags use the peeled commit. If HEAD equals the selected remote release commit, that tag also establishes the installed version even without a local tag. A verified different installed tag establishes pending release-target work and a version transition. With an untagged HEAD, pending work requires locally available ancestry evidence that it is behind the selected release; divergent or unverified commits remain unknown. No objects are fetched for discovery. Missing, malformed or conflicting references, including an unqualified release name colliding with a branch, retain unknown evidence. Queries use read-only Git operations and HTTPS; no fetch, pull, checkout, stash or updater execution during detection.

Only a complete supported literal fixed-tag updater can establish a Git no-op. A matching commit in a delegated, mixed or otherwise unverified updater confirms the release version for a report, not the absence of maintenance work for preflight. The WireGuard/WGDashboard-specific reviewed bodies and availability logic have been removed. No checkout path, repository or application identity is built into the detector. Multiple differing release checks for the same normalized Community Scripts marker no longer independently prove availability or identify an installed version.

## Generic Python applications (DET04)

Identify literal, independent registry distribution upgrades from `pip install --upgrade`, `python -m pip install --upgrade`, `uv pip install --python <absolute interpreter> --upgrade` and explicit `uv tool upgrade` or forced tool installation. Simple preceding literal interpreter-path assignments, unpinned extras and corroborated retry/fallback commands are supported. A primary distribution needs a unique normalized launcher identity, including separator-only aliases, or an unambiguous standalone tool identity. Release-guard dependency rebuilds, ambiguous environments, pins, requirements files, custom index arguments, project lock/sync operations and unsupported shell control flow do not establish an independent candidate. No application names or paths are built into the detector.

For uv tools, locate the installed manager using its executable or standard installation paths, discover its tool directory and verify the receipt's first requirement and exact distribution in that environment. If uv itself is missing, the conventional/configured tool directory and valid receipt can still corroborate installed metadata via the environment's Python interpreter in isolated, no-site/no-bytecode mode. No manager or interpreter is downloaded or installed during discovery. Explicit tool Python requests must match the installed interpreter before querying its candidate; receipt constraints and unsupported tool options keep candidate evidence indeterminate.

Use the actual pip/uv installed package listing and the manager's JSON outdated listing, excluding unrelated distributions and reusing each environment observation. Confirm the same installed name/version, non-editable target and a distinct newer registry candidate selected by the manager; no custom version sorter, arbitrary PyPI latest-version assumption, package imports, install, upgrade, build or source execution. Nonpersistent cache mode and no Python downloads are used. This is a package-level advisory candidate for the existing Python environment, not a complete dependency resolution or guarantee of a successful future update. An empty outdated listing alone cannot prove version equality: a distribution with no usable index release can also be omitted. For pip, report mode queries the same manager with `--uptodate` for affirmative matching primary-version evidence. uv does not provide that query, so an empty uv listing remains indeterminate. Dependencies, migrations, force-reinstalls and helper maintenance can still require the protected workflow regardless of version equality. A primary Python observation is reused by reports and fresh final version detection; unrelated dependency candidates never replace a verified application version.

## Generic Node.js applications (DET05)

Identify explicit, independent global npm registry updates from literal
`npm install -g <package>[@latest]` and `npm update -g <package>` commands,
including scoped packages, common aliases and supported literal flags.
Pins, other dist-tags, ranges, alternate source/registry/prefix arguments,
ambiguous environments and nonliteral operations remain indeterminate.
A unique installed target matching the launcher identity establishes the
primary application; other target packages may be pending without an app
candidate.

Observe the exact global installation using npm's JSON package inventory
(`ls --global --depth=0 --long --json`) and targeted `outdated` report.
Corroborate package name, installed version and global package location;
exclude links, non-registry sources, malformed or conflicting evidence from
candidate discovery. Only a strictly newer stable three-component version
with matching installed, wanted/latest and location evidence is reported.
The manager's configured registry is used, not a hardcoded repository.
npm's exit 1 can represent a positive outdated report; error diagnostics
or an invalid report remain unknown. Query once per literal executable,
with a private temporary guest cache, no lifecycle scripts or persistent
npm cache writes, and bounded timeouts. Neither npm nor Node is installed
or upgraded. Installed-only observations never query the registry.

For source builds, a literal absolute working directory followed by a
supported npm/pnpm/yarn project install or build identifies a possible
`package.json`. Read it as bounded JSON, without importing, executing or
building code. Require a uniquely matching package name and valid
version; ambiguous or dynamic directories remain unknown. An existing
verified release marker takes precedence. If the marker is unavailable,
the project manifest can supply installed evidence and, in report mode,
be compared with the verified release guard's candidate. An explicitly
pending marker cannot be overridden. A source build's dependencies do
not determine its application release; no npm registry candidate is
inferred from the manifest.

For global npm packages, an empty outdated result is not proof of
version equality. In report mode, query the identified primary package's
`npm view <package>@latest version --json` using the same private cache
policy and require an explicit matching version. Independent Node.js
maintenance keeps protected no-op decisions indeterminate even when a
package is current; a pending registry
candidate is advisory, not a guarantee of compatible dependencies,
runtime or a successful future update. The versioned fallback library
remains available for unsupported installation layouts.

## Installed version sources

For identified APT, Python and Node.js applications, the shared definition and installed package evidence provide the same version source for check, preflight and fresh result observations. If generic installed evidence is missing, the isolated detector library may supply a verified version. For other supported mechanisms, literal release guards identify the installed-version marker. An exact slug match takes priority; a single unambiguous alternative marker is also supported. Multiple ambiguous or unsupported guards do not justify guessing a version. The same selection is used by availability and fresh before/after observations; a pending or invalid marker is not a verified version. Older definitions without recognized mechanisms retain the canonical marker convention. For identified Git mechanisms, both availability and fresh installed-version observations use the verified checkout and exact remote tag commits described above. A remote release tag alone is not proof of installation. See [application observations](../results/README.md#application-observations-f222) for observation timing and reuse.

## Changelog metadata

The application observer requests metadata only for a verified application version change that survives a successful update. It uses the official Community Scripts `ct/<slug>.sh` definition, not an application URL supplied by a local updater or inferred from the slug.

- `definitions.sh` uses bounded HTTPS requests (3-second connection timeout, 10-second total timeout, 1 MiB maximum response) and the existing private per-run definition cache. The same definition or recorded fetch failure is reused by availability, resource requirements and result collection. Rename fallback is attempted only after an HTTP 404; other errors stop lookup.
- `metadata.py` examines comment lines in the first 40 lines of the definition. It considers the first `Github:` and `Source:` entries and returns the valid single-token HTTP(S) Github URL first, otherwise the valid Source URL, otherwise `-`. Downloaded header text is not executed for this lookup.
- The resulting `app_repository` is an application metadata link, not a guarantee of release notes, a live URL or a particular repository. A Source link may be a website. Missing metadata is not an update failure.

The final table displays the link only for successful LXC updates with verified unequal application versions; if the link is missing it displays `-`. All other targets leave Changelog empty. See [final results table](../ui/README.md#final-results-table).

The OS migration preflight also uses the same canonical definition cache. The `installer-os` metadata mode recognizes simple literal `var_os`/`var_version` header declarations and distinguishes overridable defaults from fixed selectors; complex layouts remain unknown and are never evaluated on the host. See [OS migration policy](../lxc/os/README.md).

CHK01 adds internal report mode to the same guarded application probe. It does not return early merely because a different component is pending: the primary, unambiguous release guard can supply a verified `app_candidate` when its release differs from the installed marker. Generic APT evidence can supply a primary package candidate; a versioned fallback may supply a candidate only when generic evidence is incomplete. A dependency-only change can be pending without an app candidate; genuinely missing or ambiguous version evidence remains unknown in reports. When a verified primary version matches the available release, independent maintenance does not generate an application availability warning. Candidate evidence is advisory and not an observed installed-version change. The original availability and version-only modes keep their exit/metadata contracts and early-exit behavior.
