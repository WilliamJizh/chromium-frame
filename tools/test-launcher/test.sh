#!/bin/bash
# Launcher test: steamvr_default_refresh, webxr-msrtt, turnip-tiled-xr and the extensions list with stubbed vrcmd/pgrep/chrome on a copy of a settings file.
#   tools/test-launcher/test.sh [<launcher> [<steamvr.vrsettings-style JSON>]]
# Defaults: tools/chromium-frame.sh and the synthetic steamvr.vrsettings.json next to this script
# (never point it at SteamVR's real settings file; a copy is used either way).
set -u
T=$(mktemp -d /tmp/cf-ltest.XXXXXX); trap 'rm -rf "$T"' EXIT
D=$(cd "$(dirname "$0")" && pwd); L=${1:-$D/../chromium-frame.sh}; REAL=${2:-$D/steamvr.vrsettings.json}
mkdir -p "$T/bin"; cp "$D/pgrep" "$T/bin/pgrep"; cp "$D/vrcmd" "$T/vrcmd"; cp "$D/chrome" "$T/chrome"; chmod +x "$T"/bin/* "$T/vrcmd" "$T/chrome"
KEY='system.generated.openxr.chromium frame.'
pass=0; fail=0
ok() { if "$@"; then pass=$((pass+1)); else fail=$((fail+1)); echo "  FAIL: $*"; fi; }
run() {  # $1 case name; env set by caller
  rm -f "$T/log" "$T/chrome-args" "$T/chrome-tu"; touch "$T/log"; cp "$REAL" "$T/s.json"
  local e=(env -u TU_AUTOTUNE_FLAGS); [[ -n ${USER_TU+x} ]] && e+=("TU_AUTOTUNE_FLAGS=$USER_TU")
  "${e[@]}" CHROMIUM_FRAME_TURNIP_LIB="${TURNIP_LIB:-$T/turnip-new.so}" STUB_LOG=$T/log STUB_SETTINGS=$T/s.json STUB_DIR=$T PATH="$T/bin:$PATH" \
    CHROMIUM_FRAME_CHROME=$T/chrome CHROMIUM_FRAME_VRCMD=$T/vrcmd CHROMIUM_FRAME_CONFIG=$T/conf \
    CHROMIUM_FRAME_EXTENSIONS_DIR="${EXTDIR:-$T/ext}" CHROMIUM_FRAME_TEST_FLATPAK_INFO="${FPINFO:-$T/no-flatpak-info}" \
    bash "$L" https://example.test/ 2>"$T/err"; echo "$?" > "$T/rc"
  echo "== $1: rc=$(cat "$T/rc") stderr=[$(tr '\n' '|' <"$T/err")] calls=[$(tr '\n' '|' <"$T/log")]"
}
val() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2],{}).get("preferredRefreshRate"))' "$T/s.json" "$KEY"; }
others_same() { python3 - "$REAL" "$T/s.json" "$KEY" <<'P'
import json,sys
a,b,k=json.load(open(sys.argv[1])),json.load(open(sys.argv[2])),sys.argv[3]
a.pop(k,None); b.pop(k,None); sys.exit(0 if a==b else 1)
P
}
same_file() { cmp -s "$REAL" "$T/s.json"; }
nocalls() { [ ! -s "$T/log" ] || ! grep -q -- '--' "$T/log"; }
noset() { ! grep -q -- '--set-settings' "$T/log"; }
launched() { [ -f "$T/chrome-args" ] && [ "$(cat "$T/rc")" = 0 ]; }

mkdir -p "$T/conf" "$T/ext/frame-recenter" "$T/ext/frame-controllers"
echo '{}' > "$T/ext/frame-recenter/manifest.json"; echo '{}' > "$T/ext/frame-controllers/manifest.json"
run "1 no config, SteamVR running"; ok launched; ok same_file; ok nocalls
export STUB_VR_RUNNING=1
echo 'steamvr-default-refresh=120   # turned on in the config' > "$T/conf/config"
run "2 config 120, key absent"; ok launched; ok test "$(val)" = 120; ok others_same; ok grep -q "set to 120 Hz" "$T/err"
# 3: key present -> untouched (a settings copy that has the key at 90)
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); d[sys.argv[3]]={"preferredRefreshRate":90,"resolutionOverride":2400}; json.dump(d,open(sys.argv[2],"w"),indent=3)' "$REAL" "$T/withkey.json" "$KEY"
REAL0=$REAL; REAL=$T/withkey.json
run "3 config 120, key present at 90"; ok launched; ok same_file; ok noset; ok test "$(val)" = 90
REAL=$REAL0
unset STUB_VR_RUNNING
run "4 config 120, SteamVR not running"; ok launched; ok same_file; ok noset; ok nocalls
export STUB_VR_RUNNING=1
for bad in abc 30 200 '' 12x; do
  echo "steamvr-default-refresh=$bad" > "$T/conf/config"
  run "5 bad value '$bad'"; ok launched; ok same_file; ok nocalls
done
echo 'steamvr-default-refresh=120' > "$T/conf/config"
STUB_DOWN=1 run "6 vrcmd cannot reach vrserver"; ok launched; ok same_file; ok noset
rm "$T/conf/config"; printf -- '--foo\nsteamvr-default-refresh=144\n' > "$T/conf/flags"
run "7 setting in flags file"; ok launched; ok test "$(val)" = 144; ok bash -c "! grep -q steamvr-default-refresh '$T/chrome-args'"; ok grep -qx -- --foo "$T/chrome-args"
rm "$T/conf/flags"; printf 'nonsense=1\nsteamvr-default-refresh=120\n' > "$T/conf/config"
run "8 unknown setting warned"; ok launched; ok grep -q "unknown setting 'nonsense=1'" "$T/err"; ok test "$(val)" = 120
rm "$T/vrcmd"
run "9 no vrcmd binary"; ok launched; ok same_file
cp "$D/vrcmd" "$T/vrcmd"; chmod +x "$T/vrcmd"
echo 'steamvr-default-refresh=0120' > "$T/conf/config"
run "10 leading zero"; ok test "$(val)" = 120
ok bash -c "! grep -vE '^[[:space:]]*#' '$L' | grep -qE 'SteamAppId|SteamGameId'"
echo 'steamvr-default-refresh=18446744073709551736' > "$T/conf/config"
run "11 oversized number is not wrapped into range"; ok launched; ok same_file; ok noset; ok grep -q "is not 60..144" "$T/err"
# webxr-msrtt: the multisampled-render-to-texture extensions stay disabled unless the config says on.
MS='--disable-gl-extensions=GL_EXT_multisampled_render_to_texture GL_EXT_multisampled_render_to_texture2 GL_OVR_multiview_multisampled_render_to_texture'
msoff() { grep -qxF -- "$MS" "$T/chrome-args"; }
mson() { ! grep -q -- '--disable-gl-extensions' "$T/chrome-args"; }
rm -f "$T/conf/config" "$T/conf/flags"
run "12 msrtt default: extensions disabled"; ok launched; ok msoff
echo 'webxr-msrtt=on' > "$T/conf/config"
run "13 webxr-msrtt=on"; ok launched; ok mson; ok grep -q "webxr-msrtt=on" "$T/err"; ok same_file
echo 'webxr-msrtt=off' > "$T/conf/config"
run "14 webxr-msrtt=off"; ok launched; ok msoff
for bad in yes 1 ''; do
  echo "webxr-msrtt=$bad" > "$T/conf/config"
  run "15 webxr-msrtt bad value '$bad'"; ok launched; ok msoff; ok grep -q "is not on or off" "$T/err"
done
rm "$T/conf/config"; printf -- '--foo\nwebxr-msrtt=on\n' > "$T/conf/flags"
run "16 webxr-msrtt in flags file"; ok launched; ok mson; ok bash -c "! grep -q webxr-msrtt '$T/chrome-args'"; ok grep -qx -- --foo "$T/chrome-args"
rm "$T/conf/flags"; printf 'webxr-msrtt=on\nsteamvr-default-refresh=120\n' > "$T/conf/config"
run "17 webxr-msrtt with steamvr-default-refresh"; ok launched; ok mson; ok test "$(val)" = 120
# turnip-tiled-xr: TU_AUTOTUNE_FLAGS=tune_small in the browser's environment, nothing else changes.
printf 'x\0TU_AUTOTUNE_FLAGS\0tune_small\0big_gmem\0' > "$T/turnip-new.so"
printf 'x\0TU_AUTOTUNE_ALGO\0' > "$T/turnip-old.so"
tu() { test "$(cat "$T/chrome-tu")" = "$1"; }
args_like() { cmp -s "$T/chrome-args" "$T/args-ref"; }
rm -f "$T/conf/config" "$T/conf/flags"
run "18 turnip-tiled-xr default (auto), Turnip with tune_small"; ok launched; ok tu tune_small; cp "$T/chrome-args" "$T/args-ref"
echo 'turnip-tiled-xr=off' > "$T/conf/config"
run "19 turnip-tiled-xr=off"; ok launched; ok tu '<unset>'; ok args_like; ok same_file
echo 'turnip-tiled-xr=on' > "$T/conf/config"
run "20 turnip-tiled-xr=on"; ok launched; ok tu tune_small; ok args_like; ok same_file; ok nocalls
TURNIP_LIB=$T/none.so run "21 on without a Turnip library"; ok launched; ok tu tune_small
echo 'turnip-tiled-xr=auto' > "$T/conf/config"
run "22 auto, Turnip knows tune_small"; ok launched; ok tu tune_small; ok args_like
TURNIP_LIB=$T/turnip-old.so run "23 auto, older Turnip"; ok launched; ok tu '<unset>'
TURNIP_LIB=$T/none.so run "24 auto, no Turnip library"; ok launched; ok tu '<unset>'
echo 'turnip-tiled-xr=on' > "$T/conf/config"
USER_TU=big_gmem run "25 on, TU_AUTOTUNE_FLAGS already set"; ok launched; ok tu big_gmem; ok grep -q "already set" "$T/err"
USER_TU= run "26 on, TU_AUTOTUNE_FLAGS set empty"; ok launched; ok tu ''
for bad in yes 1 ''; do
  echo "turnip-tiled-xr=$bad" > "$T/conf/config"
  run "27 turnip-tiled-xr bad value '$bad'"; ok launched; ok tu tune_small; ok grep -q "is not auto, on or off" "$T/err"
done
rm "$T/conf/config"; printf -- '--foo\nturnip-tiled-xr=on\n' > "$T/conf/flags"
run "28 turnip-tiled-xr in flags file"; ok launched; ok tu tune_small; ok bash -c "! grep -q turnip-tiled '$T/chrome-args'"; ok grep -qx -- --foo "$T/chrome-args"
rm "$T/conf/flags"; printf 'turnip-tiled-xr=on\nwebxr-msrtt=on\nsteamvr-default-refresh=120\n' > "$T/conf/config"
run "29 all three settings"; ok launched; ok tu tune_small; ok mson; ok test "$(val)" = 120
# extensions: bundled ones loaded by default; one --load-extension and one --disable-features, merged.
R=$T/ext/frame-recenter C=$T/ext/frame-controllers
nload() { test "$(grep -c -- '^--load-extension=' "$T/chrome-args")" = "$1"; }
loads() { grep -qxF -- "--load-extension=$1" "$T/chrome-args"; }
ndis() { test "$(grep -c -- '^--disable-features=' "$T/chrome-args")" = "$1"; }
dis_has() { grep -- '^--disable-features=' "$T/chrome-args" | tr '=,' '\n\n' | grep -qx "$1"; }
dis_count() { test "$(grep -- '^--disable-features=' "$T/chrome-args" | tr '=,' '\n\n' | grep -cx "$1")" = "$2"; }
rm -f "$T/conf/config" "$T/conf/flags"
run "30 extensions default: both bundled"; ok launched; ok nload 1; ok loads "$R,$C"; ok dis_has DisableLoadExtensionCommandLineSwitch; ok ndis 1
echo 'extensions=none' > "$T/conf/config"
run "31 extensions=none"; ok launched; ok nload 0; ok ndis 0
echo 'extensions=recenter' > "$T/conf/config"
run "32 extensions=recenter"; ok launched; ok loads "$R"
echo 'extensions= controllers , recenter ' > "$T/conf/config"
run "33 extensions list order and spaces"; ok launched; ok loads "$C,$R"
rm "$T/conf/config"; printf -- '--load-extension=/x/models,/x/browsing\n--disable-features=Foo,DisableLoadExtensionCommandLineSwitch\n' > "$T/conf/flags"
run "34 flags file --load-extension merged with the bundled list"; ok launched; ok nload 1; ok loads "$R,$C,/x/models,/x/browsing"; ok ndis 1; ok dis_has Foo; ok dis_count DisableLoadExtensionCommandLineSwitch 1
echo 'extensions=none' > "$T/conf/config"
run "35 extensions=none keeps the user's"; ok launched; ok loads "/x/models,/x/browsing"; ok dis_has DisableLoadExtensionCommandLineSwitch
rm "$T/conf/config"; printf -- '--load-extension=%s,/x/a\n' "$R" > "$T/conf/flags"
run "36 a bundled directory given again is loaded once"; ok launched; ok loads "$R,$C,/x/a"
rm "$T/conf/flags"
EXTDIR=$T/missing run "37 bundled directory missing"; ok launched; ok nload 0; ok ndis 0; ok grep -q "extension 'recenter' not found" "$T/err"
echo 'extensions=recenter,teleport' > "$T/conf/config"
run "38 unknown extension name warned"; ok launched; ok loads "$R"; ok grep -q "unknown extension 'teleport'" "$T/err"
rm "$T/conf/config"; printf -- '--load-extension=/x/f\n' > "$T/conf/flags"
run2() { rm -f "$T/chrome-args"; env -u TU_AUTOTUNE_FLAGS CHROMIUM_FRAME_TURNIP_LIB=$T/turnip-new.so STUB_LOG=$T/log STUB_SETTINGS=$T/s.json STUB_DIR=$T PATH="$T/bin:$PATH" \
  CHROMIUM_FRAME_CHROME=$T/chrome CHROMIUM_FRAME_VRCMD=$T/vrcmd CHROMIUM_FRAME_CONFIG=$T/conf CHROMIUM_FRAME_EXTENSIONS_DIR=$T/ext \
  bash "$L" --load-extension=/x/cmd --disable-features=Bar https://example.test/ 2>"$T/err"; echo "$?" > "$T/rc"; echo "== 39 command line too: rc=$(cat "$T/rc")"; }
run2; ok launched; ok nload 1; ok loads "$R,$C,/x/f,/x/cmd"; ok ndis 1; ok dis_has Bar; ok dis_has DisableLoadExtensionCommandLineSwitch
rm "$T/conf/flags"
# Inside the Flatpak steamvr-default-refresh cannot see vrserver: it says so and calls nothing.
echo 'steamvr-default-refresh=120' > "$T/conf/config"; : > "$T/flatpak-info"
FPINFO=$T/flatpak-info run "40 steamvr-default-refresh inside the Flatpak"; ok launched; ok same_file; ok nocalls; ok grep -q "does nothing inside the Flatpak" "$T/err"
rm "$T/conf/config"
echo "PASS $pass FAIL $fail"
[[ $fail -eq 0 ]]
