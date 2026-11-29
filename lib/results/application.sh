#!/bin/bash
# Description: Read-only application-version probes for positively identified
# Community Scripts updaters. No version cache, downloads, or updater execution.

FORGE_APP_SLUG=""
FORGE_APP_REPOSITORY="-"
FORGE_APP_BEFORE="-"
FORGE_APP_AFTER="-"
FORGE_APP_FINISHED=false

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
forge_app_parse_slug() {
  local script="$1" matches
  # Current generated launchers use variables rather than an expanded ct/*.sh
  # URL. Never source or execute a launcher to learn its application identity.
  if grep -Fxq '# Community-Scripts update entrypoint (generated - do not edit by hand).' <<< "$script"; then
    local slug_line name_line slug name
    [[ "$(grep -c '^export SCRIPT_SLUG=' <<< "$script")" == 1 ]] || return 1
    [[ "$(grep -c '^export UPDATE_SCRIPT_NAME=' <<< "$script")" == 1 ]] || return 1
    [[ "$(grep -c '^export COMMUNITY_SCRIPTS_URL=' <<< "$script")" == 1 ]] || return 1
    [[ "$(grep -Fxc 'export COMMUNITY_SCRIPTS_URL="https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main"' <<< "$script")" == 1 ]] || return 1
    [[ "$script" == *'${COMMUNITY_SCRIPTS_URL}/ct/${UPDATE_SCRIPT_NAME}.sh'* ]] || return 1

    slug_line="$(grep -E '^export SCRIPT_SLUG="[a-z0-9_-]+"$' <<< "$script")" || return 1
    name_line="$(grep -E '^export UPDATE_SCRIPT_NAME="[a-z0-9_-]+"$' <<< "$script")" || return 1
    slug="${slug_line#export SCRIPT_SLUG=\"}"
    slug="${slug%\"}"
    name="${name_line#export UPDATE_SCRIPT_NAME=\"}"
    name="${name%\"}"
    [[ "$slug" == "$name" ]] || return 1
    printf '%s\n' "$slug"
    return 0
  fi

  # A recognizable official repository with an unsupported launcher layout
  # is a detection error, not evidence of a third-party updater.
  if ! grep -Eq '(community-scripts/ProxmoxVE|tteck/Proxmox)' <<< "$script"; then
    return 2
  fi
  matches="$(printf '%s\n' "$script" |
    grep -Eo 'https?://(raw\.githubusercontent\.com/(community-scripts/ProxmoxVE|tteck/Proxmox)/((refs/heads/)?main)|github\.com/(community-scripts/ProxmoxVE|tteck/Proxmox)/raw/main)/ct/[a-z0-9_-]+\.sh' |
    sed -E 's@^.*/ct/([a-z0-9_-]+)\.sh$@\1@' | LC_ALL=C sort -u)" || return 1
  [[ -n "$matches" && "$matches" != *$'\n'* ]] || return 1
  printf '%s\n' "$matches"
}

# Retrieve application URLs from the official Community Scripts definition,
# never from a hardcoded slug-to-repository mapping. Do not execute downloaded
# shell code: parse only metadata comments near the beginning of the script.
# This is called only for a verified successful application version change.
forge_app_valid_url() {
  local pattern='^https?://[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]{1,5})?(/[A-Za-z0-9._~/%+?=&#:@,;!-]*)?$'
  [[ "$1" =~ $pattern ]]
}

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

forge_app_repository() {
  local slug="$1" script line source_url="" github_url="" url
  local source_pattern='^#[[:space:]]*Source:[[:space:]]*(https?://[^[:space:]|]+)'
  local github_pattern='(^|[[:space:]|])Github:[[:space:]]*(https?://[^[:space:]|]+)'
  local line_count=0

  script="$(forge_app_definition "$slug" 2>/dev/null)" || {
    printf '%s\n' '-'
    return 0
  }

  while IFS= read -r line; do
    ((line_count += 1))
    (( line_count <= 40 )) || break
    [[ "$line" == \#* ]] || continue

    if [[ -z "$source_url" && "$line" =~ $source_pattern ]]; then
      source_url="${BASH_REMATCH[1]}"
    fi
    if [[ -z "$github_url" && "$line" =~ $github_pattern ]]; then
      github_url="${BASH_REMATCH[2]}"
    fi
  done <<<"$script"

  # Explicit Github wins when valid. If absent or malformed, use Source.
  # If neither yields a safe HTTP(S) URL, keep the missing-value marker.
  url="-"
  if forge_app_valid_url "$github_url"; then
    url="$github_url"
  elif forge_app_valid_url "$source_url"; then
    url="$source_url"
  fi
  printf '%s\n' "$url"
}

forge_app_probe() {
  local vmid="$1" slug="$2" output state version
  [[ "$vmid" =~ ^[0-9]+$ ]] || return 1
  case "$slug" in
    plex)             output="$(pct exec "$vmid" -- dpkg-query -W '-f=${db:Status-Abbrev}\t${Version}\n' plexmediaserver </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    audiobookshelf)   output="$(pct exec "$vmid" -- dpkg-query -W '-f=${db:Status-Abbrev}\t${Version}\n' audiobookshelf </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    caddy)            output="$(pct exec "$vmid" -- caddy version </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    pihole)           output="$(pct exec "$vmid" -- /usr/local/bin/pihole -v </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    vaultwarden)      output="$(pct exec "$vmid" -- /opt/vaultwarden/bin/vaultwarden --version </dev/null 200>&- 2>/dev/null)" ||
                        output="$(pct exec "$vmid" -- /usr/bin/vaultwarden --version </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    docmost)          output="$(pct exec "$vmid" -- node -p "require('/opt/docmost/apps/server/package.json').version" </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    immich)           output="$(pct exec "$vmid" -- node -p "require('/opt/immich/app/package.json').version" </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    *) return 1 ;;
  esac
  case "$slug" in
    plex|audiobookshelf)
      [[ "$output" == *$'\t'* && "$output" != *$'\n'* ]] || return 1
      state="${output%%$'\t'*}"
      version="${output#*$'\t'}"
      [[ "$state" == ii* ]] || return 1
      ;;
    caddy)
      [[ "$output" =~ ^(v[0-9][A-Za-z0-9._+~-]*)([[:space:]]|$) ]] || return 1
      version="${BASH_REMATCH[1]}"
      ;;
    pihole)
      [[ "$output" =~ (^|$'\n')Core[[:space:]]version[[:space:]]is[[:space:]](v[0-9][A-Za-z0-9._+~-]*) ]] || return 1
      version="${BASH_REMATCH[2]}"
      ;;
    vaultwarden)
      # The executable prints its main version on the first line and may
      # follow it with independent Web-Vault information or warnings.
      local first_line
      first_line="${output%%$'\n'*}"
      [[ "$first_line" =~ ^[Vv]aultwarden[[:space:]]+(v?[0-9][A-Za-z0-9._+~-]*)$ ]] || return 1
      version="${BASH_REMATCH[1]}"
      ;;
    docmost|immich)
      [[ "$output" != *$'\n'* ]] || return 1
      version="$output"
      ;;
  esac
  [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]] || return 1
  printf '%s\n' "$version"
}

# Community Scripts' check_for_gh_release stores the installed release in
# /root/.<app>. Use the verified launcher slug as the marker name.
# Missing/unparseable files remain unknown. Never execute a script to inspect.
forge_app_marker_version() {
  local vmid="$1" slug="$2" output
  [[ "$vmid" =~ ^[0-9]+$ && "$slug" =~ ^[a-z0-9_-]+$ ]] || return 1
  output="$(pct exec "$vmid" -- cat "/root/.$slug" </dev/null 200>&- 2>/dev/null)" || return 1
  [[ "$output" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]] || return 1
  printf '%s\n' "$output"
}

# For updaters without a marker, require the successful application stage to
# confirm an old/new version AND the exact deployed version. Neither progress
# text nor a failed stage is evidence of the final installed application.
forge_app_log_versions() {
  local log_file="$1" slug="$2" observation old new
  [[ -f "$log_file" && "$slug" =~ ^[a-z0-9_-]+$ ]] || return 1
  observation="$(awk -v slug="$slug" '
    / event=stage_start / {
      active=(index($0," stage=application_update ")>0)
      if (active) { old=""; new=""; deployed=""; succeeded=0 }
      next
    }
    / event=stage_end / {
      if (active && index($0," stage=application_update ")>0) {
        succeeded=(index($0," status=success ")>0)
        active=0
      }
      next
    }
    active {
      if (index($0,"Update available: " slug " ")>0) {
        line=$0
        sub(/^.*Update available: /,"",line)
        count=split(line,part,/ +/)
        if (count>=4 && part[1]==slug && part[3]=="->") {
          old=part[2]; new=part[4]
        }
      }
      if (index($0,"Deployed: " slug " (")>0) {
        line=$0
        sub(/^.*Deployed: /,"",line)
        if (index(line,slug " (")==1) {
          sub(/^[^(]*\(/,"",line)
          sub(/\).*$/,"",line)
          deployed=line
        }
      }
    }
    END {
      if (succeeded && old!="" && new!="" && deployed==new)
        printf "%s|%s\n",old,new
    }
  ' "$log_file")" || return 1
  [[ "$observation" == *"|"* ]] || return 1
  old="${observation%%|*}"
  new="${observation#*|}"
  [[ "$old" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ && "$new" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]] || return 1
  printf '%s|%s\n' "$old" "$new"
}

# Prefer the same installed-version adapters used by final results. A native
# probe already performed by preflight is authoritative; a release marker is
# only a fallback. A reported missing marker must not be read a second time.
forge_app_read_version() {
  local vmid="$1" slug="$2" kind="${3:-}" version="${4:-}"
  if [[ "$kind" == probe && "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]; then
    printf '%s\n' "$version"
    return 0
  fi
  forge_app_probe "$vmid" "$slug" && return 0
  if [[ "$kind" == marker ]]; then
    [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]] || return 1
    printf '%s\n' "$version"
  else
    forge_app_marker_version "$vmid" "$slug"
  fi
}

forge_app_begin() {
  local vmid="$1" updater="$2" planned_slug="${3:-}" planned_version="${4:--}" slug version
  FORGE_APP_SLUG=""
  FORGE_APP_REPOSITORY="-"
  FORGE_APP_BEFORE="-"
  FORGE_APP_AFTER="-"
  FORGE_APP_FINISHED=false
  # The guarded run plan already checked the guest identity and state. Reuse
  # its observation only for the supported updater, never an unrelated path.
  if [[ "$updater" == /usr/bin/update && "$planned_slug" == "-" && "$planned_version" == "-" ]]; then
    return 0
  fi
  if [[ "$updater" == /usr/bin/update && "$planned_slug" =~ ^[a-z0-9_-]+$ ]]; then
    slug="$planned_slug"
    FORGE_APP_SLUG="$slug"
    if [[ "$planned_version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]; then
      FORGE_APP_BEFORE="$planned_version"
      return 0
    fi
  else
    slug="$(forge_app_detect_slug "$vmid" "$updater")" || return 0
    FORGE_APP_SLUG="$slug"
  fi
  version="$(forge_app_read_version "$vmid" "$slug")" || return 0
  FORGE_APP_BEFORE="$version"
}

# Observe a version pair without finalizing the run or transferring results.
forge_app_observe() {
  local vmid="$1" log_file="${2:-}" allow_log_fallback="${3:-false}" version observed old new
  FORGE_APP_AFTER="-"
  if [[ -n "$FORGE_APP_SLUG" ]]; then
    version="$(forge_app_read_version "$vmid" "$FORGE_APP_SLUG")" || version=""
    if [[ -n "$version" ]]; then
      FORGE_APP_AFTER="$version"
    fi
  fi
  # Success-only fallback from the updater's explicit deployed-version text.
  # A failed update or rollback must be measured from the restored guest.
  if [[ "$allow_log_fallback" == true && -n "$FORGE_APP_SLUG" && -n "$log_file" ]]; then
    observed="$(forge_app_log_versions "$log_file" "$FORGE_APP_SLUG")" || observed=""
    if [[ -n "$observed" ]]; then
      old="${observed%%|*}"
      new="${observed#*|}"
      if [[ "$FORGE_APP_BEFORE" == "-" || "$FORGE_APP_BEFORE" == "$old" ]]; then
        if [[ "$FORGE_APP_AFTER" == "-" || "$FORGE_APP_AFTER" == "$new" ]]; then
          FORGE_APP_BEFORE="$old"
          FORGE_APP_AFTER="$new"
        fi
      fi
    fi
  fi
  # Only compare versions when both observations are verified.
  if [[ "$FORGE_APP_BEFORE" == "-" || "$FORGE_APP_AFTER" == "-" ]]; then
    FORGE_APP_BEFORE="-"
    FORGE_APP_AFTER="-"
  fi
}

# 0 changed, 1 unchanged, 2 unobservable. Do not consume or publish the final
# result: later hooks may fail and roll the guest back.
forge_app_builtin_changed() (
  FORGE_APP_BEFORE="$2"
  forge_app_observe "$1" "$3" true
  [[ "$FORGE_APP_BEFORE" != "-" && "$FORGE_APP_AFTER" != "-" ]] || return 2
  [[ "$FORGE_APP_BEFORE" != "$FORGE_APP_AFTER" ]]
)

forge_app_finalize() {
  local vmid="$1" log_file="${2:-}" allow_log_fallback="${3:-false}"
  [[ "$FORGE_APP_FINISHED" != true ]] || return 0
  FORGE_APP_FINISHED=true
  forge_app_observe "$vmid" "$log_file" "$allow_log_fallback"
  # No network request for no-op/unknown/failed or recovered updates.
  if [[ "$allow_log_fallback" == true && -n "$FORGE_APP_SLUG" &&
        "$FORGE_APP_BEFORE" != "-" && "$FORGE_APP_AFTER" != "-" &&
        "$FORGE_APP_BEFORE" != "$FORGE_APP_AFTER" ]]; then
    FORGE_APP_REPOSITORY="$(forge_app_repository "$FORGE_APP_SLUG")"
  fi
  if [[ "${FORGE_RESULTS_AGGREGATE:-}" == bulk && -n "${FORGE_APP_RESULT_FILE:-}" ]]; then
    printf '%s\t%s\t%s\n' "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY" > "$FORGE_APP_RESULT_FILE" ||
      printf 'WARNING: could not transfer application versions to bulk summary\n' >&2
  fi
}
