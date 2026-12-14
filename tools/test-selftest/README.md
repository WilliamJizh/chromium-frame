# Decode self-test

`selftest.py` checks video decode of a Chromium build on the Steam Frame. It runs
on the headset with python3 (standard library only). It starts the browser on
gamescope's X display with a new temporary profile, which it deletes afterwards.
Then it plays each clip in a page for a few seconds and seeks once in the middle.
For each clip it reports:

- which decoder Chromium picked, and whether that decoder is hardware or software;
- how many frames reached the page, before and after the seek;
- whether a 2D canvas and a WebGL texture read back a real picture: a picture is
  "real" when its pixel values span more than 20 levels, so a black or flat frame
  fails.

It also records whether the GPU process ran with its sandbox: the seccomp mode
from `/proc`, plus `GPUInfo.sandboxed` and the Skia/ANGLE backends from DevTools,
which is the data chrome://gpu shows.

    tools/test-selftest/make-media.sh                  # once: clips into tools/test-selftest/media/
    tools/test-selftest/selftest.py --chrome <chrome> --preset frame --json r.json

- **`--chrome`:** required. It is a `chrome` binary or a shim that starts one.
  For the Flatpak, `tools/packaging/run-installed.sh --shim FILE <app id>`
  writes such a shim.
- **`--media DIR`:** takes the clips from another directory.
- **`--clips a.mp4 b.mp4`:** plays only those clips.
- **`--seconds N`:** play time per clip; the default is 6.
- **`--flag=--switch`:** adds a Chromium switch. It can be given more than once.
- **`--lock FILE`:** if set, or if `$SELFTEST_LOCK` is set, the test holds
  `flock(2)` on that file while the browser runs. Other tools that take the same
  file then wait their turn on a shared headset. `--lock-wait` sets how long the
  test waits for it; the default is 3600 s.

## Presets

Each preset is a set of Chromium switches. The harness adds its own switches on
top: profile, X11, window, logging, and autoplay.

| Preset | Switches |
|---|---|
| `frame` (default) | What `tools/chromium-frame.sh` passes on a normal start, with the sandbox on: ANGLE on Vulkan, OpenXR, V4L2 hardware decode. The build reports use this preset. |
| `frame-tsync` | `frame` plus `GpuSandboxWithDriverThreads` (patch 0027). |
| `xr` | The switches of Chromium XR 157's `launch.sh`, without the XR-only ones; its seccomp filter is off. |
| `mm` | A community launcher's switches, kept for comparison. |
| `plain` | None. |

## Clips

`make-media.sh [DIR]` makes the clips from FFmpeg's moving `testsrc2` pattern.
`ONLY=<part of a name>` makes only the matching clips. The repository holds no
media.

| Clip | Expected decoder |
|---|---|
| `h264_1920x960_30.mp4`, `hevc_1920x960_30.mp4`, `hevc_3840x1920_60.mp4` | hardware |
| `hevc_5760x2880_60_10bit.mp4` (HEVC Main 10) | hardware |
| `hevc_8192x4096_60.mp4` | hardware; **fails on the Steam Frame**, see below |
| `av1_3840x1920_60.mp4` | hardware (patch 0007) |
| `vp9_3840x1920_30.webm` | software, libvpx (patch 0006 keeps VP9 off the hardware decoder) |

## Reading the result

Each clip prints one line:

    PASS hevc_3840x1920_60.mp4: decoder=V4L2VideoDecoder hardware=True (expected hardware)
         size=3840x1920 presented=351 afterSeek=201 dropped=0 picture2d=True pictureGl=True

A clip passes when all of these hold:

- at least `seconds × 10` frames reached the page;
- at least 10 frames reached it after the seek;
- the page and the media pipeline raised no error;
- the decoder is of the expected kind;
- both read-backs show a picture.

`--json` writes the full report, including the media errors and messages, the
GPU process state and the browser log lines about decode and the sandbox.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Every clip passed. |
| 1 | At least one clip failed. |
| 2 | The browser did not start. |
| 3 | The lock was not free in time. |

With `--preset frame`, a warning says when the GPU process ran without its
seccomp filter; such a run did not test decode under the sandbox.

**Known failure:** `hevc_8192x4096_60.mp4` fails on the Steam Frame with
`PIPELINE_ERROR_DECODE` in every build. The cause is below Chromium: the decoder
firmware reports session errors, and starting the CAPTURE queue then fails with
ENOMEM. The same stream fails without a browser. NOTES.md has the details under
"8192x4096 start failure". A run of the full clip set therefore passes 6 of 7.

In the Flatpak with the runtime's graphics driver (`CHROMIUM_FRAME_VULKAN_DRIVER=runtime`),
`hevc_5760x2880_60_10bit.mp4` decodes on the hardware but reads back black
(`picture2d=False pictureGl=False`). SteamOS's own driver, the package default,
shows it.
