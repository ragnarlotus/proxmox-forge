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
`RUN_UPDATE_HOOKS=false` does not disable them (or local read-only detectors).

Discovery precedence:

1. Enabled explicit local detectors select the administrator's application
   identity completely; the library is not consulted for that identity.
2. Verified generic evidence is preferred.
   `installed.sh` fills only a missing installed version, including during
   fresh final or recovered-state observation.
3. `available.sh` receives the best verified installed version (or `-`).
   It fills an indeterminate primary comparison, including when a
   component has a confirmed update but the primary version is unresolved.
   A verified generic comparison or candidate is never replaced.

The available detector compares only its verified application version
with the selected compatible release. Return 0 and the newer candidate,
1 and the matching installed version when current, or 2 when the
comparison cannot be established. Do not account for unrelated updater
operations in this contract. Both check and preflight use the same result.
A matching version does not erase confirmed pending component work;
preflight separately evaluates package changes, required hooks and
unknown conditions before deciding whether to skip.
Additional/unverified launchers are not eligible for library availability.
A failure, unsupported installation or ambiguous version remains unknown.
No detector authorizes or performs an update.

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
| `pihole` | Exact stable version tag of the official Core checkout. | Latest compatible stable Core release for the verified default branch, including equality. |

Pi-hole's version command can refresh its on-disk cache, so neither
detector calls it or its update checker. Core is the application version
reported by this fallback. Equal versions confirm current Core for both consumers;
they do not imply Web/FTL version equality. Web/FTL-only updates do not yield a misleading Core
candidate. Docmost is covered by generic release-marker and source-project
manifest detection and does not need a separate detector.
