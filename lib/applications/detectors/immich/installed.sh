#!/bin/bash
# Older source layouts have a deployed application manifest, but no
# usable literal project path in the canonical updater.
[[ ! -e /root/.immich.pending ]] || exit 2
env -u NODE_OPTIONS -u NODE_PATH node -e '
  const fs = require("node:fs");
  const file = "/opt/immich/app/package.json";
  try {
    if (!fs.statSync(file).isFile() || fs.statSync(file).size > 1048576)
      process.exit(2);
    const data = JSON.parse(fs.readFileSync(file, "utf8"));
    if (data.name !== "immich" || typeof data.version !== "string" ||
        !/^v?[0-9][A-Za-z0-9._+~-]{0,127}$/.test(data.version))
      process.exit(2);
    console.log(data.version);
  } catch { process.exit(2); }
'
