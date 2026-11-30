# Application domain

Read-only Community Scripts inspection and application metadata are independent of result presentation:

| Component | Responsibility |
| --- | --- |
| `launcher.sh` | Inspect the guest launcher once, validate its identity and parse metadata. |
| `metadata.py` | Parse launcher and official definition text without executing it. |
| `definitions.sh` | Fetch canonical definitions, apply rename fallback, reuse the private run cache and resolve repository URLs. |
| `versions.sh` | Observe installed native package/binary versions and release markers. |
| `releases.py` | Interpret reviewed release/update checks and obtain remote release evidence. |
| `availability.sh` | Guarded application availability or installed-version-only inspection. |
| `resources.sh` | Guarded extraction of application resource defaults, evaluating only the existing declaration block inside the guest. |

The LXC resource planner sources only launcher inspection. Application availability uses launcher, definition and version libraries; resource discovery uses launcher and definition libraries. The separate `../results/application.sh` observer uses those libraries to compare before/after versions, interpret successful stage log evidence, and publish results. Actual application updates remain guarded stages in `../lxc/update/application.sh`. The owning runtime retains responsibility for cache creation, authenticated handoff and cleanup. See [internal architecture](../README.md) for the relationship with preflight, LXC resources and results.

## Changelog metadata

The application observer requests metadata only for a verified application version change that survives a successful update. It uses the official Community Scripts `ct/<slug>.sh` definition, not an application URL supplied by a local updater or inferred from the slug.

- `definitions.sh` uses bounded HTTPS requests (3-second connection timeout, 10-second total timeout, 1 MiB maximum response) and the existing private per-run definition cache. The same definition or recorded fetch failure is reused by availability, resource requirements and result collection. Rename fallback is attempted only after an HTTP 404; other errors stop lookup.
- `metadata.py` examines comment lines in the first 40 lines of the definition. It considers the first `Github:` and `Source:` entries and returns the valid single-token HTTP(S) Github URL first, otherwise the valid Source URL, otherwise `-`. Downloaded header text is not executed for this lookup.
- The resulting `app_repository` is an application metadata link, not a guarantee of release notes, a live URL or a particular repository. A Source link may be a website. Missing metadata is not an update failure.

The final table displays the link only for successful LXC updates with verified unequal application versions; if the link is missing it displays `-`. All other targets leave Changelog empty. See [result and changelog presentation](../workflows/README.md#application-changelog-metadata-f223).
