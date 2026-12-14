#!/bin/zsh
# Makes the counter clips in media/: ffmpeg testsrc2 (the content of the project's earlier
# test clips) plus a 12-bit binary frame counter and corner markers that the page reads
# back from the sphere texture to detect repeated, skipped, cropped or scaled frames.
# Layout (fractions of W,H so any size works): 12 blocks, block b (MSB first) at
# x=(8+b*2)/64*W .. +1/64*W, y=2/32*H .. 3/32*H, white=1. A white "sync" block at
# x=34/64 (always 1) and a black one at x=36/64 (always 0) calibrate the threshold.
# Bitrates as listed below (ONLY=<substring> limits which clips are made).
# Corners: white square W/32 x H/16 top-left and top-right, black ones bottom-left
# and bottom-right, each inside a 1/128 W thick opposite-colour frame.
set -e
mkdir -p "${0:A:h}/../media"; cd "${0:A:h}/../media"
mk() { # codec W H FPS SECS pixfmt name kbps
  local codec=$1 W=$2 H=$3 R=$4 S=$5 pf=$6 name=$7 kb=$8
  local bw=$((W/64)) bh=$((H/32)) y=$((H*2/32)) f=""
  for b in {0..11}; do
    local bit=$((11-b)) x=$(( (8+b*2)*W/64 ))
    f+=",drawbox=x=${x}:y=${y}:w=${bw}:h=${bh}:color=black:t=fill,drawbox=x=${x}:y=${y}:w=${bw}:h=${bh}:color=white:t=fill:enable='eq(mod(floor(n/$((1<<bit))),2),1)'"
  done
  f+=",drawbox=x=$((34*W/64)):y=${y}:w=${bw}:h=${bh}:color=white:t=fill,drawbox=x=$((36*W/64)):y=${y}:w=${bw}:h=${bh}:color=black:t=fill"
  local cw=$((W/32)) ch=$((H/16))
  f+=",drawbox=x=0:y=0:w=${cw}:h=${ch}:color=white:t=fill,drawbox=x=$((W-cw)):y=0:w=${cw}:h=${ch}:color=white:t=fill"
  f+=",drawbox=x=0:y=$((H-ch)):w=${cw}:h=${ch}:color=black:t=fill,drawbox=x=$((W-cw)):y=$((H-ch)):w=${cw}:h=${ch}:color=black:t=fill"
  local enc
  if [[ ${codec} == hevc ]]; then enc=(-c:v libx265 -preset veryfast -b:v ${kb}k -maxrate $((kb*3/2))k -bufsize $((kb*2))k -tag:v hvc1 -x265-params log-level=error)
  else enc=(-c:v libx264 -preset veryfast -b:v ${kb}k -maxrate $((kb*3/2))k -bufsize $((kb*2))k -profile:v high); fi
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=s=${W}x${H}:r=${R}:d=${S},format=yuv420p${f}" \
    -pix_fmt ${pf} $enc -movflags +faststart "${name}.tmp.mp4" && mv "${name}.tmp.mp4" "${name}.mp4" || { echo "FAILED ${name}"; exit 1; }
  echo "made ${name}.mp4 $(wc -c < ${name}.mp4 | tr -d " ") bytes"
}
[[ -n $ONLY && $ONLY != *h264_1920* ]] || mk h264 1920 960 30 30 yuv420p ctr_h264_1920x960_30 3800
[[ -n $ONLY && $ONLY != *hevc_1920* ]] || mk hevc 1920 960 30 30 yuv420p ctr_hevc_1920x960_30 2500
[[ -n $ONLY && $ONLY != *3840* ]] || mk hevc 3840 1920 60 30 yuv420p ctr_hevc_3840x1920_60 18000
[[ -n $ONLY && $ONLY != *5760* ]] || mk hevc 5760 2880 60 30 yuv420p10le ctr_hevc_5760x2880_60_10bit 40000
[[ -n $ONLY && $ONLY != *8192* ]] || mk hevc 8192 4096 60 30 yuv420p ctr_hevc_8192x4096_60 47000
echo ALL_DONE
