#!/usr/bin/env bash
# Set up a new git worktree for one work package, ready for a Claude Code session.
#
#   scripts/new-worktree.sh <name> [branch]
#   scripts/new-worktree.sh harness feat/m2-harness
#
# Creates ../Cuttlefish-<name> next to the main checkout, on a new branch from the
# latest origin/main (default branch: feat/<name>), installs its dependencies, and
# gives it its own database name so its tests don't clash with other worktrees'.
# Postgres itself is shared: start it once with deploy/compose.dev.yml.
set -euo pipefail

usage() {
    echo "Usage: scripts/new-worktree.sh <name> [branch]" >&2
    echo "  <name>: lowercase letters, digits and underscores, for example harness" >&2
    exit 2
}

[[ $# -ge 1 && $# -le 2 ]] || usage
name=$1
branch=${2:-feat/$name}

# The name becomes part of a database name, so keep it to characters Postgres accepts
# without quoting.
[[ $name =~ ^[a-z][a-z0-9_]*$ ]] || usage

# The main checkout, found through git's shared folder, so this works from any worktree.
main=$(cd "$(git rev-parse --git-common-dir)/.." && pwd)
worktree="$(dirname "$main")/Cuttlefish-$name"

if [[ -e $worktree ]]; then
    echo "$worktree already exists." >&2
    exit 1
fi

echo "==> Fetching the latest main"
git -C "$main" fetch --quiet origin

echo "==> Creating $worktree on branch $branch"
# --no-track: the branch is pushed to its own name later, never to main.
git -C "$main" worktree add --no-track "$worktree" -b "$branch" origin/main

echo "==> Installing Python dependencies"
(cd "$worktree/cuttlefish" && uv sync --quiet)

if [[ -f $worktree/portal/package.json ]]; then
    echo "==> Installing portal dependencies"
    (cd "$worktree/portal" && pnpm install --frozen-lockfile)
fi

echo "==> Giving it its own database: cuttlefish_$name (tests use cuttlefish_${name}_test)"
cat >"$worktree/cuttlefish/.env" <<EOF
CUTTLEFISH_DATABASE_URL=postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish_$name
EOF

cat <<EOF

Ready. Start Postgres if it isn't running (from $main):
  docker compose -f deploy/compose.dev.yml up -d --wait
Then start the session:
  cd $worktree && claude
When the work has merged, remove it (from $main):
  git worktree remove $worktree
EOF
