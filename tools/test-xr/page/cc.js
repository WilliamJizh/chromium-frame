// Colour patches of the cc_*.mp4 clips (tools/make-cc-clips.sh, which has the
// same list): patch k = 0..7 covers x = (4+7k)/64*W .. +5/64*W and
// y = 22/32*H .. 25/32*H of the video frame. The values are sRGB as drawn
// before the clip was converted to Y'CbCr; a correct decoder + renderer gives
// them back within a few levels. run.py has a copy (CC_PATCHES) for the 2D
// page check and decides PASS/FAIL.
export const CC_PATCHES = [
  ['red', [200, 32, 32]], ['green', [32, 200, 32]], ['blue', [32, 32, 200]],
  ['yellow', [224, 200, 32]], ['cyan', [32, 200, 224]], ['magenta', [200, 32, 200]],
  ['grey', [128, 128, 128]], ['light', [224, 224, 224]],
];

// Centre of patch k in an image of w x h that shows the whole video frame.
export function ccPatchCentre(k, w, h) {
  return [Math.round((4 + 7 * k + 2.5) / 64 * w), Math.round(23.5 / 32 * h)];
}

// Mean RGB of a (2r+1)^2 block at each patch centre of an RGBA8 image
// (row 0 at the top unless flipY). Returns [{name, want, got}].
export function samplePatches(px, w, h, { r = 2, flipY = false } = {}) {
  return CC_PATCHES.map(([name, want], k) => {
    const [cx, cy0] = ccPatchCentre(k, w, h);
    const cy = flipY ? h - 1 - cy0 : cy0;
    const sum = [0, 0, 0];
    let n = 0;
    for (let y = Math.max(0, cy - r); y <= Math.min(h - 1, cy + r); y++) {
      for (let x = Math.max(0, cx - r); x <= Math.min(w - 1, cx + r); x++) {
        const i = (y * w + x) * 4;
        sum[0] += px[i]; sum[1] += px[i + 1]; sum[2] += px[i + 2]; n++;
      }
    }
    return { name, want, got: sum.map(s => Math.round(s / Math.max(1, n))) };
  });
}

// The video as a 2D canvas sees it (drawImage + getImageData), 960 px wide.
export function sampleVideoViaCanvas(video) {
  if (!video.videoWidth) return { error: 'video has no size yet' };
  const w = 960, h = Math.round(960 * video.videoHeight / video.videoWidth);
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const cx = c.getContext('2d', { willReadFrequently: true });
  cx.drawImage(video, 0, 0, w, h);
  let data;
  try {
    data = cx.getImageData(0, 0, w, h).data;
  } catch (e) {
    return { error: String(e) };
  }
  return { w, h, currentTime: video.currentTime, patches: samplePatches(data, w, h) };
}
