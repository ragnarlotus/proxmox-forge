#!/bin/bash
# Fetch and reuse canonical official definitions; resolve repository metadata.
# Read-only library sourced by guarded Forge components.

# Requires launcher.sh for the shared metadata parser.

# All three consumers use the same canonical Community Scripts definition.
# Cache only within the private directory created by the owning CLI. Without
# that context (isolated helper tests), the same fetch logic runs uncached.
# Exit 2 denotes a genuine 404; other errors must never trigger rename fallback.
forge_app_fetch_definition() {
  local name="$1" cache="${FORGE_DEFINITION_CACHE:-}" file status_file response status rc content="" tmp
  [[ "$name" =~ ^[a-z0-9_-]+$ && "$name" != "-" ]] || return 1
  if [[ -n "$cache" ]]; then
    [[ "$cache" == /* && -d "$cache" && ! -L "$cache" &&
       "$(stat -c '%u:%a' -- "$cache")" == "$EUID:700" ]] || return 1
    file="$cache/$name.sh"
    status_file="$cache/$name.status"
    if [[ -e "$file" || -L "$file" ]]; then
      [[ ! -e "$status_file" && ! -L "$status_file" && -f "$file" && ! -L "$file" &&
         -s "$file" && "$(stat -c '%u:%a' -- "$file")" == "$EUID:600" ]] || return 1
      cat -- "$file"
      return $?
    fi
    if [[ -e "$status_file" || -L "$status_file" ]]; then
      [[ -f "$status_file" && ! -L "$status_file" &&
         "$(stat -c '%u:%a' -- "$status_file")" == "$EUID:600" ]] || return 1
      IFS= read -r status < "$status_file" || return 1
      [[ "$status" == 404 ]] && return 2
      return 1
    fi
  fi

  command -v curl >/dev/null 2>&1 || return 1
  response="$(curl --fail --silent --show-error \
    --connect-timeout 3 --max-time 10 --max-filesize 1048576 \
    --proto '=https' --write-out '\n%{http_code}' \
    "https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/$name.sh")"
  rc=$?
  status="${response##*$'\n'}"
  if (( rc == 0 )) && [[ "$status" == 200 && "$response" == *$'\n'* ]]; then
    content="${response%$'\n'*}"
    if [[ -n "$content" && "${#content}" -le 1048576 ]]; then
      status=200
    else
      status=error
    fi
  elif (( rc == 22 )) && [[ "$status" == 404 ]]; then
    status=404
  else
    status=error
  fi

  # Publish atomically, with no executable bits. Record failures too, so a
  # later consumer cannot silently use a different definition in this run.
  if [[ -n "$cache" ]]; then
    tmp="$(mktemp "$cache/.definition.XXXXXXXX")" || return 1
    if [[ "$status" == 200 ]]; then
      if ! printf '%s\n' "$content" > "$tmp" || ! mv -T -- "$tmp" "$file"; then
        rm -f -- "$tmp"
        return 1
      fi
    elif ! printf '%s\n' "$status" > "$tmp" || ! mv -T -- "$tmp" "$status_file"; then
      rm -f -- "$tmp"
      return 1
    fi
  fi
  case "$status" in
    200) printf '%s\n' "$content" ;;
    404) return 2 ;;
    *) return 1 ;;
  esac
}

forge_app_definition() {
  local slug="$1" candidate without_version definition rc
  local -a candidates=("$slug")
  local -A seen=()
  [[ "$slug" =~ ^[a-z0-9_-]+$ && "$slug" != "-" ]] || return 1
  [[ "$slug" != alpine-* ]] || candidates+=("${slug#alpine-}")
  without_version="$(printf '%s' "$slug" | sed -E 's/-v[0-9]+$//')"
  [[ "$without_version" == "$slug" ]] || candidates+=("$without_version")
  [[ "$slug" != pbs ]] || candidates+=(proxmox-backup-server)
  for candidate in "${candidates[@]}"; do
    [[ "$candidate" =~ ^[a-z0-9_-]+$ && "$candidate" != "-" ]] || continue
    [[ -z "${seen[$candidate]+x}" ]] || continue
    seen[$candidate]=1
    definition="$(forge_app_fetch_definition "$candidate")"
    rc=$?
    if (( rc == 0 )); then
      printf '%s\n' "$definition"
      return 0
    fi
    (( rc == 2 )) || return 1
  done
  return 1
}

# Inspect metadata only after a verified successful application version change.
forge_app_repository() {
  local slug="$1" script url
  script="$(forge_app_definition "$slug" 2>/dev/null)" || {
    printf '%s\n' '-'
    return 0
  }
  url="$(forge_app_parse_metadata repository "$script")" || url=-
  printf '%s\n' "$url"
}
