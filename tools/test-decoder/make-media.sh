#!/bin/bash
# Generates the reproducer's media (synthetic test pattern, nothing downloaded).
#
#   tools/test-decoder/make-media.sh [<out dir>]
#
# Default <out dir>: media/ next to this script, where repro.py (which serves
# its own directory) expects it.
#
# MSE renditions (fragmented MP4, init.mp4 + seg-N.m4s, 1 s segments, a key
# frame per segment, 2 B-frames, 8 s, 30 fps, 8-bit 4:2:0):
#   h264_720  1280x720 H.264 High    h264_480  854x480 H.264 High
#   hevc_720  1280x720 HEVC Main     hevc_480  854x480 HEVC Main
# Switching renditions between segments changes the decoder config (new init
# segment with another resolution): Chromium flushes the decoder with an end
# of stream and re-initializes it (DecoderStream "config changed midstream").
#
# Progressive clips with an in-band resolution change (one sample description,
# parameter sets in band: avc3 / hev1), 4 s at 1280x720 then 4 s at 854x480:
#   drc_h264.mp4, drc_hevc.mp4
# and the same with only 0.2 s at 854x480 (change right before the end):
#   drcend_h264.mp4, drcend_hevc.mp4
# The container config does not change, the decoder sees a V4L2 source change
# (resolution change) in the middle of the stream.
#
# Plain progressive clips, 1280x720, 8 s: prog_h264.mp4, prog_hevc.mp4
#
# With LONG=1 also long_hevc_2160.mp4 (row long_prog_4k): 3840x2160 HEVC
# Main, 30 fps, 600 s, 3 Mbit/s target, about 350 MB; VideoToolbox on macOS (not
# bit-exact between runs), libx265 elsewhere.
set -euo pipefail
out=${1:-$(cd "$(dirname "$0")" && pwd)/media}
mkdir -p "$out"
cd "$out"

enc() { # codec -> encoder args
  if [[ $1 == h264 ]]; then
    echo "-c:v libx264 -profile:v high -preset veryfast -crf 30 -x264-params keyint=30:min-keyint=30:scenecut=0"
  else
    echo "-c:v libx265 -preset veryfast -crf 32 -x265-params keyint=30:min-keyint=30:scenecut=0:log-level=error"
  fi
}

rendition() { # name size codec
  local name=$1 size=$2 codec=$3 tag=""
  [[ $codec == hevc ]] && tag="-tag:v hvc1"
  mkdir -p "$name"
  # shellcheck disable=SC2046
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=${size}:rate=30:duration=8" \
    -pix_fmt yuv420p $(enc "$codec") $tag -bf 2 \
    -f dash -seg_duration 1 -use_template 1 -use_timeline 0 \
    -init_seg_name init.mp4 -media_seg_name 'seg-$Number$.m4s' "$name/manifest.mpd"
}

rendition h264_720 1280x720 h264
rendition h264_480 854x480 h264
rendition hevc_720 1280x720 hevc
rendition hevc_480 854x480 hevc

drc() { # codec name seconds-at-720p seconds-at-480p
  local codec=$1 name=$2 first=$3 second=$4 raw ext tag
  if [[ $codec == h264 ]]; then ext=h264; tag=avc3; else ext=hevc; tag=hev1; fi
  for part in "1280x720:$first" "854x480:$second"; do
    size=${part%%:*}
    # shellcheck disable=SC2046
    ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=${size}:rate=30:duration=${part##*:}" \
      -pix_fmt yuv420p $(enc "$codec") -bf 2 -f "$ext" "${name}_part_${size}.${ext}"
  done
  raw="${name}_${codec}.${ext}"
  cat "${name}_part_1280x720.${ext}" "${name}_part_854x480.${ext}" > "$raw"
  ffmpeg -hide_banner -loglevel error -y -r 30 -f "$ext" -i "$raw" -c copy -tag:v "$tag" \
    -movflags +faststart "${name}_${codec}.mp4"
  rm -f "$raw" "${name}_part_1280x720.${ext}" "${name}_part_854x480.${ext}"
}
for codec in h264 hevc; do
  drc "$codec" drc 4 4
  # The change 0.2 s before the end: the end of stream's drain and the
  # source change race (STOP sent before the change is signalled).
  drc "$codec" drcend 4 0.2
done

# Plain progressive clips, one resolution (seek-to-end, src swap, two players).
for codec in h264 hevc; do
  tag=""; [[ $codec == hevc ]] && tag="-tag:v hvc1"
  # shellcheck disable=SC2046
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=8" \
    -pix_fmt yuv420p $(enc "$codec") $tag -bf 2 -movflags +faststart "prog_${codec}.mp4"
done
# Annex B input for drain_probe.py: stream A = the 1280x720 rendition 0-4 s,
# stream B = the 854x480 rendition 4-8 s (what the decoder gets at the MSE
# rendition switch).
mkdir -p annexb
for codec in h264 hevc; do
  fmt=$codec; bsf=${codec}_mp4toannexb
  cat "${codec}_720/init.mp4" "${codec}_720"/seg-{1,2,3,4}.m4s > annexb/a.mp4
  cat "${codec}_480/init.mp4" "${codec}_480"/seg-{5,6,7,8}.m4s > annexb/b.mp4
  ffmpeg -hide_banner -loglevel error -y -i annexb/a.mp4 -c copy -bsf:v "$bsf" -f "$fmt" "annexb/${codec}_720.annexb"
  ffmpeg -hide_banner -loglevel error -y -i annexb/b.mp4 -c copy -bsf:v "$bsf" -f "$fmt" "annexb/${codec}_480.annexb"
  rm -f annexb/a.mp4 annexb/b.mp4
done
ls -la . ./*/ | head -60

if [[ ${LONG:-0} == 1 ]]; then
  if ffmpeg -hide_banner -encoders 2>/dev/null | grep -q hevc_videotoolbox; then
    henc=(-c:v hevc_videotoolbox -b:v 3M -g 60)
  else
    henc=(-c:v libx265 -preset ultrafast -b:v 3M -x265-params keyint=60:min-keyint=60:log-level=error)
  fi
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=3840x2160:rate=30:duration=600" \
    -pix_fmt yuv420p "${henc[@]}" -tag:v hvc1 -movflags +faststart long_hevc_2160.mp4
fi
