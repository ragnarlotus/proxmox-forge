#!/bin/bash
# Shared numeric validation for the guarded free-space and memory preflights.
# All comparisons operate on nonnegative decimal KiB within Bash's signed
# integer range; never evaluate an unvalidated observation arithmetically.

forge_capacity_minimum_kib() {
  local minimum="$1" label="$2"
  if [[ ! "$minimum" =~ ^[1-9][0-9]*$ ]]; then
    printf "ERROR: invalid minimum %s (MiB): '%s'\n" "$label" "$minimum" >&2
    return 1
  fi
  if (( ${#minimum} > 7 )) || (( minimum > 1048576 )); then
    printf 'ERROR: minimum %s exceeds 1048576 MiB\n' "$label" >&2
    return 1
  fi
  printf '%s\n' "$((minimum * 1024))"
}

forge_capacity_measurement_kib() {
  local raw="$1" target="$2" label="$3" decimal
  local LC_ALL=C
  # Remove leading zeros before checking the range, preserving zero itself.
  if [[ "$raw" =~ ^0*([1-9][0-9]*|0)$ ]]; then
    decimal="${BASH_REMATCH[1]}"
    if (( ${#decimal} < 19 )) ||
       { (( ${#decimal} == 19 )) && [[ "$decimal" < 9223372036854775807 || "$decimal" == 9223372036854775807 ]]; }; then
      printf '%s\n' "$decimal"
      return 0
    fi
  fi
  printf "ERROR: invalid %s value for %s: '%s'\n" "$label" "$target" "$raw" >&2
  return 1
}
