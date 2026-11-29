#!/bin/bash
# Parse whitespace-delimited key=value records as data, never as shell code.
# Source from guarded callers. Domain-specific validation remains with them.
# The caller supplies the name of an associative array.
forge_parse_fields() {
  local -n parsed_fields="$2"
  local -a tokens=()
  local token key
  parsed_fields=()
  # A NUL delimiter reads the complete input without pathname expansion or
  # backslash interpretation. EOF is expected for these text records.
  IFS=$' \t\n' read -r -d '' -a tokens <<< "$1" || :
  for token in "${tokens[@]}"; do
    [[ "$token" == *=* ]] || continue
    key="${token%%=*}"
    if [[ ! "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ || -n "${parsed_fields[$key]+x}" ]]; then
      parsed_fields=()
      return 1
    fi
    parsed_fields["$key"]="${token#*=}"
  done
  return 0
}
