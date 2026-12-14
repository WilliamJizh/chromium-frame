#!/bin/zsh
# Makes the colour-check clips media/cc_*.mp4: the counter clips' layout (see
# make-clips.sh: 12-bit frame counter at y=2/32 H, sync blocks, corner markers)
# plus eight colour patches with known sRGB values, drawn in RGB and converted
# once to Y'CbCr with BT.709 matrix, TV range, tagged BT.709 in the bitstream
# (VUI) and in the mp4 (colr box), so a correct decoder + renderer must give the
# patch colours back within a few levels.
#
# Patch k (0..7) is at x=(4+7k)/64*W .. +5/64*W, y=22/32*H .. 25/32*H; the page
# and run.py read the centre of each. Colours (R,G,B), also in page/cc.js:
#   red 200,32,32  green 32,200,32  blue 32,32,200  yellow 224,200,32
#   cyan 32,200,224  magenta 200,32,200  grey 128,128,128  light 224,224,224
# cc_*_bt2020 converts the same patches to BT.2020 primaries, BT.2020 NCL
# matrix, BT.2020 10-bit transfer (same curve as BT.709) and tags it so; a
# correct pipeline converts back to the same sRGB values. A renderer that uses
# the BT.601 matrix for BT.2020 (Chromium 159's Vulkan YCbCr sampler, see fork
# patch 0016) shifts the colours by tens of levels.
# ONLY=<substring> limits which clips are made.
set -e
mkdir -p "${0:A:h}/../media"; cd "${0:A:h}/../media"
PATCHES=(c82020 20c820 2020c8 e0c820 20c8e0 c820c8 808080 e0e0e0)
mk() { # codec W H FPS SECS pixfmt name kbps [709|2020]
  local codec=$1 W=$2 H=$3 R=$4 S=$5 pf=$6 name=$7 kb=$8 cs=${9:-709}
  local bw=$((W/64)) bh=$((H/32)) y=$((H*2/32)) f=""
  for b in {0..11}; do
    local bit=$((11-b)) x=$(( (8+b*2)*W/64 ))
    f+=",drawbox=x=${x}:y=${y}:w=${bw}:h=${bh}:color=black:t=fill,drawbox=x=${x}:y=${y}:w=${bw}:h=${bh}:color=white:t=fill:enable='eq(mod(floor(n/$((1<<bit))),2),1)'"
  done
  f+=",drawbox=x=$((34*W/64)):y=${y}:w=${bw}:h=${bh}:color=white:t=fill,drawbox=x=$((36*W/64)):y=${y}:w=${bw}:h=${bh}:color=black:t=fill"
  local cw=$((W/32)) ch=$((H/16))
  f+=",drawbox=x=0:y=0:w=${cw}:h=${ch}:color=white:t=fill,drawbox=x=$((W-cw)):y=0:w=${cw}:h=${ch}:color=white:t=fill"
  f+=",drawbox=x=0:y=$((H-ch)):w=${cw}:h=${ch}:color=black:t=fill,drawbox=x=$((W-cw)):y=$((H-ch)):w=${cw}:h=${ch}:color=black:t=fill"
  local py=$((22*H/32)) ph=$((3*H/32)) pw=$((5*W/64))
  for k in {0..7}; do
    f+=",drawbox=x=$(( (4+7*k)*W/64 )):y=${py}:w=${pw}:h=${ph}:color=0x${PATCHES[$((k+1))]}:t=fill"
  done
  local tags=(-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv)
  local x265cs="colorprim=bt709:transfer=bt709:colormatrix=bt709"
  local conv="scale=out_color_matrix=bt709:out_range=tv,format=${pf}"
  if [[ $cs == 2020 ]]; then
    tags=(-colorspace bt2020nc -color_primaries bt2020 -color_trc bt2020-10 -color_range tv)
    x265cs="colorprim=bt2020:transfer=bt2020-10:colormatrix=bt2020nc"
    conv="scale=out_color_matrix=bt709:out_range=tv,format=yuv444p10le,colorspace=all=bt2020:iall=bt709:itrc=srgb:trc=srgb:irange=tv:range=tv:format=yuv420p10,format=${pf}"
  fi
  local enc
  if [[ ${codec} == hevc ]]; then
    enc=(-c:v libx265 -preset veryfast -b:v ${kb}k -maxrate $((kb*3/2))k -bufsize $((kb*2))k -tag:v hvc1
         -x265-params "log-level=error:${x265cs}:range=limited")
  else
    enc=(-c:v libx264 -preset veryfast -b:v ${kb}k -maxrate $((kb*3/2))k -bufsize $((kb*2))k -profile:v high)
  fi
  ffmpeg -hide_banner -loglevel error -y -f lavfi \
    -i "testsrc2=s=${W}x${H}:r=${R}:d=${S},format=rgb24${f},${conv}" \
    -pix_fmt ${pf} $tags $enc -movflags +faststart+write_colr "${name}.tmp.mp4" \
    && mv "${name}.tmp.mp4" "${name}.mp4" || { echo "FAILED ${name}"; exit 1; }
  echo "made ${name}.mp4 $(wc -c < ${name}.mp4 | tr -d " ") bytes"
}
[[ -n $ONLY && $ONLY != *h264_1920* ]] || mk h264 1920 960 30 30 yuv420p cc_h264_1920x960_30 3800
[[ -n $ONLY && $ONLY != *hevc_1920x960* ]] || mk hevc 1920 960 30 30 yuv420p cc_hevc_1920x960_30 2500
[[ -n $ONLY && $ONLY != *1920x1080* ]] || mk hevc 1920 1080 30 30 yuv420p10le cc_hevc_1920x1080_30_10bit 4000
[[ -n $ONLY && $ONLY != *3840* ]] || mk hevc 3840 1920 60 30 yuv420p cc_hevc_3840x1920_60 18000
[[ -n $ONLY && $ONLY != *5760* ]] || mk hevc 5760 2880 60 30 yuv420p10le cc_hevc_5760x2880_60_10bit 40000
[[ -n $ONLY && $ONLY != *8192* ]] || mk hevc 8192 4096 60 30 yuv420p cc_hevc_8192x4096_60 47000
[[ -n $ONLY && $ONLY != *bt2020* ]] || mk hevc 1920 1080 30 30 yuv420p10le cc_hevc_1920x1080_30_10bit_bt2020 4000 2020
echo ALL_DONE
