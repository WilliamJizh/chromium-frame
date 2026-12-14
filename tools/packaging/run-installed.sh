#!/bin/bash
# Run the installed Flatpak app the way a user start does (flatpak run, zypak,
# Chromium's sandbox on), for tests. Throwaway profiles must lie inside the
# app's own directory (~/.var/app/<app id>/, visible to the app at the same
# path): run the harnesses with TMPDIR=~/.var/app/<app id>/data/harness-tmp.
#
#   run-installed.sh [--direct] [--env K=V]... [--shim FILE] [<app id>] [--] [chromium args]
#
#   --direct    CHROMIUM_FRAME_DIRECT=1: Chromium with only the given switches
#               (test-selftest/selftest.py and test-xr/run.py pass their own presets)
#   --env K=V   extra environment inside the sandbox (repeatable)
#   --shim FILE write FILE, an executable running this script with the options
#               given and its own arguments, for selftest.py / run.py --chrome FILE
# Without <app id>: the one of io.github.chromium_frame.ChromiumFrame and
# io.github.chromium_frame.ChromiumFrame.Devel that is installed for this user
# (refused if both or neither are; then pass it). Turnip/Mesa knobs and
# SteamAppId set by a harness are forwarded explicitly.
set -euo pipefail

self=$(readlink -f "$0")
PK_NAME=run-installed
# shellcheck source=lib.sh
. "$(dirname "$self")/lib.sh"
app= direct=0 envs=() shim= opts=()
while (( $# )); do
  case $1 in
    --direct) direct=1; opts+=("$1") ;;
    --env) pk_operand "$1" $# "${2-}"; [[ $2 == [A-Za-z_]*=* ]] || pk_die "--env needs NAME=VALUE, not '$2'"
           envs+=("$2"); opts+=("$1" "$2"); shift ;;
    --shim) pk_operand "$1" $# "${2-}"; shim=$2; shift ;;
    --) shift; break ;;
    -*) break ;;
    *) [[ $1 == io.github.chromium_frame.ChromiumFrame || $1 == io.github.chromium_frame.ChromiumFrame.Devel ]] ||
         pk_die "$1 is not a Chromium Frame app id"
       app=$1 ;;
  esac
  shift
done
if [[ -z $app ]]; then
  installed=$(flatpak list --user --app --columns=application 2>/dev/null) ||
    pk_die "flatpak list failed; pass the app id"
  found=()
  for id in io.github.chromium_frame.ChromiumFrame io.github.chromium_frame.ChromiumFrame.Devel; do
    grep -qxF "$id" <<<"$installed" && found+=("$id")
  done
  case ${#found[@]} in
    1) app=${found[0]} ;;
    0) pk_die "no Chromium Frame app is installed for this user; pass the app id" ;;
    *) pk_die "both Chromium Frame apps are installed; pass the app id" ;;
  esac
fi

if [[ -n $shim ]]; then
  # NUL-terminated marker: tools/test-xr/run.py scans --chrome for "Chromium Frame\0"
  # (patch 0029); bash never reads past the exec line.
  if [[ -e $shim || -L $shim ]]; then
    [[ -f $shim ]] && grep -qa 'fixed OpenXR application name of the packaged build' "$shim" ||
      pk_die "$shim exists and is not a shim written here; not replacing it"
  fi
  {
    printf '#!/bin/bash\nexec %q' "$self"
    printf ' %q' ${opts[@]+"${opts[@]}"} "$app" --
    printf ' "$@"\n# fixed OpenXR application name of the packaged build: Chromium Frame\0\n'
  } >"$shim.tmp.$$"
  chmod 0755 "$shim.tmp.$$"
  mv -f -- "$shim.tmp.$$" "$shim"
  echo "run-installed: wrote $shim"
  exit 0
fi

extra=()
(( direct )) && extra+=(--env=CHROMIUM_FRAME_DIRECT=1)
for v in TU_AUTOTUNE_FLAGS TU_AUTOTUNE_ALGO TU_DEBUG MESA_GPU_TRACES MESA_SHADER_CACHE_DISABLE \
         MESA_VK_TRACE VK_LOADER_DEBUG SteamAppId SteamGameId SteamOverlayGameId; do
  [[ -n ${!v+x} ]] && extra+=(--env="$v=${!v}")
done
for kv in ${envs[@]+"${envs[@]}"}; do extra+=(--env="$kv"); done
exec flatpak run --user ${extra[@]+"${extra[@]}"} "$app" "$@"
