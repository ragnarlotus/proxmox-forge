# Host restore internals

The public standalone recovery entry point remains `../restore.sh`. Its
coordinator acquires the existing global lock before any interaction, prepares
the archive, confirms the plan, executes standard subjects in order, executes
advanced cluster recovery last when selected, and prints the final summary.

| Module | Responsibility |
| --- | --- |
| `context.sh` | Existing runtime guard, standalone lock, metadata and cleanup. |
| `archive.sh` | Backup discovery, selection, validation and workspace extraction. |
| `wizard.sh` | CLI options, help, subject selection, confirmations and summary. |
| `files.sh` | Shared file/directory copy operations and path-based subjects. |
| `subjects.sh` | Standard subject-specific restore operations and ordering. |
| `cluster.sh` | Advanced pmxcfs database checks, confirmation and replacement. |

Modules are sourced by the coordinator, not independent recovery entry points.
The same shell owns the lock descriptor, workspace, selected subjects and
summary state. Dry-run behavior, copy allowlists, confirmation requirements,
cluster recovery ordering and failure semantics remain unchanged.
