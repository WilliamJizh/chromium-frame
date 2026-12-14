# test-decoder: MSE rendition changes, seeks and drains on the V4L2 decoder

Reproduces, in the browser, the decoder cases patches 0010 and 0040 handle:
MSE rendition switches with and without seeks, seeks to the end, in-band
resolution changes, `src` swaps and two players at once. Python standard
library only on the headset; the clips are generated, nothing is downloaded.

## Run it

1. Make the media (anywhere with `ffmpeg`, `libx264` and `libx265`):

       tools/test-decoder/make-media.sh

   writes `tools/test-decoder/media/` (MSE renditions, progressive clips,
   Annex B streams for `drain_probe.py`). Another directory can be given as
   the first argument, but `repro.py` serves its own directory and the page
   loads `media/` from there, so the clips must end up in `media/` next to
   `repro.py`. `LONG=1` also makes the 600 s 4K clip for `long_prog_4k`.

2. Copy this directory (with `media/`) to any location on the headset and run
   there:

       python3 repro.py --chrome <path to chrome> --lock <lock file>

   `--lock FILE` (or `$REPRO_LOCK`) takes `flock(2)` on FILE for the whole run
   so that tools sharing the device take turns (exit 3 if it is not free within
   `--lock-wait`, default 3600 s). Without `--lock`, wrap the call in
   `flock -w <secs> <lock file> python3 repro.py ...` if anything else uses
   the device. `--rows`, `--codecs`, `--iters`, `--vmodule`, `--json` and
   `--keep-log` are described in `repro.py`'s header. Exit 0: every
   iteration passed; 1: one failed; 2: the browser did not start.

3. With `--vmodule --keep-log run.log`, `python3 count_events.py run.log`
   counts 0040's decoder events per row and codec.

`drain_probe.py` replays the decoder's ioctl sequence without a browser
(`python3 drain_probe.py --codec hevc media/annexb/hevc_720.annexb
media/annexb/hevc_480.annexb --scenario close`); it opens the decoder, so run
it under the same lock.
