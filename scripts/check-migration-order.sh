#!/usr/bin/env bash
# M2c-6b-2a (plan docs/design/m2c-6b-2-plan.md §2.6; critic2 CSO2-5): production applies migrations in the order they
# merge, and `supabase db push` refuses a migration older than the last one applied (« Found local migration files to be
# inserted before the last migration on remote database »). Fails when a migration file this branch adds sorts before
# the latest migration file of the base (default origin/main), compared by name.
# M3a-1 review (CDU-1): also fails when a migration file of the base is changed, renamed or removed here. Production
# never re-applies a version it has applied, so an edited migration would reach every fresh reset and CI but never
# production (`make rates` rewrites a migration's generated block when a committed rate entry is edited: this refuses
# it). A branch behind the base shows the base's newer files as removed: rebase it.
# M3b-2 review round 2 (new:migration-version-shared-with-amended-base): Supabase records an applied migration by its
# version, the timestamp before the first underscore, so the comparison is by version: a new file sharing the base's
# latest version sorts after it by name yet collides with it. Two files of this tree with one version are refused too
# (as after a rebase onto a base that added the other).
#
#   scripts/check-migration-order.sh [base-ref]
set -euo pipefail

base="${1:-origin/main}"
dir="supabase/migrations"

latest="$(git ls-tree --name-only "$base" "$dir/" | sed "s|^$dir/||" | grep '\.sql$' | sort | tail -n 1)"
if [ -z "$latest" ]; then
  echo "no migration on $base: nothing to compare" >&2
  exit 0
fi
# the files present here and not on the base (two-dot: no merge base needed, a shallow clone suffices)
added="$(git diff --name-only --diff-filter=A "$base" HEAD -- "$dir/" | sed "s|^$dir/||" | grep '\.sql$' | sort || true)"
status=0
# the base's files changed or missing here (renames as a removal plus an addition)
changed="$(git diff --name-only --no-renames --diff-filter=MDT "$base" HEAD -- "$dir/" | sed "s|^$dir/||" | grep '\.sql$' | sort || true)"
for f in $changed; do
  echo "migration $f is on $base and is changed or removed here: migrations are forward-only (restore it and add a" \
    "new migration; if this branch is behind $base, rebase it)" >&2
  status=1
done
latest_version="${latest%%_*}"
for f in $added; do
  version="${f%%_*}"
  if [[ "$version" == "$latest_version" ]]; then
    echo "migration $f shares version $latest_version with $latest, the latest on $base: rename it with a later" \
      "timestamp" >&2
    status=1
  elif [[ "$version" < "$latest_version" ]]; then
    echo "migration $f sorts before $latest, the latest on $base: rename it with a later timestamp" >&2
    status=1
  fi
done
# one version per file in this tree (HEAD)
while read -r count version; do
  [ -n "$version" ] || continue
  echo "$count migrations share version $version: rename all but one with a later timestamp" >&2
  status=1
done < <(git ls-tree --name-only HEAD "$dir/" | sed "s|^$dir/||" | grep '\.sql$' | sed 's/_.*//' | sort | uniq -cd)
if [ "$status" -eq 0 ]; then
  echo "new migrations sort after $latest (${added:-none added})"
fi
exit "$status"
