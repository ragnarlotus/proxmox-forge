# Legacy Forge scripts

This directory is retained to protect existing host-local scripts during migration. Forge now uses [hooks.d](../hooks.d/README.md).

Do not add new scripts here. Move each existing `<VMID>/*.sh` into the appropriate phase directory in `HOOKS_DIR`. Forge refuses to update affected targets while legacy files remain and hooks are enabled. Backups retain this directory when present.
