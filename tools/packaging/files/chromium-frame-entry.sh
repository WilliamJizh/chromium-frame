#!/bin/bash
# Flatpak entry point of Chromium Frame (installed as /app/bin/chromium-frame,
# the app's `command`). Chooses the Vulkan driver and the config directory,
# then runs the launcher (chromium-frame.sh), which starts Chromium through
# zypak (chrome-zypak): Chromium's own sandbox inside Flatpak.
#
# Environment (set with `flatpak override --user --env=NAME=VALUE <app id>`
# or `flatpak run --env=...`):
#   CHROMIUM_FRAME_VULKAN_DRIVER=host|runtime
#       host (default): SteamOS's own Turnip (/usr/lib/libvulkan_freedreno.so,
#       seen as /run/host/usr/lib through the host-os:ro permission), the
#       driver the project's measurements were made with and the only one of
#       the two that shows 6K 10-bit HEVC (the runtime's Mesa 26.2.8 decodes
#       it to a black picture, in pages and in WebXR). WebXR with the sandbox
#       on needs patch 0034 (build 10 on): the XR process's sandbox otherwise
#       cannot read the driver named in VK_DRIVER_FILES and SteamVR's
#       compositor client finds no Vulkan driver. Before each start the host
#       driver is checked the way it will be used: the dynamic loader
#       resolves the library and all its dependencies with this sandbox's
#       library path (missing sonames, too-old symbol versions), then
#       vulkan-probe.py creates a Vulkan instance and a device on it (about
#       35 ms together). Its manifest is written from the host's own
#       (/run/host/usr/share/vulkan/icd.d/freedreno_icd.<arch>.json, which
#       gives the API version) into $XDG_CACHE_HOME/chromium-frame/vulkan/. If
#       any step fails (say, after a SteamOS update the runtime cannot
#       satisfy), the runtime's driver is used, with a warning that says why.
#       runtime: the Freedesktop runtime's GL extension (Mesa 26.2.x Turnip),
#       found through the Vulkan loader's default search (inherited
#       VK_DRIVER_FILES, VK_ICD_FILENAMES and VK_ADD_DRIVER_FILES are
#       dropped); the configuration the Flathub Chrome app runs on the Frame.
#       Chosen only when set; unset, empty or another value means host.
#   CHROMIUM_FRAME_CONFIG  config dir (default $XDG_CONFIG_HOME/chromium-frame,
#       which flatpak run sets to ~/.var/app/<app id>/config/chromium-frame).
#   CHROMIUM_FRAME_DIRECT=1  for test harnesses only: run Chromium with exactly
#       the given switches (no launcher flags, no config), after the driver
#       choice above. tools/test-selftest/selftest.py and tools/test-xr/run.py pass
#       their own presets.
#   CHROMIUM_FRAME_TEST_HOST_DRIVER, CHROMIUM_FRAME_TEST_HOST_ICD  for tests
#       only: another host driver library or host manifest to check (a broken
#       copy, to see the fallback happen). CHROMIUM_FRAME_TEST_PROBE: another
#       probe script (the stub tests' stand-in for vulkan-probe.py).
#   CHROMIUM_FRAME_CHROME  for tests only: the binary instead of chrome-zypak.
#       An app run uninstalled (flatpak build) cannot use zypak: the portal
#       starts the sandboxed zygote with `flatpak run <app id>`, which needs
#       the app installed; such tests use /app/chromium-frame/chrome and
#       --no-sandbox.
set -euo pipefail

dir=/app/chromium-frame
export CHROMIUM_FRAME_CONFIG=${CHROMIUM_FRAME_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/chromium-frame}
export CHROMIUM_FRAME_CHROME=${CHROMIUM_FRAME_CHROME:-$dir/chrome-zypak}

arch=$(uname -m)
host_lib=${CHROMIUM_FRAME_TEST_HOST_DRIVER:-/run/host/usr/lib/libvulkan_freedreno.so}
host_icd=${CHROMIUM_FRAME_TEST_HOST_ICD:-/run/host/usr/share/vulkan/icd.d/freedreno_icd.$arch.json}
runtime_lib=/usr/lib/$arch-linux-gnu/GL/default/lib/libvulkan_freedreno.so
# Host Turnip's libraries that the runtime does not carry (libdisplay-info.so.3,
# libSPIRV-Tools.so); /app/lib/host-mesa holds symlinks to exactly these, so
# nothing else is taken from the host. An inherited LD_LIBRARY_PATH (a start
# from inside a running instance) loses that directory first, so runtime mode
# never keeps it and host mode never adds it twice.
ld_rest=
IFS=: read -r -a ld_parts <<<"${LD_LIBRARY_PATH:-}"
for p in ${ld_parts[@]+"${ld_parts[@]}"}; do
  [[ -n $p && $p != /app/lib/host-mesa ]] && ld_rest+=${ld_rest:+:}$p
done
host_ld_path=/app/lib/host-mesa${ld_rest:+:$ld_rest}
vk_cache=${XDG_CACHE_HOME:-$HOME/.cache}/chromium-frame/vulkan
probe_py=${CHROMIUM_FRAME_TEST_PROBE:-/app/libexec/chromium-frame/vulkan-probe.py}

# host_driver_check: 0 and $host_manifest set if the host driver loads and
# works here; otherwise 1 and $why says what failed.
host_driver_check() {
  local ldso out api json probe
  [[ -r $host_lib ]] || { why="no $host_lib"; return 1; }
  [[ -r $host_icd ]] || { why="no host manifest $host_icd"; return 1; }
  json=$(<"$host_icd")
  if [[ $json =~ \"api_version\"[[:space:]]*:[[:space:]]*\"([0-9]+\.[0-9]+\.[0-9]+)\" ]]; then
    api=${BASH_REMATCH[1]}
  else
    why="no api_version in $host_icd"; return 1
  fi
  for ldso in /lib/ld-linux-$arch.so.1 /usr/lib/$arch-linux-gnu/ld-linux-$arch.so.1 ""; do
    [[ -x $ldso ]] && break
  done
  [[ -n $ldso ]] || { why="no dynamic loader found to check it with"; return 1; }
  # Every dependency resolved and every symbol version present (a missing
  # version is reported with exit status 0, hence the text check too).
  if ! out=$(LD_LIBRARY_PATH=$host_ld_path LD_BIND_NOW=1 LD_WARN=1 "$ldso" --list "$host_lib" 2>&1) ||
     [[ $out == *"not found"* || $out == *"undefined symbol"* || $out == *"error while loading"* ]]; then
    out=${out//$'\n'/ }
    why="its libraries do not load here: ${out:0:300}"; return 1
  fi
  command -v python3 >/dev/null || { why="no python3 to probe it with"; return 1; }
  mkdir -p "$vk_cache" || { why="cannot create $vk_cache"; return 1; }
  # One manifest per (library, API version): concurrent starts in other PID
  # namespaces, or with another test driver, never share a name. Written to a
  # file created exclusively, then renamed into place.
  local key tmp
  key=$(printf '%s\n%s\n' "$host_lib" "$api" | sha256sum | cut -c1-16)
  host_manifest=$vk_cache/freedreno_host_icd-$key.json
  tmp=$(mktemp "$vk_cache/.freedreno_host_icd.XXXXXXXX") || { why="cannot write in $vk_cache"; return 1; }
  if ! printf '{\n    "file_format_version": "1.0.1",\n    "ICD": {\n        "library_path": "%s",\n        "library_arch": "64",\n        "api_version": "%s"\n    }\n}\n' \
         "$host_lib" "$api" >"$tmp" || ! chmod 0644 "$tmp" || ! mv -f -- "$tmp" "$host_manifest"; then
    rm -f -- "$tmp"; why="cannot write $host_manifest"; return 1
  fi
  # A real start of the driver: instance, physical device, logical device.
  if ! probe=$(env -u VK_ICD_FILENAMES -u VK_ADD_DRIVER_FILES VK_DRIVER_FILES="$host_manifest" \
               LD_LIBRARY_PATH="$host_ld_path" timeout -k 1 10 \
               python3 -I "$probe_py" "$dir/libvulkan.so.1" 2>&1); then
    probe=${probe//$'\n'/ }
    why="it does not start: ${probe:0:300}"; return 1
  fi
  return 0
}

driver=${CHROMIUM_FRAME_VULKAN_DRIVER:-host}
driver=${driver,,}
case $driver in
  host|runtime) ;;
  *) echo "chromium-frame: CHROMIUM_FRAME_VULKAN_DRIVER=$CHROMIUM_FRAME_VULKAN_DRIVER is not host or runtime, using host" >&2
     driver=host ;;
esac
if [[ $driver == host ]] && ! host_driver_check; then
  echo "chromium-frame: host Vulkan driver not usable ($why), using the runtime's" >&2
  driver=runtime
  # Only after a fallback (a working host driver costs nothing here): say so if
  # the runtime's does not start either; Chromium then draws without Vulkan.
  if command -v python3 >/dev/null &&
     ! probe=$(env -u VK_DRIVER_FILES -u VK_ICD_FILENAMES -u VK_ADD_DRIVER_FILES -u LD_LIBRARY_PATH \
               ${ld_rest:+LD_LIBRARY_PATH=$ld_rest} timeout -k 1 10 \
               python3 -I "$probe_py" "$dir/libvulkan.so.1" 2>&1); then
    echo "chromium-frame: the runtime's Vulkan driver does not start either (${probe//$'\n'/ })" >&2
  fi
fi
unset VK_ICD_FILENAMES VK_ADD_DRIVER_FILES
if [[ $driver == host ]]; then
  export VK_DRIVER_FILES=$host_manifest
  export LD_LIBRARY_PATH=$host_ld_path
  # The launcher's turnip-tiled-xr=auto looks for tune_small in this library.
  export CHROMIUM_FRAME_TURNIP_LIB=$host_lib
else
  unset VK_DRIVER_FILES
  if [[ -n $ld_rest ]]; then export LD_LIBRARY_PATH=$ld_rest; else unset LD_LIBRARY_PATH; fi
  export CHROMIUM_FRAME_TURNIP_LIB=$runtime_lib
fi
export CHROMIUM_FRAME_VULKAN_DRIVER=$driver

if [[ ${CHROMIUM_FRAME_DIRECT:-0} == 1 ]]; then
  exec "$CHROMIUM_FRAME_CHROME" "$@"
fi
exec "$dir/chromium-frame.sh" "$@"
