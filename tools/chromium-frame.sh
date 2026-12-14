#!/bin/bash
# chromium-frame launcher for the Steam Frame (SteamOS, gamescope, SteamVR).
#
#   chromium-frame.sh [chromium args...] [URL]
#
# Starts the chromium-frame build with the runtime flags the patch series
# needs. All arguments go to Chromium. Our --enable-features/--disable-features
# and --load-extension lists are merged with any given on the command line or
# in the flags file (Chromium itself only honours the last such switch).
#
# Environment:
#   CHROMIUM_FRAME_CHROME   chrome binary (default: ./chrome next to this
#                           script, else ../chrome)
#   CHROMIUM_FRAME_CONFIG   config dir (default ~/.config/chromium-frame); holds
#                           the default profile (profile/) and an optional
#                           `flags` file, one extra switch per line, # comments
#   CHROMIUM_FRAME_NO_SECCOMP=1  turn the seccomp-bpf filter off (see below)
#   CHROMIUM_FRAME_VRCMD    SteamVR's vrcmd (default
#                           /opt/steamvr/bin/linuxarm64/vrcmd), see below
#   CHROMIUM_FRAME_TURNIP_LIB  Turnip library turnip-tiled-xr=auto looks at
#                           (default /usr/lib/libvulkan_freedreno.so)
#   CHROMIUM_FRAME_EXTENSIONS_DIR  where the bundled extensions are (default
#                           extensions/ next to this script; the Flatpak has
#                           them read-only in /app/chromium-frame/extensions)
#
# Config file $CHROMIUM_FRAME_CONFIG/config: launcher settings, `name=value` per
# line, # comments (a line of the same form in `flags` is read as a setting too
# and not passed to Chromium). The first two are off unless the line is there:
#   steamvr-default-refresh=<Hz>   see steamvr_default_refresh below
#   webxr-msrtt=on                 expose the multisampled-render-to-texture
#                                  extensions to WebGL (default off; needs
#                                  patch 0032, see the flags list below)
#   turnip-tiled-xr=auto|on|off    let Turnip tile the WebXR render pass
#                                  (default auto: on when the driver knows
#                                  the flag; see turnip_tiled_xr below)
#   extensions=recenter,controllers  bundled extensions to load (default both;
#                                  `none` for none): recenter = hold B or Y to
#                                  recentre a WebXR view, controllers = pages
#                                  that ask for hand tracking only as an option
#                                  get controllers (tools/extensions/README.md).
#                                  Extensions of your own: a
#                                  --load-extension=<dir>[,<dir>...] line in
#                                  `flags`, added to these.
#
# Display refresh rate and render height in WebXR are SteamVR's per-application
# settings, not the browser's (NOTES.md, "Display rate and render height on the
# Frame"). For 60 fps video set 120 Hz once: SteamVR Settings -> Video ->
# Per-Application Video Settings -> Chromium Frame -> Refresh Rate Override.
# The app key is "system.generated.openxr.chromium frame." (patch 0029: fixed
# OpenXR application name, so the setting survives browser updates; default
# 72 Hz until set). This launcher sets no SteamAppId; started from a Steam
# shortcut, the key is that shortcut's (steam.app.<id>) instead.
# With steamvr-default-refresh=<Hz> in the config file the launcher fills in
# that key's preferredRefreshRate when it is unset (see steamvr_default_refresh).
#
# On the headset every launch must be serialized with the shared lock:
#   flock -w 900 ~/chromium-frame/lock chromium-frame.sh ...
#
# Flag sources: yellkell/frameplayer tools/webxr/frame-title/launch.sh
# (Chromium XR 157, the configuration that passes the decode self-test) and
# mmis1000/chromium-webxr-steam-frame frame/chromium-xr (158).
set -euo pipefail

here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
chrome=${CHROMIUM_FRAME_CHROME:-}
if [[ -z $chrome ]]; then
  for c in "$here/chrome" "$here/../chrome"; do
    [[ -x $c ]] && { chrome=$c; break; }
  done
fi
[[ -n $chrome && -x $chrome ]] || {
  echo "chromium-frame: no chrome binary (set CHROMIUM_FRAME_CHROME)" >&2; exit 1; }
conf=${CHROMIUM_FRAME_CONFIG:-$HOME/.config/chromium-frame}

# Steam preloads its overlay (gameoverlayrenderer.so) into what it launches; it
# crashes Chromium's zygote and then "GPU process isn't usable". Drop it, keep
# anything else that was preloaded. (Both references do this.)
if [[ -n ${LD_PRELOAD:-} ]]; then
  keep=()
  IFS=' :' read -r -d '' -a libs < <(printf '%s' "$LD_PRELOAD") || true
  for lib in ${libs[@]+"${libs[@]}"}; do
    [[ -z $lib || $lib == *gameoverlayrenderer.so ]] || keep+=("$lib")
  done
  if (( ${#keep[@]} )); then
    LD_PRELOAD=$(IFS=:; echo "${keep[*]}")
    export LD_PRELOAD
  else
    unset LD_PRELOAD
  fi
fi

# Features we need on:
# - OpenXR: the Linux OpenXR device (WebXR through SteamVR) is off by default.
# - Vulkan, DefaultANGLEVulkan, VulkanFromANGLE: Skia and ANGLE (WebGL) on
#   Vulkan (Turnip), sharing ANGLE's VkDevice. yellkell: only this gives the XR
#   device a GPU fence so the next page frame overlaps GPU work (Fire Fight 2:
#   38 fps on GL/zink, 54 on Vulkan). It is also the configuration Chromium XR
#   157 passes the decode self-test with (all clips on V4L2, canvas and WebGL
#   readable). mmis1000 instead disables VulkanFromANGLE/DefaultANGLEVulkan for
#   direct NV12 import into WebGL; that setup is the one that logged the
#   gbm_support_x11 NV12 failures on the headset, so it is not used here.
#   Patch 0004 makes WebGL take the RGBA copy path with this setup.
#   On Linux, V4L2 decode is only enabled with Skia on Vulkan (or with GL plus
#   AcceleratedVideoDecodeLinuxGL), see media/mojo/services/
#   gpu_mojo_media_client_linux.cc.
# - AcceleratedVideoDecoder: hardware decode on Linux (kAcceleratedVideoDecode-
#   Linux) is off by default in builds without VA-API.
# - PreferV4L2VideoAcceleration: pick V4L2 over VA-API; a no-op in our build
#   (VA-API is not compiled in), kept so the flag set matches the self-test's
#   "xr" preset and Chromium XR 157.
enable=(OpenXR Vulkan DefaultANGLEVulkan VulkanFromANGLE AcceleratedVideoDecoder PreferV4L2VideoAcceleration)
disable=()

flags=(
  --use-angle=vulkan
  # The Linux OpenXR backend can't composite WebXR layers, but pages are still
  # offered XRWebGLBinding.createProjectionLayer and three.js then draws into a
  # projection layer: the headset stays black. Without the API three.js falls
  # back to an XRWebGLLayer, which works. (yellkell)
  --disable-blink-features=WebXRLayers
  # gamescope's X display (Xwayland), where each app window is a panel.
  --ozone-platform=x11
  # A first-run or keyring prompt would be invisible in the headset.
  --no-first-run --no-default-browser-check --password-store=basic
  --enable-logging=stderr
)

# Antialiased WebXR rendered with implicit (multisampled-render-to-texture)
# resolve never reached the headset: every antialiased page was black.
# Without these extensions Blink resolves with a blit, which works. (yellkell)
# Still so on 159 (build 5): ANGLE moves the XR intermediate texture onto a
# private image when it is bound for MSRTT, so the runtime's image is never
# written (NOTES "Depth, MSAA and the tiler"). Patch 0032 (Blink) avoids that.
# Until a build with it has shown the XR intermediate being written, the
# extensions stay off unless the config has webxr-msrtt=on (added below, after
# the config is read).
msrtt_off="--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture"

# Sandbox: kept on. Stock Chromium 158 on this headset runs WebXR with the
# seccomp filter on (SteamOS 0.5.8+ fixed the XR permission issue), and
# mmis1000's launcher dropped --disable-seccomp-filter-sandbox on SteamOS 0.5.7.
# yellkell's default title turns it off only because its build predates that.
# Escape hatch for diagnosing an XR session SteamVR refuses:
if [[ ${CHROMIUM_FRAME_NO_SECCOMP:-0} == 1 ]]; then
  # --test-type hides the "unsupported command-line flag" bar.
  flags+=(--disable-seccomp-filter-sandbox --test-type)
fi

# Without a window manager a window saved partly off-screen stays there and the
# pointer can't reach its edge: open at the top-left, the size of the screen.
size=$(xdpyinfo 2>/dev/null | awk '/dimensions:/ {print $2; exit}' || true)
[[ $size =~ ^[0-9]+x[0-9]+$ ]] || size=1280x720
flags+=(--window-position=0,0 --window-size="${size/x/,}")

# Launcher settings (config file, and `name=value` lines of the flags file).
cfg_default_refresh=
cfg_msrtt=off
cfg_tiled=auto
cfg_extensions=recenter,controllers
cfg_line() {  # $1: a trimmed line; returns 1 if it is not a launcher setting
  case $1 in
    steamvr-default-refresh=*) cfg_default_refresh=${1#*=} ;;
    webxr-msrtt=*)
      case ${1#*=} in
        on|off) cfg_msrtt=${1#*=} ;;
        *) echo "chromium-frame: webxr-msrtt=${1#*=} is not on or off, using off" >&2
           cfg_msrtt=off ;;
      esac ;;
    turnip-tiled-xr=*)
      case ${1#*=} in
        auto|on|off) cfg_tiled=${1#*=} ;;
        *) echo "chromium-frame: turnip-tiled-xr=${1#*=} is not auto, on or off, using auto" >&2
           cfg_tiled=auto ;;
      esac ;;
    extensions=*) cfg_extensions=${1#*=} ;;
    *) return 1 ;;
  esac
}
trim() { printf '%s' "${1%%#*}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//'; }
if [[ -f $conf/config ]]; then
  while IFS= read -r line || [[ -n $line ]]; do
    line=$(trim "$line")
    [[ -z $line ]] || cfg_line "$line" ||
      echo "chromium-frame: $conf/config: unknown setting '$line' ignored" >&2
  done <"$conf/config"
fi

# Extra switches: the flags file, then the command line (later ones win).
extra=()
if [[ -f $conf/flags ]]; then
  while IFS= read -r flag || [[ -n $flag ]]; do
    flag=$(trim "$flag")
    [[ -z $flag ]] || cfg_line "$flag" || extra+=("$flag")
  done <"$conf/flags"
fi
extra+=("$@")

# After both files: webxr-msrtt can be in either.
if [[ $cfg_msrtt != on ]]; then
  flags+=("$msrtt_off")
else
  echo "chromium-frame: webxr-msrtt=on: multisampled-render-to-texture extensions exposed" >&2
fi

# turnip-tiled-xr (config or flags file). Turnip (Mesa's Adreno Vulkan driver)
# draws a render pass with fewer than 5 draws straight to memory without asking
# its bandwidth estimate ("Too few draws to tune", tu_autotune.cc). A WebXR video
# page's frame is exactly such a pass, one draw per eye into a 3456x1728 2x MSAA
# target with depth, and in memory it costs 5.7-5.9 ms of GPU per frame against
# 3.4-3.9 ms tiled: 96-104 fps at 120 Hz instead of 120 (NOTES.md, "Turnip
# tiling of the XR pass"). TU_AUTOTUNE_FLAGS=tune_small, set for the browser
# only, lets the estimate decide those passes too; passes it finds cheaper in
# memory stay there. auto (default): on when the Turnip library knows the flag.
# Build 7: no worse anywhere else (2D, video, colour, decode; NOTES). Never
# replaces a TU_AUTOTUNE_FLAGS that is already set. TU_DEBUG=gmem or =sysmem
# still win over it (the driver checks them first).
turnip_tiled_xr() {
  local lib=${CHROMIUM_FRAME_TURNIP_LIB:-/usr/lib/libvulkan_freedreno.so}
  case $cfg_tiled in
    off) return 0 ;;
    auto) [[ -r $lib ]] && grep -qaF tune_small "$lib" || return 0 ;;
  esac
  if [[ -n ${TU_AUTOTUNE_FLAGS+x} ]]; then
    echo "chromium-frame: TU_AUTOTUNE_FLAGS=$TU_AUTOTUNE_FLAGS already set, turnip-tiled-xr leaves it" >&2
    return 0
  fi
  export TU_AUTOTUNE_FLAGS=tune_small
}
turnip_tiled_xr

# Bundled extensions (config `extensions`), loaded before any of the user's.
ext_dir=${CHROMIUM_FRAME_EXTENSIONS_DIR:-$here/extensions}
load=()
if [[ $cfg_extensions != none ]]; then
  IFS=, read -r -a names <<<"$cfg_extensions"
  for n in ${names[@]+"${names[@]}"}; do
    n=$(trim "$n")
    case $n in
      '') ;;
      recenter|controllers)
        if [[ -f $ext_dir/frame-$n/manifest.json ]]; then
          load+=("$ext_dir/frame-$n")
        else
          echo "chromium-frame: extension '$n' not found in $ext_dir, not loaded" >&2
        fi ;;
      *) echo "chromium-frame: extensions=$cfg_extensions: unknown extension '$n' ignored (recenter, controllers or none)" >&2 ;;
    esac
  done
fi

# Merge feature and extension lists; note whether a profile directory was given.
pass=()
have_profile=0
for a in ${extra[@]+"${extra[@]}"}; do
  case $a in
    --enable-features=*)  IFS=, read -r -a f <<<"${a#*=}"; enable+=("${f[@]}") ;;
    --disable-features=*) IFS=, read -r -a f <<<"${a#*=}"; disable+=("${f[@]}") ;;
    --load-extension=*)   IFS=, read -r -a f <<<"${a#*=}"; load+=(${f[@]+"${f[@]}"}) ;;
    --user-data-dir=*)    have_profile=1; pass+=("$a") ;;
    *)                    pass+=("$a") ;;
  esac
done
# One --load-extension with every directory once (bundled first). Chromium
# ignores the switch unless DisableLoadExtensionCommandLineSwitch is disabled.
if (( ${#load[@]} )); then
  uniq=()
  for d in "${load[@]}"; do
    [[ -z $d ]] && continue
    dup=0
    for u in ${uniq[@]+"${uniq[@]}"}; do [[ $u == "$d" ]] && dup=1; done
    (( dup )) || uniq+=("$d")
  done
  if (( ${#uniq[@]} )); then
    flags+=(--load-extension="$(IFS=,; echo "${uniq[*]}")")
    have=0
    for d in ${disable[@]+"${disable[@]}"}; do [[ $d == DisableLoadExtensionCommandLineSwitch ]] && have=1; done
    (( have )) || disable+=(DisableLoadExtensionCommandLineSwitch)
  fi
fi
# A feature disabled explicitly is taken out of our enable list (Chromium lets
# --enable-features win when a feature is in both).
if (( ${#disable[@]} )); then
  kept=()
  for e in "${enable[@]}"; do
    drop=0
    for d in "${disable[@]}"; do [[ ${e%%<*} == "${d%%<*}" ]] && drop=1; done
    (( drop )) || kept+=("$e")
  done
  enable=(${kept[@]+"${kept[@]}"})
fi
if (( ! have_profile )); then
  mkdir -p "$conf/profile"
  flags=(--user-data-dir="$conf/profile" "${flags[@]}")
fi
flags+=(--enable-features="$(IFS=,; echo "${enable[*]}")")
(( ${#disable[@]} )) && flags+=(--disable-features="$(IFS=,; echo "${disable[*]}")")

# SteamVR's per-application settings key of this browser: patch 0029's
# kOpenXrApplicationName ("Chromium Frame") lower-cased, then "." and the
# executable name, which SteamVR cannot see in the sandboxed XR process (empty).
# Keep in step with device/vr/openxr/openxr_platform_helper.cc.
steamvr_app_key='system.generated.openxr.chromium frame.'

# Off unless the config has steamvr-default-refresh=<Hz>. When SteamVR is
# running and this browser's key has no preferredRefreshRate, set it to <Hz>
# through vrcmd (live, SteamVR writes steamvr.vrsettings). Never overwrites a
# value (the user's own, from SteamVR's per-application settings, wins), never
# touches another key or section, never stops the launch. Without it SteamVR
# runs the browser at the Frame driver's default of 72 Hz, which judders with
# 60 fps video; 120 is the rate measured best for it (NOTES.md). Inside the
# Flatpak it cannot work (the sandbox's PID namespace hides SteamVR's
# vrserver), so there it only says so on stderr.
steamvr_default_refresh() {
  local hz=$1 vrcmd=${CHROMIUM_FRAME_VRCMD:-/opt/steamvr/bin/linuxarm64/vrcmd}
  local name="$steamvr_app_key.preferredRefreshRate" out probe raw=$1
  if [[ -e ${CHROMIUM_FRAME_TEST_FLATPAK_INFO:-/.flatpak-info} ]]; then
    echo "chromium-frame: steamvr-default-refresh does nothing inside the Flatpak (the sandbox cannot see SteamVR's vrserver); set the rate in SteamVR -> Settings -> Video -> Per-Application Video Settings -> Chromium Frame" >&2
    return 0
  fi
  # At most three digits after leading zeroes: bash arithmetic wraps larger
  # numbers (18446744073709551736 would read as 120).
  if [[ $raw =~ ^0*([0-9]{1,3})$ ]]; then hz=$((10#${BASH_REMATCH[1]})); else hz=0; fi
  if (( hz < 60 || hz > 144 )); then
    echo "chromium-frame: steamvr-default-refresh=$raw is not 60..144, ignored" >&2
    return 0
  fi
  [[ -x $vrcmd ]] || return 0
  pgrep -x vrserver >/dev/null 2>&1 || return 0  # SteamVR not running
  # -k: a vrcmd that ignores TERM must not hold up the browser start.
  run_vrcmd() { LD_LIBRARY_PATH=$(dirname "$vrcmd") timeout -k 1 5 "$vrcmd" "$@" 2>/dev/null; }
  # vrcmd prints "<name>=<value>", or nothing for an absent key; it also prints
  # nothing when it cannot reach vrserver, so first read a key that always
  # exists: unless that answers, do nothing.
  probe=$(run_vrcmd --settings-int steamvr.preferredRefreshRate) || return 0
  [[ $probe =~ =[0-9]+$ ]] || return 0
  # Best effort, not atomic: vrcmd has no "set if absent", so a value chosen in
  # SteamVR's own settings UI in the moment between this read and the write
  # below would be replaced. The read is the last thing before the write to
  # keep that window to one process start.
  out=$(run_vrcmd --settings-int "$name") || return 0
  [[ -z $out ]] || return 0  # set already (or unreadable): leave it
  run_vrcmd --set-settings-int "$name" "$hz" >/dev/null || return 0
  echo "chromium-frame: SteamVR '$steamvr_app_key' had no refresh rate; set to $hz Hz" >&2
}
if [[ -n $cfg_default_refresh ]]; then
  steamvr_default_refresh "$cfg_default_refresh" || true
fi

exec "$chrome" "${flags[@]}" ${pass[@]+"${pass[@]}"}
