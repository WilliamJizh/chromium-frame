# Chromium Frame

Patches, a launcher and Flatpak packaging that make **Chromium 159.0.8154.58** (Google's stable
tag) work better on the **Valve Steam Frame** headset (SteamOS, arm64, SteamVR/OpenXR). The
project is mainly about two things:

1. **HEVC on the Frame's hardware video decoder, including 10-bit, in a current Chromium.** The
   headset's Qualcomm iris decoder is driven through Chromium's V4L2 decoder, in ordinary pages and
   inside WebXR. H.264 and AV1 use the same path.
2. **Recentring inside a WebXR video player: hold B or Y for half a second.** This works with
   players that have no recentre of their own, sitting up or lying down.

Everything else here supports those two: smoother WebXR video, the Frame's controllers in WebXR,
fixes for crashes and decoder errors, and packaging as a user Flatpak.

This is an unofficial hobby project. It is not affiliated with Valve or Google. It was developed
and tested on one headset with one SteamOS version. The repository's release carries one prebuilt
Flatpak, the tested build 16 (see "Prebuilt package"); anything else you build yourself from the
patch series. There is no promise of support.

## Status

The series has 35 patches (`patches/series`). **Build 16 is the tested release.** It was compiled
from the patches in this repository. The published patches differ from build 16's sources only in
their descriptions and in two code comments of 0015. The published launcher differs from the one in
the tested package only by the message it prints when `steamvr-default-refresh` is set inside the
Flatpak. Apart from that, only documentation and test tools changed. "Build N" is the Nth test
build of the series, and each result below names the build it was measured on; a "plain" build is a
build directory started with the launcher, without Flatpak. The technical notes,
[NOTES.md](NOTES.md), explain every patch by subject, with the measurements before and after it;
section 1 defines the builds and tools named here.

What build 16 passed (December 2026):

- **Build:** all 35 patches applied and compiled without errors or fixes.
- **Unit tests** (arm64 under QEMU): `*OpenXr*` 29/29, `XrSandboxHookLinux*` 12/12, `*V4L2*` 8/11.
  The three failures are `V4L2UtilsTest` layout tests that no patch touches. Reading 159's source,
  the tests expect no format modifier, but on Linux the code sets `DRM_FORMAT_MOD_LINEAR` (only
  ChromeOS leaves it unset), so they should fail the same way in any desktop Linux build of 159;
  that was inferred from the source, not run on a stock build (NOTES.md, section 13).
- **Decoder quality switches (0040):** 78 of 78 iterations (13 scenarios x 2 codecs x 3; NOTES.md,
  section 3.4, lists them). Three 600 s plays dropped no frames. No 1 s fallback, refused STOP,
  pipeline error or iris kernel message in any run.
- **A new XR process per VR session (0038):** 18 of 18 sessions in the plain build, each in
  its own process. In 2 of 2 control runs with the feature off, the failure came back.
- **Package gate** (installed Flatpak, Chromium's sandbox on):
  - 18 of 18 WebXR sessions across both graphics-driver modes;
  - hardware decode and the colour check pass on the default driver;
  - the fallback to the runtime's driver works.
- **Sustained run:** 600 s of 4K HEVC at 120 Hz, 119.84 fps, 24 of 35,984 video frames dropped.

Never exercised on the device, so not known to work:
- 0038's handling of a session start that fails after setup, and its setup retries. No safe
  trigger was found; every replacement process connected on its first try. These paths ran only
  in a stub harness.
- 0040's 1 s fallback and its shutdown paths. No run ever needed them.
- 10-bit video through a quality switch: the reproducer's clips are 8-bit.
- Real streaming sites, and a quality switch inside a VR session. All decoder tests used
  synthetic clips in 2D pages.

## 1. HEVC on the hardware decoder

Stock Chromium on the Frame decodes video in software and does not play HEVC at all. With this
series:

- H.264, HEVC Main (8-bit), HEVC Main 10 (10-bit) and AV1 are decoded by the iris decoder through
  Chromium's V4L2 stateful decoder (patches 0001-0003, 0007, 0009, 0010, 0012).
- 10-bit HEVC is decoded as real 10-bit (P010) frames, imported without GBM and converted with the
  correct BT.2020 matrix when the stream says BT.2020 (0014-0016).
- Decoded frames can be drawn into WebGL and canvas, which WebXR video players need (0004, 0005).
- The decoder can be opened through the GPU sandbox's broker (0008). On this device the GPU
  process enters its seccomp sandbox only with the experimental, default-off 0027, because Mesa
  starts driver threads too early; with it, decode works (NOTES.md, section 8). Inside the Flatpak,
  see Known limits.
- VP9 is decoded in software on purpose: the iris firmware is not reliable with VP9 (0006).
- **A video that switches quality in the middle (MSE streams) keeps playing (0040).** Chromium
  re-initializes the decoder at every such switch. On iris, 0040 first lets the old stream drain
  (or drains it itself when a seek skipped the drain), then closes the decoder session and opens
  a new one. Re-using the session, as upstream does, made the switch fail or stall. One case is
  documented as not handled: Chromium's ImageProcessor stage. It is not reachable with the
  provided launcher: the patched decoder selects NV12 or P010 on iris, and both can be drawn
  directly.

Measured (synthetic test clips made with FFmpeg):

| What | Result | Build |
|---|---|---|
| Decode self-test (`tools/test-selftest`): H.264 1920x960 30 fps, HEVC 1920x960 30 fps, HEVC 3840x1920 60 fps, HEVC 5760x2880 60 fps 10-bit, AV1 3840x1920 60 fps, HEVC 8192x4096 60 fps, VP9 3840x1920 30 fps | 6 of 7 pass: H.264, HEVC and AV1 play on `V4L2VideoDecoder` and VP9 in software, as intended, each with the picture readable in canvas and WebGL. 8K fails (see Known limits). | build 16; also build 7 |
| 4K 60 fps video in a 2D page | 0 of 1,199 frames dropped | build 7 |
| Colour check (`tools/test-xr/run.py --cc`): the 4K and the 6K 10-bit clip, four WebGL upload variants, each read back from WebGL, a canvas and the page | 24/24, error at most 2 levels | build 7 |
| Colour check (`tools/test-xr/run.py --cc`) | 12/12, error at most 1 level | build 16 |
| Seek and stress test (35 steps; an earlier harness, not published) | 35/35 | build 7 |
| Quality switches without 0040, and with its first version (decoder reproducer `tools/test-decoder`, switch without seek) | H.264: decode error, 3 of 3; HEVC: stall, 3 of 3 | build 8 (without), build 10 (version 1) |
| Quality switches with the shipped 0040 (13 scenarios, H.264 and HEVC, 3 iterations each) | 78/78 pass. 318 new decoder sessions; 118 waits for a drain, each ended by a completed drain (0.5-9.4 ms, median 1.8 ms). No 1 s fallback, refused STOP, pipeline error or iris kernel message | build 16 |
| Long plays with the shipped 0040, 600 s each | H.264 with a switch every 10 s (59 switches, 18,000 frames), HEVC with a switch every 10 s (59 switches), 4K HEVC (18,000 frames): 0 dropped in each. The GPU process, sampled every 10 s from 60 s on, stayed within 184-196 file descriptors (1 video device, 8 eventfds, 15-25 dma-bufs) and 26-27 threads, with no growth | build 16 |

The BT.2020 colour clip is checked separately: Chromium converts BT.2020 with the sRGB curve, so
its expected values differ from a BT.709-curve generator's (NOTES.md, section 4.4). A note on HEVC
picture counts: the HEVC switch play delivered 17,430 pictures from 18,000 inputs
with 0 dropped. The test clips (libx265, open GOP) carry two inputs with the same timestamp in
every 1 s segment. Chromium keeps one of each pair, and at about three of every four new sessions
two leading pictures are not output. The same happens on builds without 0040.

## 2. Recentre in a WebXR video player

The launcher loads two small browser extensions from `tools/extensions/` by default. They are
Manifest V3 content scripts with no permissions, no network access and no storage.

**frame-recenter**: in a VR session, **hold B or Y for half a second** and the view is recentred on
where you are looking.

- With your head upright (within 25 degrees), only the heading changes and the world stays level.
- Lying down, the full head orientation is used, so what was straight ahead becomes your line of
  sight.
- The page needs no support for it: the extension gives the page offset reference spaces in place
  of its own, so the whole scene moves with the recentre.
- Tested on the headset (build 10i with the extensions loaded): holding B or Y recentred the view
  inside a real WebXR video player, and the extension logged recentres in both its upright and
  lying-down modes.
- Limits: a reference space that a page requests after a recentre is adjusted only by the next
  recentre; the page still sees the B or Y press itself; WebXR layers are not covered (they are off
  in this build).

**frame-controllers**: when a page asks for hand tracking only as an *optional* feature, the
session starts without it. The Frame has no camera hand tracking: SteamVR derives hand joints from
the controllers, and players given hands often ignore the buttons, including B and Y. Pages that
*require* hand tracking keep it. This extension is adapted from FramePlayer's
`video-controllers.js` (MIT); the file's header carries the notice.

Choose in the launcher's `config` file (`~/.var/app/<app id>/config/chromium-frame/config` in the
Flatpak):

```
extensions=recenter,controllers   # default
extensions=recenter               # only the recentre
extensions=none                   # neither
```

Your own unpacked extensions go in the `flags` file as `--load-extension=<dir>[,<dir>...]`; the
launcher merges them with the bundled ones. Restart the browser after a change.

## What else the series changes

- **WebXR video performance.** Video uploads in WebGL stay on the GPU (0021, 0030, 0031). On the
  community Chromium XR 157 build (FramePlayer's), a player that updates its texture with
  `texSubImage2D` got 10.8 distinct video frames per second from a 60 fps 4K clip, because of a
  GPU-to-CPU readback on every call. The launcher also lets Turnip (the Mesa Vulkan driver) render
  the WebXR pass in tiles (`turnip-tiled-xr`, on by default).
  - Build 7 at 120 Hz, three.js player, 4K 60 fps video: 101.7 / 95.7 fps at 5.65-5.91 ms GPU time
    per frame without tiling, 119.8 / 119.8 fps at 3.79-3.93 ms with it.
  - Build 7, 6K 10-bit video: 58.6 fps (SteamVR dropped the display to 60.5 Hz) without tiling,
    111.8 / 110.9 fps with it.
  - Build 16 (plain build, sandbox on, launcher option `webxr-msrtt=on`):
    - 4K HEVC at 120 Hz: 119.7-119.9 fps at 1.9-2.1 ms GPU time per frame;
    - 6K 10-bit HEVC at 90 Hz: 89.9 fps at 2.6-2.7 ms.
  - Build 16, plain build, 600 s at 120 Hz with 4K video: 119.84 fps on average, 24 of 35,984
    video frames dropped, peak temperatures 74.1 °C (GPU) and 93.1 °C (CPU). The notes do not
    record the MSRTT setting for this run (NOTES.md, section 5.8).
  - Installed package, build 16, default driver: 4K HEVC at 120 Hz, 119.4-119.7 fps over 9
    sessions, no video frame dropped.
  - The in-pass antialiasing resolve (MSRTT, 0032) is off by default; turn it on with
    `webxr-msrtt=on` in the launcher's `config`. At 72 Hz it halves the application's GPU time per
    frame: 4K 2.0 against 4.4 ms, 6K 10-bit 2.6 against 4.5 ms (15 runs with the option on build 10,
    against 15 runs each without it on builds 8 and 10i; NOTES.md, section 5.7). The frame rate
    does not change at 72 Hz, where 4.4 ms fits easily in a 13.9 ms frame. At 120 Hz, which leaves
    8.3 ms per frame, the saving matters more.
  - Further XR changes: antialiasing that suits the headset's GPU (0020, 0023, 0024; the optional
    in-pass resolve above, 0032), page framebuffer size (0022), no CPU
    wait per frame and correct queue handoff (0025, 0026), freeing the XR drawing buffer when its
    layer is replaced (0033), refresh-rate logging (0028).
- **Sandboxed WebXR with the system graphics driver (0034).** The package uses SteamOS's own
  Vulkan driver by naming its driver manifest in the Vulkan loader's environment
  (`VK_DRIVER_FILES`). Chromium's XR sandbox did not let the loader read that manifest, so every VR
  session failed with the sandbox on. 0034 reads the loader's variables the way the loader does.
  Before the sandbox closes, it grants read-only access to the named manifests and directories and
  to each driver library they name, after checking it is a regular file, and loads those libraries
  in advance. Nothing changes when none of the variables is set. As documented in the patch, the
  grants follow paths rather than file identities, so they trust the browser user's own
  environment. The hook may also accept a manifest the loader later skips; the cost is then one
  extra read-only grant and a preloaded library chosen by that same environment. 0027 (GPU sandbox
  with driver threads) is experimental and off by default.
- **Steam Frame controller profile (0035-0037).** Pages see the profiles `valve-frame,
  oculus-touch-v3, oculus-touch, generic-trigger-squeeze-thumbstick`, 13 buttons on the left and
  11 on the right, with B and Y where Quest-style players look for them (checked on the headset).
  Without these patches, SteamVR maps Touch bindings onto the Frame: B, X and Y share one action
  and the left view button ends the VR session. While the Steam menu is open, a Frame controller
  keeps its profile for up to 2 s instead of turning into an unknown controller, and a held trigger
  or squeeze ends as cancelled. Pages still see each input source re-created around the menu, as on
  the community 157 build (NOTES.md, section 9).
- **A new XR process for each VR session (0038).** SteamVR's client library keeps Vulkan state
  across sessions, while Chromium re-creates its Vulkan device for each one. A second VR session
  in the same browser therefore crashed or showed no frames. With 0038, the XR service process
  retires itself after each immersive session; the browser starts a new one, as after a service
  loss.
  - Measured with three sessions per browser:
    - builds 11, 13 and 16: 15/15, 18/18 and 18/18 sessions presented, each in its own XR process;
    - with the feature off: the second session failed in 2 of 2 runs on each build;
    - installed package, build 16: 9 of 9 sessions in each graphics-driver mode.
  - The new process was connected to SteamVR about 45 ms after the previous session ended. A
    page that reloads and asks again was never refused.
  - A page that requests a session immediately, before the new process is ready, is rejected once
    and gets `devicechange` events. Example: a page that navigates while presenting and requests at
    once on the next page. A second request works.
  - If the new process cannot connect at first, the setup is retried after 5, 10 and 20 s, then
    every 60 s.
  - Kill switch: `--disable-features=XrServiceProcessPerImmersiveSession`.
- **Stable OpenXR application name** "Chromium Frame" (0029), so SteamVR's per-application settings
  survive browser updates.

## Building

You need an x86-64 Linux machine (WSL2 works, in its Linux filesystem) with about 100 GB of free
disk and Chromium's usual build prerequisites. These are Chromium's standard steps for a
linux/arm64 cross-build, with the patch series and `args.gn` added:

```sh
git clone https://chromium.googlesource.com/chromium/tools/depot_tools.git
export PATH="$PWD/depot_tools:$PATH"
mkdir chromium && cd chromium
fetch --nohooks chromium
cd src
TAG=$(cat /path/to/chromium-frame/CHROMIUM_VERSION)     # 159.0.8154.58
git fetch origin tag "$TAG" --no-tags
git checkout "tags/$TAG"
gclient sync -D --with_branch_heads --with_tags
build/install-build-deps.sh
build/linux/sysroot_scripts/install-sysroot.py --arch=arm64

/path/to/chromium-frame/tools/apply-patches.sh "$PWD" --check   # dry run
/path/to/chromium-frame/tools/apply-patches.sh "$PWD"

mkdir -p out/frame
cp /path/to/chromium-frame/args.gn out/frame/args.gn
gn gen out/frame
autoninja -C out/frame chrome
autoninja -C out/frame device_unittests content_unittests media_unittests   # optional: the unit tests
```

The test binaries are written to the output directory:

- `out/frame/device_unittests --gtest_filter='*OpenXr*'` (patches 0022, 0035-0038);
- `out/frame/content_unittests --gtest_filter='XrSandboxHookLinux*'` (0034);
- `out/frame/media_unittests --gtest_filter='*V4L2*'` (decoder patches; three `V4L2UtilsTest`
  layout cases fail, and by reading 159's source they fail the same way in stock 159, which was
  not run).

`args.gn` cross-compiles for arm64, so on an x86-64 build host the test binaries run under QEMU
user-mode emulation (`qemu-aarch64`, directly or through binfmt_misc), pointed at the arm64
sysroot Chromium's build uses (`-L <that sysroot>`); on the headset they run natively. This
repository has no script for the QEMU setup.

`args.gn` explains every argument: linux/arm64, a release build without LTO, proprietary codecs
and HEVC on, V4L2 on, VA-API off, AV1 hardware decode, OpenXR.
- The `.gclient` file needs `target_os = ["linux"]` (the default on Linux) so that
  `third_party/openxr` is checked out.
- The directory you copy to the headset is `chrome` with the runtime files next to it in
  `out/frame`: `*.pak`, `locales/`, `icudtl.dat`, the V8 snapshot and the bundled shared
  libraries.

`tools/chromium-frame.sh` starts that build with the switches the series needs. To run a plain
build, copy `tools/chromium-frame.sh` into the build directory next to `chrome`, and
`tools/extensions/` next to it as `extensions/`. Alternatively, set `CHROMIUM_FRAME_CHROME` to the
`chrome` binary. Its header documents every option: settings go in
`~/.config/chromium-frame/config` (one `name=value` per line) and extra Chromium switches in
`~/.config/chromium-frame/flags` (one per line).

## Prebuilt package (build 16)

The release `v159.0.8154.58-frame16` of this repository carries the Flatpak bundle that the build-16
package results in this README were measured on:

- file `io.github.chromium_frame.ChromiumFrame.Devel-159.0.8154.58-frame16.flatpak`, 150,487,760
  bytes, aarch64 only, unsigned;
- SHA-256 `258d94593e304376ae2f22024f20854a13a5e3aa141b1d1b6746345665103e6c`;
- app id `io.github.chromium_frame.ChromiumFrame.Devel`, because it was built without `--release`.

What to know before installing it:
- It needs the `org.freedesktop.Platform` 26.08 runtime, which must already be installed (the
  Flathub Google Chrome app installs it). Nothing else is required at run time.
- Install it for your user with the `flatpak install` command in the next section, giving the path
  of the downloaded file.
- It contains Chromium built with this repository's `args.gn`, which turns on Chromium's
  proprietary codec set (H.264, AAC, HEVC); the launcher as it was at build 16 (see Status); the
  two extensions; and zypak with its licence. Chromium's third-party licences are shown at
  `chrome://credits` in the browser.
- The package was tested on one headset only; see Known limits.

## Packaging and installing (user Flatpak)

On the headset, with the build directory copied over:

```sh
tools/packaging/build-flatpak.sh --build <build dir> --out <dir>
```

What the bundle needs and contains:
- **Inputs:** `flatpak`, the Flathub Google Chrome app (the bundle reuses its copy of
  [zypak](https://github.com/refi64/zypak) for Chromium's sandbox, with zypak's licence) and the
  `org.freedesktop.Platform` 26.08 runtime, which Chrome already uses. Nothing is downloaded.
- **Output:** each run makes a new directory `<dir>/<app id>-<version>-<time stamp>/` with the
  bundle, and writes `<dir>/latest` last. The bundle contains the two extensions.
- **App id:** without `--release` it is `io.github.chromium_frame.ChromiumFrame.Devel`; with it,
  `io.github.chromium_frame.ChromiumFrame`.

Install for your user:

```sh
flatpak install --user --no-deps --no-related <dir>/<app id>-<version>-<time>/<app id>-<version>.flatpak
```

Flatpak lists what it will do and asks first. The list should contain exactly one line, the
Chromium Frame app, in the "user" installation; if it lists anything else, answer `n`. Steam shows
the app in its list of desktop apps once the list refreshes (at the latest after restarting Steam).
To update, install a newer bundle with `--reinstall`; the profile stays.

The app can access:
- the network, the X display and audio;
- all devices (the video decoder has no narrower Flatpak permission);
- SteamVR's OpenXR files and logs (the same permissions SteamOS gives the Flathub Chromium and
  Chrome apps);
- your Downloads folder, notifications and media keys;
- SteamOS's system files, read-only (`host-os:ro`, for the system graphics driver).

Profile and settings are in `~/.var/app/<app id>/config/chromium-frame/`.

**Graphics driver.** The app uses SteamOS's own Vulkan driver by default. The reason is that the
runtime's driver (Mesa 26.2.8) shows no picture for 6K 10-bit HEVC, in pages and in WebXR; the
video decodes, but reads back black. Before each start, the app checks that the system driver
loads and can create a device. If it cannot, the app falls back to the runtime's driver and
prints a warning. To force the runtime's driver, or to go back to the default:

```sh
flatpak override --user --env=CHROMIUM_FRAME_VULKAN_DRIVER=runtime <app id>
flatpak override --user --unset-env=CHROMIUM_FRAME_VULKAN_DRIVER <app id>   # back to the default
```

**Refresh rate.** The app gets its own SteamVR application key, "Chromium Frame". A new key has no
per-application refresh rate, so SteamVR uses the device default of 72 Hz until you set one. For
60 fps video, set 120 Hz once: SteamVR -> Settings -> Video -> Per-Application Video Settings ->
Chromium Frame -> tick "Refresh Rate Override" -> 120 Hz. The launcher's own option for this,
`steamvr-default-refresh`, does nothing inside the Flatpak: the sandbox's PID namespace hides
SteamVR's processes from it, and the launcher says so on stderr when the option is set there. It
works only in a plain build (see the launcher's header). The browser's log may report 120 or 144 Hz
for the first session: Chromium reads the rate just before SteamVR switches the display, and the
session still runs at 72 Hz.

## Running the tests

| Test | How |
|---|---|
| Launcher (stubs, no browser) | `tools/test-launcher/test.sh`. It tests `tools/chromium-frame.sh` against the synthetic SteamVR settings file next to it (`steamvr.vrsettings.json`), which it copies and never changes; another launcher and settings file can be given as arguments (see its header). |
| Packaging scripts (stubs, no Flatpak) | `tools/packaging/tests/test-packaging.sh`; the gate's verdict logic: `tools/packaging/check-package.py --self-test` |
| Installed package: sandbox, processes, core dumps (on the headset) | `tools/packaging/check-package.py --out r.json --profile <new dir under ~/.var/app/<app id>/data> -- flatpak run --user <app id>`. It passes only if the sandbox is complete (zypak's SUID layer, every renderer in its own namespaces with Chromium's seccomp filter) and nothing leaves a core dump. |
| Installed package: WebXR, one or more sessions (on the headset) | Make the clips first (next row but one). `tools/packaging/run-installed.sh --shim <file> <app id>` writes a small script that starts the installed app (without `<app id>` it takes the one Chromium Frame app installed for the user and refuses if both or neither are); then `python3 tools/test-xr/run.py --chrome <file> --preset frame --unattended --sessions 3`. |
| Decode self-test (on the headset) | `tools/test-selftest/make-media.sh` once, then `tools/test-selftest/selftest.py --chrome <chrome> --preset frame --json r.json`. One line per clip; 6 of 7 is the expected result (8K, see Known limits). Its README explains the checks. |
| WebXR video measurement (on the headset) | `zsh tools/test-xr/tools/make-clips.sh` (and `tools/test-xr/tools/make-cc-clips.sh` for the colour check) on any machine with FFmpeg writes the clips to `tools/test-xr/media/`; copy `tools/test-xr/` with its `media/` to the headset and run `python3 run.py --unattended --chrome <chrome>` there; `--cc` runs the colour check. Its README documents every option. |
| Decoder quality-switch reproducer (on the headset) | `tools/test-decoder/make-media.sh` on any machine with FFmpeg writes the clips to `tools/test-decoder/media/`; copy `tools/test-decoder/` with its `media/` to the headset and run `python3 repro.py --chrome <chrome> --lock <lock file>` there. `count_events.py` counts the decoder events in its logs; `drain_probe.py` replays the decoder's V4L2 calls without a browser. Its README explains the cases and options. |
| Unit tests (build machine) | Build the targets and run them under QEMU (see Building). `out/frame/device_unittests` with the argument `--gtest_filter='*OpenXr*'`: 29 of 29 pass (build 16). `out/frame/content_unittests` with `--gtest_filter='XrSandboxHookLinux*'`: 12 of 12. `out/frame/media_unittests` with `--gtest_filter='*V4L2*'`: 8 of 11; the three `V4L2UtilsTest.V4L2FormatToVideoFrameLayout*` failures are in tests no patch touches, and by reading 159's source they should fail the same way in any desktop Linux build (not run on a stock build; NOTES.md, section 13). |

Package gate on build 16 (installed Flatpak, December 2026):
- **`check-package.py`:** passed in every driver mode: SUID sandbox, seccomp with TSYNC, and
  renderers in their own PID and network namespaces with Chromium's filter.
- **`run.py --sessions 3`, three times:** 9/9 sessions on the default driver and 9/9 on the
  runtime's.
- **Self-test and colour check:** 3/3 and 6/6 on the default driver. On the runtime's driver,
  6K 10-bit has no picture (see Graphics driver).
- **Fallback:** with a deliberately broken system driver, the app fell back to the runtime's
  driver with a warning.

`check-package.py` also has a `--webxr` option. On the Frame it never starts a session, for an
unknown reason, so the gate uses `tools/test-xr/run.py` for WebXR.

On a shared headset, browser tests should not overlap. `tools/test-xr/run.py` and
`check-package.py` take a lock file (`~/chromium-frame/lock`, or `$TEST_XR_LOCK`) themselves; the
decode self-test and the decoder reproducer take one only with `--lock FILE` (or `$SELFTEST_LOCK`
and `$REPRO_LOCK`); without it, wrap them in `flock`. The tools use throwaway profiles, and `run.py`
puts back any SteamVR setting it changes.

## Known limits

- **8K HEVC (8192x4096) does not play.** The failure is below Chromium: the decoder firmware
  reports session errors and refuses to start streaming. The same stream fails in a test program
  without a browser.
- **HDR video drawn through WebGL shows raw PQ/HLG values.** `texImage2D` uploads of BT.2020 PQ or
  HLG frames carry the frame's own code values, without conversion, as upstream Chromium does
  (NOTES.md, section 4.3). No HDR
  tone mapping was tested; the headset's display is SDR.
- **The picture quality of the antialiased (multisampled) path, as seen through the lenses, was not
  formally assessed.** The frame rates and colour checks above are measurements; the visible edge
  quality is not.
- **A VR session that the runtime reports lost before it is ready leaves the page's request
  pending**, as in stock Chromium 159. SteamVR has not been seen to do this.
- **Buttons the system reserves cannot be used by pages.** SteamVR keeps the Steam button and its
  menu for itself, which is why the recentre uses B and Y; a page also still sees the B or Y press.
- **A session requested at once after another ends may be refused once** while the new XR
  process starts (0038); a second request works.
- **Inside the Flatpak, Chromium's own GPU sandbox is not active.** The GPU process runs under
  Flatpak's seccomp filter and namespaces only, and Chromium reports it as unsandboxed.
  Renderers keep Chromium's sandbox. The series' optional GPU-sandbox feature
  (0027, `GpuSandboxWithDriverThreads`) is off by default, and the launcher does not enable it.
- **With the runtime's graphics driver** (forced, or after a fallback), 6K 10-bit HEVC decodes in
  hardware but shows no picture. The default system driver shows it.
- **72 Hz until you set a rate** for the "Chromium Frame" key (see Refresh rate).
- **Tested on one headset and one SteamOS version only** (the iris driver of SteamOS 0.5.11). No
  Widevine, so DRM video services that need it do not play.

## Removing it

```sh
flatpak uninstall --user <app id>                  # keeps ~/.var/app/<app id> (your profile)
flatpak uninstall --user --delete-data <app id>    # also removes the profile
```

Afterwards:
- `flatpak remotes --user --show-disabled` may still list the bundle's disabled origin remote,
  named after the app. Check with `flatpak remote-ls --user <name>` that it carries nothing else,
  then remove it with `flatpak remote-delete --user <name>`.
- To keep the browser but turn the extensions off, put `extensions=none` in its `config`.
- A SteamVR per-app refresh rate you set stays in SteamVR's settings under "Chromium Frame" until
  you reset it there.

## Repository layout

| Path | What |
|---|---|
| `CHROMIUM_VERSION` | the upstream tag the series applies to |
| `args.gn` | GN arguments, every line explained |
| `patches/series`, `patches/*.patch` | the patch series, `git apply`-able against `src/` at that tag, in order |
| `patches/LICENSES/` | notices for patches ported from other projects |
| `NOTES.md` | technical notes by subject: problem, cause, what each patch does, numbers before and after, open items |
| `tools/apply-patches.sh` | applies the series, or checks it with `--check` |
| `tools/chromium-frame.sh` | launcher |
| `tools/extensions/` | recentre and controller extensions (loaded by default) |
| `tools/packaging/` | Flatpak bundle, package gate and their tests |
| `tools/test-selftest/` | decode self-test |
| `tools/test-xr/` | WebXR video measurement (includes three.js r187, MIT) |
| `tools/test-decoder/` | decoder quality-switch reproducer, event counter and V4L2 drain probe |
| `tools/test-launcher/` | launcher tests with stubs |

## Credits and licence

This work builds on:
- Chromium;
- the community Steam Frame work in FramePlayer and its Chromium XR build, IWFDK and
  chromium-webxr-steam-frame;
- zypak and the Flathub Chrome packaging;
- Mesa and the Vulkan loader;
- the Linux iris driver and the V4L2 documentation;
- the OpenXR and WebXR specifications.

The full list, with what was taken from each and its licence, is in [CREDITS.md](CREDITS.md).

Licence: BSD-3-Clause ([LICENSE](LICENSE)), like Chromium. Code taken from other projects keeps
its notices: [patches/LICENSES/](patches/LICENSES/), the header of
`tools/extensions/frame-controllers/controllers.js`, and `tools/test-xr/page/vendor/three-LICENSE`.
Steam, Steam Frame and SteamVR are trademarks of Valve Corporation; Chrome and Chromium are
trademarks of Google LLC.
