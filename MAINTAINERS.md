# Forge maintainer guide

Follow the development and review policy in [AGENTS.md](AGENTS.md). For implementation details, see the [internal architecture](lib/README.md).

## Release workflow

Forge uses annotated Git tags named `vMAJOR.MINOR.PATCH` as its sole version authority. There is no package manifest, version file, build or ZIP to publish. Choose MAJOR for incompatible changes, MINOR for backward-compatible features and PATCH for backward-compatible fixes. Keep `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) current, move its entries into the selected version heading with the release date, and merge that documentation through the usual PR and CI process. A prepared changelog heading is not a published release until its tag exists.

From a maintainer checkout with write access, on the exact verified `main` commit to be released (replace the example version with the approved version):

```bash
git switch main
git pull --ff-only
git tag -a vX.Y.Z -m "Forge vX.Y.Z"
git push origin refs/tags/vX.Y.Z
```

The first version uses `v1.0.0`; later releases choose their number explicitly. Tag only a clean, CI-approved `main` commit matching the changelog entry. Never move or reuse a published tag. GitHub Releases and attached assets are optional and not required for deployment. Proxmox checkouts need only read access.
