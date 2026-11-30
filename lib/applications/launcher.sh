#!/bin/bash
# Inspect and validate Community Scripts launcher identity and metadata text.
# Read-only library sourced by guarded Forge components.

# One read-only guest inspection supplies resource, availability and result
# consumers. A readable non-executable launcher still identifies resources;
# an additional updater prevents confirming application availability.
forge_app_inspect_launcher() {
  local vmid="$1" output header script slug rc executable addons
  [[ "$vmid" =~ ^[0-9]+$ ]] || return 1
  output="$(timeout 15 pct exec "$vmid" -- sh -c '
    executable=false
    addons=false
    [ ! -x /usr/bin/update ] || executable=true
    for addon in /usr/local/bin/update_*; do
      if [ -e "$addon" ]; then addons=true; break; fi
    done
    if [ ! -e /usr/bin/update ]; then
      printf "absent %s %s\n" "$executable" "$addons"
    elif [ ! -r /usr/bin/update ]; then
      printf "unreadable %s %s\n" "$executable" "$addons"
    else
      printf "present %s %s\n" "$executable" "$addons"
      head -c 8192 /usr/bin/update
    fi
  ' </dev/null 200>&- 2>/dev/null)" || return 1
  header="${output%%$'\n'*}"
  if [[ "$header" =~ ^(absent|unreadable)\ (true|false)\ (true|false)$ && "$output" == "$header" ]]; then
    printf '%s -\n' "$header"
    return 0
  fi
  [[ "$header" =~ ^present\ (true|false)\ (true|false)$ ]] || return 1
  executable="${BASH_REMATCH[1]}" addons="${BASH_REMATCH[2]}"
  script=""
  [[ "$output" == "$header" ]] || script="${output#*$'\n'}"
  slug="$(forge_app_parse_slug "$script")"
  rc=$?
  case "$rc" in
    0) [[ "$slug" =~ ^[a-z0-9_-]+$ && "$slug" != "-" ]] || return 1
       printf 'official %s %s %s\n' "$executable" "$addons" "$slug" ;;
    2) printf 'unrelated %s %s -\n' "$executable" "$addons" ;;
    *) printf 'malformed %s %s -\n' "$executable" "$addons" ;;
  esac
}

# Validate the record before use across component boundaries; never evaluate
# guest output as shell. Callers receive only these four bounded fields.
forge_app_load_launcher() {
  local record="$1"
  if [[ "$record" =~ ^official\ (true|false)\ (true|false)\ ([a-z0-9_-]+)$ ]]; then
    FORGE_LAUNCHER_KIND=official
    FORGE_LAUNCHER_EXECUTABLE="${BASH_REMATCH[1]}"
    FORGE_LAUNCHER_ADDONS="${BASH_REMATCH[2]}"
    FORGE_LAUNCHER_SLUG="${BASH_REMATCH[3]}"
    [[ "$FORGE_LAUNCHER_SLUG" != "-" ]] || return 1
  elif [[ "$record" =~ ^(absent|unreadable|unrelated|malformed|error)\ (true|false)\ (true|false)\ -$ ]]; then
    FORGE_LAUNCHER_KIND="${BASH_REMATCH[1]}"
    FORGE_LAUNCHER_EXECUTABLE="${BASH_REMATCH[2]}"
    FORGE_LAUNCHER_ADDONS="${BASH_REMATCH[3]}"
    FORGE_LAUNCHER_SLUG=-
    [[ "$FORGE_LAUNCHER_KIND" != absent || "$FORGE_LAUNCHER_EXECUTABLE" == false ]] || return 1
  else
    return 1
  fi
}

forge_app_detect_slug() {
  local vmid="$1" updater="$2" record
  [[ "$vmid" =~ ^[0-9]+$ && "$updater" == /usr/bin/update ]] || return 1
  record="$(forge_app_inspect_launcher "$vmid")" || return 1
  forge_app_load_launcher "$record" || return 1
  [[ "$FORGE_LAUNCHER_KIND" == official && "$FORGE_LAUNCHER_EXECUTABLE" == true ]] || return 1
  printf '%s\n' "$FORGE_LAUNCHER_SLUG"
}

# Parse an already-read launcher; distinguish unrelated scripts (2) from
# malformed official launchers (1). The version probe treats both as unknown.
forge_app_parse_metadata() {
  local mode="$1" script="$2" source_file="${BASH_SOURCE[0]}" parser
  if [[ "$source_file" == */* ]]; then
    parser="${source_file%/*}/metadata.py"
  else
    parser="./metadata.py"
  fi
  [[ -r "$parser" ]] || return 1
  python3 "$parser" "$mode" 200>&- <<< "$script"
}

forge_app_parse_slug() {
  forge_app_parse_metadata launcher "$1"
}
