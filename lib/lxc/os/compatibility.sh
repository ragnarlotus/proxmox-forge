#!/bin/bash
# Guarded read-only compatibility review for an already-discovered candidate.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -eq 4 ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
# The Python observer receives the already-inspected OS01 and LXC records and
# effective capacity minimums. External guest commands do not inherit the lock.
python3 "$script_dir/debian/compatibility.py" "$@" 200>&-
