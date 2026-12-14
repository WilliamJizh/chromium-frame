#!/bin/bash
# Makes the self-test's clips (FFmpeg's moving testsrc2 pattern; nothing is
# downloaded) in <out dir> (default: media/ next to this script):
#
#   tools/test-selftest/make-media.sh [<out dir>]
#   ONLY=<substring> tools/test-selftest/make-media.sh   only the clips whose name has it
#
#   h264_1920x960_30.mp4         H.264 High, 8-bit, 30 fps, 12 s     hardware
#   hevc_1920x960_30.mp4         HEVC Main, 8-bit, 30 fps, 12 s      hardware
#   hevc_3840x1920_60.mp4        HEVC Main, 8-bit, 60 fps, 10 s      hardware
#   hevc_5760x2880_60_10bit.mp4  HEVC Main 10, 60 fps, 10 s          hardware
#   hevc_8192x4096_60.mp4        HEVC Main, 8-bit, 60 fps, 8 s       hardware; fails on
#                                the Steam Frame below Chromium (README.md)
#   av1_3840x1920_60.mp4         AV1 Main, 8-bit, 60 fps, 8 s        hardware (patch 0007)
#   vp9_3840x1920_30.webm        VP9 profile 0, 30 fps, 8 s          software (patch 0006)
#
# Needs ffmpeg with libx264, libx265, libsvtav1 and libvpx-vp9. The 8K and 6K
# clips take a few minutes each to encode.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/media}
mkdir -p "$out"
cd "$out"

mk() { # name size fps seconds pixfmt encoder and rate args...
  local name=$1 size=$2 fps=$3 secs=$4 pixfmt=$5; shift 5
  [[ -z ${ONLY:-} || $name == *"$ONLY"* ]] || return 0
  local tmp=".${name%.*}.tmp.${name##*.}"
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=${size}:rate=${fps}:duration=${secs}" \
    -pix_fmt "$pixfmt" "$@" "$tmp" || { rm -f -- "$tmp"; echo "FAILED $name" >&2; return 1; }
  mv -f -- "$tmp" "$name"
  echo "made $name ($(wc -c <"$name" | tr -d ' ') bytes)"
}
rate() { echo "-b:v ${1}k -maxrate $(($1 * 3 / 2))k -bufsize $(($1 * 2))k"; }
x264=(-c:v libx264 -preset veryfast -profile:v high -movflags +faststart)
x265=(-c:v libx265 -preset veryfast -tag:v hvc1 -x265-params log-level=error -movflags +faststart)

# shellcheck disable=SC2046
{
mk h264_1920x960_30.mp4        1920x960  30 12 yuv420p     "${x264[@]}" $(rate 3800)
mk hevc_1920x960_30.mp4        1920x960  30 12 yuv420p     "${x265[@]}" $(rate 2500)
mk hevc_3840x1920_60.mp4       3840x1920 60 10 yuv420p     "${x265[@]}" $(rate 18000)
mk hevc_5760x2880_60_10bit.mp4 5760x2880 60 10 yuv420p10le "${x265[@]}" $(rate 40000)
mk hevc_8192x4096_60.mp4       8192x4096 60 8  yuv420p     "${x265[@]}" $(rate 47000)
mk av1_3840x1920_60.mp4        3840x1920 60 8  yuv420p     -c:v libsvtav1 -preset 8 -b:v 16000k -movflags +faststart
mk vp9_3840x1920_30.webm       3840x1920 30 8  yuv420p     -c:v libvpx-vp9 -deadline realtime -cpu-used 8 -row-mt 1 $(rate 14000)
}
