#!/bin/bash
# Stub tests of the packaging scripts: no Flatpak, no browser, no install
# outside a scratch directory. Linux (GNU coreutils, flock), as on the headset.
#
#   tests/test-packaging.sh [scratch dir, kept; default: a new mktemp -d, removed at exit]
#
# A stub `flatpak` (build-export / build-bundle / info), a stub build tree and
# a stub zypak source (ELF files copied from /bin/true, so the architecture
# checks see real binaries).
set -uo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
if [[ -n ${1:-} ]]; then T=$1; mkdir -p "$T"
else T=$(mktemp -d); trap 'rm -rf -- "$T"' EXIT  # its own directory only; a given one is kept
fi
T=$(readlink -f "$T")
pass=0 fail=0
ok() { echo "PASS $*"; pass=$((pass + 1)); }
no() { echo "FAIL $*"; fail=$((fail + 1)); }
check() { local what=$1; shift; if "$@"; then ok "$what"; else no "$what"; fi; }
refused() { local what=$1; shift; if "$@" >"$T/last.out" 2>&1; then no "$what (was not refused)"; cat "$T/last.out"; else ok "$what"; fi; }

# --- stubs -------------------------------------------------------------------
mkdir -p "$T/stubbin"
cat >"$T/stubbin/flatpak" <<'EOF'
#!/bin/bash
case $1 in
  build-export) repo=${@: -3:1}; mkdir -p "$repo/objects"; echo "stub" >"$repo/config" ;;
  build-bundle) out=$3
    printf 'partial' >"$out"
    [[ ${STUB_FAIL:-} == bundle ]] && exit 1
    printf 'stub bundle %s\n' "$(date +%s%N)" >"$out" ;;
  list) [[ -n ${STUB_INSTALLED:-} ]] && printf '%s\n' $STUB_INSTALLED; exit 0 ;;
  info) [[ $* == *--show-commit* ]] && echo "${STUB_ACTIVE:-$(printf 'a%.0s' {1..64})}" || echo "     Version: 1.0-stub" ;;
  *) echo "stub flatpak: $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$T/stubbin/flatpak"
cat >"$T/stubbin/uname" <<'EOF'
#!/bin/bash
[[ -n ${STUB_ARCH:-} && $* == -m ]] && { echo "$STUB_ARCH"; exit 0; }
exec /usr/bin/uname "$@"
EOF
cat >"$T/stubbin/date" <<'EOF'
#!/bin/bash
[[ -n ${STUB_DATE:-} && $* == "-u +%Y%m%dT%H%M%SZ" ]] && { echo "$STUB_DATE"; exit 0; }
exec /usr/bin/date "$@"
EOF
chmod +x "$T/stubbin/uname" "$T/stubbin/date"
export PATH=$T/stubbin:$PATH

B=$T/build
mkdir -p "$B/locales"
cp /bin/true "$B/chrome"; touch "$B/resources.pak" "$B/locales/en-US.pak"
printf 'Chromium: 159.0.8154.58\nBuild number: 8\n' >"$B/BUILD-INFO.txt"
Z=$T/zsrc/app/com.google.Chrome/aarch64/stable/$(printf 'a%.0s' {1..64})/files
mkdir -p "$Z/bin" "$Z/lib" "$Z/share/licenses/com.google.Chrome/zypak"
printf '[Application]\nname=com.google.Chrome\nruntime=org.freedesktop.Platform/aarch64/26.08\n' >"${Z%/files}/metadata"
cp /bin/true "$Z/bin/zypak-helper"; cp /bin/true "$Z/bin/zypak-sandbox"
printf '#!/bin/sh\nexec "$@"\n' >"$Z/bin/zypak-wrapper.sh"
cp /bin/true "$Z/lib/libzypak-preload-host.so"
echo "Redistribution and use in source and binary forms, with or without modification" \
  >"$Z/share/licenses/com.google.Chrome/zypak/LICENSE"
BF() { "$here/build-flatpak.sh" --build "$B" --zypak-from "$Z" "$@"; }

# --- output directory ---------------------------------------------------------
refused "build: --out without operand refused" BF --out
refused "build: --out followed by an option refused" BF --out --release
refused "build: --out '' refused" BF --out ''
refused "build: missing --extensions directory refused" BF --out "$T/o0" --extensions "$T/no-such-dir"
STUB_ARCH=x86_64 refused "build: not on aarch64 refused" BF --out "$T/o0"

# --- operands and templates ---------------------------------------------------
refused "build: branch with & refused" BF --out "$T/o2" --branch 'a&b'
refused "build: branch with | refused" BF --out "$T/o2" --branch 'a|b'
refused "build: bad fork commit refused" BF --out "$T/o2" --fork-commit 'x y'
mv "$B/BUILD-INFO.txt" "$T/BUILD-INFO.saved"
if BF --out "$T/o-noinfo" --no-bundle >"$T/last.out" 2>&1; then
  check "build: missing BUILD-INFO gives version unknown" grep -q 'unknown' "$T/last.out"
else no "build: missing BUILD-INFO failed"; cat "$T/last.out"; fi
mv "$T/BUILD-INFO.saved" "$B/BUILD-INFO.txt"
# many matching lines: the old `sed | head -1` took SIGPIPE here
for i in $(seq 1 20000); do echo "Chromium: 159.0.8154.58"; done >>"$B/BUILD-INFO.txt"
check "build: long BUILD-INFO parsed" bash -c "\"$here/build-flatpak.sh\" --build \"$B\" --zypak-from \"$Z\" --out \"$T/o-long\" --no-bundle >/dev/null 2>&1"
printf 'Chromium: 159.0.8154.58\nBuild number: 8\n' >"$B/BUILD-INFO.txt"

# --- a good build, a second one, a failing one --------------------------------
O=$T/o3; mkdir -p "$O"; echo keep >"$O/foreign"
id=io.github.chromium_frame.ChromiumFrame.Devel
R1=$O/$id-159.0.8154.58-frame8-20261213T000001Z R2=$O/$id-159.0.8154.58-frame8-20261213T000002Z
if STUB_DATE=20261213T000001Z BF --out "$O" --fork-commit abcdef1 >"$T/last.out" 2>&1; then ok "build: stub build and bundle"; else no "build: stub build"; cat "$T/last.out"; fi
bundle=$R1/$id-159.0.8154.58-frame8.flatpak
check "build: run dir has the bundle" test -s "$bundle"
check "build: run dir has app and repo" test -f "$R1/app/metadata" -a -d "$R1/repo"
check "build: complete run has no INCOMPLETE" test ! -e "$R1/INCOMPLETE"
check "build: latest names it" test "$(cat "$O/latest")" = "$R1"
check "build: latest is a plain file" test -f "$O/latest" -a ! -L "$O/latest"
check "build: metadata has [Application]" grep -qx '\[Application\]' "$R1/app/metadata"
check "build: metadata has sdk= (flatpak info aborts without it)" grep -qx 'sdk=org.freedesktop.Sdk/aarch64/26.08' "$R1/app/metadata"
PI=$R1/app/files/chromium-frame/PACKAGE-INFO.txt
check "build: PACKAGE-INFO has source deployment commit" grep -q "commit $(printf 'a%.0s' {1..64})" "$PI"
check "build: PACKAGE-INFO has source app version" grep -q 'zypak source app version: 1.0-stub' "$PI"
check "build: PACKAGE-INFO has source runtime" grep -qx 'zypak source runtime: org.freedesktop.Platform/aarch64/26.08' "$PI"
for x in bin/zypak-wrapper.sh "share/licenses/$id/zypak/LICENSE" bin/zypak-helper lib/libzypak-preload-host.so; do
  check "build: PACKAGE-INFO hashes $x" grep -q "  $x\$" "$PI"
done
check "build: PACKAGE-INFO has arch" grep -qx 'Arch: aarch64' "$PI"
for x in frame-recenter/manifest.json frame-recenter/recenter.js frame-controllers/manifest.json frame-controllers/controllers.js; do
  check "build: bundled extension file $x identical" cmp -s "$here/../extensions/$x" "$R1/app/files/chromium-frame/extensions/$x"
  check "build: PACKAGE-INFO hashes extensions/$x" grep -q "  extensions/$x\$" "$PI"
done
check "build: extension files read-only for others, not executable" test "$(stat -c %a "$R1/app/files/chromium-frame/extensions/frame-recenter/recenter.js")" = 644
check "build: extensions README not packaged" test ! -e "$R1/app/files/chromium-frame/extensions/README.md"
if STUB_ACTIVE=$(printf 'b%.0s' {1..64}) STUB_DATE=20261213T000009Z BF --out "$T/o7" --no-bundle >"$T/last.out" 2>&1; then
  check "build: version of a deployment that is not the active one is unknown" \
    grep -q 'zypak source app version: unknown' "$T/o7/$id-159.0.8154.58-frame8-20261213T000009Z/app/files/chromium-frame/PACKAGE-INFO.txt"
else no "build: build from an inactive deployment"; cat "$T/last.out"; fi
check "build: no fixed ICD manifest packaged" test ! -e "$R1/app/files/share/chromium-frame/vulkan/freedreno_host_icd.json"
before=$(cat "$bundle")
refused "build: existing run dir refused" env STUB_DATE=20261213T000001Z "$here/build-flatpak.sh" --build "$B" --zypak-from "$Z" --out "$O"
check "build: the existing run dir is untouched" test "$(cat "$bundle")" = "$before" -a ! -e "$R1/INCOMPLETE"
if STUB_DATE=20261213T000002Z STUB_FAIL=bundle BF --out "$O" >"$T/last.out" 2>&1; then no "build: failing bundle step reported success"; else ok "build: failing bundle step fails"; fi
check "build: failed run dir marked INCOMPLETE" test -f "$R2/INCOMPLETE"
check "build: latest still names the last complete run" test "$(cat "$O/latest")" = "$R1"
check "build: earlier run untouched by the failed one" test "$(cat "$bundle")" = "$before"
check "build: foreign file in --out untouched" test "$(cat "$O/foreign")" = keep
O2=$T/o5; mkdir -p "$O2"; echo target >"$T/latest-target"; ln -s "$T/latest-target" "$O2/latest"
refused "build: latest that is a symlink not replaced" env STUB_DATE=20261213T000003Z "$here/build-flatpak.sh" --build "$B" --zypak-from "$Z" --out "$O2"
check "build: symlink target untouched" test "$(cat "$T/latest-target")" = target -a -L "$O2/latest"
cp /bin/true "$T/x86"; printf '\x3e\x00' | dd of="$T/x86" bs=1 seek=18 conv=notrunc 2>/dev/null
cp "$B/chrome" "$T/chrome.saved"; cp "$T/x86" "$B/chrome"
refused "build: chrome of another architecture refused" BF --out "$T/o4" --no-bundle
cp "$T/chrome.saved" "$B/chrome"
cp "$T/x86" "$B/libEGL.so"
refused "build: a copied library of another architecture refused" env STUB_DATE=20261213T000004Z "$here/build-flatpak.sh" --build "$B" --zypak-from "$Z" --out "$T/o6" --no-bundle
mv "$B/libEGL.so" "$T/x86-egl.moved"
cp "$T/x86" "$Z/lib/libzypak-preload-x.so"
refused "build: a zypak library of another architecture refused" env STUB_DATE=20261213T000005Z "$here/build-flatpak.sh" --build "$B" --zypak-from "$Z" --out "$T/o6" --no-bundle
mv "$Z/lib/libzypak-preload-x.so" "$T/x86-zypak.moved"

# --- run-uninstalled.sh ------------------------------------------------------
RU=$here/run-uninstalled.sh
mkdir -p "$T/badapp/files"; : >"$T/badapp/metadata"
refused "run-uninstalled: empty metadata refused" "$RU" "$T/badapp"
printf '[Context]\nshared=network;\n' >"$T/badapp/metadata"
refused "run-uninstalled: metadata without [Application] refused" "$RU" "$T/badapp"
refused "run-uninstalled: --home without operand refused" "$RU" --home
refused "run-uninstalled: --env without NAME=VALUE refused" "$RU" --env foo "$R1/app"
refused "run-uninstalled: bad --driver refused" "$RU" --driver gpu "$R1/app"
echo "not a shim" >"$T/precious"
refused "run-uninstalled: --shim does not overwrite another file" "$RU" --shim "$T/precious" "$R1/app"
check "run-uninstalled: that file kept" test "$(cat "$T/precious")" = "not a shim"
if "$RU" --direct --shim "$T/shim" "$R1/app" >/dev/null && "$RU" --shim "$T/shim" "$R1/app" >/dev/null; then
  ok "run-uninstalled: shim written and rewritten"; else no "run-uninstalled: shim"; fi
check "run-uninstalled: shim has the NUL marker" grep -qaP 'Chromium Frame\x00' "$T/shim"

# --- run-installed.sh: which app id -------------------------------------------
RI=$here/run-installed.sh S=io.github.chromium_frame.ChromiumFrame D=io.github.chromium_frame.ChromiumFrame.Devel
shim_app() { grep -q -- " $1 -- " "$T/ri-shim" && ! grep -q -- " $2 -- " "$T/ri-shim"; }
STUB_INSTALLED="$D" "$RI" --shim "$T/ri-shim" >/dev/null 2>&1; check "run-installed: default is the installed Devel" shim_app "$D" "$S"
rm -f "$T/ri-shim"; STUB_INSTALLED="$S" "$RI" --shim "$T/ri-shim" >/dev/null 2>&1; check "run-installed: default is the installed stable app" shim_app "$S" "$D"
refused "run-installed: both installed, no id refused" env STUB_INSTALLED="$S $D" "$RI" --shim "$T/ri-shim2"
refused "run-installed: none installed, no id refused" env STUB_INSTALLED= "$RI" --shim "$T/ri-shim2"
rm -f "$T/ri-shim"; STUB_INSTALLED="$S $D" "$RI" --shim "$T/ri-shim" "$D" >/dev/null 2>&1; check "run-installed: an explicit id wins" shim_app "$D" "$S"
refused "run-installed: a foreign id refused" "$RI" --shim "$T/ri-shim2" org.example.Other

# --- entry script: driver choice and LD_LIBRARY_PATH --------------------------
E=$here/files/chromium-frame-entry.sh
mkdir -p "$T/entry"
printf '{"ICD": {"library_path": "x", "api_version": "1.4.363"}}\n' >"$T/entry/icd.json"
cat >"$T/entry/chrome" <<'EOF2'
#!/bin/bash
{ echo "LD=${LD_LIBRARY_PATH-<unset>}"; echo "VK=${VK_DRIVER_FILES-<unset>}"; echo "DRV=$CHROMIUM_FRAME_VULKAN_DRIVER"; } >"$STUB_OUT"
EOF2
printf '#!/usr/bin/env python3\nimport os, sys\nprint("stub probe")\nsys.exit(0 if os.environ.get("STUB_PROBE") == "ok" else 1)\n' >"$T/entry/probe.py"
chmod +x "$T/entry/chrome"
ent() {  # ent <driver or - for unset> <LD_LIBRARY_PATH or -> [probe ok|fail] [host lib]
  local ldenv=() drv=()
  [[ $2 != - ]] && ldenv=(LD_LIBRARY_PATH="$2")
  [[ $1 != - ]] && drv=(CHROMIUM_FRAME_VULKAN_DRIVER="$1")
  env -u LD_LIBRARY_PATH -u CHROMIUM_FRAME_VULKAN_DRIVER ${ldenv[@]+"${ldenv[@]}"} ${drv[@]+"${drv[@]}"} \
    XDG_CACHE_HOME="$T/entry/cache" CHROMIUM_FRAME_DIRECT=1 CHROMIUM_FRAME_CHROME="$T/entry/chrome" \
    STUB_PROBE=${3:-ok} STUB_OUT="$T/entry/out" \
    CHROMIUM_FRAME_TEST_HOST_DRIVER=${4:-$(readlink -f /bin/true)} CHROMIUM_FRAME_TEST_HOST_ICD="$T/entry/icd.json" \
    CHROMIUM_FRAME_TEST_PROBE="$T/entry/probe.py" CHROMIUM_FRAME_CONFIG="$T/entry/conf" \
    bash "$E" 2>"$T/entry/err"
}
got() { grep -qxF -- "$1" "$T/entry/out"; }
ent runtime /app/lib/host-mesa:/x/lib
check "entry: runtime mode drops an inherited host-mesa path" got "LD=/x/lib"
check "entry: runtime mode sets no VK_DRIVER_FILES" got "VK=<unset>"
ent runtime /app/lib/host-mesa
check "entry: runtime mode with only host-mesa inherited unsets LD_LIBRARY_PATH" got "LD=<unset>"
check "entry: runtime set as an override wins over a working host driver" got "DRV=runtime"
ent RUNTIME -
check "entry: the value is case-insensitive" got "DRV=runtime"
ent - -
check "entry: default (unset) is the host driver when it works" got "DRV=host"
check "entry: default sets the host manifest" bash -c "grep -q '^VK=.*/freedreno_host_icd-' '$T/entry/out'"
ent "" -
check "entry: set but empty is the default (host)" got "DRV=host"
ent gpu -
check "entry: an unknown value uses the default (host)" got "DRV=host"
check "entry: an unknown value is reported" grep -q 'CHROMIUM_FRAME_VULKAN_DRIVER=gpu is not host or runtime, using host' "$T/entry/err"
ent - /x/lib fail
check "entry: default falls back to the runtime driver when the probe fails" got "DRV=runtime"
check "entry: default fallback sets no VK_DRIVER_FILES" got "VK=<unset>"
check "entry: default fallback says why" grep -q 'host Vulkan driver not usable' "$T/entry/err"
ent host /app/lib/host-mesa:/x/lib
check "entry: host mode chosen when the probe works" got "DRV=host"
check "entry: host mode adds host-mesa once" got "LD=/app/lib/host-mesa:/x/lib"
vk=$(sed -n 's/^VK=//p' "$T/entry/out")
check "entry: host manifest keyed by library and API version" bash -c "[[ '$vk' =~ /freedreno_host_icd-[0-9a-f]{16}\.json$ ]]"
check "entry: host manifest names the library" grep -q "\"library_path\": \"$(readlink -f /bin/true)\"" "$vk"
check "entry: no temporary manifest left" bash -c "! ls -A '$T/entry/cache/chromium-frame/vulkan' | grep -q '^\.freedreno'"
cp "$(readlink -f /bin/true)" "$T/entry/other-turnip.so"
ent host - ok "$T/entry/other-turnip.so"
check "entry: another test driver gets another manifest" bash -c "[[ \$(sed -n 's/^VK=//p' '$T/entry/out') != '$vk' ]]"
ent host /app/lib/host-mesa:/x/lib fail
check "entry: failing probe falls back to the runtime driver" got "DRV=runtime"
check "entry: fallback drops host-mesa" got "LD=/x/lib"
check "entry: fallback says why" grep -q 'host Vulkan driver not usable (it does not start: stub probe' "$T/entry/err"

# --- check-package.py verdict ------------------------------------------------
if python3 -B "$here/check-package.py" --self-test >"$T/last.out" 2>&1; then
  ok "check-package: self-test ($(grep -c '^PASS' "$T/last.out") cases: a good result passes, each defect fails)"
else no "check-package: self-test"; cat "$T/last.out"; fi

echo "PASS $pass FAIL $fail"
(( fail == 0 ))
