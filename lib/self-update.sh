#!/bin/bash
# F238: resolve and safely install an approved Forge Git revision.
# The Forge CLI owns the global lock; this helper never updates host/guests.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: Forge runtime guard is unavailable\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ $# -eq 3 ]] || fail "usage: self-update.sh check|update REPOSITORY REVISION"
mode="$1"
repo="$2"
selector="$3"
[[ "$mode" == check || "$mode" == update ]] || fail "invalid self-update mode"
command -v git >/dev/null 2>&1 || fail "Git is unavailable"
source "$(dirname -- "${BASH_SOURCE[0]}")/version.sh" || fail "version helper is unavailable"

# Stable version tags and hexadecimal commit IDs are reserved selectors.
# A pinned revision uses a local managed branch, never a detached HEAD.
managed_branch=forge-revision
if forge_version_tag "$selector"; then
  kind=version
  branch=main
elif [[ "$selector" =~ ^[0-9a-fA-F]{7,40}$ ]]; then
  kind=commit
  branch=main
else
  kind=branch
  branch="$selector"
  [[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && "$branch" != "$managed_branch" ]] ||
    fail "invalid Git branch or revision '$branch'"
  git check-ref-format --branch "$branch" >/dev/null 2>&1 || fail "invalid Git branch '$branch'"
fi

repo="$(cd "$repo" && pwd -P)" || fail "Forge checkout is unavailable"
top="$(git -C "$repo" rev-parse --show-toplevel)" || fail "Forge checkout is not a Git repository"
[[ "$(cd "$top" && pwd -P)" == "$repo" ]] ||
  fail "Forge must run from the root of its own Git checkout"
[[ -f "$repo/forge" && -f "$repo/forge.conf.default" ]] ||
  fail "repository does not contain the Forge entrypoint/configuration"

current_branch="$(git -C "$repo" symbolic-ref --quiet --short HEAD)" ||
  fail "Forge checkout has a detached HEAD"
current_sha="$(git -C "$repo" rev-parse --verify HEAD)" ||
  fail "cannot read current Forge commit"

remote="$(git -C "$repo" config --get "branch.$current_branch.remote")" ||
  fail "current Forge branch '$current_branch' has no configured remote"
[[ -n "$remote" && "$remote" != . ]] || fail "invalid Forge remote"
remote_url="$(git -C "$repo" remote get-url "$remote")" ||
  fail "cannot resolve configured Forge remote '$remote'"
# The local checkout has historically used an SSH alias named github-proxmox-forge.
case "$remote_url" in
  git@github.com:ragnarlotus/proxmox-forge|\
  git@github.com:ragnarlotus/proxmox-forge.git|\
  git@github-proxmox-forge:ragnarlotus/proxmox-forge|\
  git@github-proxmox-forge:ragnarlotus/proxmox-forge.git|\
  github-proxmox-forge:ragnarlotus/proxmox-forge|\
  github-proxmox-forge:ragnarlotus/proxmox-forge.git|\
  ssh://git@github.com/ragnarlotus/proxmox-forge|\
  ssh://git@github.com/ragnarlotus/proxmox-forge.git|\
  ssh://git@github-proxmox-forge/ragnarlotus/proxmox-forge|\
  ssh://git@github-proxmox-forge/ragnarlotus/proxmox-forge.git|\
  https://github.com/ragnarlotus/proxmox-forge|\
  https://github.com/ragnarlotus/proxmox-forge.git)
    ;;
  *) fail "configured Forge remote is not the approved ragnarlotus/proxmox-forge repository" ;;
esac

# Refuse modified/staged tracked files, but leave untracked and ignored
# host-local files alone. Git already protects ordinary untracked files from
# checkout collisions; ignored files need explicit protection (git merge may
# otherwise overwrite them when the upstream branch starts tracking that path).
if [[ -n "$(git -C "$repo" status --porcelain=v1 --untracked-files=no)" ]]; then
  fail "Forge checkout contains changes to tracked files; update manually after reviewing them"
fi

# Fetch the authoritative remote branch and version tags without forcing
# tag changes. An explicit tag must exist on the remote, not just locally.
remote_ref="refs/remotes/$remote/$branch"
refspecs=("refs/heads/$branch:$remote_ref" 'refs/tags/v*:refs/tags/v*')
if [[ "$kind" == version ]]; then
  refspecs+=("refs/tags/$selector:refs/tags/$selector")
fi
git -C "$repo" fetch --atomic --quiet --no-tags "$remote" "${refspecs[@]}" ||
  fail "cannot fetch Forge revision '$selector' from '$remote'"
branch_sha="$(git -C "$repo" rev-parse --verify "$remote_ref^{commit}")" ||
  fail "Forge remote branch '$branch' does not resolve to a commit"

destination="$branch"
case "$kind" in
  branch)
    remote_sha="$branch_sha"
    # Preserve the existing fast-forward-only branch policy.
    git -C "$repo" merge-base --is-ancestor "$current_sha" "$remote_sha" ||
      fail "branch '$branch' is divergent or older; refusing non-fast-forward update"
    ;;
  version)
    [[ "$(git -C "$repo" cat-file -t "refs/tags/$selector")" == tag ]] ||
      fail "Forge version '$selector' is not an annotated tag"
    remote_sha="$(git -C "$repo" rev-parse --verify "refs/tags/$selector^{commit}")" ||
      fail "Forge version '$selector' does not identify a commit"
    destination="$managed_branch"
    ;;
  commit)
    # Resolve only an unambiguous object ID, never a similarly named ref.
    candidates="$(git -C "$repo" rev-parse --disambiguate="${selector,,}")" ||
      fail "cannot resolve Forge commit '$selector'"
    [[ "$candidates" =~ ^[0-9a-f]{40}$ && "$(git -C "$repo" cat-file -t "$candidates")" == commit ]] ||
      fail "unknown, ambiguous or non-commit revision '$selector'"
    remote_sha="$candidates"
    destination="$managed_branch"
    ;;
esac

if [[ "$kind" != branch ]]; then
  git -C "$repo" merge-base --is-ancestor "$remote_sha" "$branch_sha" ||
    fail "requested Forge revision is outside the verified remote main history"
  git -C "$repo" merge-base --is-ancestor "$current_sha" "$branch_sha" ||
    fail "installed Forge revision is divergent from remote main; refusing to discard local history"
fi

if git -C "$repo" show-ref --verify --quiet "refs/heads/$destination"; then
  local_sha="$(git -C "$repo" rev-parse --verify "refs/heads/$destination")" ||
    fail "cannot resolve local Forge branch '$destination'"
  if [[ "$kind" == branch ]]; then
    git -C "$repo" merge-base --is-ancestor "$local_sha" "$remote_sha" ||
      fail "local branch '$destination' is divergent; refusing to overwrite it"
  else
    [[ "$(git -C "$repo" config --get "branch.$destination.forge-managed")" == true &&
       "$(git -C "$repo" config --get "branch.$destination.remote")" == "$remote" &&
       "$(git -C "$repo" config --get "branch.$destination.merge")" == refs/heads/main ]] ||
      fail "reserved local branch '$destination' is not managed by Forge"
    git -C "$repo" merge-base --is-ancestor "$local_sha" "$branch_sha" ||
      fail "managed Forge revision is divergent from remote main"
  fi
fi

# Do not install an arbitrary historical tree without a runnable entrypoint
# and tracked default configuration.
entry="$(git -C "$repo" ls-tree "$remote_sha" -- forge)" ||
  fail "cannot inspect target Forge entrypoint"
[[ "$entry" == "100755 blob "*$'\t'forge ]] ||
  fail "requested revision does not contain an executable Forge entrypoint"
[[ "$(git -C "$repo" cat-file -t "$remote_sha:forge.conf.default" 2>/dev/null)" == blob ]] ||
  fail "requested revision does not contain Forge defaults"

case "$kind" in
  branch) selection="branch=$branch" ;;
  version) selection="version=$selector" ;;
  commit) selection="commit=$remote_sha" ;;
esac
if [[ "$mode" == check ]]; then
  if [[ "$current_sha" == "$remote_sha" ]]; then
    printf 'self_update=up_to_date %s current=%s\n' "$selection" "$current_sha"
  else
    printf 'self_update=available %s current=%s remote=%s\n' \
      "$selection" "$current_sha" "$remote_sha"
  fi
  exit 0
fi

# An upstream addition must never replace a host-local file, including an
# ignored file (e.g. forge.conf). For an unchanged tracked checkout, any path
# newly tracked by the requested revision that already exists locally is a
# collision. Preserve it and fail without switching branches or merging.
incoming_paths_file="$(mktemp)" || fail "cannot create temporary path inventory"
trap 'rm -f -- "$incoming_paths_file"' EXIT
git -C "$repo" diff --name-only --diff-filter=A -z "$current_sha" "$remote_sha" > "$incoming_paths_file" ||
  fail "cannot inspect paths added by Forge update"
while IFS= read -r -d '' incoming_path; do
  if [[ -e "$repo/$incoming_path" || -L "$repo/$incoming_path" ]]; then
    fail "Forge update would overwrite local untracked or ignored file: $incoming_path"
  fi
done < "$incoming_paths_file"
rm -f -- "$incoming_paths_file" || fail "cannot remove temporary path inventory"
trap - EXIT

direction=switch
if [[ "$current_sha" == "$remote_sha" ]]; then
  direction=unchanged
elif git -C "$repo" merge-base --is-ancestor "$current_sha" "$remote_sha"; then
  direction=upgrade
elif git -C "$repo" merge-base --is-ancestor "$remote_sha" "$current_sha"; then
  direction=downgrade
fi

# Compute presentation before changing code; older revisions may not have
# the current version helper or translation catalogue.
if [[ "$kind" == version ]]; then
  previous_label="$(forge_git_version "$repo" "$current_sha")" ||
    fail "cannot describe installed Forge version"
  current_label="$selector"
else
  previous_label="$(git -C "$repo" rev-parse --short=7 "$current_sha")" ||
    fail "cannot describe installed Forge commit"
  current_label="$(git -C "$repo" rev-parse --short=7 "$remote_sha")" ||
    fail "cannot describe requested Forge commit"
fi
summary="$(python3 "$repo/lib/i18n/translate.py" "cli.self_update.$direction" \
  "previous=$previous_label" "current=$current_label")" ||
  fail "cannot format Forge version transition"

# Switch directly to the validated target, without an intermediate checkout.
# -C moves only a validated branch ref after a successful checkout; it does
# not discard worktree changes. Never use reset --hard or --discard-changes.
git -C "$repo" switch --quiet --no-overwrite-ignore -C "$destination" "$remote_sha" ||
  fail "Forge checkout failed; inspect checkout before updating systems"
git -C "$repo" config "branch.$destination.remote" "$remote" &&
  git -C "$repo" config "branch.$destination.merge" "refs/heads/$branch" ||
  fail "Forge revision selected but could not configure its remote tracking branch"
if [[ "$kind" != branch ]]; then
  git -C "$repo" config "branch.$destination.forge-managed" true ||
    fail "Forge revision selected but could not record managed branch ownership"
fi

final_sha="$(git -C "$repo" rev-parse --verify HEAD)" ||
  fail "cannot verify final Forge revision"
[[ "$final_sha" == "$remote_sha" ]] ||
  fail "Forge revision after update does not match requested revision"
if [[ "$kind" == version ]]; then
  printf 'self_update=success %s previous=%s current=%s previous_sha=%s current_sha=%s direction=%s\n' \
    "$selection" "$previous_label" "$current_label" "$current_sha" "$final_sha" "$direction"
else
  printf 'self_update=success %s previous=%s current=%s direction=%s\n' \
    "$selection" "$current_sha" "$final_sha" "$direction"
fi
printf '%s\n' "$summary"
