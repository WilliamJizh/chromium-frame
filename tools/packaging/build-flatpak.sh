#!/bin/bash
# Build a Flatpak bundle of Chromium Frame from a build directory, without
# flatpak-builder and without an SDK: hand-written metadata, then
# `flatpak build-export` and `flatpak build-bundle`. Nothing is installed and no
# installation, remote or runtime is touched. aarch64 only (the Steam Frame).
#
# Every run writes into a NEW directory it creates under --out,
#   <out>/<app id>-<version>-<UTC time>/  app/ (runnable uninstalled with
#                                         run-uninstalled.sh), repo/ (OSTree
#                                         repo), <app id>-<version>.flatpak
# and refuses if that directory exists. Nothing that existed before the run is
# deleted or replaced, except <out>/latest, a text file naming the last
# complete directory, written last. A failed run leaves its directory with an
# INCOMPLETE file in it.
#
#   build-flatpak.sh --build <build dir> --out <dir> [options]
#
#   --build DIR       a chromium-frame build (chrome, *.pak, locales/, ...)
#   --out DIR         where the run's directory is created (created if missing)
#   --release         app id io.github.chromium_frame.ChromiumFrame; default is
#                     the prototype id ...ChromiumFrame.Devel, which can never
#                     replace or be mistaken for a release
#   --launcher FILE   launcher to package (default: ../chromium-frame.sh next to
#                     this script, i.e. the fork's current one)
#   --extensions DIR  bundled extensions, installed read-only next to the
#                     launcher in /app/chromium-frame/extensions (default:
#                     ../extensions next to this script; every subdirectory
#                     with a manifest.json)
#   --zypak-from DIR  files/ of an installed app that carries zypak (default:
#                     the Flathub Google Chrome app in the system installation;
#                     resolved to its deployment, whose commit, version, runtime
#                     and the hashes of every copied file go into PACKAGE-INFO.txt)
#   --runtime-branch  org.freedesktop.Platform branch (default 26.08, the one
#                     zypak there was built against)
#   --branch NAME     Flatpak branch of the app (default stable)
#   --fork-commit SHA recorded in PACKAGE-INFO.txt
#   --no-bundle       stop after preparing app/
set -euo pipefail

here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
PK_NAME=build-flatpak
# shellcheck source=lib.sh
. "$here/lib.sh"
build= out= release=0 launcher=$here/../chromium-frame.sh extensions=$here/../extensions bundle=1
zypak_from=/var/lib/flatpak/app/com.google.Chrome/current/active/files
runtime_branch=26.08 branch=stable fork_commit=
while (( $# )); do
  case $1 in
    --build) pk_operand "$1" $# "${2-}"; build=$2; shift ;;
    --out) pk_operand "$1" $# "${2-}"; out=$2; shift ;;
    --release) release=1 ;;
    --launcher) pk_operand "$1" $# "${2-}"; launcher=$2; shift ;;
    --extensions) pk_operand "$1" $# "${2-}"; extensions=$2; shift ;;
    --zypak-from) pk_operand "$1" $# "${2-}"; zypak_from=$2; shift ;;
    --runtime-branch) pk_operand "$1" $# "${2-}"; runtime_branch=$2; shift ;;
    --branch) pk_operand "$1" $# "${2-}"; branch=$2; shift ;;
    --fork-commit) pk_operand "$1" $# "${2-}"; fork_commit=$2; shift ;;
    --no-bundle) bundle=0 ;;
    *) echo "build-flatpak: unknown argument $1" >&2; exit 2 ;;
  esac
  shift
done
[[ -n $build && -n $out ]] || { sed -n '2,/^set -euo/p' "$0" | sed '$d'; exit 2; }
[[ $(uname -m) == aarch64 ]] || pk_die "aarch64 only (this is $(uname -m))"
flatpak_arch=aarch64 elf_machine=183
[[ -x $build/chrome ]] || { echo "build-flatpak: no $build/chrome" >&2; exit 1; }
[[ -f $launcher ]] || { echo "build-flatpak: no launcher $launcher" >&2; exit 1; }
[[ -d $extensions ]] || pk_die "no extensions directory $extensions"
pk_safe_word "--runtime-branch" "$runtime_branch"
pk_safe_word "--branch" "$branch"
[[ -z $fork_commit || $fork_commit =~ ^[0-9a-f]{7,64}$ ]] || pk_die "--fork-commit '$fork_commit' is not a commit id"
[[ $(pk_elf_machine "$build/chrome") == "$elf_machine" ]] || pk_die "$build/chrome is not a $flatpak_arch binary"

if (( release )); then
  app_id=io.github.chromium_frame.ChromiumFrame; app_name="Chromium Frame"
else
  app_id=io.github.chromium_frame.ChromiumFrame.Devel; app_name="Chromium Frame (Devel)"
fi
if [[ -f $build/BUILD-INFO.txt ]]; then
  chromium_version=$(pk_field "$build/BUILD-INFO.txt" Chromium)
  build_number=$(pk_field "$build/BUILD-INFO.txt" "Build number")
else
  echo "build-flatpak: warning: no $build/BUILD-INFO.txt, version 'unknown'" >&2
  chromium_version= build_number=
fi
version=${chromium_version:-unknown}${build_number:+-frame$build_number}
pk_safe_word "version (from BUILD-INFO.txt)" "$version"

# zypak's source: the deployment the given path resolves to now, pinned for
# the whole build (current/active may move under a concurrent update).
zypak_from=$(readlink -f -- "$zypak_from") || pk_die "no $zypak_from"
zypak_deploy= zypak_app= zypak_commit= zypak_version= zypak_runtime=
if [[ $zypak_from =~ /app/([^/]+)/([^/]+)/([^/]+)/([0-9a-f]{64})/files$ ]]; then
  zypak_app=${BASH_REMATCH[1]} zypak_commit=${BASH_REMATCH[4]}
  [[ ${BASH_REMATCH[2]} == "$flatpak_arch" ]] || pk_die "$zypak_from is for ${BASH_REMATCH[2]}, not $flatpak_arch"
  zypak_deploy="$zypak_app/${BASH_REMATCH[2]}/${BASH_REMATCH[3]} commit $zypak_commit"
  # From the pinned deployment itself (its metadata), not from what is active now.
  zypak_runtime=$(pk_field_eq "${zypak_from%/files}/metadata" runtime)
  zypak_active=$(flatpak info --system --show-commit "$zypak_app" 2>/dev/null) || true
  if [[ -n $zypak_active && $zypak_active == "$zypak_commit" ]]; then
    zypak_version=$(flatpak info --system "$zypak_app" 2>/dev/null | sed -n 's/^ *Version: //p') || true
  elif [[ -n $zypak_active ]]; then
    echo "build-flatpak: note: $zypak_app's active commit is now $zypak_active; copying from $zypak_commit" >&2
  fi
fi
[[ -z $zypak_runtime || $zypak_runtime == "org.freedesktop.Platform/$flatpak_arch/$runtime_branch" ]] ||
  echo "build-flatpak: note: zypak's source app runs on $zypak_runtime, the package on $runtime_branch" >&2
for x in zypak-helper zypak-sandbox; do
  [[ $(pk_elf_machine "$zypak_from/bin/$x") == "$elf_machine" ]] || pk_die "$zypak_from/bin/$x is not a $flatpak_arch binary"
done

out=$(pk_canonical "$out")
[[ -d $out ]] || mkdir -p -- "$out" || pk_die "cannot create $out"
run_dir=$out/$app_id-$version-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -- "$run_dir" 2>/dev/null || pk_die "$run_dir exists (or cannot be created); not touching it"
echo "build-flatpak: started $(date -u +%FT%TZ); this file is removed when the run completes" >"$run_dir/INCOMPLETE"
app=$run_dir/app
f=$app/files
mkdir -p "$f/bin" "$f/lib/host-mesa" "$f/libexec/chromium-frame" "$f/chromium-frame" \
  "$f/share/applications" "$f/share/icons/hicolor/scalable/apps" "$f/share/metainfo" \
  "$f/share/licenses/$app_id" "$app/var" "$app/export/share/applications" \
  "$app/export/share/icons/hicolor/scalable/apps"

# The build: only what Chromium loads at run time. Left out: unit tests,
# results, Vulkan validation/mock layers (angledata, libVk*), the trace
# processor, the Qt shims (no Qt in the runtime), *.pak.info debug files.
copy() { cp -a "$build/$1" "$f/chromium-frame/${2:-$1}"; }
for x in chrome chrome_crashpad_handler chrome_100_percent.pak chrome_200_percent.pak \
         headless_command_resources.pak resources.pak icudtl.dat snapshot_blob.bin \
         v8_context_snapshot.bin libEGL.so libGLESv2.so libvulkan.so.1 libvk_swiftshader.so \
         vk_swiftshader_icd.json BUILD-INFO.txt; do
  [[ -e $build/$x ]] && copy "$x"
done
for d in MEIPreload hyphen-data IwaKeyDistribution resources; do
  [[ -d $build/$d ]] && copy "$d"
done
mkdir -p "$f/chromium-frame/locales"
cp -a "$build"/locales/*.pak "$f/chromium-frame/locales/"
# Chromium looks for its setuid helper next to the binary; zypak answers for
# it, the file only has to exist (Flatpak never keeps a setuid bit).
[[ -e $build/chrome_sandbox ]] && cp "$build/chrome_sandbox" "$f/chromium-frame/chrome-sandbox"
chmod 0755 "$f/chromium-frame/chrome-sandbox" 2>/dev/null || true
install -m 0755 "$launcher" "$f/chromium-frame/chromium-frame.sh"
# Bundled extensions (the launcher's `extensions` setting), files 0644.
mkdir -p "$f/chromium-frame/extensions"
for x in "$extensions"/*/; do
  x=${x%/}
  [[ -f $x/manifest.json ]] || continue
  pk_safe_word "extension directory name" "$(basename -- "$x")"
  cp -R -- "$x" "$f/chromium-frame/extensions/"
done
find "$f/chromium-frame/extensions" -type d -exec chmod 0755 {} + -o -type f -exec chmod 0644 {} +
sed "s|@APP_ID@|$app_id|g" "$here/files/chrome-zypak.sh" >"$f/chromium-frame/chrome-zypak"
chmod 0755 "$f/chromium-frame/chrome-zypak"

install -m 0755 "$here/files/chromium-frame-entry.sh" "$f/bin/chromium-frame"
install -m 0755 "$here/files/xdpyinfo.py" "$f/bin/xdpyinfo"
install -m 0755 "$here/files/vulkan-probe.py" "$f/libexec/chromium-frame/vulkan-probe.py"
ln -s /run/host/usr/lib/libdisplay-info.so.3 "$f/lib/host-mesa/libdisplay-info.so.3"
ln -s /run/host/usr/lib/libSPIRV-Tools.so "$f/lib/host-mesa/libSPIRV-Tools.so"

# zypak, with its licence (BSD-3-Clause; redistribution in binary form allowed
# with the notice). Same build the Flathub Chrome app runs.
zl=$zypak_from/share/licenses/com.google.Chrome/zypak/LICENSE
if [[ ! -f $zl ]]; then
  zl=
  for x in "$zypak_from"/share/licenses/*/zypak/LICENSE; do [[ -f $x ]] && { zl=$x; break; }; done
fi
[[ -n $zl && -f $zl ]] && grep -q 'Redistribution and use in source and binary forms' "$zl" || {
  echo "build-flatpak: no BSD zypak licence under $zypak_from/share/licenses" >&2; exit 1; }
for x in zypak-helper zypak-sandbox zypak-wrapper.sh; do
  install -m 0755 "$zypak_from/bin/$x" "$f/bin/$x"
done
ln -s zypak-wrapper.sh "$f/bin/zypak-wrapper"
cp -a "$zypak_from"/lib/libzypak-*.so "$f/lib/"
mkdir -p "$f/share/licenses/$app_id/zypak"
cp "$zl" "$f/share/licenses/$app_id/zypak/LICENSE"
cat >"$f/share/licenses/$app_id/README" <<EOF
Chromium: BSD-3-Clause and the third-party licences listed at chrome://credits
(the same text is in the binary). chromium-frame patch series and launcher:
see the fork repository. zypak: zypak/LICENSE (BSD-3-Clause, Endless Mobile).
EOF

# Every value below is fixed here or checked by pk_safe_word (no | & or \\).
subst() {
  sed -e "s|@APP_ID@|$app_id|g" -e "s|@APP_NAME@|$app_name|g" -e "s|@EXEC@|chromium-frame|g" \
      -e "s|@VERSION@|$version|g" -e "s|@DATE@|$(date -u +%F)|g" -e "s|@RUNTIME_BRANCH@|$runtime_branch|g" "$1"
}
subst "$here/files/metadata.in" >"$app/metadata"
subst "$here/files/app.desktop.in" >"$f/share/applications/$app_id.desktop"
subst "$here/files/app.metainfo.xml.in" >"$f/share/metainfo/$app_id.metainfo.xml"
cp "$here/files/icon.svg" "$f/share/icons/hicolor/scalable/apps/$app_id.svg"
cp "$f/share/applications/$app_id.desktop" "$app/export/share/applications/"
cp "$f/share/icons/hicolor/scalable/apps/$app_id.svg" "$app/export/share/icons/hicolor/scalable/apps/"

{
  echo "App id: $app_id"
  echo "Version: $version"
  echo "Branch: $branch"
  echo "Arch: $flatpak_arch"
  echo "Runtime: org.freedesktop.Platform/$flatpak_arch/$runtime_branch"
  echo "Packaged: $(date -u +%FT%TZ)"
  echo "Build dir: $(readlink -f -- "$build")"
  echo "Build sha256 (chrome): $(sha256sum -- "$build/chrome" | cut -d' ' -f1)"
  echo "Fork commit (packaging): ${fork_commit:-unknown}"
  echo "Launcher sha256: $(sha256sum -- "$launcher" | cut -d' ' -f1)"
  echo "Bundled extensions (sha256):"
  (cd "$f/chromium-frame" && find extensions -type f -print0 | sort -z | xargs -0 -r sha256sum -- | sed 's/^/  /')
  echo "zypak from: $zypak_from"
  echo "zypak source deployment: ${zypak_deploy:-unknown (not a Flatpak deployment path)}"
  echo "zypak source app version: ${zypak_version:-unknown (not the active deployment)}"
  echo "zypak source runtime: ${zypak_runtime:-unknown}"
  echo "zypak files (sha256):"
  (cd "$f" && sha256sum -- bin/zypak-helper bin/zypak-sandbox bin/zypak-wrapper.sh lib/libzypak-*.so \
     "share/licenses/$app_id/zypak/LICENSE" | sed 's/^/  /')
} >"$f/chromium-frame/PACKAGE-INFO.txt"
[[ -s $app/metadata ]] && grep -qx '\[Application\]' "$app/metadata" || pk_die "metadata was not written"
# Every ELF file in the app is an aarch64 one (the build, zypak, their libraries).
n=0
while IFS= read -r -d '' x; do
  m=$(pk_elf_machine "$x")
  [[ $m == none ]] && continue
  [[ $m == "$elf_machine" ]] || pk_die "${x#"$f/"} is not an $flatpak_arch ELF file (e_machine $m)"
  n=$((n + 1))
done < <(find "$f" -type f -print0)
echo "build-flatpak: prepared $app ($app_id $version, $n ELF files, all $flatpak_arch)"

if (( bundle )); then
  bundle_file=$run_dir/$app_id-$version.flatpak
  flatpak build-export --arch="$flatpak_arch" --subject="$app_id $version" "$run_dir/repo" "$app" "$branch"
  flatpak build-bundle "$run_dir/repo" "$bundle_file" "$app_id" "$branch"
  [[ -s $bundle_file ]] || pk_die "flatpak build-bundle wrote nothing"
  ls -la -- "$bundle_file"
  sha256sum -- "$bundle_file"
fi
rm -- "$run_dir/INCOMPLETE"
# latest: replaced only if it is a plain file (written by an earlier run).
[[ ! -e $out/latest && ! -L $out/latest ]] || [[ -f $out/latest && ! -L $out/latest ]] ||
  pk_die "$out/latest is not a plain file; not replacing it ($run_dir is complete)"
printf '%s\n' "$run_dir" >"$out/latest.new.$$" && mv -f -- "$out/latest.new.$$" "$out/latest"
echo "build-flatpak: complete: $run_dir"
