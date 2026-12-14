#!/bin/bash
# Apply patches/series to a Chromium checkout, in order.
#
#   tools/apply-patches.sh <path-to-src> [--check]
#
# <path-to-src> is the Chromium `src` directory at the tag in CHROMIUM_VERSION.
# Each patch is applied with `git apply --index` (falling back to `--3way`,
# which needs the pre-image blobs, i.e. a full checkout). The first patch that
# does not apply stops the run, is named, and the exit code is 1; patches
# before it stay applied (undo with `git -C <src> reset --hard` or
# `git -C <src> checkout -- <files>`).
#
# Re-running on a tree where the whole series is already applied does nothing;
# a partly patched or hand-edited tree is refused (restore the files first).
#
# --check: apply nothing; check that the whole series applies in order to the
# files as they are in the worktree, using a scratch copy of only the files the
# series touches (works on a sparse or blobless checkout too).
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
series=$here/patches/series
src=${1:-}
mode=${2:-apply}
[[ -n $src && -d $src ]] || { echo "usage: $0 <path-to-chromium-src> [--check]" >&2; exit 2; }
src=$(cd "$src" && pwd)
[[ -f $series ]] || { echo "no $series" >&2; exit 2; }

patches=()
while IFS= read -r line || [[ -n $line ]]; do
  line=${line%%#*}
  line=$(echo "$line" | tr -d '[:space:]')
  [[ -n $line ]] && patches+=("$here/patches/$line")
done <"$series"
(( ${#patches[@]} )) || { echo "series is empty" >&2; exit 2; }
for p in "${patches[@]}"; do
  [[ -f $p ]] || { echo "missing patch file: $p" >&2; exit 2; }
  if grep -q $'\r$' "$p"; then echo "CRLF line endings in $(basename "$p")" >&2; exit 2; fi
done

want=$(tr -d '[:space:]' <"$here/CHROMIUM_VERSION" 2>/dev/null || true)
have=$(git -C "$src" describe --tags --exact-match HEAD 2>/dev/null || true)
if [[ -n $want && -n $have && $have != "$want" ]]; then
  echo "warning: $src is at $have, the series is for $want" >&2
fi

# Files the series touches (the "a/" side of every diff header; new files
# would show as a/dev/null and are skipped).
files=$(grep -h '^diff --git a/' "${patches[@]}" | awk '{sub("^a/","",$3); print $3}' | sort -u)

# Build the fully patched version of those files in a scratch repo: proves the
# series applies in order and gives the expected result to compare against.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for f in $files; do
  if [[ -f $src/$f ]]; then
    mkdir -p "$tmp/$(dirname "$f")"
    if [[ $mode == --check ]]; then
      cp "$src/$f" "$tmp/$f"        # worktree copy: fine for a sparse/blobless checkout
    else
      git -C "$src" show "HEAD:$f" >"$tmp/$f"   # the pristine file, even if src is patched
    fi
  fi
done
git -C "$tmp" init -q
git -C "$tmp" add -A
git -C "$tmp" -c user.name=check -c user.email=check@invalid commit -qm base
clean=1
for p in "${patches[@]}"; do
  if git -C "$tmp" apply --index "$p"; then
    if [[ $mode == --check ]]; then echo "ok      $(basename "$p")"; fi
  else
    echo "FAILED  $(basename "$p") does not apply cleanly after the patches before it" >&2
    [[ $mode == --check ]] && exit 1
    clean=0
    break
  fi
done
if [[ $mode == --check ]]; then
  echo "series applies cleanly in order (${#patches[@]} patches)"
  exit 0
fi

cd "$src"
if (( ! clean )); then
  # Not the pinned tag (or a moved upstream): try patch by patch, 3-way.
  echo "warning: trying patch by patch with --3way" >&2
elif git diff --quiet HEAD -- $files; then
  :
else
  # State of the touched files: all at HEAD (apply everything), all exactly as the
  # series leaves them (nothing to do), or anything else (stop, don't guess).
  same=1
  for f in $files; do
    cmp -s "$tmp/$f" "$src/$f" || { same=0; break; }
  done
  if (( same )); then
    echo "series already applied (${#patches[@]} patches); nothing to do"
    exit 0
  fi
  echo "touched files match neither HEAD nor the patched result:" >&2
  git diff --stat HEAD -- $files >&2
  echo "restore them (git checkout HEAD -- <files>) and run again" >&2
  exit 1
fi

for p in "${patches[@]}"; do
  name=$(basename "$p")
  if git apply --index "$p" 2>/dev/null; then
    echo "applied $name"
  elif git apply --index --3way "$p"; then
    echo "applied $name (3-way merge; review the result)"
  else
    echo "FAILED  $name: stopping here; the patches before it stay applied" >&2
    exit 1
  fi
done
echo "all ${#patches[@]} patches applied"
