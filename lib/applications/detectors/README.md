# Community Scripts detector library

Contribute read-only application version detectors here only when Forge's
generic installation/update-mechanism probes cannot supply the evidence.

```text
detectors/
  <community-script-slug>/
    installed.sh
    available.sh
```

Use the exact slug from the verified Community Scripts update launcher,
not the LXC hostname, numeric ID or upstream repository name. Either
script is optional; only the two fixed names, regular files and
non-symlink directories are recognized. Detection is performed in the
guest, never by sourcing these files on the Proxmox host.

The [detector script contract](../../../hooks.d/README.md#custom-application-version-detection)
applies to both local and versioned detectors: the same arguments, strict
single-token stdout, exit codes, timeouts and read-only requirements.
There is no new config option. These versioned fallbacks belong to
built-in Community Scripts discovery, not to the local hook phases;
`RUN_HOOKS=false` does not disable them.

Discovery precedence:

1. Enabled explicit local detectors select the administrator's application
   identity completely; the library is not consulted for that identity.
2. Verified generic evidence is preferred.
   `installed.sh` fills only a missing installed version, including during
   fresh final or recovered-state observation.
3. `available.sh` receives the best verified installed version (or `-`).
   It may supply a compatible candidate when availability is indeterminate,
   or when a report confirms pending work but lacks a primary candidate.
   A valid generic candidate is never replaced. A confirmed generic no-op
   is not rechecked.

For the existing shared detector contract, a current claim requires a
corroborated installed version and evidence that the whole built-in
updater has no work (including other components or maintenance, where
applicable). The report can accept a verified matching detector version
independently of canonical definition availability or APT prerequisites;
the protected gate still requires its original prerequisite evidence.
If it can only compare one release, and other work cannot be excluded,
return 2 rather than claiming current. A matching version does not erase
confirmed pending work. For preflight it does not erase an unavailable
canonical definition or unresolved application APT prerequisites. Additional/unverified launchers are not eligible for
library availability. A failure, unsupported installation or ambiguous
version remains unknown. No detector authorizes or performs an update.

For a contribution, document the installation layout and version/update
source being verified, use bounded read-only guest commands, and include
regression tests exercising both verified and missing/contradictory
evidence. Do not copy entire updater bodies, execute an updater, alter
configuration, update metadata on disk, install dependencies, or commit
host-local paths, credentials or VMIDs. Prefer an existing generic
mechanism when one suffices. New or changed library scripts ship through
the ordinary Forge PR, review and self-update workflow.


## Included fallbacks

| Community Scripts slug | Installed evidence | Available evidence |
| --- | --- | --- |
| `caddy` | Version reported by the installed Caddy executable, if the delegated updater does not identify a package. | Generic discovery only. |
| `vaultwarden` | Main version from the supported executable paths; reject conflicting installations. | Generic discovery only. |
| `immich` | Installed application manifest in the older source layout; reject an explicitly pending deployment. | Generic discovery only. |
| `pihole` | Exact stable version tag of the official Core checkout. | A newer stable Core release for the verified default branch. |

Pi-hole's version command can refresh its on-disk cache, so neither
detector calls it or its update checker. A matching Core release alone
cannot rule out Web, FTL or maintenance updates. In that case availability
remains indeterminate; the protected updater is not skipped. Web/FTL-only
updates do not yield a misleading Core candidate. Docmost is covered by
generic release-marker and source-project manifest detection and does not
need a separate detector.
