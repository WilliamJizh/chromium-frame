# Technical notes

These notes explain why each patch in this repository exists, what was measured before and after
it, and what is still open. They are organised by subject, not by date. The [README](README.md)
summarises them; the patch headers in `patches/` describe each change in detail.

Marks used below: **(m)** measured on the headset, **(i)** inferred from reading the source or
from other measurements. Without a mark, a statement describes the code.

### Where to find a patch, and names cited elsewhere

Patch numbers that do not appear in `patches/series` are not used.

| Patches | Section |
|---|---|
| 0001-0003, 0006-0009, 0011, 0012, 0014-0016 | 2.2 |
| 0010 | 2.2; its state machine in 2.5 |
| 0040 | 3 |
| 0004, 0005 | 4.1 |
| 0021, 0030, 0031 | 4.2 (the 0021 sequences there); colour step 4.3 |
| 0020, 0022-0026, 0033 | 5.1 |
| 0028 | 5.5 and 6 |
| 0032 | 5.6 |
| 0034 | 7 |
| 0027 | 8 |
| 0035-0037 | 9 |
| 0038 | 10 |
| 0029 | 11 |

Patch headers, `patches/series` and the tools cite some subjects of these notes by an earlier
name. They are here:

| Name cited | Section |
|---|---|
| "Details per patch" (`patches/series`) | the patch table above |
| "Tier 1a" to "Tier 1g" (`patches/series`) | 2 and 3 (decode), 4.1 (0004, 0005) |
| "Tier 2" (`patches/series`) | 5 (presentation path), 4.2 (0021, 0030, 0031), 6-11 (0027-0029, 0034-0038). Every patch compiled in build 16 (section 1), so no compile risk is left open. |
| "the notes' P010 section" (0015) | 2: 0014 and 0015 in 2.2 (GBM lists NV12 but not P010) |
| "the 0027 notes" | 8 (why the window stays open, and why the feature is off by default) |
| "patch 0010" section, the 0010 table | 2.5 |
| "NOTES (0021)", the sequences | 4.2 |
| "NOTES table" (0031) | 4.3 |
| "build 2, 6K tex vs rvfc" (0030) | 5.2 |
| "Depth, MSAA and the tiler" | 5.3 and 5.6 |
| "documented in NOTES" (0032, indexed colour masks) | 5.6, "Open" |
| "Turnip tiling of the XR pass" | 5.3 |
| "Display rate and render height on the Frame" | 5.4 and 6 |
| refresh rate, "see NOTES.md" (0028, launcher) | 5.4 and 6 |
| "Packaging" | 12 |
| "Drain refused with EBUSY" | 3.2 and 3.3 |
| "8192x4096 start failure" | 2.4 |
| "Build 7 findings", "NOTES.md 0004" | 4.1, 4.3 and 4.4 |
| "A new XR process per immersive session: 0038" | 10 |

## 1. Scope and vocabulary

### Device and software

- **Headset:** one Valve Steam Frame. Every result in these notes comes from that single device.
- **GPU:** Adreno 750, driven by Mesa's Turnip Vulkan driver. The system driver is SteamOS's Mesa
  27.0.0-devel, which reports itself as 26.99.99. The Flatpak runtime's driver is Mesa 26.2.8.
- **Video decoder:** the Qualcomm iris decoder, driven by the Linux 7.2 iris V4L2 driver.
  AV1 decoding uses the iris driver of SteamOS 0.5.11.
- **XR runtime:** SteamVR's OpenXR runtime, client library `vrclient.so` 2.19.5.
- **Display modes:** 72, 80, 90, 96, 108, 120 and 144 Hz, at 4320x2160.
- **Base:** Chromium 159.0.8154.58 (`CHROMIUM_VERSION`), built for linux/arm64 with `args.gn`,
  run on X11 (gamescope's Xwayland) with ANGLE on Vulkan.

### Builds

"Build N" is the Nth test build of the series. The series in this repository is published; of
the builds, only build 16, as a Flatpak bundle attached to the repository's release (README,
"Prebuilt package"). Build 16 was compiled from the patches in this repository. Since then the
patches changed only in their descriptions and in two code comments of 0015. The launcher gained
only a message for `steamvr-default-refresh` inside the Flatpak (sections 6 and 12.3). The
documentation and the test tools changed too. The other builds named in these notes:

| Build | What it was |
|---|---|
| 1, 1b, 2, 4, 5 | early builds of the decode tiers ("Tier 1a" to "Tier 1g" in `patches/series`) and the WebXR tier ("Tier 2"); build 1b is build 1 plus 0025 |
| 7 | the series without 0032; the Turnip tiling and colour checks |
| 8 | 0010 without 0040; the first Flatpak bundle |
| 10i | build 8's patches plus the controller patches 0035-0037 |
| 10 | the complete series with 0032-0034, 0035-0037 and the first revision of 0040 (only the deferral and the STOP retry) |
| 10m | build 10 with the launcher option `webxr-msrtt=on` (section 5.6) |
| 11, 13 | first and second revisions of 0038; build 13 also carries the third revision of 0040 |
| 12 | the second revision of 0040 |
| 14 | the third revision of 0038 |
| 15 | 0038 as published |
| 16 | the release: every patch as published |

- **Plain build:** a build directory started with `tools/chromium-frame.sh`, without Flatpak.
- **Package:** the Flatpak made by `tools/packaging/build-flatpak.sh`.
  - *Installed:* installed as a per-user Flatpak and started with `flatpak run`, with Chromium's sandbox
    working through zypak.
  - *Installed apart:* installed into a separate, throwaway Flatpak user installation (same
    sandbox, nothing of the real installation touched).
  - *Uninstalled:* run from the build output with `flatpak build`. This needs `--no-sandbox`,
    because zypak's sandboxed zygote can only be started for an installed app.

### How things were measured

All test clips are synthetic, made with FFmpeg (`testsrc2` and drawn patterns). In clip names,
"4K" is `ctr_hevc_3840x1920_60` (HEVC, 60 fps, 8-bit) and "6K" is `ctr_hevc_5760x2880_60_10bit`
(HEVC Main 10, 60 fps).

- **`tools/test-selftest/selftest.py`:** the decode self-test. It plays each clip in a 2D page,
  checks that the picture is readable in canvas and WebGL, and records which decoder ran and the
  GPU process's sandbox state.
- **`tools/test-xr/run.py`:** WebXR video on a sphere in an `immersive-vr` session.
  - Variants: `tex` uploads the video with `texImage2D` on every XR frame; `rvfc` uploads only
    when `requestVideoFrameCallback` reports a new frame; `sub` uses `texStorage2D` and then
    `texSubImage2D`; `three` is three.js r187 (included in `tools/test-xr/page/vendor/`).
  - `--cc` is the colour check. Colour patches are read back from the WebGL texture, a 2D canvas
    and the page, and each readback gives one PASS or FAIL line.
  - `--svr-timing` reads SteamVR's per-frame compositor statistics
    (`IVRCompositor::GetFrameTimings`): app CPU and GPU time per frame, frames reprojected, and
    frames throttled to half rate.
  - `--sessions N` runs N sessions in one browser; `--msrtt on` turns on the launcher option of
    section 5.6; `--trace` records a Chromium trace. Turnip's own render-pass trace
    (`MESA_GPU_TRACES=print`) is summarised by `tools/test-xr/tools/trp.py`.
- **Terms used with run.py results:**
  - *XR fps:* frames per second the page rendered.
  - *Judder:* the share of video frames whose time on screen differs from the most common one.
    60 fps video gives about 0.5 at 90 Hz and close to 0 at 120 Hz.
  - *GPU ms per XR frame:* the GPU process's GPU busy time per second (from the DRM fdinfo of
    its render node) divided by the XR fps.
  - *App GPU ms:* SteamVR's own per-frame figure for the application.
- **`tools/test-decoder/`:** the quality-switch reproducer.
  - `repro.py` drives the rows of `repro.html`, synthetic MSE renditions and progressive clips
    from `make-media.sh`.
  - `count_events.py` counts the decoder's log events.
  - `drain_probe.py` replays the decoder's V4L2 ioctl sequence without a browser.
- **`tools/packaging/check-package.py`:** the installed package's sandbox, processes and core
  dumps.
- **`tools/test-launcher/test.sh`:** the launcher, run against stubs.

Some checks were made with harnesses that are not published: stub compiles of patched functions
against mock Chromium types, a 35-step seek and stress mode of an earlier version of the decode
self-test, and one-off probes. They are named as such where they appear.

## 2. Hardware decode on iris, including HEVC and 10-bit as P010 (0001-0003, 0006-0012, 0014-0016)

### 2.1 Problem as observed

Stock Chromium 159 on the Frame decodes H.264 in software and plays no HEVC. Its V4L2 stateful
decoder can be enabled, but on iris it fails before the first frame. What 159 does (read at the
tag):

- `V4L2StatefulVideoDecoder::Initialize()` sets the OUTPUT (bitstream) format with a 0x0 coded
  size and 2 or 4 MiB buffers. iris refuses the following `VIDIOC_REQBUFS`.
- `Decode()` has `NOTIMPLEMENTED()` for HEVC, while `GetSupportedV4L2DecoderConfigs()`
  advertises HEVC Main and Main 10 from the driver. HEVC is therefore accepted at initialisation
  and fails at the first frame. HEVC parsing and Annex B conversion are already there:
  `enable_hevc_parser_and_hw_decoder` defaults to true on Linux with proprietary codecs, and the
  pipeline converts H.264 and HEVC to Annex B for platform decoders.
- V4L2 decoding on Linux needs the `AcceleratedVideoDecoder` feature (off without VA-API) and
  Skia on Vulkan, or GL with `AcceleratedVideoDecodeLinuxGL`. With Skia on Vulkan the decoder's
  renderable formats are NV12 and P010, so no ImageProcessor stage is used. The launcher selects
  that configuration.
- `use_av1_hw_decoder=true` also compiles the stateless AV1 delegate. The bullseye arm64 sysroot
  has linux-libc-dev 6.1, and the stateless AV1 controls arrived in 6.5, so that build fails.

### 2.2 What each patch does, and how the cause was established

- **0001 (coded size and input buffers).** iris refuses `REQBUFS` after an `S_FMT` with a 0x0
  coded size (m), so the patch declares the coded size. Input buffers are 8 MiB above 4096x2160.
  An oversized frame fails the decode instead of hitting a CHECK. Origin: FramePlayer's patch
  0014 (first hunk); the same change exists in two other community builds.
- **0002 (empty CAPTURE buffers).** iris returns empty CAPTURE buffers, seen between AV1 frames
  (m). They are recycled instead of being treated as pictures.
- **0003 (HEVC).** HEVC goes through the stateful decoder, using the pipeline's existing Annex B
  conversion.
- **0006 (VP9 in software).** VP9 is not offered on iris. Closing a VP9 session in the middle of
  a decode crashed the firmware and took every decoder session down; once it came with kernel
  page-table corruption (m). libvpx keeps up with 4K60 VP9 in software.
- **0007 (AV1 build).** AV1 (`AV01`) is decoded by the stateful decoder. `args.gn` sets
  `use_v4l2_stateless_av1_decoder=false`, an argument that exists only with this patch. Without
  0007, `use_av1_hw_decoder = true` fails to compile.
- **0008 (decoder node under the GPU sandbox).** The GPU sandbox's broker grants read-write
  access to `/dev/video-dec0`, the decoder node SteamOS designates (a link to the iris device),
  and the device scan tries that node first.
- **0009 (profiles).** Only profiles that have a reverse mapping are offered.
- **0010 (session, seeks, drain and errors).** A state machine for iris:
  - polling;
  - picture tokens that map timestamps back to pictures and drop pictures from before a
    `Reset()`;
  - a kept session across seeks (the idea comes from FramePlayer's patch 0018, whose VP9 part is
    0006);
  - drain;
  - resolution change;
  - errors latched into an error state. A failed CAPTURE dequeue or CAPTURE setup ends in
    `MEDIA_ERR_DECODE` instead of a `play()` that never settles.
- **0011 (diagnostics).** One warning per distinct case when 0005's rule passes a multi-planar
  allocation on, and one naming the backing factory that took each kind of multi-planar shared
  image. These lines established which backing serves video frames (section 8).
- **0012 (pipeline fallback and reset).** `VideoDecoderPipeline` returns an error instead of
  dereferencing its null frame pool when a later format change would need an image processor
  (the Linux V4L2 path has no frame pool), and a resolution change deferred during a `Reset()` is
  applied when the reset completes.
- **0014 (10-bit as P010).**
  - iris enumerates NV12, Q08C, P010 and Q10C on CAPTURE; Q08C and Q10C are UBWC-compressed
    (m). The patch filters the candidates by bit depth: NV12 for 8-bit, P010 for 10-bit.
  - Before it, 10-bit streams came out as NV12 and the picture was garbage: mean luma error
    313 of 1023, 99.7% of samples off (m).
  - P010 layout as iris writes it: Y at offset 0 with size bytes-per-line x height, CbCr right
    after it.
  - A raw V4L2 probe (`tools/test-xr/tools/v4l2_p010_probe.py`) matched ffmpeg's decode bit
    for bit at 1920x1080 and at 5760x2880 (m). At 1920x1080: 3840 bytes per line, height 1088,
    CbCr at byte 4177920, sizeimage 6266880. Eight sizes from 720x480 to 8192x4096 report
    sizeimage = bytes per line x height x 1.5.
- **0015 (P010 import on X11 without GBM).**
  - Mesa's GBM reports no P010 support for any usage, while NV12 is supported (m, read-only
    query).
  - The patch imports P010 dma-bufs directly into Vulkan, after layout and size checks.
    Renderer-side handles are refused for P010, and the Vulkan usage is SAMPLED | TRANSFER_SRC
    only.
  - A LINEAR dma-buf import with COLOR_ATTACHMENT is refused for P010 by the Vulkan query
    (`tools/test-xr/tools/vk_p010_usage.py`); NV12 reports the same refusal and still gets 159's
    full usage set.
  - Without 0015 every P010 frame failed to import.
- **0016 (BT.2020 matrix).** The Vulkan YCbCr sampler uses the BT.2020 model for BT.2020
  non-constant-luminance video; 159 used BT.601 for everything that was not BT.709.
  - With BT.601, red 200,32,32 in the BT.2020 colour clip comes out about 155,56,41 in an
    ffmpeg model of the error.
  - With BT.2020 the model gives 159,60,40 117,192,66 51,38,190 211,201,71 126,194,220
    165,63,191 128,128,128 224,224,224 for the clip's eight patches. The measured WebGL values
    are equal to within 1 (m, build 7), which confirms the matrix, the range and the P010
    handling of 0014 and 0015.

### 2.3 Numbers

| What | Result | Build, tool |
|---|---|---|
| Decode self-test, 7 clips: H.264 1920x960 30, HEVC 1920x960 30, HEVC 3840x1920 60, HEVC 5760x2880 60 10-bit, AV1 3840x1920 60, HEVC 8192x4096 60, VP9 3840x1920 30 | 6 of 7. H.264, HEVC and AV1 on `V4L2VideoDecoder`, VP9 in software as intended, picture readable in canvas and WebGL. 8K fails (section 2.4). | 16 (also 7, with and without tiling), `selftest.py --preset frame` |
| 4K 60 fps video in a 2D page | 0 of 1,199 and 0 of 1,198 frames dropped | 7, run.py `flat` page |
| 35-step seek and stress test | 35/35 | 7 (stress harness not published) |
| Same stress test on comparators | desktop Chrome 158 on macOS 35/35; the community Chromium XR 157 build 24/35 (hangs on a seek after play at 3840x1920 and 5760x2880; its 10-bit pictures are NV12 garbage) | control runs |
| Colour check, 4K and 6K 10-bit clips, variants `tex`, `rvfc`, `sub`, `three`, readbacks WebGL, canvas and page | 24 PASS, 0 FAIL, maximum error 2 levels (tolerance 10); the same with and without tiling | 7, `run.py --cc` |
| Colour check | 12/12, maximum error 1 | 16, `run.py --cc` |
| Colour check on the installed package, default driver (4K and 6K 10-bit; WebGL, canvas, page) | 6/6, maximum error 2 | 16, `run.py --cc` |
| 6K 10-bit decoding during WebXR | 59.3-60.0 distinct video frames per second in every variant; frame handling in the GPU process about 0.07 ms per frame | 2, run.py `--trace` |

The BT.2020 colour clip is not one of the 24 checks; section 4.4 explains its values.

### 2.4 Open and residual

- **8K (8192x4096) does not start.**
  - The decoder is selected, then the firmware reports session errors 0x1000006 and 0x4000004
    and CAPTURE `VIDIOC_STREAMON` fails with ENOMEM (m).
  - The same stream fails in `tools/test-xr/tools/v4l2_p010_probe.py` without a browser, so the
    cause is below Chromium.
  - Steam's own web helper held four idle decoder sessions at the time. 8K decoded once while
    two were held and failed after the other two appeared: a correlation, not established.
  - With 0010 the failure ends in `MEDIA_ERR_DECODE`; there is no software HEVC decoder to fall
    back to.
- **The last frame after a seek to the very end can be late.**
  - Measured with the stress mode's `seek_to_duration_playing` step on an H.264 clip (m): V4L2
    builds failed 14 times in 180 runs, the community Chromium XR 157 build 5 in 60, the Flathub
    Chromium 158 app (software decode) 0 in 60; V4L2 against software, Fisher p ≈ 0.02.
  - In every failure the right frame appeared later: `ended` fired 165-168 ms after the seek,
    the previous frame was on screen 150 ms after that, and the last frame 150 ms later still.
  - Cause, by reading 159 (consistent with every measurement; the renderer logs only at debug
    level):
    - On this path `VideoDecoderPipeline` has no frame pool, so `CanReadWithoutStalling()` is
      always false.
    - `VideoRendererImpl` then completes the seek with one frame. The last frame is not a "best
      first frame", so its paint is posted 250 ms later.
    - If the decoder's end of stream arrives after the playback sink has started, `ended` fires
      before that paint. This race happens in about 1 run in 13.
  - Not fixed. The fix would be an accurate `CanReadWithoutStalling()` for the stateful decoder,
    which changes the renderer's buffering for all V4L2 playback. A wrong answer stalls playback,
    because there are only `num_codec_reference_frames + 2` CAPTURE buffers.
  - Effect: after a seek to the very end, the previous frame stays up to about 0.3 s.
- **A 10-bit to 8-bit change in mid-stream** is untested.
- **HDR:** PQ and HLG tone mapping is untested (no HDR clip, SDR display). 0016 covers the
  matrix only.
- **0005's diagnosis** is by reading: the allocating caller was not identified (section 4.1).

### 2.5 The 0010 state machine

This is the table that the 0010 header and its code comments refer to. It describes the code;
0040 (section 3) changes, on iris only, what happens around a re-`Initialize()` and an end of
stream whose STOP the driver refuses.

- **One dispatch.** The poll thread only polls. On the decoder sequence, `OnDeviceReady()`
  dequeues events first (until `ENOENT`), then CAPTURE buffers, then services the queues (drain
  completion, source-change notice, CAPTURE and OUTPUT enqueue), then re-arms one poll. Mask:
  `POLLPRI` always, `POLLIN` while CAPTURE runs, `POLLOUT` while OUTPUT has buffers in the driver,
  nothing while stopped at a resolution change's LAST buffer. A wake with only `POLLERR` or
  `POLLHUP` re-polls after 10 ms, doubling to 1 s, unless work was queued.
- **Timestamps.** Other drivers: upstream (driver timestamp = presentation time). iris: tokens.
  A token is the presentation time in microseconds plus an offset within a segment. A new
  segment starts 1 s above the highest token at session start, after a kept `Reset()`, for a
  time below the segment's floor, for an infinite time, and on overflow. Tokens are never reused
  on a session. A picture whose token is unknown comes from before a `Reset()` and is dropped.
  Equal presentation times share a token. The table holds at most 4096 entries; a completed drain
  and a kept `Reset()` clear it.
- **Drain.** A STOP is sent only with CAPTURE streaming and no resolution change pending. No
  bitstream is queued while a drain runs. An end of stream with nothing queued since
  `Initialize()`, the last STOP or a `Reset()` completes at once.
- **Resolution change.** The client is told at once before the first CAPTURE setup, otherwise
  after the change's LAST buffer (2 s fallback timer). A LAST buffer belongs to the change
  whenever a change is pending.
- **Errors.** Every failed dequeue, enqueue, STOP, START, event dequeue or CAPTURE setup, a null
  frame, an empty or out-of-bounds visible rectangle (was a `CHECK`) and a null wrapping frame
  (was a null dereference) latch an error status. Both weak-pointer factories are invalidated,
  and every queued decode callback and the flush callback complete once, in order, with that
  status.

States, and what each event does in them ("queue" = the pending decode requests; every row
re-arms the poll unless stated):

| State | Decode | End of stream | Reset | Source-change event | LAST buffer | Error |
|---|---|---|---|---|---|---|
| **Uninit** (no OUTPUT queue) | lazy `Initialize()`, then as AwaitFmt; failure: callback with error | same | teardown | - | - | - |
| **AwaitFmt** (OUTPUT on, no CAPTURE) | queued; callback kOk once given to the driver | nothing queued since init, drain or reset: kOk at once; else waits | iris: keep the session, abort the queue and the flush callback, new token segment; other drivers: teardown | recorded; client told at once | - | latch; fail the queue and the flush |
| **Running** (CAPTURE on) | as AwaitFmt; pictures out, tokens looked up on iris | at queue head: STOP, its callback becomes the flush callback; to Draining | as AwaitFmt | to ChangePending; 2 s fallback timer | unexpected: START, continue (logged) | same |
| **Draining** (STOP sent) | held | held | iris: flush callback aborted, the drain stays; other drivers: teardown | to ChangePending, drain kept | to DrainLast | same |
| **DrainLast** (drain's LAST seen) | held | held | as Draining | that LAST was the change's: to Stopped, drain kept | - | same |
| **ChangePending** (event seen, CAPTURE on) | queued | waits | as before; the client is not told yet | same change | to Stopped; client told | same |
| **Stopped** (change's LAST seen) | queued | waits | as before; if the client was told, it is asked again after the reset | ignored | - | same |
| **Error** | callback with error | callback with error | teardown, clears the error | not polled | - | latched once; later reasons only logged |

Other transitions:

- DrainLast, once every OUTPUT buffer is back: START, flush callback kOk, token table cleared,
  back to Running; held bitstream and a held end of stream go on. A failed START is an error.
- Stopped, when the pipeline applies the new resolution: a new CAPTURE queue (its STREAMOFF
  aborts a running drain), then the STOP is sent again if a drain was running (`EBUSY` means
  the driver kept it); Running or Draining. A failed setup is an error.
- Re-`Initialize()` from any initialised state: both queues off, CAPTURE dropped, stale events
  discarded; AwaitFmt. On iris the old session cannot decode a new stream after that, which is
  what 0040 fixes.
- Destroy, in any state: wake the poll, close the file descriptors on the poll thread.
- A teardown `Reset()` keeps upstream behaviour for every driver; the iris kept `Reset()` is
  skipped in the error state.
- Gap left, as upstream: an end of stream after bitstream that never yields a source change (no
  decodable header) waits, because no STOP is possible before CAPTURE exists.
- In a debug build, the re-ask after a kept `Reset()` could hit
  `DCHECK(!need_apply_new_resolution)` in `VideoDecoderPipeline::PrepareChangeResolution()` in
  one ordering (i). Release builds are unaffected.

## 3. Quality switches: the re-initialize failure on iris (0040)

### 3.1 Problem as observed

On build 8, 8-bit video could stop with a decode error. The log showed (m):

- `v4l2_queue.cc: Failed to issue command 1 (STOP): Device or resource busy (16)`;
- `Failed to start a drain (V4L2_DEC_CMD_STOP)`;
- then `DecoderStatus` 103 (kPlatformDecodeFailure), 108 (kDecoderStreamInErrorState) and
  `PIPELINE_ERROR_DECODE`.

No iris kernel message appeared. Section 3.2 reproduces the failure under control.

### 3.2 Cause and how it was established

- At every decoder config change, such as an MSE rendition switch, `DecoderStream` flushes the
  decoder (end of stream: STOP, LAST, START all succeed) and then calls `Initialize()` again on
  the same decoder.
- Upstream's re-Initialize() (kept by 0010) streams both queues off, frees CAPTURE, sets OUTPUT
  up again and waits for the new stream's source change.
- On iris that source change arrives and CAPTURE is set up, but no picture is decoded. The new
  stream's first STOP is then refused with EBUSY. H.264 fails with the errors above; HEVC stalls
  at the switch (readyState 2, no error).
- `tools/test-decoder/drain_probe.py` replays the ioctl sequence without a browser (m). In
  every scenario, stream A first ran STOP, LAST and START:

| Scenario | H.264 stream B | HEVC stream B |
|---|---|---|
| `reinit`: both queues off, both freed, OUTPUT set up again (= upstream re-Initialize) | source change, CAPTURE set up, 0 pictures, stall | same |
| `nostart`: as `reinit` without START | 0 pictures, no source change | same |
| `interrupt`: STOP, then `reinit` before the LAST (a seek during the flush) | 0 pictures | same |
| `restart`: only OUTPUT off and on, CAPTURE kept | 120 pictures, but no source change for the smaller stream (decoded into the 1280x736 buffers) | same |
| `close`: session closed, new file descriptor | 120 pictures, STOP/LAST/START ok | 120 of 122 units, ok |
| `close`, 20 switches back to back | 19 of 19 later switches ok | 19 of 19 |

- No iris kernel message appeared during any probe run.
- Why a kept session stays silent is not visible in the upstream iris driver source, whose state
  rules would allow the STOP. The firmware's state after both queues are streamed off is the
  likely place (i).
- A seek is not needed: the failure shows on a plain rendition change (row `mse_switch_play`).
- Every failing reproducer row changes the decoder config through MSE. In-band resolution
  changes (a V4L2 source change on the same stream) pass.

### 3.3 What the patch does

- On iris, re-Initialize() of an initialised decoder closes the session and opens a new one.
  Other drivers keep the upstream path.
- The session is not closed while iris still decodes old bitstream:
  - a running drain (a seek interrupted the flush) is waited for;
  - bitstream that a `Reset()` left undrained is first drained through an internal end of stream,
    with no client callback.
- The new session opens after STOP, LAST, the return of every OUTPUT buffer and START. If that
  cannot be confirmed within 1 s (an error, a refused STOP, no LAST), it opens anyway.
- The old session's descriptors are closed on its own poll thread, after a `poll()` that may
  still use them has returned. The new session then opens on the decoder sequence.
- iris only: an end of stream whose STOP is refused with EBUSY stays queued. The STOP is sent
  again at most every 20 ms and fails after 1 s.
- The patch header lists what is not handled. The ImageProcessor case is not reachable here:
  901 iris sessions logged with pipeline logging on were 900 NV12 (up to 8192x4096) and 1 P010
  (5760x2880), none with "Initializing ImageProcessor".
- Cost (i, from the probe): about 15 ms from stream-off to freed queues, then 5-8 ms from the new
  file descriptor to the new stream's CAPTURE setup, per config change.

### 3.4 Numbers before and after

Reproducer rows (`tools/test-decoder/repro.py`), iterations per row and codec. Before the fix:
build 8 (0010 without 0040) and build 10 (0040's first revision, which only deferred and retried
the STOP).

| Row | Build 8 H.264 | Build 8 HEVC | Build 10 H.264 | Build 10 HEVC |
|---|---|---|---|---|
| `mse_switch_play` (rendition change, no seek) | error 3/3 | stall 3/3 | error 3/3 | stall 3/3 |
| `mse_switch_seek` | error 12, no seek 4, ok 2 of 18 | stall 16, no seek 2 of 18 | ok 3/3 | stall 3/3 |
| `mse_switch_pause_seek` | error 5, no seek 4, ok 6 of 15 | stall 11, no seek 4 of 15 | error 5/5 | stall 5/5 |
| `mse_alternate_rapid_seeks` | stall 5/5 | stall 5/5 | error 3, stall 1, ok 1 of 5 | stall 5/5 |
| `mse_seek_no_switch`, `mse_eos_seek_end`, `prog_seek_end`, `drc_seek`, `drc_at_end`, `src_swap`, `two_players` | ok 5/5 each | ok 5/5 each | ok 5/5 each | ok 5/5 each |

"No seek" means a seek that did not complete within 5 s. Build 10's "ok" for `mse_switch_seek`
H.264 still logged refused STOPs: the seek after the error reached the teardown `Reset()`, that
is, a new session (i).

After the fix:

- **Build 12 (second revision), 3 iterations per row and codec (m):** every row passed for H.264
  and HEVC. "New iris session" was logged 350 times and the drain wait 50 times; the 1 s fallback
  never ran. `drain_probe.py`, without a browser: `close` decoded stream B in 4 of 4 later
  cycles, and `reinit` still gave 0 pictures.
- **Build 13 (third revision) (m):** every row passed, including `mse_seek_across_switch`.
  - 397 new sessions and 126 drain waits, each ended by a completed drain. From the wait to the
    new session: 0.5-9.7 ms, median 1.8 ms.
  - Of the waits, 72 were internal drains and 54 waits for a running drain.
  - `mse_seek_across_switch` reached the internal-drain state 6 times in 6 per codec.
- **Build 16 (as published), 3 iterations of each of the 13 rows for H.264 and HEVC: 78 of 78
  pass (m).**
  - The 13 rows: `mse_switch_seek`, `mse_seek_no_switch`, `mse_switch_play`,
    `mse_switch_pause_seek`, `mse_seek_at_switch`, `mse_seek_across_switch`,
    `mse_alternate_rapid_seeks`, `mse_eos_seek_end`, `prog_seek_end`, `drc_seek`, `drc_at_end`,
    `src_swap`, `two_players`.
  - 318 new iris sessions and 118 drain waits (64 internal drains, 54 for a running drain), each
    ended by a completed drain, in 0.5-9.4 ms (median 1.8 ms).
  - No 1 s fallback, no refused STOP, no "Failed to start a drain", no `PIPELINE_ERROR`, no iris
    kernel message (`count_events.py`).
  - No picture was delivered between a wait and its new session. The 967 pictures dropped in
    those windows were from before a seek's `Reset()`, as on build 13.
- **Long plays on build 16, 600 s each, all on `V4L2VideoDecoder` (m):**
  - `long_mse_switch` H.264, a rendition change every 10 s: 59 changes, 59 new sessions, 18,000
    frames, 0 dropped;
  - `long_mse_switch` HEVC: 59 changes, 59 new sessions, 0 dropped, 17,430 pictures from 18,000
    inputs (section 3.5);
  - `long_prog_4k` (3840x2160 HEVC): 18,000 frames, 0 dropped.
  - The GPU process, sampled every 10 s from 60 s on (`repro.py --sample-gpu 10`): 1 video device
    descriptor, 8 eventfds, 15-25 dma-buf descriptors, 184-196 descriptors in total, 26-27
    threads (4 pool threads). Nothing grew.
  - To repeat: `LONG=1 tools/test-decoder/make-media.sh tools/test-decoder/media` makes the 4K
    file; then `repro.py --rows long_prog_4k --codecs hevc --iters 1 --sample-gpu 10` (and the
    same with `long_mse_switch`).

### 3.5 HEVC picture counts (not a decoder fault)

- The HEVC renditions from `make-media.sh` (libx265, open GOP, two B-frames) have, in every 1 s
  segment, two inputs with the CRA picture's timestamp (m, ffprobe).
- 0010's token scheme keeps one of each pair and logs the other as "Dropping a picture from
  before a Reset()": 480 in the 600 s HEVC play, none for H.264.
- In 45 of the 60 HEVC sessions two more pictures are not output. These are likely the leading
  pictures of the CRA that a new session starts at; this was not checked picture by picture.
- Neither involves 0040: the same drops per row appear on builds 8 and 10.

### 3.6 Open

- Never exercised on the device: the 1 s fallback, the EBUSY deadline and the shutdown paths. No
  run needed them.
- 10-bit content through a quality switch: the reproducer's clips are 8-bit.
- Real streaming sites, and a quality switch inside a WebXR session. All rows ran in 2D pages
  with synthetic clips.

## 4. Video into WebGL and WebXR (0004, 0005, 0021, 0030, 0031)

### 4.1 Hardware frames in WebGL and canvas (0004, 0005)

- **0004.** On Linux, `texImage2D` of a multi-planar (NV12 or P010) hardware frame takes upstream's
  intermediate path:
  - the frame is converted on the GPU into an RGBA shared image, cached per player;
  - that image is copied into the page's texture.
  Before the patch the upload failed with "invalid mailbox name" and the texture stayed black.
  Cost: one GPU YUV-to-RGBA conversion per new frame (with 0030), and one copy per upload. WebGL
  gets 10-bit video at 8 bits per channel, because the intermediate is 8-bit.
- **0005.** A community Chromium 158 build logged "gbm_support_x11.cc: Can't create buffer --
  unsupported config: usage=GPU_READ, format=(Y_UV…)"; 157 never showed it.
  `OzoneImageBackingFactory::IsSupported` now refuses allocations that GBM cannot make, so they
  go to another backing (ExternalVkImage). The allocating caller was not identified; the
  diagnosis is by reading.

### 4.2 Uploads that stay on the GPU (0021, 0030, 0031)

- **Problem (m).** On the community Chromium XR 157 build, a 3840x1920 60 fps HEVC clip uploaded
  with `texSubImage2D` showed 10.8 distinct frames per second, against 59.1 with `texImage2D`. On
  Linux, 159 reads `texSubImage2D(video)` back to the CPU on every call. That exclusion is a
  performance note for shared-memory frames (Chromium issue 1181562), not validation; every other
  platform takes the GPU path for this call.
- **0021.** `texSubImage2D(video)` of a GPU-resident frame takes the GPU path, as `texImage2D`
  does, when the call's format and type are known to match the destination level. Shared-memory
  frames keep the CPU path.
  - Blink does not track level formats, so `WebGLTexture` now records one per 2D and cube-face
    level. The record is written only after the GL call that defines the level was issued.
  - For `texStorage2D`, a call whose arguments ES 3.0 always rejects (levels, width or height
    below 1, a size above the target's maximum, a non-square cube face, too many levels) changes
    nothing: the existing record stays and later definitions are recorded as usual. After that
    check, the levels are recorded when the format is RGBA8, SRGB8_ALPHA8, RGB8 or SRGB8 and no
    pixel-local-storage pass was ever begun on the context. Any other `texStorage2D` marks the
    texture uncertain, and the ordinary path is used for it from then on.
  - Without a record, the ordinary validated upload runs.
  - Documented residual: a definition that Blink issued but that fails inside ANGLE (out of
    memory, or an ANGLE-only check) leaves a record. A later `texSubImage2D(video)` can then
    copy into the old level where the ordinary path would raise `INVALID_OPERATION`. That copy is
    what upstream does on Windows, macOS, ChromeOS and Android with no record at all, and ANGLE
    still validates the destination level and rectangle. The two known sequences (WebGL 2):
    1. `texImage2D(TEXTURE_2D, 0, RGB8, w, h, 0, RGB, UNSIGNED_BYTE, null)`; bind a
       `PIXEL_UNPACK_BUFFER` smaller than w x h x 4; `texImage2D(TEXTURE_2D, 0, RGBA8, w, h, 0,
       RGBA, UNSIGNED_BYTE, 0)`. Blink's offset check passes and the record says RGBA8, but ANGLE
       rejects the call for the buffer size and the level stays RGB8. Unbind the buffer;
       `texSubImage2D(TEXTURE_2D, 0, 0, 0, RGBA, UNSIGNED_BYTE, video)` is then a GPU copy into
       the RGB8 level with `NO_ERROR`. The same holds for a `texImage2D` without a buffer whose
       internalformat, format and type combination ANGLE rejects although Blink accepted each
       value.
    2. A mutable texture whose `texStorage2D` passes every check Blink and 0021 make, but exceeds
       the implementation's texture byte limit: 0021 records it as immutable RGBA8, ANGLE leaves
       it mutable. A later successful `texImage2D(RGB8, RGB, UNSIGNED_BYTE)` is not recorded
       (immutable records never change), and `texSubImage2D(RGBA, UNSIGNED_BYTE, video)` is a
       GPU copy into the RGB8 level with `NO_ERROR`. The variant where ANGLE refuses the
       `texStorage2D` because a pixel-local-storage pass is active is closed by the rule above.
- **0030 (an upstream cache bug).** `VideoFrameSharedImageCache::GetOrCreateSharedImage` never
  recorded the frame it converted after the first one. Every `texImage2D(video)` therefore
  converted the frame again, even when the same frame was uploaded on several XR frames.
  - The cache now records a frame id once its caller confirms that the conversion was submitted.
  - What still happens: if the GPU process rejects a confirmed write, uploads of the same frame
    reuse the old contents until the next video frame, the cache's expiry, or a context change.
    Each repeated hit re-arms the expiry timer, so while the same frame keeps being uploaded the
    expiry does not end it. The renderer is never told about such failures.
  - For opaque NV12 and P010 frames, the copy into the page's texture does no alpha operation. The
    output is bit-identical (alpha is 255 in every pixel), and no speed change is expected on the
    Frame.
- **0031.** `texSubImage2D(video)` of a GPU-resident frame into an 8-bit RGBA or RGB level copies
  from the player's cached RGBA intermediate at the offset. Before, it created a new shared image
  per call: the trace showed 58.5 creations per second at 4K, at a median 2.2 ms on the GPU main
  thread, and a median 6.3 ms at 6K (m, build 2).
  - The copy runs under the same state protection as the path it replaces: pixel-local-storage
    interrupt, texture binding restore and unpack-state reset.
  - It requires a top-left source origin.
  - It is taken only when the old path's colour step is provably the identity (section 4.3).

Measured before and after (run.py; build 2 is before 0030 and 0031):

| Row | Build 2 | Later build |
|---|---|---|
| 6K 10-bit `sub`, 90 Hz | 44.7 fps; 45.0 / 45.0 in a second batch, every frame throttled to half rate | 89.93 fps, judder 0.50 (build 10 uninstalled package, system driver); 89.91 (plain build 10i) |
| 6K 10-bit `sub`, 120 Hz | 59.9 fps | 119.92 (build 10 uninstalled, system driver); 117.93 (build 10 installed apart); 110.20 (plain build 10i) |
| 6K 10-bit `tex`, 120 Hz | 91.2 fps | 108.5 and 114.1 (build 7, default tiling); 114.9 and 113.5 with `tune_small` (section 5.3) |

The later builds differ in more than these patches (tiling, driver), so the second column is not
an A/B of 0030 and 0031 alone.

### 4.3 Colour: the upstream behaviour for BT.2020 and HDR in WebGL

- The `texImage2D` copy path (0004's route, upstream code) ignores `UNPACK_COLORSPACE_CONVERSION_WEBGL`
  on every platform. A BT.2020, PQ or HLG frame therefore uploads its own R'G'B' code values. The
  old `texSubImage2D` snapshot path converts to sRGB primaries (no tone mapping) when the
  conversion is left at its default.
- 0031 keeps the snapshot path wherever the two would differ. It takes the fast path only when
  the conversion is `NONE`, or when the frame's colour space equals sRGB (BT.709, BT.601 and
  untagged frames do).
- three.js sets `NONE`, so its uploads are fast for every clip. With the default conversion,
  only BT.2020, PQ and HLG frames lose the fast path; among the test clips, that is the BT.2020
  colour clip alone.
- Measured on builds 7 and 8 (m, the BT.2020 clip, centres of the patches):
  - `tex` (default conversion and `NONE`) and `sub` with `NONE`: raw values on both builds;
  - `sub` with the default conversion: raw on build 7, converted on build 8 (equal to the 2D
    canvas);
  - the 2D canvas: converted on both.
- Making `tex` convert too would send such frames down the snapshot path on `texImage2D` as well,
  with a shared image created per call. Not done.

### 4.4 The BT.2020 colour clip and the conformance fixture (not browser defects)

- **BT.2020 colour clip** (`cc_hevc_1920x1080_30_10bit_bt2020.mp4`).
  - The page and the canvas differed from the expected values by up to 32 levels, in the low
    channels of saturated colours (m, build 7).
  - The generator converted BT.709 to BT.2020 by linearising with the inverse BT.709 OETF.
    Chromium linearises BT.709 and BT.2020 with the sRGB curve on purpose (`ui/gfx/color_space.cc`:
    "more closely match other media players").
  - Chromium's model applied to the decoded values gives 195,22,30 0,199,9 13,31,199 222,200,6
    0,199,224 196,17,199 128,128,128 224,224,223. That is the measured canvas to within 1.
  - Decoding is correct (section 2.2, 0016). The generator in this repository
    (`tools/test-xr/tools/make-cc-clips.sh`) now uses the sRGB curve (`itrc=srgb:trc=srgb`), for
    which Chromium's model returns the targets within 2 (computed, not measured).
- **WebGL conformance video pages with hardware decode.**
  - Uploads with a source sub-rectangle read black: 2,560 failing checks, all reading 0,0,0 (m,
    build 7).
  - Cause: the widened test fixture. The original `red-green.mp4` (80x128) has an 8-pixel black
    border on each side. The hardware variant, widened 16x to 1280x128, has a 128-pixel border,
    and the pages' sub-rectangle x coordinates (20-60) all fall inside it.
  - The same black appears on builds 7 and 8, on the community Chromium XR 157 build and with
    software decode.
  - A corrected fixture keeps the original columns at the left. With it,
    `conformance2/textures/video/tex-2d-rgba8-rgba-unsigned_byte.html` and
    `tex-3d-rgba8-rgba-unsigned_byte.html` pass 146/0 on build 7 with hardware decode (before:
    114/32 and 98/48).
  - The sub-rectangle path is upstream's CPU readback; no patch here changes it.

### 4.5 Not done

- **Skipping the copy into the page's texture when the same frame is uploaded again.** A `tex`
  page re-copies an unchanged 60 fps frame on most XR frames. Skipping that is only correct if
  nothing else wrote the texture in between, and WebGL has no single write hook. Pages can avoid
  the redundant copy with `requestVideoFrameCallback`, as three.js does.
- **Zero-copy NV12 into WebGL** (removing 0004's RGBA copy): not attempted.

## 5. WebXR rendering and timing (0020, 0022-0026, 0028, 0032, 0033)

### 5.1 The presentation path on Linux

The launcher disables the three multisampled-render-to-texture GL extensions unless
`webxr-msrtt=on` (section 5.6). Blink therefore allocates a 2x multisampled colour and depth
buffer and resolves it explicitly into the shared image of the OpenXR binding. That binding then
copies the image into the runtime's swapchain image with Vulkan.

- **0020 (antialiased `{alpha:false}` layers).** ANGLE's blit accepts RGB8 into RGBX8 but not into
  BGRA8, which is the runtime image's format. Without the patch the resolve failed: 512
  "glBlitFramebuffer: Attempt to blit from a multisampled framebuffer" lines in one run, and none
  with alpha on or antialiasing off (m, community 157 build).
  - The resolve now goes to the RGBX8 back buffer, which is copied into the shared image; the
    copy writes alpha 1.
  - Matching formats keep the upstream path. Cost: one full-size copy per frame, only for
    `alpha:false` with antialiasing; not measured.
- **0022 (page framebuffer size).** Pages with `framebufferScaleFactor` other than 1 were black:
  Blink sizes depth and multisample buffers by the transfer size, so a swapchain-sized shared image
  made the framebuffer incomplete.
  - The intermediate images are now made at the transfer size and scaled onto the swapchain image
    with `vkCmdBlitImage`.
  - The blit runs only if the source format has BLIT_SRC and the swapchain format has BLIT_DST;
    the filter is LINEAR only if the source supports it. On the Frame, B8G8R8A8 and R8G8B8A8
    (SRGB and UNORM) have all of these, in linear, optimal and both DRM modifiers (m, read-only
    Vulkan query).
  - Swapchains get `XR_SWAPCHAIN_USAGE_TRANSFER_DST_BIT` on Linux; SteamVR accepts it.
  - WebXR Layers layers with texture arrays or stereo layout are declined on Linux, because only
    slice 0 would be transferred. WebXR Layers is off in the launcher anyway.
  - Origin: FramePlayer's patch 0009, rewritten for 159's binding.
- **0023 (antialiasing honoured).** 159 requires `maxSwapchainSampleCount > 1`, and SteamVR
  reports 1. On Linux the page never renders into the swapchain (Blink resolves first), so
  antialiasing is allowed. Origin: FramePlayer's patch 0010.
- **0024 (2x instead of 4x MSAA on Linux arm64,** as on Android). Adreno 750 is fill-rate bound.
  On the community 157 build, which has the same change, the 4K page draw cost 2.95 ms of GPU per
  frame with 2x and 2.80 ms without antialiasing (m); 4x was not measured. Origin: FramePlayer's
  patch 0013.
- **0026 (queue-family handoff).** The intermediate images cross from the GPU process's ANGLE to
  the XR process's Vulkan device.
  - Every copy now acquires the image from the foreign queue family (`VK_EXT_queue_family_foreign`,
    which Turnip offers) and releases it afterwards. New linear images are released to the
    external side once before first use.
  - The CPU wait in 159 only orders the copy in time; without the acquire, the other side's writes
    are not made available to this device. Correct pictures without it were Turnip behaviour, not
    an API guarantee.
- **0025 (no CPU wait per frame).** 159 waits twice per frame on the CPU, so frame time = page CPU
  time + GPU time.
  - The copy now waits on the GPU, on a semaphore imported per copy from the page's sync file.
  - Each intermediate image owns its command buffer, fence and semaphore, and is waited for before
    reuse, before destruction and before its swapchain is destroyed. A copy still writing into a
    destroyed swapchain image had faulted the GPU and lost every GL context.
  - Device loss ends the session.
  - Origin: FramePlayer's patch 0011, rewritten so that every layer's copy waits for the page.
  - Enabled after an A/B on the headset: build 1 without and build 1b with 0025, two runs each,
    interleaved (m).
    - SteamVR's app CPU time per frame: 8.8-19.7 ms without, 2.9-10.3 ms with.
    - 4K `sub` with `alpha=0&aa=1`: 86.0 to 89.4 XR fps, reprojections 361 to 45.
    - 6K `sub`: about 45 fps in both (GPU bound, 12 ms of GPU per frame). `tex`: 90 fps in both.
    - No Vulkan, OpenXR or GL errors; colour checks 18/18 in both.
- **0028 (refresh-rate logging).** Section 6.
- **0033 (free the drawing buffer's GL objects on teardown).** Upstream's own comment says these
  resources leak.
  - Each `XRWebGLLayer` replaced on a live context kept its 2x colour and depth renderbuffers
    until the context went away. Measured before the patch: DRM residency grew about 115 MiB per
    replaced layer (the back buffer included), never freed (m, build 7, a test page that replaces
    its layer every second).
  - The patch deletes the renderbuffers and the resolve framebuffer, ends a still-open shared
    image access, and flushes. It applies on all platforms.
  - After it, a later measurement still showed 22.89 MiB retained per replaced layer, with MSRTT
    on and off. The teardown runs, so the loss is after it; the cause is unresolved.
  - Documented residual: the layer's opaque framebuffer object is not deleted, because its id may
    already belong to a page framebuffer.

### 5.2 Why 6K 10-bit did not hold 120 Hz (build 2)

Measured at 120 Hz with SteamVR's frame timing and a Chromium trace (m, build 2):

| Clip, variant | XR fps | Judder | GPU ms per XR frame | Frames throttled to half rate |
|---|---|---|---|---|
| 4K `tex` | 119.9 | 0.05 | 4.0 | 0 of 1539 |
| 6K 10-bit `tex` | 91.2 | 0.47 | 5.8 | 393 of 1194 |
| 6K 10-bit `tex`, no antialiasing | 115.3 | 0.12 | 5.3 | 48 of 1494 |
| 6K 10-bit `rvfc` | 118.4 | 0.07 | 4.6 | 24 of 1518 |
| 6K 10-bit `sub` | 59.9 | 0.02 | 9.4 | 835 of 835 |
| 4K `three` | 95.8 | 0.41 | 5.9 | 324 of 1273 |

- The limit is GPU time per XR frame, not the CPU. In the 6K trace the GPU process main thread was
  busy 16.5% and the XR render loop waited in `xrWaitFrame`. The GPU clock was at its maximum,
  903 MHz, in 98-99% of every window.
- The largest part was re-copying an unchanged video frame on every XR frame: about 2-2.5 ms per
  copy at 6K, estimated from the `tex`/`rvfc` difference.
- When frames come late, SteamVR throttles the app to half rate and turns motion smoothing on,
  which costs its compositor more GPU time (200 against 121 ms per second).
- At 6K, `sub` created a new shared image on every call (0031 removes that). `three` missed 120 Hz
  for a different reason: section 5.3.

### 5.3 Depth, MSAA and the tiler: Turnip's autotuner (builds 5 and 7)

- **Cause.** Turnip renders a render pass with fewer than 5 draws in system memory instead of
  tiles ("Too few draws to tune"), before any bandwidth estimate. This is `tu_autotune.cc`, read
  in the Mesa source at the commit named in CREDITS.md, and confirmed by the driver's own trace on
  the device (m).
  - A video sphere is two draws per frame, one per eye, and so is three.js's.
  - In system memory, the 2x D24S8 depth buffer (3456x1728, about 48 MB) is cleared, tested and
    written in DRAM on every frame.
  - three.js draws with depth test and depth write by default, and so do A-Frame and Babylon.js
    (read in their npm packages, not run).
- **The threshold, measured** (4K, 120 Hz, extra empty draws added by the page, build 7):

| Page | Draws in the XR pass | Mode | fps | GPU ms per frame |
|---|---|---|---|---|
| raw `rvfc` | 2 | memory | 92 / 96 | 5.9-6.0 |
| raw `rvfc` | 4 | memory | 97 / 96 | 5.7-5.9 |
| raw `rvfc` | 5 | tiled | 120 / 120 | 3.3-3.4 |
| three.js | 2 | memory | 89 / 104 | 5.7-5.8 |
| three.js | 6, 12 or 42 | tiled | 120 | 3.7-3.9 |

- **The knob.** `TU_AUTOTUNE_FLAGS=tune_small` lets the autotuner decide small passes too. The
  device's Turnip knows the flag; the driver logs `Mod Flags: 0x4 (TUNE_SMALL)`.
  - The launcher's `turnip-tiled-xr=auto` (the default) exports it when the Turnip library
    contains the string.
  - Default against `tune_small` (fps / GPU ms per frame, two runs each, build 7):

| Row | Default | `tune_small` | Everything tiled (`TU_DEBUG=gmem`) |
|---|---|---|---|
| 4K `three`, 120 Hz | 101.7/5.65, 95.7/5.91 | 119.8/3.79, 119.8/3.93 | 119.8/4.58, 119.7/4.65 |
| 4K `tex`, 120 Hz | 119.8/3.71, 117.9/3.83 | 119.8/3.54, 119.8/3.71 | 119.8/4.47, 117.9/4.45 |
| 4K `rvfc`, 120 Hz | 119.9/3.54, 118.0/3.66 | 119.8/3.38, 119.8/3.50 | 118.0/4.17, 117.8/4.16 |
| 4K `three`, 90 Hz | 89.9/5.53, 89.8/5.80 | 89.8/3.97, 89.8/4.12 | 89.8/4.84, 89.9/4.87 |
| 4K `tex`, 90 Hz | 89.8/3.82, 89.9/3.87 | 89.9/3.71, 89.9/3.74 | 89.9/4.49, 89.9/4.58 |
| 4K `rvfc`, 90 Hz | 89.7/3.65, 89.9/3.72 | 89.8/3.54, 89.7/3.61 | 89.9/4.31, 89.8/4.35 |
| 6K 10-bit `three`, 120 Hz | 58.6/8.56, 58.5/8.51 (SteamVR dropped the display to 60.5 Hz) | 111.8/5.17, 110.9/5.27 | 87.2/6.45, 72.5/7.11 (78 Hz) |
| 6K 10-bit `tex`, 120 Hz | 108.5/5.40, 114.1/5.33 | 114.9/5.16, 113.5/5.24 | 82.2/6.64, 77.1/6.82 (80 Hz) |
| 6K 10-bit `three`, 90 Hz | 87.9/7.50, 87.9/7.55 | 89.9/5.66, 89.9/5.67 | 89.9/6.52, 89.9/6.69 |
| 6K 10-bit `tex`, 90 Hz | 89.8/5.58, 89.9/5.63 | 89.9/5.47, 89.9/5.60 | 89.9/6.57, 89.8/6.55 |

  - Paired in table order (10 rows, two rounds, 20 pairs): `tune_small` had lower GPU time than
    the default in all 20 pairs. Its fps was equal or higher in 16 of 20 and lower in 4: 6K
    10-bit `tex` at 120 Hz (114.1 against 113.5; the other round 108.5 against 114.9), and by
    0.1-0.2 fps at the display rate in 4K `rvfc` 120 Hz, 4K `three` 90 Hz and 4K `rvfc` 90 Hz.
  - In its trace the XR pass is tiled (948 of 951 frames), while the one-draw passes (video
    upload, clear, copy) stay in memory.
  - `TU_DEBUG=gmem` tiles everything. It beats the default for 4K `three`, costs 0.6-0.8 ms more
    for 4K `tex` and `rvfc`, and is far worse at 6K 120 Hz, where the display rate fell to 78-80 Hz.
  - Even with `tune_small`, 6K 10-bit at 120 Hz still reprojects about 30-45% of frames, the
    content limit of section 5.2. At 90 Hz it holds.
- **No regression found for 2D** (default against `tune_small`, two rounds, build 7, m): a heavy
  2D page ran at 143.9 against 143.89 fps, rAF p50/p95/p99 7/7/7.1 ms in both, GPU busy 5.8%
  against 5.7%. In both: 4K60 video in the 2D window dropped 0 of about 1,199 frames, the colour
  check passed 24/24, the decode self-test 6/7 and the stress test 35/35. Not covered: a 2D page
  that keeps the GPU busy (the heavy page used 6%).
- **Why the explicit resolve stays a separate pass.**
  - The multisampled buffer is RGBA8 and the runtime's image BGRA8. ANGLE resolves inside the
    render pass only for identical formats; otherwise it uses a shader blit, which ends the pass,
    so the multisampled colour and depth are stored to memory (16 bytes per pixel, m).
  - A page-side proxy of an in-pass resolve saved 0.8 ms per frame when tiled (2.79 against
    3.57 ms). In memory it was much worse (59.4 fps at 8.33 ms, against 100.0 fps at 5.95 ms),
    because Turnip's system-memory resolve is slow.
  - No patch: it would be worse whenever tiling is off.

### 5.4 Display rate and content (build 2)

60 fps video wants a display rate that is a multiple of 60. Measured with SteamVR's per-app rate
for the browser's key, render height 1728 (m, build 2, `tex` unless noted):

| Clip | Hz | XR fps | Judder | Reprojections per 24 s | App GPU ms (budget) |
|---|---|---|---|---|---|
| 4K | 72 | 72.0 | 0.21 | 4 | 2.3 (13.9) |
| 4K | 90 | 89.9 | 0.51 | 8 | 2.2 (11.1) |
| 4K | 120 | 119.2 | 0.03-0.09 | 52 | 2.0 (8.3) |
| 4K | 144 | 139.7 | 0.43 | 651 | 2.5 (6.9) |
| 4K, render height 2160 | 120 | 86.5 | 0.44 | 1133 | 5.2 (8.3) |
| 6K 10-bit | 90 | 90.0 | 0.51 | 17 | 2.7 (11.1) |
| 6K 10-bit | 120 | 99.8 | 0.37 | 1327 | 4.3 (8.3) |

- At 120 Hz every frame of 60 fps video gets 2 refreshes.
- 144 Hz alternates 2 and 3 and misses frames; 72 Hz alternates 1,1,1,1,2 but is cheap and
  steady; 90 Hz is the worst cadence (1,2).
- 30 fps content is even at 90 and 120 Hz.
- Render height 2160 at 120 Hz costs too much; keep the default 1728.
- No video frames were dropped in the `tex` runs (0-1 of 1200). The colour check at 120 Hz passed
  6/6.

### 5.5 Frame timing (0028's read path)

The render loop stores the `XrFrameState` of every `xrWaitFrame` and sends its predicted display
time to Blink, which derives the `requestAnimationFrame` time from it. At 72, 120 and 144 Hz the
page measured exactly that rate (m). Nothing in the timing path needed a change.

### 5.6 MSRTT: implicit resolve into a texture the context owns (0032)

- **Why it was black.** With the multisampled-render-to-texture extensions exposed, ANGLE uses
  Turnip's native `VK_EXT_multisampled_render_to_single_sampled`.
  - The shared image the page draws into is a VkImage that Chromium created without the MSRTSS
    create flag. When the page attaches it for MSRTT, ANGLE respecifies the texture: it releases
    the imported image, allocates its own and copies the old contents once (read in ANGLE's
    `TextureVk`).
  - From then on the page draws into ANGLE's private copy, and the runtime's image is never
    written.
  - A whole-run Vulkan API dump confirmed this (m, build 5): all 953 XR-size render passes went
    into ANGLE-owned images, and each of the three imported images was copied from once and never
    written again.
  - A flag on the import side cannot fix it, because for DRM-modifier tiling Turnip reports only
    one sample.
- **0032.** On Linux in implicit-resolve mode, the page renders into a texture its own context
  owns, which ANGLE creates with the MSRTSS flag.
  - The frame is then copied into the shared image: a 1:1 `BlitFramebufferCHROMIUM` (a transfer,
    no render pass) on WebGL 2, and `CopySubTextureCHROMIUM` on WebGL 1.
  - Depth and stencil are discarded while the page's pass is still open, so they are not stored.
  - If the private target cannot be allocated or is incomplete, the layer falls back to the
    explicit resolve for good and logs it once.
  - With the extensions disabled (the launcher's default), 0032 runs only a mode comparison at
    its call sites.
  - Turnip renders every MSRTSS pass tiled, whatever the draw count, so MSRTT also avoids
    section 5.3's problem.
- **Numbers (m):**
  - Build 10m against builds 8 and 10i at 72 Hz, three.js, 4K and 6K 10-bit (15 runs each; see
    section 5.7): app GPU time 2.29 ms against 4.44 and 4.29 ms; GPU busy 23.4% / 36.5% against
    42.5-42.6% / 57.7-57.8%; median reprojected 0.24% against 0.48%. Per clip: 4K 2.0 against 4.4 ms, 6K
    2.6 against 4.5 ms.
  - Build 16, plain, sandboxed, `webxr-msrtt=on`:

| Row | XR fps | App GPU ms |
|---|---|---|
| 4K `three`, 120 Hz | 119.69 | 2.06 |
| 4K `tex`, 120 Hz | 119.89 | 1.94 |
| 6K 10-bit `three`, 90 Hz | 89.88 | 2.74 |
| 6K 10-bit `tex`, 90 Hz | 89.89 | 2.59 |
| 4K `tex`, system driver named through `VK_DRIVER_FILES` (0034) | 119.80 | 1.87 |

  - For comparison, build 7 with the explicit resolve and `tune_small`: 4K `three` at 120 Hz,
    119.8 fps at 3.79-3.93 ms.
- **Open.** MSRTT stays off by default. Not assessed: the visible edge quality through the lenses,
  and the indexed colour masks a page may have set with `OES_draw_buffers_indexed` (only index 0
  is restored after the frame-start clear, as in upstream's clear helper).

### 5.7 Lag comparison at 72 Hz (builds 8, 10i, 10m)

This compared whether the controller patches, the extensions, hand tracking or heat make WebXR
video slower.

- Setup: `run.py --product-key --variants three`, 72 Hz, 20 s windows, 4K and 6K 10-bit. Three
  conditions: none; the page asks for hand tracking; four extensions loaded (this repository's
  `frame-recenter` and `frame-controllers`, and the community Chromium XR 157 build's
  `frame-models` and `frame-browsing`).
- 45 valid runs of 48 planned, in two interleaved batches; three runs were lost to the test
  scripts (one never started because its script was stopped; two hit the script's timeout while
  another job held the device lock). First-batch runs that asked for
  hand tracking with the permission denied count as "none". Every run: 71.3-72.0 fps, at most 1
  of 1200 video frames dropped, `V4L2VideoDecoder`.

| Build | App CPU ms | App GPU ms | GPU busy (4K / 6K) | Median reprojected |
|---|---|---|---|---|
| 8 | 3.44 | 4.44 | 42.5 / 57.8% | 0.48% |
| 10i | 3.46 | 4.29 | 42.6 / 57.7% | 0.48% |
| 10m | 3.30 | 2.29 | 23.4 / 36.5% | 0.24% |

Runs per build, clip and condition (none / hand tracking / extensions):

| Build | 4K | 6K | Total |
|---|---|---|---|
| 8 | 3 / 1 / 3 | 3 / 2 / 3 | 15 |
| 10i | 2 / 2 / 3 | 3 / 2 / 3 | 15 |
| 10m | 3 / 2 / 3 | 3 / 2 / 2 | 15 |

- The controller patches (10i) have no measurable effect. Judder (0.21-0.23) is the 60-on-72
  cadence, the same on every build.
- Hand tracking and the extensions cost nothing beyond the run-to-run spread (about ±0.4 ms).
  Two of the four remove optional hand tracking from session requests by design:
  `frame-controllers` on every page (section 9.4) and `frame-browsing` on pages with a video. So
  the extension runs had it off. Of the two extensions in this repository, only `frame-controllers`
  does this.
- Heat: GPU 58-72 °C, CPU 72-90 °C. The starting temperature does not track app GPU time
  (correlation -0.11 for build 8, -0.02 for 10i).
- Not measured: motion-to-photon latency, and rates above 72 Hz.

### 5.8 Sustained run (build 16)

600 s of 4K HEVC at 120 Hz, plain build (m):

- 119.84 fps on average;
- 24 of 35,984 video frames dropped;
- GPU 68.7 °C rising to 70.6 °C (peak 74.1 °C), CPU peak 93.1 °C.

## 6. The display rate: 72 Hz per app, and the first session's reading

- **SteamVR picks the display mode per application when the app connects.**
  - The values come from the app key's section in SteamVR's settings: `preferredRefreshRate` and
    `resolutionOverride` (render height per eye; the WebXR framebuffer is twice the height wide,
    for example 3456x1728).
  - The Frame driver's defaults are a per-app rate of 72 Hz and a height of 1728. SteamVR's idle
    rate is a separate setting.
  - An app without a per-app rate therefore runs at 72 Hz (m).
- **No way to ask for a rate from the browser.**
  - SteamVR's OpenXR runtime lists exactly one rate per session in `XR_FB_display_refresh_rate`:
    the display's rate at that moment (144 Hz for a session started from idle, 90 Hz right after
    another session). It refuses any other rate (m).
  - Chromium is not an OpenVR client, so it cannot write SteamVR's settings either.
- **0028** therefore requests nothing. It enables `XR_FB_display_refresh_rate` when offered and
  logs once per session, at WARNING, the runtime's rate list and current rate, plus any
  refresh-rate-changed event. The log shows at once if a SteamVR update starts listing more rates.
- **159's WebXR frame-rate API is a stub** end to end. On SteamVR it could only report one rate,
  so it was not implemented.
- **Every session runs at 72 Hz** unless a rate is set for the key (m, builds 11-16). The product
  key `system.generated.openxr.chromium frame.` (section 11) has no rate of its own.
- **The first session's log line.** The first session of a browser often logs 120 or 144 Hz.
  Chromium reads the rate about 4 ms after SteamVR's scene transition, while the display is still
  at its previous rate; SteamVR's compositor selects 72 Hz about 115 ms later. No
  refresh-rate-changed event reaches Chromium, and the session runs at 72 fps. Later sessions log
  72 Hz.
- **To get 120 Hz** for 60 fps video, set it once in SteamVR's per-application video settings for
  "Chromium Frame" (tick "Refresh Rate Override", 120 Hz).
  - The launcher's optional `steamvr-default-refresh=<Hz>` writes the key's rate through `vrcmd`,
    but only when the key has none yet.
  - That option works only outside Flatpak: inside the package the sandbox has its own PID
    namespace, so the launcher cannot see SteamVR running and the option does nothing (section
    12.3). The published launcher says so on stderr; the launcher in the build-16 package does
    not.

## 7. XR under the sandbox: a driver named by the loader's environment (0034)

- **Problem as observed (m, build 8, installed package).** The package ran SteamOS's own Turnip by
  naming it in `VK_DRIVER_FILES`. Video played, but every attempt to enter VR failed. SteamVR's
  client log, 38 times:
  - "Required vulkan instance extension is unavailable: VK_KHR_external_memory_capabilities"
    (and four more extensions);
  - then "CSxrCompositorOpenVR::CreateVulkanInstance: failed to query the vulkan extensions".

  The XR process had the runtime's Mesa drivers mapped, not the named one.
- **Cause** (read in 159's `xr_sandbox_hook_linux.cc`):
  - Before the seccomp seal, the hook pre-loads the Vulkan drivers by soname. Inside the Flatpak
    the library path finds the runtime's Mesa.
  - Its broker allows only `/usr/share/vulkan`, `/etc/vulkan` and the Flatpak GL extension
    directory.
  - After the seal, the Vulkan loader in the XR process could not read the manifest named in
    `VK_DRIVER_FILES`. That variable disables the default search, so it found no driver, and
    SteamVR's compositor client, which creates its own VkInstance in that process, failed.
  - The GPU process has its own hook and was not affected. All earlier package tests ran with
    `--no-sandbox`, where the hook does not run.
- **What 0034 does.** The hook follows the loader's own precedence: `VK_DRIVER_FILES`, else
  `VK_ICD_FILENAMES`, else `VK_ADD_DRIVER_FILES`, with the same secure lookup, manifest/directory
  rule and `VK_LOADER_DRIVERS_SELECT`/`DISABLE` filters. Reads are bounded. Then:
  - Before the broker forks, it grants read-only access to each listed directory, each manifest
    and each validated driver library, by spelling and by `realpath()`, with their ancestor
    directories. Nothing is granted recursively.
  - It pre-loads each driver library by the exact name the loader will `dlopen()` it by, local to
    the process, before the soname list.
  - Nothing changes when none of the variables is set.
  - Checked against the Vulkan-Loader source (CREDITS.md).
- **Numbers (m):**
  - Build 10 installed apart: VR entry with the sandbox on works in both driver modes.
  - Build 16, plain, sandboxed: 4K `tex` at 120 Hz with the system driver named through
    `VK_DRIVER_FILES`, 119.80 fps at 1.87 ms, with the system driver's library mapped in the XR
    process.
  - Package gate on build 16: 9 of 9 sessions in each driver mode (section 12.4).
  - Unit tests: `XrSandboxHookLinux*` 12/12 (section 13).
- **Residuals (documented in the patch header).**
  - Grants follow paths, not file identities. They trust the environment of the account the
    browser runs as.
  - The hook may accept a manifest that the loader later skips. The cost is then one extra
    read-only grant and a pre-loaded library chosen by the same environment.
  - It does not read the loader settings file.

## 8. The GPU process sandbox (0027) and the state inside the Flatpak

- **Problem as observed (m).** The GPU process never entered its seccomp sandbox on this device:
  "InitializeSandbox() called with multiple threads in process gpu-process", Seccomp 0.
  - The extra threads at that point, from `/proc/<pid>/task` sampling and `strace` of the build-1
    GPU process:
    - Turnip's own Perfetto thread;
    - Mesa's shader disk-cache queue;
    - ANGLE's clean-up thread.
  - The Flathub Chromium 158 app shows the same: GPU process with only Flatpak's filter, reported
    unsandboxed. So this is upstream behaviour with Mesa on this device.
  - `--gpu-sandbox-start-early` reached Seccomp 2, but ANGLE could no longer connect to X: no
    WebGL, and decode fell back. Not usable.
- **What 0027 does.** A two-phase start behind the feature `GpuSandboxWithDriverThreads`, disabled
  by default; with it off, nothing changes.
  - Phase 1, before the drivers load: the broker is forked while the process is single-threaded,
    and SIGSYS is unblocked on the main thread so that every driver thread inherits it.
  - Phase 2, after GL and Vulkan initialise: seccomp-BPF is installed with TSYNC, after a final
    fail-closed inspection. Every thread must have SIGSYS unblocked and no directory may be open.
    If not, the filter is not started, or the process exits when `--gpu-sandbox-failures-fatal` is
    set.
  - A decode-feature change after phase 1 discards the preparation.
- **Numbers (m, feature on):**
  - build 2 (first version): every thread and the broker at Seccomp 2, the stress test 35/35;
  - build 4 with the GBM device present: 26 of 26 threads at Seccomp 2;
  - a 6K 10-bit `tex` A/B at 90 Hz, five runs each, interleaved: reprojections with the feature off
    33, 79, 66, 99, 41 (mean 64, mean 89.10 fps), and on 159, 96, 32, 100, 36 (mean 85, mean 88.68
    fps). Mann-Whitney U = 10, p ≈ 0.7: no effect found.
  - With the filter on, Mesa's `dri_gbm.so` could not be loaded after the seal, so the GPU process
    had no GBM device. Video frames do not need it: every NV12 and P010 allocation went to ANGLE's
    Vulkan backing with and without it. The patch now creates the GBM device before the final
    inspection.
- **Why it is off by default.** The driver threads keep running through phase 2, and the checks
  are snapshots.
  - A thread's signal mask can change right after it was read, and a directory opened in that
    window stays open under the filter.
  - TSYNC does not validate signal masks or close directories.
  - Nothing in Chromium can pause Mesa's or ANGLE's workers safely. Enabling it by default would
    need a design that quiesces driver threads.
- **Inside the Flatpak (m, build 16 gate).** The GPU process carries only Flatpak's seccomp filter,
  and Chromium reports it unsandboxed. The launcher does not enable 0027. Renderers and the
  storage service have Chromium's filter in their own PID and network namespaces.
- **Plain build without the feature:** Seccomp 0 as well, so 0008's broker grant is exercised
  only with 0027's feature on (build 4: decode and colour checks pass).

## 9. Controller input (0035-0037) and the two extensions

### 9.1 Problem as observed (build 8)

In the build-8 WebXR video player test, neither Y nor B recentred the view; on the community
Chromium XR 157 build both did (m). The session stayed focused the whole time, so input was
delivered.

- 159 has no Frame interaction profile. SteamVR remapped the Touch bindings onto the Frame
  controller (m, its remap file and logs):

| Chromium action | Frame input |
|---|---|
| right upper button | A |
| right lower button | B, X and Y |
| left upper button | D-pad down |
| left lower button | D-pad left, right and up |
| left menu | view button: ends the WebXR session |
| trigger | trigger and bumper |

- A page saw the profiles `oculus-touch, generic-trigger-squeeze-thumbstick` and 7 buttons per
  hand. B reached right slot 5, the same slot as on 157. A Quest-style page reads Y at left slot 5,
  which here was the D-pad.
- So B failing pointed at the page choosing its mapping by profile name (it knows
  `oculus-touch-v3`), or needing the newer layout's button count.

### 9.2 What the patches do

- **0035** (port of IWFDK's patch 0004): declares `/interaction_profiles/valve/frame_controller_valve`
  from `XR_VALVE_frame_controller_interaction`, which SteamVR offers on the headset.
  - Eight new button types: X and Y on the right; D-pad and view on the left; the menu as an app
    menu, which never ends the session.
  - The Frame part is a separate stage that runs only when the runtime offers the extension.
    Without it, the stock calls run in the stock order. If any Frame step fails, the Frame actions
    are removed from both hands before the action sets are attached.
- **0036** (port of FramePlayer's patch 0006):
  - profiles `valve-frame, oculus-touch-v3, oculus-touch, generic-trigger-squeeze-thumbstick`;
  - right hand: 4 A, 5 B, 7 X, 8 Y, 9 shoulder, 10 menu (11 buttons);
  - left hand: 4 X, 5 Y, 7-10 D-pad, 11 shoulder, 12 view (13 buttons);
  - the right gamepad's X and Y are copied into the left's slots 4 and 5, only between two live
    Frame gamepads.
- **0037** (port of FramePlayer's patch 0017, limited to the Frame on Linux):
  - A hand gets no description until the runtime reports its profile.
  - A source reported live as a Frame keeps its description while the profile is absent (the
    Steam menu), for at most 2 s.
  - While a source is kept, select and squeeze are released without a click. Blink ends a held
    gesture as cancelled.
  - Every other controller, runtime and platform runs the stock code.
- Not ported: haptics (FramePlayer's patches 0008, 0012, 0015 and 0016). That is a 19-file change,
  and no video page needs vibration to work.

### 9.3 Numbers and checks

- **Build 10i on the headset (m):** profiles `valve-frame, oculus-touch-v3, oculus-touch,
  generic-trigger-squeeze-thumbstick`; 13 buttons on the left and 11 on the right; B at right
  slot 5; Y at right slot 8, mirrored to left slot 5.
- **Lag comparison:** no measurable cost (section 5.7).
- **Checks without a device:** stub compiles of the real patched functions on a fake runtime, 13
  cases covering the Steam menu below, at and above 2 s, held trigger or squeeze, profile changes,
  and deferral at session start. Also the input helper's call order with and without the
  extension.
- Chromium's own fake OpenXR runtime lists no Frame extension, so the browser tests run the stock
  action sets. Retention, expiry and cancellation have no automatic test.
- **Residuals (the same as the 157 build):**
  - Blink re-creates each controller's input source around the Steam menu.
  - A button held across the menu can count as a new press on return.
  - With the Frame extension, a non-Frame controller also waits for its profile before it is first
    described.
  - Whether hand joints arrive while a Frame controller is held was not checked.

### 9.4 The extensions in `tools/extensions/`

- **frame-recenter** (this project's own): holding B or Y for half a second recentres the view in
  any WebXR page, by giving the page offset reference spaces.
  - Upright within 25 degrees, only the heading changes. Lying down, the full head orientation is
    used.
  - On build 10i, holding B or Y recentred the view inside a WebXR video player, and the extension
    logged recentres in both modes (m). No Chromium on this headset had a way to recentre inside
    such a player before.
  - Buttons that SteamVR reserves do not reach the page.
- **frame-controllers** (adapted from FramePlayer's `video-controllers.js`): removes `hand-tracking`
  from a session request when the page asks for it only as optional. SteamVR derives hand joints
  from the controllers, and players given hands often ignore the buttons.
- Both load by default through the launcher's `extensions` setting. In the lag comparison they cost
  nothing (section 5.7).

## 10. The second-session failure and a new XR process per session (0038)

### 10.1 Problem and cause

- **Problem as observed (m).** The XR process died in the second WebXR session of one browser run:
  - SIGSEGV at address 0 in Mesa's `__vk_sync_wait`, called from SteamVR's `vrclient.so`
    (`SharedResource::WaitSemaphore`);
  - SIGABRT in `xrCreateVulkanDeviceKHR`;
  - vrclient's `m_pExportDevice` assertion;
  - or a session that ran without frames ("wait on semaphores failed -13").

  12 of 12 logged processes with two or more sessions failed, in three browsers (builds of this
  series, the Flathub Chromium app and the Flathub Chrome app) and with both Mesa builds. No
  single-session process failed.
- **Cause.** Established from core dumps, SteamVR's logs and the disassembly of the crash site. The
  semaphore's sync type pointer pointed at freed memory.
  - `vrclient.so` 2.19.5 keeps Vulkan state for the whole process across `xrDestroyInstance` and
    `xrCreateInstance`: volk's VkInstance and function table, and its shared resources' export
    device and semaphores.
  - Chromium 159 keeps the XR process for the browser's lifetime and creates a new XrInstance,
    VkInstance and VkDevice per session, so the second session uses the first one's freed handles.
  - The driver choice is not the cause. A harness that starts a new browser per run never sees it.
- **Build 10 without the patch:** `run.py --sessions 2`, 3 runs. Session 1 ran (about 575 frames at
  72 Hz) every time; session 2 gave no result every time (m).

### 10.2 What 0038 does

- On Linux with OpenXR, the XR service's utility process retires itself once it has destroyed the
  XrInstance of an immersive session. The browser side is 159's, unchanged.
- The browser sees an ordinary service loss, removes the runtime and launches a new process. The
  next session starts there.
- In the task that ended the session, the service closes its own pipe and every runtime
  provider's, and the provider closes its runtime pipe; a message not yet dispatched on those
  pipes is dropped, and the page's request is rejected. The service object is deleted in a later
  task, which closes the remaining provider pipe; the browser then launches a new process and the
  old one exits. Until then no instance can be created there: a `RequestDevices` already queued
  is still dispatched but returns at once.
- A start that fails after the instance was adopted also retires the process; the page's request
  is rejected once.
- If the new process's first `xrCreateInstance` fails, the OpenXR setup is retried after 5, 10 and
  20 s, then every 60 s, each time with a new platform helper. Retries stop on results another
  attempt cannot change. 159 would never poll again.
- Not retired: once a test hook is bound, and in single-process mode.
- Kill switch: `--disable-features=XrServiceProcessPerImmersiveSession`. The feature is on by
  default, on Linux builds with OpenXR only.

### 10.3 Numbers

Measured with `tools/test-xr/run.py --sessions 3`: three 8 s sessions in one browser, the page
reloading between sessions, product key, 72 Hz, H.264 1080p `tex` unless noted. On and off runs
alternated (m).

| Build | Feature on | Feature off |
|---|---|---|
| 11 | 5 runs, 15/15 sessions presented (576-577 frames), a new XR process per session, 0 core dumps | 2/2 runs fail: session 2 failed, with a core dump of the old process each time |
| 13 | 6 runs, 18/18 sessions, 0 core dumps | 2/2 fail (SIGSEGV, SIGABRT) |
| 16 | 6 runs, one with 4K HEVC and three.js: 18/18 sessions (575-577 frames, 71.87-72.06 fps), each in its own process, no core dump of Chromium | 2/2 fail: SIGABRT of the old process both times; session 2 failed, session 3 ran after the relaunch |

Restart timings with the feature on (ranges over the runs):

| | Build 11 | Build 13 | Build 16 |
|---|---|---|---|
| session 2: end to `isSessionSupported` true | 1746-1784 ms | 1757-1781 ms | 1751-1803 ms |
| session 2: end to first presented frame | 2065-2159 ms | 2069-2130 ms | 2061-2157 ms |
| session 3: end to `isSessionSupported` true | 603-615 ms | 588-633 ms | 523-625 ms |
| session 3: end to first presented frame | 922-974 ms | 931-1005 ms | 926-1027 ms |
| request to first frame, any session | - | 289-378 ms | 297-402 ms |
| new process connected to SteamVR after the end | +42-49 ms | +42-59 ms | +41-56 ms |

- The page's reload hides the restart. The first `isSessionSupported` answered true in every
  restart, and the feature-off runs need the same time to their first check.
- With the request made right after the reload: 3/3 sessions, no rejection (build 13).
- `isSessionSupported` every 5 s for 60 s before a session: 12/12 true, one XR process
  throughout. A polling instance alone does not retire the process (builds 13 and 16).
- 4K HEVC on build 16: `V4L2VideoDecoder` in all three sessions, 0/480 video frames dropped.
- Installed package, build 16: 9 of 9 sessions in each driver mode (section 12.4).

### 10.4 Open

- Not exercised on the device: a start that fails after the instance is adopted (no non-invasive
  trigger), the setup retry, and the extension-list check. Every replacement connected on its
  first try. These paths ran only in a stub harness: 24 scenarios, with 20 of 23 mutations caught.
- A session lost before it is ready (`XR_SESSION_STATE_LOSS_PENDING`) leaves the page's request
  pending, as in 159. SteamVR has not been seen to send it.
- A page that navigates while presenting and requests a session at once on the next page is
  rejected once. A second request works.
- **GPU faults at session end.** Pairs of GPU write-translation faults fall between
  `xrDestroySession` and `xrDestroyInstance`. vrclient's submits on Chromium's queue are the likely
  writer (i). An experiment would be `vkDeviceWaitIdle` at the start of
  `OpenXrVulkanContext::DestroyVulkanState()`; it was not run.

## 11. The application name and SteamVR's key (0029)

- **Problem.** SteamVR keys its per-application settings on the OpenXR application name. Chromium
  sends "<product> <major>" ("Chromium 159"), so every major update was a new key. Each new key
  starts again from the Frame driver's defaults (72 Hz, render height 1728) and loses the rate,
  resolution, motion smoothing and input bindings set for the previous key.
- **Key format, measured (m):** an OpenXR instance created through SteamVR's own loader by a
  probe.
  - The key is `system.generated.openxr.<lower-cased name>.<executable basename>`.
  - Application version 8154 and 9999 gave the same key, and the engine fields are not part of it.
  - Chromium's sandboxed XR process gives SteamVR no executable path, so the product's key is
    `system.generated.openxr.chromium frame.`. With `--no-sandbox` the suffix becomes `chrome` (m,
    uninstalled package).
- **0029:** on Linux the application name is the constant "Chromium Frame". The version and
  engine fields stay upstream's.
  - The dashboard shows "Chromium Frame", and input-binding files carry that key.
  - WebXR input profiles do not change: they come from the interaction profile.
  - Under Steam with a `SteamAppId`, the key is `steam.app.<id>` as before. The launcher sets none.
- **Numbers (m):**
  - Builds 11-16: every XR process registered as `system.generated.openxr.chromium frame.`.
  - The uninstalled package at 72 Hz: 71.87 fps, judder 0.20.
- Settings under earlier "chromium <major>." keys are not carried over. Stock Chromium keeps its
  own section.

## 12. Packaging as a user Flatpak

### 12.1 Design

- **App id:** `io.github.chromium_frame.ChromiumFrame`; test packages use
  `io.github.chromium_frame.ChromiumFrame.Devel`, a separate app with its own data.
- **Runtime:** `org.freedesktop.Platform` 26.08, the one the Flathub Chrome app uses.
- **Sandbox:** Chromium's own sandbox cannot use nested user namespaces inside Flatpak
  (`unshare -Ur` fails with EPERM, m). The bundle therefore copies zypak from the installed Flathub
  Chrome app, as that app does: renderers run in a sandboxed zygote started by the Flatpak portal.
- **Layout:** the build's run-time files under `/app/chromium-frame/`, the unchanged launcher, the
  two extensions (read-only), and an entry script.
  - The entry script picks the Vulkan driver and runs the launcher through zypak.
  - Profile and settings live under the app's own data directory and are kept across updates.
  - The bundle is 677 MB unpacked.
- **Permissions:** each one in `tools/packaging/files/metadata.in`, matching what the sandbox was
  measured to need: all devices (the decoder node has no narrower Flatpak class); `/dev/shm` for
  SteamVR's IPC; read-only access to SteamVR's OpenXR and OpenVR configuration and to
  `/opt/steamvr`, plus its log directories; the network, which is also how the abstract socket to
  vrserver is reached; X11 and IPC; PulseAudio; Downloads; notifications, screensaver inhibit and
  media keys; `host-os:ro` for the system driver.

  The SteamOS package `deckard-chromium-integration` grants the Flathub Chromium and Chrome apps the
  same SteamVR permissions through overrides (CREDITS.md).
- **Desktop entry** without a MIME type: the package does not offer itself as the default browser.
  Steam lists it among the desktop apps.
- **Bundle:** unsigned, aarch64 only. Every copied ELF file is checked. Each run writes a new output
  directory. Updates are installed with `--reinstall`; `flatpak update` cannot fetch for a bundle
  install.
- **`flatpak info` and the `sdk=` key:** Flatpak 1.16.3's `flatpak info` aborted after printing,
  because the metadata had no `sdk=` key. The metadata now carries one; it is informational, and no
  SDK is needed.

### 12.2 Driver choice: system driver by default

- The system Turnip runs inside the sandbox through `host-os:ro`: the host's `/usr` appears at
  `/run/host/usr`.
  - It needs glibc up to 2.38 and GLIBCXX 3.4.30; the runtime has 2.44 and 3.4.36.
  - Two libraries it needs are missing from the runtime (`libdisplay-info.so.3`,
    `libSPIRV-Tools.so`). They are linked from `/run/host/usr/lib` in a directory that heads
    `LD_LIBRARY_PATH`. Neither the runtime nor its GL extension ships either soname, so no other
    lookup changes.
  - An ICD manifest naming the host library goes into `VK_DRIVER_FILES`.
- **Before each start, the entry script checks the system driver:**
  - it reads the host's own manifest;
  - it has the dynamic loader resolve the library with the sandbox's library path, failing on
    "not found", "undefined symbol" and similar text;
  - it creates a Vulkan instance and device in a small probe
    (`tools/packaging/files/vulkan-probe.py`).

  Measured on the host: 2-3 ms for the loader check and 26-32 ms for the probe. On broken copies of
  the library (a renamed dependency, a required `GLIBC_2.99`, a truncated file) both checks fail
  (m). Any failure selects the runtime's driver, with a warning that gives the reason.
- **Why the system driver is the default: the runtime's Mesa 26.2.8 shows no picture for 6K 10-bit
  HEVC (m, build 10).** The video decodes in hardware (0 dropped), but every readback is black, in
  2D, WebGL and WebXR, with and without the sandbox:

| Form | Driver | 4K HEVC 2D/WebGL | 6K 10-bit 2D/WebGL | WebXR colour, 6K 10-bit |
|---|---|---|---|---|
| installed 10i, sandbox | runtime 26.2.8 | readable | black | black (0,0,0 for 224,200,32) |
| installed 10i, sandbox | system | readable | readable | (no VR: 10i has no 0034) |
| build 10 uninstalled, no sandbox | runtime | readable | black | black |
| build 10 uninstalled, no sandbox | system | readable | readable | 6/6 PASS (maximum error 1) |
| build 10 installed apart, sandbox | runtime | readable | black | black |
| build 10 installed apart, sandbox | system | readable | readable | 6/6 PASS (maximum error 1) |

  Same binary, same package, same sandbox state: the driver alone decides. Whether the runtime's
  Turnip cannot sample the P010 import at this size or imports it as zero memory was not
  investigated.
- **Speed with a picture:** the package on the system driver is as fast as the plain build at 4K.
  At 6K it costs about 0.3-0.6 ms more app CPU time and 1.0-1.4 ms more GPU time per frame than the
  runtime's driver, which draws no video there.
  - Example rows, build 10 installed apart with the system driver: 4K `three` at 120 Hz, 119.76
    fps; 6K 10-bit `three` at 90 Hz, 89.92 fps.
  - Before the black picture was found, the runtime's driver passed the decode check and the 4K
    `three` row (119.59-119.60 fps, m, build 8 uninstalled).
- **Costs of the system driver:** it depends on SteamOS's Mesa and its ABI against the runtime.
  `host-os:ro` stays granted in every mode, because Flatpak permissions are static.
- **Force the runtime's driver** with `CHROMIUM_FRAME_VULKAN_DRIVER=runtime` (a `flatpak override`
  environment variable). The runtime mode unsets inherited loader variables.

### 12.3 What the package cannot do

- **`steamvr-default-refresh`:** the sandbox has its own PID namespace, so `pgrep -x vrserver`
  finds nothing and the option does nothing. Probing `vrcmd` without that guard could start SteamVR
  when it is not running. Set the rate in SteamVR's per-application settings instead (section 6).
- **Chromium's GPU sandbox:** not active inside the package (section 8).
- **Widevine:** not included.
- **Other:** no Wayland socket, no system bus.

### 12.4 The gate (build 16, installed apart, Chromium's sandbox on, m)

Three driver modes:

- *system* (no variable: the default);
- *runtime* (`CHROMIUM_FRAME_VULKAN_DRIVER=runtime`);
- *fallback* (system mode pointed at a deliberately truncated copy of the system driver).

| Check | System (default) | Runtime | Fallback |
|---|---|---|---|
| entry script | system driver chosen, no warning | runtime driver chosen, no warning | runtime chosen, with the warning "host Vulkan driver not usable" |
| `check-package.py` (sandbox, processes, core dumps) | pass: SUID sandbox, seccomp-BPF with TSYNC, renderers and storage service in their own PID and network namespaces with 2 filters; nothing left after stop; no core dump of ours | pass | pass |
| GPU driver seen by Chromium | Turnip, Mesa 26.99.99, Vulkan 1.4.363 | Mesa 26.2.8, Vulkan 1.4.354 | Mesa 26.2.8 |
| decode self-test (4K HEVC, 6K 10-bit HEVC, H.264) | 3/3, hardware, 0 dropped | 4K and H.264 pass; 6K 10-bit fails (decoded, no picture) | not run |
| WebXR, `run.py --sessions 3` three times, 4K `tex`, 120 Hz | 9/9 sessions, 119.39-119.66 fps, 0/480 dropped, XR process restart 4.3-4.7 s, 0 core dumps | 9/9 sessions, 116.42-119.66 fps, 0/480 dropped, restart 4.3-4.9 s, 0 core dumps | not run |
| WebXR 6K 10-bit `three`, 90 Hz | 89.83 fps, 57.7 video frames/s, judder 0.52, 0/720 dropped | 89.82 fps, no video | not run |
| colour check (4K and 6K 10-bit; WebGL, canvas, page) | 6/6, maximum error 2 | not run | not run |

- In every second and third session, the old XR process reached `VR_Shutdown` and a new one served
  the session (0038).
- The core dumps recorded during the gate were none of the package's Chromium: the entry script's
  loader check on the truncated driver (twice, as intended), a separate test run of the plain
  build, and SteamVR's `vrwebhelper`.
- **`check-package.py --webxr` does not start a session on the Frame.** Its own WebXR start never
  got past the stage before `xrCreateSession`, while `run.py` started sessions on the same installs.
  The tool's header records the same on builds 8, 10i and 10 with SteamVR 2.19.5.
  - The XR process connected to SteamVR, which left standby and re-entered it 5 s later, and all
    XR threads waited idle. The cause is unknown.
  - The gate's WebXR part is therefore `tools/test-xr/run.py`; `check-package.py` keeps the sandbox,
    process and core-dump checks.

### 12.5 Tests of the packaging scripts

- `tools/packaging/tests/test-packaging.sh` uses a stub `flatpak`, stub ELF files and scratch
  directories. It covers output-directory safety, the build steps and the packaged extension files.
- `check-package.py --self-test` runs mocked verdict cases.
- The final release gate (section 12.4) ran the package as an installed app, started with
  `flatpak run` as a desktop start does, and included WebXR sessions.

## 13. Unit tests

Build 16 (m). The binaries are `out/frame/device_unittests`, `out/frame/content_unittests` and
`out/frame/media_unittests` (arm64), run under QEMU user-mode emulation on the x86-64 build host,
with these filter arguments:

- `device_unittests --gtest_filter='*OpenXr*'`: 29/29.
  - From build 10i to build 14, `OpenXrApiWrapperTest.SessionSurvivesBeingStopped` and
    `SessionEndsWhenExited` failed (27/29). Both causes were in test code and are fixed in 0022's
    test hunks:
    1. 159's fake runtime accepted only `COLOR_ATTACHMENT` swapchain usage, so 0022's
       `TRANSFER_DST` made the session fail. On Linux it now expects exactly
       `COLOR_ATTACHMENT | TRANSFER_DST`.
    2. Stock test isolation: two Vulkan binding tests create a session and never poll, and 159's
       test helper kept the queued events across `xrDestroySession`. The next test's session got a
       second READY and ended. The helper now drops a destroyed session's events.
  - 29/29 on builds 15 and 16.
- `content_unittests --gtest_filter='XrSandboxHookLinux*'` (0034's new tests included): 12/12.
- `media_unittests --gtest_filter='*V4L2*'`: 8/11.
  - The three failures are `V4L2UtilsTest.V4L2FormatToVideoFrameLayout*`, which no patch touches.
  - By reading 159 (not run on a stock build): `v4l2_utils.cc` sets `DRM_FORMAT_MOD_LINEAR` under
    `IS_LINUX`, while the tests expect no modifier, which only holds on ChromeOS. So they are
    expected to fail the same way on any desktop Linux build of 159 (i).
- Not recorded as run: `device_unittests --gtest_filter='OpenXrInteractionProfilesTest.*'`
  (0035-0036's new test), the WebXR browser tests, and the `media_unittests` and
  `blink_unittests` filters for 0030-0031.

## 14. Known limits

- **8K HEVC** does not start; the cause is below Chromium (section 2.4).
- **After a seek to the very end** the previous frame can stay up to about 0.3 s (section 2.4).
- **HDR in WebGL:** BT.2020, PQ and HLG frames upload their own code values on the `texImage2D`
  path, as upstream does (section 4.3). Tone mapping is untested.
- **6K 10-bit at 120 Hz** reprojects part of the time, even with tiling (sections 5.2 and 5.3).
  90 Hz holds.
- **MSRTT** is off by default (section 5.6). The explicit resolve with `tune_small` is the default
  path.
- **72 Hz** until a per-application rate is set for "Chromium Frame" (section 6).
- **Inside the Flatpak,** Chromium's GPU sandbox is not active (section 8), and
  `steamvr-default-refresh` does nothing (section 12.3).
- **The runtime's graphics driver** shows no picture for 6K 10-bit video (section 12.2).
- **Controllers:** input sources are re-created around the Steam menu (section 9.3).
- **XR process restart:** a session requested at once from a navigated page is refused once
  (section 10.4).
- **One device:** one headset and one SteamOS version (AV1 with the iris driver of SteamOS 0.5.11).
  No Widevine.

## 15. Earlier community patches that were not ported

The community Chromium XR 157 build (FramePlayer) carries patches 0001-0017. Besides the ones
ported (0009-0011 and 0013 as 0022-0025, 0006 as 0036, 0017 as 0037; IWFDK's 0004 as 0035):

- **0001 and 0002 (sandbox broker and `/proc/self` grants) and 0003 (`getsockopt` SO_PEERCRED).**
  Probably not needed on 159, which ships a SteamVR-aware XR sandbox: its hook brokers the
  connection to SteamVR's socket and checks `VALVE_runtime_is_steamvr`. A stock Chromium 158 runs
  WebXR sandboxed on this headset, and every sandboxed WebXR result in these notes ran without
  them.
- **0005 (no depth/stencil discard on Linux).** Seen on ANGLE-GL with Zink. Not ported, since this
  build runs ANGLE on Vulkan.
- **0008, 0012, 0015, 0016 (haptics).** Left out: no video page needs vibration.
