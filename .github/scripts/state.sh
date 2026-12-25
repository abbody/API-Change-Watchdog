#!/usr/bin/env bash
# Keep a state file on the watchdog-state branch: state.sh pull|push <file>
# Never touches the checkout's own branch or index.
set -euo pipefail

ref=refs/heads/watchdog-state
command=$1
file=$2
name=$(basename "$file")

export GIT_AUTHOR_NAME="github-actions[bot]" GIT_COMMITTER_NAME="github-actions[bot]"
export GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"

# Sets tip to the branch's commit, or "" if there is no branch yet.
# Any other failure stops the run: a network error must not look like an empty state.
fetch_tip() {
  local code=0
  git ls-remote --exit-code origin "$ref" >/dev/null || code=$?
  if [ "$code" -eq 2 ]; then
    tip=""
    return
  fi
  if [ "$code" -ne 0 ]; then
    echo "state.sh: cannot reach origin" >&2
    exit 1
  fi
  git fetch --quiet --no-tags origin "$ref"
  tip=$(git rev-parse FETCH_HEAD)
}

case "$command" in
  pull)
    fetch_tip
    if [ -n "$tip" ] && [ -n "$(git ls-tree --name-only "$tip" "$name")" ]; then
      git show "$tip:$name" >"$file"
    fi
    ;;
  push)
    [ -f "$file" ] || exit 0
    index=$(mktemp -d)
    trap 'rm -rf "$index"' EXIT
    for _ in 1 2 3 4 5; do
      fetch_tip
      blob=$(git hash-object -w --no-filters "$file")
      GIT_INDEX_FILE="$index/index" git read-tree "${tip:---empty}"
      GIT_INDEX_FILE="$index/index" git update-index --add --cacheinfo "100644,$blob,$name"
      tree=$(GIT_INDEX_FILE="$index/index" git write-tree)
      if [ -n "$tip" ] && [ "$tree" = "$(git rev-parse "$tip^{tree}")" ]; then
        exit 0
      fi
      commit=$(git commit-tree "$tree" ${tip:+-p "$tip"} -m "Update $name")
      if git push --quiet origin "$commit:$ref"; then
        exit 0
      fi
    done
    echo "state.sh: could not push the state after 5 tries" >&2
    exit 1
    ;;
  *)
    echo "usage: state.sh pull|push <file>" >&2
    exit 2
    ;;
esac
