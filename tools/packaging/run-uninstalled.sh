#!/bin/bash
# Run the prepared Flatpak app directory (build-flatpak.sh's OUT/app) inside the
# runtime's sandbox without installing it: `flatpak build -r`, with the
# permissions its metadata requests. Nothing is registered with Flatpak; the
# app's XDG config/cache/data directories live under --home.
#
#   run-uninstalled.sh [options] <app dir> [--] [chromium args]
#
#   --home DIR        stands in for ~/.var/app/<app id> (default: <app dir>/../test-home)
#   --driver D        CHROMIUM_FRAME_VULKAN_DRIVER=host|runtime (default: the app's default)
#   --direct          CHROMIUM_FRAME_DIRECT=1: Chromium with only the given switches (harnesses)
#   --env K=V         extra environment inside the sandbox (repeatable)
#   --command CMD     run CMD inside the sandbox instead of /app/bin/chromium-frame
#   --shim FILE       instead of running: write FILE, an executable that runs this
#                     script with the options given so far and its own arguments,
#                     for test-selftest/selftest.py / test-xr/run.py --chrome FILE (an existing
#                     FILE is replaced only if it is such a shim)
#
# Options go before the app dir; what follows it (after an optional --) goes
# to Chromium. Raw Chromium without zypak, as the harnesses need it here:
#   run-uninstalled.sh --env CHROMIUM_FRAME_CHROME=/app/chromium-frame/chrome \
#     OUT/app -- --no-sandbox --user-data-dir=/tmp/p
#
# Differences from an installed app (flatpak run), all test-only:
# - flatpak build runs with the devel seccomp filter (allows ptrace/perf);
# - flatpak build grants filesystems=host by default; taken away again here
#   (--nofilesystem=host), so only the metadata's filesystems are visible;
# - no per-app directory mounts: XDG_CONFIG_HOME/XDG_CACHE_HOME/XDG_DATA_HOME are
#   set to --home, and its config/openxr and config/openvr are symlinks to the
#   host's ~/.config/openxr and ~/.config/openvr (flatpak run bind-mounts them
#   there for the xdg-config/openxr and xdg-config/openvr permissions);
# - for every --user-data-dir=X argument, X is created first and granted
#   (--filesystem=X), so harnesses can use their throwaway profiles under /tmp;
# - flatpak build does not hand the caller's environment to the app, so the
#   variables the harnesses set for a run (Turnip/Mesa knobs, SteamAppId) are
#   forwarded explicitly when set (an installed app gets TU_AUTOTUNE_FLAGS from
#   the launcher inside the sandbox).
set -euo pipefail

self=$(readlink -f "$0")
PK_NAME=run-uninstalled
# shellcheck source=lib.sh
. "$(dirname "$self")/lib.sh"
home= driver= direct=0 envs=() shim= opts=() command=/app/bin/chromium-frame
while (( $# )); do
  case $1 in
    --home) pk_operand "$1" $# "${2-}"; home=$2; opts+=("$1" "$2"); shift ;;
    --driver) pk_operand "$1" $# "${2-}"; driver=$2; opts+=("$1" "$2"); shift ;;
    --direct) direct=1; opts+=("$1") ;;
    --env) pk_operand "$1" $# "${2-}"; [[ $2 == [A-Za-z_]*=* ]] || pk_die "--env needs NAME=VALUE, not '$2'"
           envs+=("$2"); opts+=("$1" "$2"); shift ;;
    --command) pk_operand "$1" $# "${2-}"; command=$2; opts+=("$1" "$2"); shift ;;
    --shim) pk_operand "$1" $# "${2-}"; shim=$2; shift ;;
    --) shift; break ;;
    -*) echo "run-uninstalled: unknown option $1" >&2; exit 2 ;;
    *) break ;;
  esac
  shift
done
(( $# )) || pk_die "no app dir given"
app=$(readlink -f -- "$1") || pk_die "no app dir $1"; shift
[[ ${1:-} == -- ]] && shift
[[ -d $app/files && -s $app/metadata ]] && grep -qx '\[Application\]' "$app/metadata" ||
  pk_die "$app is not a complete app dir (files/ and a metadata file with [Application])"
case $driver in ''|host|runtime) ;; *) pk_die "--driver is host or runtime, not '$driver'" ;; esac

if [[ -n $shim ]]; then
  # The trailing NUL-terminated marker lets tools/test-xr/run.py recognise a build with
  # patch 0029 (it scans the --chrome file for "Chromium Frame\0"); bash never
  # reads past the exec line.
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
  echo "run-uninstalled: wrote $shim"
  exit 0
fi

home=$(pk_canonical "${home:-$(dirname "$app")/test-home}")
pk_refuse_system "$home"
mkdir -p -- "$home/config" "$home/cache" "$home/data"
for d in openxr openvr; do
  [[ -L $home/config/$d || ! -e $home/config/$d ]] && ln -sfn "$HOME/.config/$d" "$home/config/$d"
done

# Permissions from the metadata's [Context] and [Session Bus Policy].
perms=()
section=
while IFS= read -r line; do
  case $line in
    \[*\]) section=$line; continue ;;
    ''|\#*) continue ;;
  esac
  key=${line%%=*} val=${line#*=}
  case $section:$key in
    '[Context]:shared')      IFS=';' read -r -a v <<<"$val"; for x in "${v[@]}"; do [[ -n $x ]] && perms+=(--share="$x"); done ;;
    '[Context]:sockets')     IFS=';' read -r -a v <<<"$val"; for x in "${v[@]}"; do [[ -n $x ]] && perms+=(--socket="$x"); done ;;
    '[Context]:devices')     IFS=';' read -r -a v <<<"$val"; for x in "${v[@]}"; do [[ -n $x ]] && perms+=(--device="$x"); done ;;
    '[Context]:filesystems') IFS=';' read -r -a v <<<"$val"; for x in "${v[@]}"; do [[ -n $x ]] && perms+=(--filesystem="$x"); done ;;
    '[Session Bus Policy]:'*)
      case $val in talk) perms+=(--talk-name="$key") ;; own) perms+=(--own-name="$key") ;; esac ;;
  esac
done <"$app/metadata"

extra=(--filesystem="$home" --env=XDG_CONFIG_HOME="$home/config" --env=XDG_CACHE_HOME="$home/cache"
       --env=XDG_DATA_HOME="$home/data")
[[ -n $driver ]] && extra+=(--env=CHROMIUM_FRAME_VULKAN_DRIVER="$driver")
(( direct )) && extra+=(--env=CHROMIUM_FRAME_DIRECT=1)
for v in TU_AUTOTUNE_FLAGS TU_AUTOTUNE_ALGO TU_DEBUG MESA_GPU_TRACES MESA_SHADER_CACHE_DISABLE \
         MESA_VK_TRACE VK_LOADER_DEBUG SteamAppId SteamGameId SteamOverlayGameId; do
  [[ -n ${!v+x} ]] && extra+=(--env="$v=${!v}")
done
for kv in ${envs[@]+"${envs[@]}"}; do extra+=(--env="$kv"); done
for a in "$@"; do
  case $a in --user-data-dir=?*) mkdir -p -- "${a#*=}"; extra+=(--filesystem="$(readlink -f -- "${a#*=}")") ;; esac
done

exec flatpak build -r --die-with-parent --nofilesystem=host ${perms[@]+"${perms[@]}"} "${extra[@]}" "$app" "$command" "$@"
