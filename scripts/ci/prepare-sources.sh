#!/usr/bin/env bash
set -euo pipefail

# This script runs only on disposable GitHub-hosted runners.
# It doesn't change any teammate's branch and doesn't merge code.
for spec in \
  'users:feature/users-service:users-service' \
  'catalog:feature/catalog-service:catalog-service' \
  'lending:feature/lending-service:lending-service'; do
  IFS=: read -r name branch folder <<< "$spec"
  dest=".integration/$name"
  if [[ -e "$dest" ]]; then
    echo "Refusing to overwrite existing $dest" >&2
    exit 1
  fi
  git fetch --no-tags --depth=1 origin \
    "+refs/heads/${branch}:refs/remotes/origin/${branch}"
  git worktree add --detach "$dest" "refs/remotes/origin/$branch"
  test -f "$dest/$folder/Dockerfile" || {
    echo "Missing $dest/$folder/Dockerfile" >&2
    exit 1
  }
  echo "Source ready: $name ($(git -C "$dest" rev-parse --short=12 HEAD))"
done
