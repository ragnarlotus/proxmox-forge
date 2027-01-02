# Debian distribution module

| Component | Responsibility |
| --- | --- |
| `discovery.sh` | Debian release observation handoff, run-local reference and candidate validation. |
| `releases.py` | Official stable metadata and Debian major-version comparison. |
| `compatibility.py` | Reviewed migration paths and read-only compatibility evidence. |
| `sources.py` | Reviewed Debian archives, suite validation and protected source rewriting; reuses [APT source parsers](../../../package-managers/apt/README.md). |
| `migrate.py` | Guarded, authorized Debian migration with reviewed package plans and recovery prerequisites. |

The [shared OS workflow](../README.md) owns inspection, orchestration, authorization and result integration. Only Debian 12 to 13 is currently a reviewed migration path.
