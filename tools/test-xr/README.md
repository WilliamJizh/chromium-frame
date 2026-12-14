# test-xr: WebXR video measurement on the Steam Frame

Measures what happens between a decoded video frame and the headset's eyes when
a page plays a clip as 360° video on a sphere inside an `immersive-vr` session.
Runs on the headset, no person needed (`--unattended`), Python standard library
only, nothing fetched at run time (three.js is vendored in `page/vendor/`, see
"Sources and licences"). The test clips are generated, not downloaded.

## Run it

Copy this directory to any location on the headset, make the clips (below)
and run, on the headset, from that directory:

    python3 run.py --unattended --chrome <path to chrome>

Defaults: `--preset frame` (the switches of `tools/chromium-frame.sh`), no
SteamAppId (SteamVR uses the browser's own app key, as for the product), no
extensions, all five counter clips × variants `tex rvfc three`, 25 s per run
after 4 s warm-up. About 45 s per run; 15 runs ≈ 11 min. Results:
`results/<timestamp>/NN-<clip>-<variant>.json`, browser log `chrome-NN.log`,
SteamVR log slices `vrlogs-NN.txt` with `--keep-vr-logs`.

Useful switches:

| switch | effect |
|---|---|
| `--clips a.mp4 b.mp4` | clips from `media/` (`ctr_*` carry the frame counter) |
| `--variants tex sub rvfc three` | upload variants (below) |
| `--page-args 'aa=0&fbs=0.8&alpha=0&vid=hidden'` | page parameters (below) |
| `--preset frame` | the switches of the project's launcher (`tools/chromium-frame.sh`), seccomp sandbox on (default) |
| `--preset xr` | the same switches with the seccomp sandbox off and `--test-type` (the launch switches of an earlier Chromium 157 OpenXR build, for comparisons) |
| `--preset plain` | only `--enable-features=OpenXR` (for a stock build) |
| `--extension DIR` | load an unpacked extension (`--load-extension`), repeatable; `--no-extensions` ignores them |
| `--cc` | colour check (below): all `cc_*` clips, variant `tex`, PASS/FAIL lines, exit 1 on any FAIL |
| `--page-args 'burn=12'` | 12 ms of busy script per XR frame (does page CPU time overlap the GPU's? patch 0025) |
| `--page-args 'handtracking=1'` | request `hand-tracking` as an optional session feature (as players with hand input do); run.py then also grants the `handTracking` permission, which Chromium requires for hand input; `enabledFeatures` is in the page events |
| `--flag=--foo` | extra Chromium switch, repeatable |
| `--steamvr-refresh 120` | SteamVR per-app `preferredRefreshRate` for the session's app key, for each browser run only (below); `refresh` in the run JSON holds what 0028 logged (rate list, current), SteamVR's selected mode and preferred rate, and `measuredHz`, the rate the session ran at |
| `--steamvr-height 2160` | SteamVR per-app `resolutionOverride` (render height per eye; the framebuffer is `result.layer.fbW x fbH`), same handling |
| `--wait-worn` | wait up to 10 min until SteamVR reports the headset in use, then run |
| `--unattended` | keep SteamVR compositing while nobody wears the headset (below) |
| `--steam-app-id ID` | present `SteamAppId=ID` to SteamVR, so it applies the settings of `steam.app.ID` (a Steam shortcut's key); default none |
| `--product-key` | run as the product launcher does: no SteamAppId (also drops one inherited from Steam), so SteamVR uses the browser's own key, `system.generated.openxr.chromium frame.` for a build with patch 0029 (detected in the binary), else `chromium <major>.`; the binding files SteamVR writes for that key during the run are removed afterwards. This is also what happens without `--steam-app-id` |
| `--app-name NAME`, `--app-key KEY` | the OpenXR application name the build presents (default `Chromium Frame`, patch 0029), or the SteamVR key outright |
| `--lock FILE` | the device lock (default `$TEST_XR_LOCK` or `~/chromium-frame/lock`); the SteamVR settings state file lives next to it. `$TEST_XR_STEAM_LOGS` overrides `~/.local/share/Steam/logs` |
| `--page-shot` | DevTools screenshot of the 2D page (the `<video>` element as viz composites it) mid-run, `NN-page.png` |
| `--screenshot` | `vrcmd --screenshot` mid-run (files a Steam screenshot in the library of the signed-in account) |
| `--trace CATS` | Chromium trace of all processes for `--trace-secs` (4) starting `--trace-delay` (3) s into the recording window, through the browser target's DevTools `Tracing` domain, gzipped to `NN-trace.json.gz`; e.g. `toplevel,gpu,gpu.service,viz,xr,media,cc,benchmark`. The trace costs frames (6K tex at 120 Hz: 92 fps traced vs about 100 untraced): compare rates only between untraced runs. Read with `tools/trace_stages.py` |
| `--svr-timing SECS` | SteamVR's per-frame compositor timing for SECS of the recording window (`tools/svr_frametiming.py`): `NN-svrtiming.json` and `svrTiming` in the run JSON (below) |
| `--msrtt off\|on\|ext1` | the multisampled-render-to-texture GL extensions: `off` (default) keeps the preset's `--disable-gl-extensions` (the launcher's setting), `on` exposes all three, `ext1` only `GL_EXT_multisampled_render_to_texture`. Without patch 0032, `on`/`ext1` do not show the picture on the Frame (ANGLE renders into a private copy of the OpenXR image; NOTES.md "Depth, MSAA and the tiler") |
| `--env K=V` | environment variable for the browser and its child processes, repeatable (e.g. `TU_DEBUG=gmem`, `VK_INSTANCE_LAYERS=VK_LAYER_LUNARG_api_dump` with `VK_APIDUMP_OUTPUT_RANGE=400-3`: the dump goes to `chrome-NN.log`) |
| `--gpu-info` | at the end of each run, save `chrome://gpu` (text, including ANGLE's Vulkan feature list) and `SystemInfo.getInfo` as `NN-gpuinfo.json`; `gpuInfo` in the run JSON lists the MSRTT extension lines |
| `--no-retry-hidden` | don't retry a run whose session SteamVR hid right after showing it (below) |
| `--sessions N` | N immersive sessions one after another in one browser and tab (the page is reloaded between them); see "Several sessions in one browser" |
| `--pre-idle SECS` | before the (first) session, ask `isSessionSupported()` every 5 s for SECS without a session (the XR process polls the device meanwhile); `preIdle` has the answers and XR PIDs |
| `--sessions-wait SECS` | With `--sessions`: wait up to SECS (default 20) after each reload for `isSessionSupported()` to answer true; 0 starts at once |

Every browser run holds the device lock (`--lock`) for its whole length
(`flock(2)` from run.py itself, the same lock `flock -w 900 <lock> ...` takes; waits up to `--lock-wait` s), one browser per run, one throwaway profile per
invocation (deleted at the end). SteamVR settings the run changes are changed and put
back inside that lock hold (see "SteamVR settings for one run").

Summarize (on any machine, after copying `results/<dir>` there):

    python3 tools/summarize.py results/<dir> --md out.md --json out.json

Clips: `zsh tools/make-clips.sh` (ffmpeg with libx264/libx265, on any machine;
copy `media/` to the headset) makes `media/ctr_*`: ffmpeg's `testsrc2` pattern
with a 12-bit binary frame counter, two calibration blocks and white/black corner
markers (H.264 1920x960@30 3.8 Mbit/s; HEVC 1920x960@30 2.5, 3840x1920@60 18,
5760x2880@60 10-bit 40, 8192x4096@60 47). `media/` and `results/` are not in git.

## Several sessions in one browser (`--sessions`)

SteamVR's vrclient keeps Vulkan state across sessions in one process, so a
second immersive session in the same XR process crashed it or ran without
frames (NOTES.md, "A new XR process per immersive session: 0038"). Patch 0038
gives each session a new XR process: the old one retires itself when the
session's teardown is complete, and the browser starts a new one as after a
crash. Until the new process has reported its runtime, `isSessionSupported()`
answers false, `requestSession()` is rejected and the page gets
`devicechange`. After each reload the harness therefore polls
`isSessionSupported()` every 100 ms (up to `--sessions-wait`, default 20 s)
before it starts, as a page that waits for `devicechange` would.
`--sessions-wait 0` starts at once and shows the rejection instead.

`sessions` in the run JSON lists, per session, the XR device service PIDs seen
while it ran, frames, fps, `endedNormally` and `times` (epoch ms of the page's
`supported-check`, `supported`, `session-request`, `session-start`,
`first-xr-frame` and `session-end`, plus `supported-ready`, the harness's first
`true`) and `unsupportedAnswers` (how many polls answered false). `restart` has,
per session from the second on, `endToSupportedMs` (the previous session's end
to `supported-ready`: the XR process restart, including the reload, to 100 ms),
`endToFirstFrameMs` (to this one's first XR frame), `endToRequestMs`,
`supportedCheckMs` (the page's own `isSessionSupported` call),
`requestToStartMs` and `requestToFirstFrameMs`. After the run, `coredumps`
(coredumpctl since the run started) and `vrclient` (per PID logged in
vrclient_.txt: the I/S/e/x/! sequence and an outcome: reached VR_Shutdown,
ASSERT m_pExportDevice, wait on semaphores failed, or cut off). Check it with, for example,
`python3 run.py --chrome <chrome> --clips ctr_h264_1920x960_30.mp4 --variants tex --secs 8 --sessions 3`,
once as is and once with `--no-extensions --flag=--disable-features=XrServiceProcessPerImmersiveSession`
(`--no-extensions`: with `--extension`, run.py appends its own `--disable-features`,
and only one of the two would count; the launcher merges them, run.py does not).
With 0038, each session shows a different XR PID, every session has frames and
`endedNormally`, there are no coredumps, and every vrclient PID reached VR_Shutdown.
Without it, the PID stays the same and session 2 shows one of the failures.
The PIDs vrclient logs are its own getpid(): inside the Flatpak or a PID
namespace they need not equal the host PIDs in `sessions`, so match them by
order and count.

## Without a person in the headset

With nobody wearing it, SteamVR puts the headset in standby and pauses its
compositor. The WebXR session then starts but stays `visibilityState: 'hidden'`
(OpenXR session not past SYNCHRONIZED) and no XR frame is ever delivered.
SteamVR's documented setting `power.pauseCompositorOnStandby` (default `true`)
keeps the compositor running in standby. `--unattended` sets it to `0` through
`vrcmd --set-settings-bool` for each browser run, under the device lock, and sets
it back to `1` afterwards (if it was on; see the next section for crashes). Setting the default value removes the
key from `~/.config/openvr/config/steamvr.vrsettings` again; verified with a diff
(the only other change SteamVR itself makes is `dashboard.lastAccessedExternalOverlayKey`,
which it rewrites whenever an app window appears). Note: `vrcmd` parses `true` as
0, so the restore must pass `1`.


## SteamVR settings for one run

SteamVR chooses the display rate and the render height per application, from the
section of the app's key in `~/.config/openvr/config/steamvr.vrsettings`:
`steam.app.<SteamAppId>` (with `--steam-app-id`), or, without a SteamAppId,
`system.generated.openxr.<application name lower-cased>.` (the sandboxed browser
gives SteamVR no executable name, which would follow the dot). Builds with
patch 0029 are "Chromium Frame" (`system.generated.openxr.chromium frame.`, the
same for every version); earlier builds "Chromium <major>" (`... chromium 159.`).

**Which key a run used.** The console header prints the expected key; each run's
JSON has `appKeyExpected`, `appKey` (the key vrcompositor named for the session,
`Preferred refresh rate for '<key>'`), `appKeyMismatch` if they differ, and
`steamAppId`; the one-line summary shows `key=`. The keys are
`preferredRefreshRate` (Hz) and `resolutionOverride` (render height per eye, px).
vrcompositor reads them when the app connects (`Preferred refresh rate for '<key>'
is ...Hz`, then `Selected display mode`), so a change through `vrcmd` applies to the
next session without restarting SteamVR.

Per browser run, run.py (class `DeviceRun`):
1. takes the device lock;
2. puts back anything a dead earlier run left (`steamvr-settings.state` next to the lock);
3. reads the originals, writes them to that state file, and starts a guard process
   (`run.py --steamvr-guard <pid>`) that shares the lock;
4. sets the values (`vrcmd --set-settings-int <key>.<name>`; standby with
   `--set-settings-bool`), runs the browser, stops it;
5. puts the originals back, checks the live values (`vrcmd --settings-*`) and the
   per-app values in `steamvr.vrsettings`, removes the state file, releases the lock.

If run.py dies (SIGTERM/SIGINT/SIGHUP run step 5; SIGKILL: the guard sees its pipe
close), the guard stops the browser's process group, puts the originals back and
logs to `steamvr-settings.state.guard.log`; only then is the lock free. If both die
(power loss), the next run.py invocation does it at step 2 before anything else.
Other users of the lock therefore never see a temporary value. A per-app key that
does not exist is not created (vrcmd cannot remove a key again); the run fails
instead. So `--steamvr-refresh` with `--product-key` works only once the browser's
key has a value (set by the user in SteamVR); otherwise the run is at SteamVR's
default (72 Hz on the Frame). With `--product-key` the first session of a key makes
SteamVR write `~/.config/openvr/config/openxr/<key>_<profile>_binding.json`; DeviceRun
lists that directory before the run and, still under the lock, removes the new
files with that key's prefix (`deviceRun.bindingFilesRemoved`); a settings section
SteamVR adds is reported (`deviceRun.newSettingsSections`), not removed. Each run's JSON has `deviceRun`: lock wait, originals, the values during
the run, values and file contents after, `restored`.

Second blocker: Chromium asks for permission before an immersive session. The
driver grants `vr` for the test origin with `Browser.grantPermissions` (CDP grants
only what it lists and denies the rest, so it lists only `vr`). The session is then
requested from `Runtime.evaluate(..., userGesture: true)`.

Displays are off in standby, so timing comes from the compositor's own clock,
not from scan-out. A run with the headset worn (`--wait-worn`, no `--unattended`)
is the check on that.

## Hidden session (SteamVR hides the session right after showing it)

Seen 2 times in about 45 build-1/2 runs: the session goes `visible` and about 0.1 s
later `hidden`, stays hidden, and no XR frame arrives (page state `running`, no
result). The driver watches the page's `xr-visibility` events before the recording
starts; when the last state is `hidden` after a `visible` for 8 s it stops the run,
records `hiddenSession` (the visibility events, `hiddenAfterVisibleMs`), writes the
SteamVR log slices to `vrlogs-NN-hidden.txt`, keeps the browser log as
`chrome-NN-hidden.log` and the whole attempt as `NN-hidden-attempt.json`, and runs
the same clip and variant once more (new browser, new lock hold). The retried run's
JSON has `hiddenSessionRetried` (the first attempt's summary and the kept files);
the one-line summary says `(retry after a hidden session)`.

## SteamVR frame timing (`--svr-timing`)

`tools/svr_frametiming.py` connects to the running SteamVR as an OpenVR background
application (`VR_Init(VRApplication_Background)`: it cannot start SteamVR, submits
nothing, changes no setting; checked: no settings section or binding file appears)
and reads `IVRCompositor::GetFrameTimings` (the data behind SteamVR's frame timing
graph) every 0.25 s. `svrTiming` in the run JSON: compositor frames, `presentsHist`
(times each app frame was shown), `misPresented`, `dropped`, from
`reprojectionFlags`: `throttleHist` (extra vsyncs SteamVR gave the app per frame:
1 = the app is run at half rate for that frame), `predictionHist`,
`motionSmoothing` (frames with motion smoothing), `reasonCpu`/`reasonGpu`; for the
compositor frames that show a new app frame (`freshFrames`): `preSubmitGpuMs` (the
app's GPU time for that frame as SteamVR measures it), `totalRenderGpuMs`,
`newFrameReadyMs` (when the frame became ready, relative to the vsync: negative =
before), `waitGetPosesCalledMs` (when the app's `xrWaitFrame` came); and
`compositorRenderGpuMs/CpuMs` over all frames. Per-process GPU time comes from DRM
fdinfo (`system.gpu`, every run).

## What one run records (one JSON)

Page (`page/player.js`), over the recording window:

- XR frames: count, fps, callback intervals (mean, p50, p95, p99, max) excluding
  the frames bracketed by `gl.finish()`, callback CPU time, frames without a pose.
- Upload: count per second, CPU time of the `texImage2D`/`texSubImage2D` call,
  `gl.finish()`-bracketed samples every 45th frame, GPU time of the upload and of
  the sphere draw from `EXT_disjoint_timer_query_webgl2`.
- Video cadence at the texture: every XR frame the page reads 19 pixels of the
  sphere texture back through a pixel-pack buffer (async, fenced): the 12-bit
  counter, calibration blocks and corners. From that: distinct video frames per
  second reaching the eye buffer, skipped frames, frames going backwards, the
  histogram of how many XR frames each video frame was shown for (60 fps at 90 Hz
  should be only 1s and 2s), black / unreadable / wrong-corner probes.
- One picture of the video texture (`snap`, default at recording frame 900):
  blitted to 960 px wide and read back, saved by the driver as
  `NN-<clip>-<variant>-texture.png` (one deliberate ~40 ms hitch in that run;
  three.js textures are stored flipped, so their picture is upside down).
- `requestVideoFrameCallback`: callbacks per second, presentedFrames delta,
  frames skipped judging by mediaTime, callback gaps.
- `getVideoPlaybackQuality()` dropped / total over the window.
- Layer: XR framebuffer size, antialias, native scale, Layers / XRMediaBinding
  availability, GL renderer, GL errors (sampled once per second).
- window `requestAnimationFrame` rate while the session runs.
- `input` (every variant with a session; `page/input.js`, read by run.py into
  `rec['input']`): per input source (key `<hand>#<n>`, n = order added) its
  handedness, targetRayMode, profiles, gamepad mapping, button and axis counts,
  when it was added / removed, and per gamepad slot `pressed` / `touched` ever,
  largest `value`, number of presses; per axis min/max; every press as
  `[t ms, hand, slot, value]` (`presses`, last 400); every `inputsourceschange`
  (`changes`). Nobody presses anything in an unattended run, so there it shows
  what the browser reports (profiles, button count) and whether sources were
  removed and re-added during the run.

Driver (`run.py`):

- decoder name (`kVideoDecoderName`) from the DevTools Media domain;
- SteamVR: vrcompositor's cumulative stats for the browser's XR process
  (presents, dropped, reprojected, app CPU/GPU ms, target fps), selected refresh
  rate, notable warnings, from the log lines appended during the run;
- per process and thread CPU % (from `/proc/<pid>/task/*/stat`), GPU busy ms per
  second per process (DRM fdinfo `drm-engine-gpu`, msm), GPU clock residency
  (devfreq `trans_stat`), for the recording window;
- browser log lines about V4L2, GL errors, OpenXR;
- `qcom-iris` kernel messages during the run and which processes hold the
  decoder node (`/dev/video-dec0`) afterwards.
- `thermal`: max GPU (`gpuss-*`) and CPU zone temperature and battery current
  (mA, negative = discharging) sampled about twice a second over the recording
  window (start, end, max, mean);
- `refresh`: the rate list and current rate patch 0028 logged, SteamVR's
  selected display mode and the preferred rate it logged for the app key,
  `measuredHz`, judder;
- `deviceRun`: the lock wait and the SteamVR settings changed for the run, before,
  during and after (see above).

## Colour check (`--cc`)

    python3 run.py --unattended --chrome <chromium-frame chrome> --cc

The `cc_*` clips (`tools/make-cc-clips.sh`) carry the counter layout plus eight
colour patches of known sRGB value (BT.709 TV range, 8-bit and 10-bit; one
BT.2020 10-bit clip). For each clip × variant the patch centres are read in
three places and compared with the known values:

- `webgl`: the WebGL video texture (blit + readPixels at recording frame `snap`,
  XR variants only),
- `canvas`: a 2D canvas, `drawImage(video)` + `getImageData` (a few seconds in),
- `page`: a DevTools screenshot of the `<video>` element in the 2D page (shown
  960 px wide in cc mode).

A check passes if every channel of every patch is within `--cc-tol` (default
10) levels. The page check also passes on a *consistent tone curve* (every
channel of the same wanted level came out equal and in order, e.g. headless
Chrome on macOS composites 128 as 139): that is the compositor's transfer
handling, while a wrong YCbCr matrix or a broken 10-bit layout moves channels of
the same level apart (BT.601 for BT.709: red 200,32,32 comes out about
155,56,41). Output: one line per check,

    PASS cc webgl  cc_hevc_1920x1080_30_10bit.mp4  tex   maxErr=3  tol=10 dec=V4L2VideoDecoder
    FAIL cc canvas cc_hevc_1920x1080_30_10bit_bt2020.mp4 tex maxErr=45 tol=10 dec=... -- red want 200,32,32 got 155,56,41

then `cc: N PASS, M FAIL`, everything in `<out>/cc-summary.json`, the page
crops in `NN-cc-page.png`, the texture pictures in `NN-<clip>-<variant>-texture.png`.
Exit status 1 if any check failed. A clip that never plays (e.g. 8K when iris
refuses the session) fails all its checks with the reason.

The `webgl` check reads stored texture bytes: with `ifmt=srgb8a8` the probe and
snapshot renderbuffers are `SRGB8_ALPHA8` too, so the blit does not decode to
linear (an RGBA8 target turned 128 into 55 and 200 into 148,
which is exactly sRGB→linear, and `sub`/`tex` with `ifmt=srgb8a8` failed 8/12).

**Making the clips and the expected values.** `zsh tools/make-cc-clips.sh` (needs
`ffmpeg` with libx264/libx265; `ONLY=<substring>` makes only matching clips)
writes `media/cc_*.mp4`: the counter layout of `make-clips.sh` plus eight 5/64 W ×
3/32 H patches at x=(4+7k)/64 W, y=22/32 H, drawn in RGB and converted once with
the BT.709 matrix to TV range (the `_bt2020` clip with BT.2020 primaries/NCL matrix)
and tagged in both the bitstream VUI and the mp4 `colr` box. The expected values
are the patch colours themselves, kept in three places that change together:
`PATCHES` in `tools/make-cc-clips.sh` (hex), `CC_PATCHES` in `page/cc.js` and `CC_PATCHES` in `run.py`
(red 200,32,32 · green 32,200,32 · blue 32,32,200 · yellow 224,200,32 ·
cyan 32,200,224 · magenta 200,32,200 · grey 128 · light 224). Nothing is derived
from a decode; a correct decoder and renderer must return them within `--cc-tol`.
Copy new clips to the headset's `media/`.

**The BT.2020 clip** (`cc_hevc_1920x1080_30_10bit_bt2020.mp4`) is converted with ffmpeg's
`colorspace` filter using the sRGB curve to linearise and re-encode (`itrc=srgb:trc=srgb`),
while it is still tagged BT.2020-10. Chromium linearises BT.709 and BT.2020 SDR with the sRGB
curve on purpose (`ui/gfx/color_space.cc`, `GetTransferFunction`), so a correct Chromium
pipeline returns the patch values (model on the decoded patches: max error 2 levels). The
clip made by an earlier version of the script used the inverse BT.709 OETF and was 32 levels off in Chromium
(NOTES.md "Build 7 findings"); the BT.709 clips are unaffected (no primaries conversion, the
curve cancels out). `tex` (`texImage2D(video)`) shows the BT.2020 values unconverted: fork
patch 0004 sends NV12/P010 frames down upstream's intermediate copy path, which never applies
`UNPACK_COLORSPACE_CONVERSION_WEBGL` (by design of that path; NOTES.md 0004 and "Build 7
findings"), so its `webgl` check FAILs on this clip. `sub` converts (from build 8 of the
project on), and the canvas and the page convert: those must PASS.

## Controller input (`--variants input`)

Needs a person in the headset holding both Steam Frame controllers. On the
headset:

    python3 run.py --chrome <chrome> --variants input \
        --clips ctr_h264_1920x960_30.mp4 --warm 0 --secs 90

(the clip is not played; run.py needs one). No `--unattended`: the headset is
worn. The session starts on its own; a panel 1.6 m in front of the eyes follows
the head (readable lying down) and shows each controller's profiles and button
count, every gamepad slot (white = pressed, grey = touched), the axes, and the
last eight presses with their slot numbers. It asks, one at a time, for A, B, X
and Y on the right controller: press and release each once (other buttons in
between count against that step). After the fourth, the rest of the 90 s is a
free test: press anything (D-pad, view, menu, shoulder, thumbstick); each press
is logged with its slot. Do not press the left controller's view button on a
build without 0035: there it is bound to the session-ending menu action.

Checks (`input_verdicts`, one PASS/FAIL line each, all in `input-summary.json`):

| check | passes when |
|---|---|
| `right-profiles`, `left-profiles` | the source's profiles start `valve-frame`, `oculus-touch-v3` and include `oculus-touch` |
| `right-buttons`, `left-buttons` | at least 11 (right) / 13 (left) gamepad buttons |
| `press-A` | A reached right slot 4 only |
| `press-B` | B reached right slot 5 only |
| `press-X` | X reached right slot 7 and left slot 4 only |
| `press-Y` | Y reached right slot 8 and left slot 5 only |

That is the layout of patches 0035/0036: slots 0-3 xr-standard (trigger, squeeze, touchpad
placeholder, thumbstick); right 4 A, 5 B, 6 thumbrest placeholder, 7 X, 8 Y,
9 shoulder, 10 menu; left 4/5 the right controller's X/Y (where Touch has them),
6 placeholder, 7-10 D-pad up/down/left/right, 11 shoulder, 12 view. Slots 0-3
are not part of the step checks. Without the patches SteamVR remaps
Touch bindings: profiles `oculus-touch`, `generic-trigger-squeeze-thumbstick`,
7 buttons, and B, X and Y all reach right slot 5.

## Page parameters

`clip`, `variant` (`tex`: `texImage2D(video)` every XR frame, what most VR players
do; `sub`: `texStorage2D` once + `texSubImage2D` every frame; `rvfc`: `texImage2D`
only after `requestVideoFrameCallback` reported a new frame; `three`: three.js r187
`VideoTexture` on a `SphereGeometry`; `flat`: no XR session, the `<video>` only plays
in the 2D page, for "does the decoder work at all" and dropped frames in the 2D window;
`heavy`: no XR session and no video, a heavy 2D page, see below), `secs`, `warm`, `aa` (XRWebGLLayer antialias,
default 1), `fbs` (framebufferScaleFactor), `alpha` (default 1), `probe`,
`finishEvery` (default 45), `vid` (`visible` default, `hidden` = display:none,
`detached` = never in the DOM, `offscreen`, `tiny`, `big` = 1200 px for `--page-shot`),
`proj` (`360`/`180`), `snap` (recording frame for the texture picture, 0 = none),
`cc` (colour check, default on for `cc_*` clips), `burn` (ms of busy script per
XR frame, default 0).

What `three` does per XR frame (three.js r187, read in `page/vendor/three.module.js`):
`VideoTexture` sets `needsUpdate` from `requestVideoFrameCallback`, so it uploads only
when a new video frame arrived (as `rvfc`), with
`texImage2D(TEXTURE_2D, 0, RGBA8, RGBA, UNSIGNED_BYTE, video)` (not `texStorage2D` /
`texSubImage2D`: three skips texture storage for video textures),
`UNPACK_FLIP_Y_WEBGL` true, `UNPACK_PREMULTIPLY_ALPHA_WEBGL` false,
`UNPACK_COLORSPACE_CONVERSION_WEBGL` NONE, no mipmaps, LINEAR filtering; the sRGB
decode of the video and the sRGB encode of the output run in the fragment shader;
it renders straight into the XRWebGLLayer framebuffer (antialias = the renderer's).

Parameters for comparing the raw variants with three.js and for splitting three's cost:
- `ifmt=rgba|rgba8|srgb8a8` (`tex`/`rvfc`/`sub`): internal format of the upload
  (default `rgba`, unsized; `sub` allocates `RGBA8` for `rgba`). three uses `rgba8`.
- `flipy=0|1` (`tex`/`rvfc`/`sub`): `UNPACK_FLIP_Y_WEBGL` with
  `UNPACK_COLORSPACE_CONVERSION_WEBGL` NONE for the upload, as three does. The
  counter probe and the `--cc` texture snapshot read such a texture bottom-up, as
  for three (earlier versions did not, so `flipy=1` gave `null`
  cadence/judder and failed `--cc` 8/12).
- `t3cs=0` (`three`): no sRGB decode of the video texture and no sRGB encode of the
  output (texture `NoColorSpace`, renderer `LinearSRGBColorSpace`); same pixels up
  to rounding, shorter fragment shader.
- `t3prec=highp|mediump` (`three`): the renderer's shader precision (three's default
  `highp`).
- `t3depth=0` (`three`): the sphere's material without depth test and depth write.
- `t3inv=1` (`three`): after `render()`, `invalidateFramebuffer(DEPTH_ATTACHMENT)` on the
  XR layer's framebuffer.
- `rawdepth=1|2` (`tex`/`rvfc`/`sub`): draw the sphere with depth test and depth write (1,
  three's default for a mesh) or depth test only (2); the raw page otherwise leaves depth
  off. `rawinv=1`: `invalidateFramebuffer(DEPTH, STENCIL)` after the draws.
  Depth test + write costs GPU time per XR frame and the invalidate does not help.
  Build 5: the cost is Turnip rendering the two-draw XR passes in sysmem ("Too few draws
  to tune", `--env MESA_GPU_TRACES=print`); with `--env TU_DEBUG=gmem` it is ~0 and 4K
  `three` holds 120 Hz (NOTES.md "Depth, MSAA and the tiler").
- `tq=0`: no GPU timer queries (upload, draw and three's `render()` timers are then
  absent; use the GPU process's ms per frame, `gpu=` in the rows). On build 5 the XR
  frame's Vulkan passes are the same with and without them (api_dump).
- `xdraws=N`: N extra cheap draw calls inside the XR pass, to move it across Turnip's
  "too few draws" threshold (< 5 draws: sysmem without any estimate). `tex`/`rvfc`/`sub`:
  N more `drawElements` of one triangle of the sphere after the two eye draws (same
  program, texture and depth state): 2 + N draws. `three`: N more one-triangle meshes
  (sphere's depth settings, `frustumCulled` off), each drawn once per eye: 2 + 2N draws.
  The driver's choice per pass: `--env MESA_GPU_TRACES=print` and `tools/trp.py`.
- `variant=heavy` (with `scroll=<px per frame>`, default 8): a heavy 2D page in the
  browser window, no XR and no video: 300 paragraphs of text with 38 images (12 generated JPEGs,
  1280x720), a fixed CSS animation (rotate/scale + blur + shadow) and a 640x400
  canvas animation (300 arcs per frame), scrolled continuously (wraps at the end).
  `result.summary.raf`: window `requestAnimationFrame` intervals over `secs` after `warm`
  (fps, p50/p90/p95/p99/max ms, frames over 1.5x the median, frames over 50 ms); the run
  record has GPU busy per process (fdinfo), GPU clock residency and temperatures as for
  any run. Use it to compare driver settings for 2D browsing (`--env`).
- `variant=check` (browser drawing-buffer checks, e.g. patch 0032): an XR session
  that draws no video. Each XR frame the page clears its framebuffer to green and records
  `gl.getError()` at the start of the next frame, where errors from the browser's own
  frame-end calls on the context show up too (a rejected resolve or copy is
  `INVALID_OPERATION`). `gl=1` uses a WebGL 1 context (default `gl=2`); `aa`, `alpha`, `fbs`
  as for the raw variants. `dbnone=1`: the first recorded frame clears to green and calls
  `drawBuffers([NONE])` on the XR framebuffer (Blink then sends NONE for every later
  `drawBuffers()` on it, so it stays); every later frame clears depth only and reads the
  centre with `readPixels`: the browser's frame-start clear must make it 0,0,0, and a green
  read counts as `stale`. A multisampled XR framebuffer (explicit resolve: MSRTT extensions
  off and `aa=1`) cannot be read; those frames count as `unreadable` (with `readError`), so
  run it with `--msrtt on` or `aa=0`. `churn=N`: replaces the base layer with a new `XRWebGLLayer` every
  second, N times (`window.gc()` every second while the run lasts if the browser has it:
  `--flag=--js-flags=--expose-gc`; `churn.collected` counts replaced layers the GC has
  collected, from a `FinalizationRegistry`, so a teardown leak can be told apart from layers
  that were never collected); with `churn=` in `--page-args` run.py samples the GPU
  process's memory every 0.5 s into the record's `gpuMem`: `[t, Pss KiB, DRM resident KiB,
  DRM total KiB]` (smaps_rollup, fdinfo per DRM client). `result.summary.check`:
  `{frames, glErrors: {code: count}, dbnone: {checks, stale, unreadable, readError, sample}, churn: {done, collected, errors}}`.
  Example: `--variants check --page-args 'gl=1&alpha=0&dbnone=1' --secs 8`.
- `msfbo=1` (`tex`/`rvfc`/`sub`, use with `aa=0`): the page draws into its own 2x MSAA
  RGBA8 + DEPTH24_STENCIL8 framebuffer at the layer's size, resolves it with
  `blitFramebuffer` into an RGBA8 texture (same format, so ANGLE can resolve inside the
  render pass), invalidates the MSAA framebuffer's colour, depth and stencil (Blink's
  order), and blits the result into the non-antialiased XR framebuffer (layer without
  depth). Emulates what the browser's antialiased layer would cost if its resolve
  matched formats; `result.msfbo` holds the size and samples.

`three` runs also record `upload.threeRenderGpuMs` (`withUpload` / `withoutUpload`):
GPU time of `renderer.render()` from `EXT_disjoint_timer_query_webgl2`, split by
whether that call uploaded a new video frame. Compare with the raw variants'
`upload.timerQueryMs` (upload) + `upload.drawTimerQueryMs` (sphere draw; the raw page's clear is outside both).

The page gives up after 20 s if `play()` has not resolved (a decoder that never
starts, e.g. iris refusing an 8K session, otherwise hangs the run).

## Tools

- `tools/make-clips.sh`: counter clips.
- `tools/make-cc-clips.sh`: colour-check clips (`cc_*`, same layout + patches).
- `tools/v4l2_p010_probe.py`, `tools/p010_compare.py`: decode a 10-bit clip on
  iris directly (P010 / NV12 CAPTURE) and compare with a software decode.
- `tools/gbm_formats.py`: which formats Mesa's GBM accepts per usage.
- `tools/summarize.py`: table + JSON from run JSONs.
- `tools/trace_stages.py <NN-trace.json.gz> [--grep REGEX]`: per thread of every
  process the busy share of the traced span and the costliest slice names (count,
  per second, p50/p95/max ms); `--grep` lists matching slices across threads.
- `tools/svr_frametiming.py <secs> <out.json>`: SteamVR compositor frame timing (above).
- `tools/xr_extensions.py`: OpenXR instance extensions SteamVR offers (ctypes on
  SteamVR's `libopenxr_loader.so`; no instance is created).
- `tools/trp.py <chrome-NN.log>`: Turnip's render-pass choices (`--env MESA_GPU_TRACES=print`).
- `tools/vk_blit_features.py`, `tools/vk_device_exts.py`, `tools/vk_p010_usage.py`:
  read-only Vulkan queries (instance only, no device) of format features and extensions.

## Sources and licences

Everything here is the project's own code, except:

| piece | where it comes from | licence |
|---|---|---|
| `page/vendor/three.module.js`, `page/vendor/three.core.js`, `page/vendor/three-LICENSE` | three.js r187, unmodified copies of `build/three.module.js`, `build/three.core.js` and `LICENSE` of the npm package `three@0.187.0` (https://registry.npmjs.org/three/-/three-0.187.0.tgz, sha256 `ff540832ded0cfe919764d24a3d88f3e2a05f23303f876423e4f893841e90728`; source https://github.com/mrdoob/three.js, tag `r187`) | MIT, © 2010-2026 three.js authors (`page/vendor/three-LICENSE`) |
| `media/ctr_*.mp4`, `media/cc_*.mp4` (not in git) | generated by `tools/make-clips.sh` and `tools/make-cc-clips.sh` from ffmpeg's built-in `testsrc2` source plus drawn boxes and colour patches; no outside footage | the clips carry no third-party content; making them needs ffmpeg (https://ffmpeg.org, LGPL/GPL depending on the build) with libx264 (GPL) and libx265 (GPL), which are not bundled |
| the `heavy` variant's images | generated in the page (canvas), nothing loaded from outside | - |

Used at run time from the system and not bundled: Python 3 (standard library
only), the browser under test, SteamVR (`vrcmd`, `libopenvr_api.so`,
`libopenxr_loader.so`, read through ctypes by `tools/svr_frametiming.py` and
`tools/xr_extensions.py`; proprietary, Valve), `libvulkan.so.1` and `libgbm.so.1`
(Mesa), `coredumpctl` (systemd). The page and run.py fetch nothing from the
network: the page is served from `127.0.0.1` by run.py itself.

## Cadence (how long each video frame stays on screen)

From the counter read back from the texture every XR frame (`ctr_*` / `cc_*`
clips), `summary.videoCadence.cadence` (page) and `tools/summarize.py` (also
for older result files, from `raw`) count, per video frame, the consecutive XR
frames that showed it (`xrFramesPerVideoFrame`) and the display refreshes
between its first XR frame and the next frame's (`refreshesPerVideoFrame`,
from the rAF timestamps, which Chromium derives from the runtime's predicted
display times; a missed XR frame still counts its refreshes). Runs touching an
unread probe at an edge, and the first and last run, are left out.

- `judder`: share of video frames whose on-screen duration differs from the
  most common one. 60 fps video at 90 Hz is 1,2,1,2 by construction (about
  0.5); at 120 Hz every frame gets 2 (0).
- `offPattern`: share whose refresh count is neither floor nor ceil of
  Hz/fps (3s at 90 Hz = a skipped or late video frame).
- `refreshHz` (also `summary.xr.refreshHz`): the display rate the session ran
  at, from the timestamp span / refreshes.
- `sequence`: the first 60 durations, e.g. `2121212...`.
