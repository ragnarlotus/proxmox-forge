# Forge LXC hooks

The default directory is `/opt/proxmox-forge/hooks.d`. Set `HOOKS_DIR` to another absolute path if needed. `RUN_HOOKS=false` disables all phases.

```text
hooks.d/
  <VMID>/
    pre-update/
    update/
    post-update/
```

- **pre-update**: run for eligible LXCs before the built-in package/application updates.
- **update**: run for eligible LXCs after the built-in updates, even if no built-in update was needed. Use for application updates not provided by Community Scripts.
- **post-update**: run after the update phase only if the built-in stages made a verified installed package or application-version change. A successful no-op or changes made by hooks themselves do not qualify. If no change can be confirmed and the evidence is incomplete, the workflow fails and follows the configured recovery policy rather than silently skipping a required hook.

All hooks run inside the guest using Bash, only regular files ending in `.sh` (including hidden names, excluding symlinks), in lexical order within each phase. Discovery and guest execution use the shared internal script helper. The guest's original running/stopped state, target selection, resource authorization and recovery rules are preserved. Any pre-update or update hook requires the same-run backup; a post-update hook alone does not justify a backup. Hook failure stops later stages and invokes the existing recovery policy.

## Migration

Target-specific scripts are ignored by Git. Move existing files from `scripts.d/<VMID>/` to the appropriate phase under `hooks.d/<VMID>/`; inspect their purpose rather than blindly moving them all to the same phase. Explicitly replace any old `RUN_CUSTOM_SCRIPTS` / `CUSTOM_SCRIPTS_DIR` overrides in `forge.conf` with `RUN_HOOKS` / `HOOKS_DIR`. Existing defaults need no override. The old layout is not executed. Forge blocks affected selected targets with unmigrated legacy scripts when hooks are enabled. The host backup/restore retains the legacy path and new hook directory. A non-default `HOOKS_DIR` should be added to `HOST_BACKUP_EXTRA_PATHS`.
