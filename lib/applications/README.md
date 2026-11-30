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

The LXC resource planner sources only launcher inspection. Application availability uses launcher, definition and version libraries; resource discovery uses launcher and definition libraries. The separate `../results/application.sh` observer uses those libraries to compare before/after versions, interpret successful stage log evidence, and publish results. Actual application updates remain guarded stages in `../lxc/update/application.sh`. The owning runtime retains responsibility for cache creation, authenticated handoff and cleanup. Existing exit codes, validation rules, upstream trust boundaries and network/cache policy are retained.
