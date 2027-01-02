# Ubuntu release discovery

`releases.py` observes release availability using Canonical's HTTPS [release catalog](https://changelogs.ubuntu.com/meta-release) and [LTS catalog](https://changelogs.ubuntu.com/meta-release-lts). Each is fetched at most once per owning invocation, including failures. Their validated release entries are retained only in the existing in-memory discovery context.

- An installed LTS follows the LTS catalog; an installed interim release follows the full catalog. This is Forge's advisory policy, not a reconstruction of the guest's `Prompt` setting.
- Compare release series (e.g. 24.04), not point releases. Only an adjacent newer supported release in the applicable catalog is reported as available. An intervening release produces an intermediate-release warning instead; a release not yet offered by the applicable catalog does not become an update candidate.
- Missing, conflicting or invalid applicable metadata remains unknown. Failure of an unrelated catalog does not invalidate verified evidence from the applicable catalog.

The [shared OS workflow](../README.md) uses the same observations for advisory checks, notifications and foreground preflight. Preflight reports Ubuntu candidates without creating a migration authorization, changing APT sources, installing a release upgrader or bypassing the routine-update availability gate. Ubuntu release migration is not implemented.
