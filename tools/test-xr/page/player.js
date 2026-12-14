// test-xr player: plays a clip as a 360 equirect video on a sphere inside an
// immersive-vr session and measures what reaches the eye buffer.
//
// URL parameters:
//   clip=media/<file>      video to play
//   variant=tex|sub|rvfc|three
//       tex   texImage2D from the <video> every XR frame (most VR players)
//       sub   texStorage2D once, texSubImage2D every XR frame
//       rvfc  texImage2D only after requestVideoFrameCallback said a new frame came
//       three three.js r187 VideoTexture (uploads on rVFC, as three does)
//       input no video: controller check (page/input.js). A head-locked panel shows live
//             button state and asks for the right controller's A, B, X, Y in turn; the
//             rest of secs is a free test. Every press is logged with its slot number.
//   Every variant with a session also records an input report (window.__xr.input:
//   per source handedness, profiles, button/axis counts, per-slot pressed/touched/
//   max value/presses, axis ranges, every press with its slot).
//   secs=25 warm=3          recording window and warm-up after the session starts
//   aa=1|0                  XRWebGLLayer antialias (three: renderer antialias)
//   fbs=<n>                 XRWebGLLayer framebufferScaleFactor (default: browser default)
//   alpha=1|0               context alpha
//   probe=1|0               read the clip's frame counter back from the video texture
//                           every XR frame (async, through a pixel-pack buffer)
//   finishEvery=45          every Nth XR frame bracket the upload with gl.finish()
//                           (0 = never) to estimate its GPU cost; those frames are
//                           excluded from the pacing statistics
//   ctr=1|0                 the clip carries the counter (default: name starts ctr_ or cc_)
//   cc=1|0                  colour check (default: name starts cc_): the eight colour
//                           patches are read from the WebGL texture (at the snap frame)
//                           and through a 2D canvas (drawImage + getImageData), and the
//                           <video> is shown 960 px wide for run.py's page screenshot.
//                           Results in result.cc; run.py decides PASS/FAIL
//   ifmt=rgba|rgba8|srgb8a8 tex/rvfc/sub: internalformat of the upload (default rgba, unsized;
//                           three r187 uses rgba8 for a VideoTexture)
//   flipy=0|1               tex/rvfc/sub: UNPACK_FLIP_Y_WEBGL (three: 1) with
//                           UNPACK_COLORSPACE_CONVERSION_WEBGL NONE (three, sRGB video)
//   t3cs=1|0                three: 0 = no sRGB decode of the video texture and no sRGB encode
//                           of the output (texture NoColorSpace, renderer LinearSRGB output);
//                           the pixels written are the same up to rounding, the shader is shorter
//   t3prec=highp|mediump    three: WebGLRenderer precision (three's default highp)
//   t3depth=1|0             three: 0 = the sphere's material without depth test or depth write
//   rawdepth=0|1|2          tex/rvfc/sub: 1 = draw the sphere with depth test and depth write
//                           (three's default for a mesh; the raw page otherwise leaves depth off);
//                           2 = depth test on, depth write off (depth read only)
//   rawinv=0|1              tex/rvfc/sub: 1 = after the draws, gl.invalidateFramebuffer(DEPTH,
//                           STENCIL) on the XR layer's framebuffer
//   t3inv=0|1               three: 1 = after render(), gl.invalidateFramebuffer(DEPTH_ATTACHMENT)
//                           on the XR layer's framebuffer (tells the GPU the depth buffer need
//                           not be written back to memory; what the browser could do itself)
//   msfbo=1|0               tex/rvfc/sub (use with aa=0): draw into the page's own 2x MSAA
//                           RGBA8 + DEPTH24_STENCIL8 framebuffer at the layer's size, resolve
//                           with blitFramebuffer into an RGBA8 texture of the same format,
//                           invalidate colour/depth/stencil of the MSAA framebuffer (the order
//                           Blink uses), then blit the result into the (non-antialiased) XR
//                           framebuffer. Emulates the browser's explicit resolve with matching
//                           formats (ANGLE can then resolve inside the render pass)
//   xdraws=N                extra cheap draws inside the XR pass, to move the pass across the
//                           driver's "too few draws" threshold (Turnip: < 5 draws -> sysmem).
//                           tex/rvfc/sub: N more drawElements of the sphere's first triangle
//                           (same program, texture and depth state), after the two eye draws:
//                           2 + N draws per pass. three: N more one-triangle meshes (same
//                           material settings as the sphere, frustumCulled off); three draws
//                           each once per eye: 2 + 2N draws per pass. Default 0
//   tq=1|0                  GPU timer queries (EXT_disjoint_timer_query_webgl2) around uploads,
//                           draws and three's render(); 0 = none (GPU time then from the GPU
//                           process). The XR frame's Vulkan passes are the same either way
//   burn=<ms>               busy-wait this long in every XR frame callback (simulates a
//                           page with heavy script; 0 = off). Shows whether the page's
//                           CPU time overlaps the GPU's (chromium-frame 0025)
// The driver calls window.__start() over DevTools with a user gesture and reads
// window.__xr.result when it is set.

import { samplePatches, sampleVideoViaCanvas } from './cc.js';
import { trackInput, startInput } from './input.js';

const q = new URLSearchParams(location.search);
const P = {
  clip: q.get('clip') || 'media/ctr_hevc_3840x1920_60.mp4',
  variant: q.get('variant') || 'tex',
  secs: +(q.get('secs') || 25),
  warm: +(q.get('warm') || 3),
  aa: q.get('aa') !== '0',
  fbs: q.get('fbs') ? +q.get('fbs') : null,
  alpha: q.get('alpha') !== '0',
  probe: q.get('probe') !== '0',
  finishEvery: +(q.get('finishEvery') ?? 45),
  proj: q.get('proj') || '360',
  // where the <video> element lives while it plays into the sphere:
  // visible (320 px in the page), hidden (display:none), detached (never in the DOM),
  // offscreen (positioned off the window), tiny (1x1 px, opacity 0)
  vid: q.get('vid') || 'visible',
  // XR frame number (within the recording) at which to grab one picture of the video texture; 0 = never
  snap: +(q.get('snap') ?? 900),
  burn: +(q.get('burn') || 0),
  ifmt: q.get('ifmt') || 'rgba',
  flipy: q.get('flipy') === '1',
  t3cs: q.get('t3cs') !== '0',
  t3prec: q.get('t3prec') || 'highp',
  t3depth: q.get('t3depth') !== '0',
  t3inv: q.get('t3inv') === '1',
  rawdepth: +(q.get('rawdepth') || 0),
  rawinv: q.get('rawinv') === '1',
  tq: q.get('tq') !== '0',
  msfbo: q.get('msfbo') === '1',
  gl: +(q.get('gl') || 2),
  dbnone: q.get('dbnone') === '1',
  churn: +(q.get('churn') || 0),
  xdraws: Math.max(0, Math.min(1000, Math.floor(+(q.get('xdraws') || 0)) || 0)),
  // ask for 'hand-tracking' as an optional session feature (as players with hand input do)
  handtracking: q.get('handtracking') === '1',
};
function burnCpu() {
  if (!(P.burn > 0)) return;
  const end = performance.now() + P.burn;
  while (performance.now() < end) { /* spin */ }
}
P.ctr = q.has('ctr') ? q.get('ctr') === '1' : /(^|\/)(ctr|cc)_/.test(P.clip);
P.cc = q.has('cc') ? q.get('cc') === '1' : /(^|\/)cc_/.test(P.clip);

const logEl = document.getElementById('log');
const log = (...a) => { logEl.textContent += a.join(' ') + '\n'; };
let v = document.getElementById('v');
if (P.vid === 'detached') { v.remove(); v = document.createElement('video'); v.playsInline = true; v.muted = true; v.preload = 'auto'; }
else if (P.vid === 'hidden') v.style.display = 'none';
else if (P.vid === 'offscreen') Object.assign(v.style, { position: 'absolute', left: '-10000px', top: '0' });
else if (P.vid === 'big') Object.assign(v.style, { position: 'absolute', left: '0', top: '0', width: '1200px', height: '600px', zIndex: '9' });
else if (P.vid === 'tiny') Object.assign(v.style, { position: 'absolute', left: '0', top: '0', width: '1px', height: '1px', opacity: '0' });
if (P.cc && P.vid === 'visible') v.style.width = '960px';
const X = window.__xr = { state: 'loading', params: P, events: [], result: null, cc: {}, timeOrigin: performance.timeOrigin };
const ev = (what, extra) => X.events.push({ t: +performance.now().toFixed(1), what, ...(extra || {}) });

v.src = P.clip;
v.loop = true;
v.muted = true;
v.addEventListener('loadedmetadata', () => ev('loadedmetadata', { w: v.videoWidth, h: v.videoHeight, dur: v.duration }));
v.addEventListener('error', () => ev('video-error', { code: v.error && v.error.code, msg: v.error && v.error.message }));
v.addEventListener('waiting', () => ev('waiting'));
v.addEventListener('stalled', () => ev('stalled'));
v.addEventListener('seeked', () => ev('seeked'));

let THREE = null;
if (P.variant === 'three') {
  import('./vendor/three.module.js').then(m => { THREE = m; ev('three-loaded', { rev: m.REVISION }); });
}

// ---------- recording state ----------
const R = {
  xr: [],       // per XR frame: [tNow, tArg, predictedDisplayTime, cbMs, upMs, uploaded(0/1), finishSample(0/1)]
  ctr: [],      // per XR frame index -> counter value read back (or null), filled async
  pix: [],      // a few full probe samples (every 90th frame) for picture checks
  upGpu: [],    // gl.finish()-bracketed upload ms (CPU wall incl. GPU)
  tq: [],       // timer-query upload GPU ms (if EXT_disjoint_timer_query_webgl2)
  tqDraw: [],
  tq3Up: [],    // three: timer-query GPU ms of renderer.render() in XR frames that uploaded
  tq3NoUp: [],  // three: same, frames without an upload
  rvfc: [],     // [now, presentedFrames, mediaTime, expectedDisplayTime, processingDuration]
  winRaf: 0,    // window.requestAnimationFrame callbacks during recording
  glErrors: {},
  vis: [],
};
let recording = false, recStart = 0, recEnd = 0, xrFrameNo = 0, recFrameNo = 0;
let pq0 = null, pq1 = null;

// window rAF counter: does the 2D page keep compositing during the session?
(function winLoop() { if (recording) R.winRaf++; requestAnimationFrame(winLoop); })();

// rVFC observer (all variants): the compositor's view of video frames.
let newFrame = false, rvfcCount = 0;
function onVideoFrame(now, md) {
  rvfcCount++;
  newFrame = true;
  if (recording) R.rvfc.push([+now.toFixed(2), md.presentedFrames, +md.mediaTime.toFixed(4), +(md.expectedDisplayTime || 0).toFixed(2), md.processingDuration ?? null]);
  v.requestVideoFrameCallback(onVideoFrame);
}
if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(onVideoFrame);

// ---------- counter probe points (texture pixel coordinates) ----------
function probePoints(W, H) {
  const pts = [];
  const y = Math.floor(2.5 * H / 32);
  for (let b = 0; b < 12; b++) pts.push([Math.floor((8 + 2 * b + 0.5) * W / 64), y]);
  pts.push([Math.floor(34.5 * W / 64), y]); // 12: sync white
  pts.push([Math.floor(36.5 * W / 64), y]); // 13: sync black
  pts.push([Math.floor(W / 64), Math.floor(H / 32)]);          // 14 TL white
  pts.push([W - 1 - Math.floor(W / 64), Math.floor(H / 32)]);  // 15 TR white
  pts.push([Math.floor(W / 64), H - 1 - Math.floor(H / 32)]);  // 16 BL black
  pts.push([W - 1 - Math.floor(W / 64), H - 1 - Math.floor(H / 32)]); // 17 BR black
  pts.push([Math.floor(W / 2), Math.floor(H / 2)]);            // 18 centre
  return pts;
}
const lum = (d, i) => (d[i * 4] * 3 + d[i * 4 + 1] * 6 + d[i * 4 + 2]) / 10;
function decodeProbe(d) {
  const white = lum(d, 12), black = lum(d, 13);
  const ok = white - black > 80;
  const thr = (white + black) / 2;
  let val = 0;
  for (let b = 0; b < 12; b++) val = (val << 1) | (lum(d, b) > thr ? 1 : 0);
  const corners = [lum(d, 14) > 160, lum(d, 15) > 160, lum(d, 16) < 70, lum(d, 17) < 70];
  let maxL = 0;
  for (let i = 0; i < 19; i++) maxL = Math.max(maxL, lum(d, i));
  return { val: ok ? val : null, sync: ok, corners, black: maxL < 16, white: +white.toFixed(0), blk: +black.toFixed(0) };
}

// ---------- GL helpers for the raw WebGL2 variants ----------
function makeSphere(segU = 96, segV = 48, r = 20) {
  const pos = [], uv = [], idx = [];
  const lonSpan = P.proj === '180' ? Math.PI : 2 * Math.PI;
  for (let j = 0; j <= segV; j++) {
    const vv = j / segV, lat = (0.5 - vv) * Math.PI;
    for (let i = 0; i <= segU; i++) {
      const u = i / segU, lon = (u - 0.5) * lonSpan;
      pos.push(r * Math.cos(lat) * Math.sin(lon), r * Math.sin(lat), -r * Math.cos(lat) * Math.cos(lon));
      uv.push(u, vv);
    }
  }
  for (let j = 0; j < segV; j++) for (let i = 0; i < segU; i++) {
    const a = j * (segU + 1) + i, b = a + segU + 1;
    idx.push(a, b, a + 1, b, b + 1, a + 1);
  }
  return { pos: new Float32Array(pos), uv: new Float32Array(uv), idx: new Uint32Array(idx) };
}
function prog(gl, vs, fs) {
  const p = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    gl.attachShader(p, s);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  return p;
}

// Async probe: readPixels of 19 single pixels into a pixel-pack buffer, fenced,
// read back a few frames later. Works on any GL texture.
function makeProber(gl, srgb = false) {
  // srgb: the probed texture has an sRGB internal format (ifmt=srgb8a8). A blit from an sRGB
  // texture into a linear RGBA8 renderbuffer is linearised (GLES 3), so the readback would be
  // the decoded values (128 -> 55), not what the upload stored; with sRGB renderbuffers the
  // blit round-trips (decode + encode) and readPixels returns the stored bytes, which are what
  // the colour targets and counter bits describe.
  const RBF = srgb ? gl.SRGB8_ALPHA8 : gl.RGBA8;
  // Each probe point is blitted (1x1, NEAREST) into one 32x1 RGBA8 renderbuffer, which is then
  // read with a single readPixels into a PBO of a ring.  Reading the video texture directly with
  // 19 readPixels per frame floods the console with "READ-usage buffer" performance warnings,
  // which count against WebGL's 256-message console cap and hide real GL errors.
  const SLOTS = 8, N = 32, BYTES = N * 4;
  const src = gl.createFramebuffer(), dst = gl.createFramebuffer();
  const rb = gl.createRenderbuffer();
  gl.bindRenderbuffer(gl.RENDERBUFFER, rb);
  gl.renderbufferStorage(gl.RENDERBUFFER, RBF, N, 1);
  gl.bindRenderbuffer(gl.RENDERBUFFER, null);
  const prevD = gl.getParameter(gl.DRAW_FRAMEBUFFER_BINDING);
  gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, dst);
  gl.framebufferRenderbuffer(gl.DRAW_FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, rb);
  gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, prevD);
  const slots = [...Array(SLOTS)].map(() => ({ pbo: (() => { const b = gl.createBuffer(); gl.bindBuffer(gl.PIXEL_PACK_BUFFER, b); gl.bufferData(gl.PIXEL_PACK_BUFFER, BYTES, gl.STREAM_READ); gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null); return b; })(), sync: null, frame: -1 }));
  let next = 0, pts = null, ptsKey = '';
  const out = new Uint8Array(BYTES);
  return {
    poll() {
      for (const s of slots) {
        if (!s.sync) continue;
        const st = gl.clientWaitSync(s.sync, 0, 0);
        if (st === gl.TIMEOUT_EXPIRED) continue;
        gl.deleteSync(s.sync); s.sync = null;
        gl.bindBuffer(gl.PIXEL_PACK_BUFFER, s.pbo);
        gl.getBufferSubData(gl.PIXEL_PACK_BUFFER, 0, out);
        gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
        const d = decodeProbe(out);
        if (s.frame >= 0) {
          R.ctr[s.frame] = d.val;
          if (s.frame % 90 === 0) R.pix.push({ f: s.frame, ...d });
          if (d.black) R.blackFrames = (R.blackFrames || 0) + 1;
          if (!d.sync) R.unreadable = (R.unreadable || 0) + 1;
          if (d.sync && !d.corners.every(Boolean)) R.badCorners = (R.badCorners || 0) + 1;
        }
      }
    },
    // flip: the texture was uploaded with UNPACK_FLIP_Y (three.js VideoTexture), so row 0 is the bottom.
    probe(tex, W, H, frame, flip = false) {
      const s = slots[next];
      if (s.sync) return false; // all slots busy: skip this frame's probe
      next = (next + 1) % SLOTS;
      const key = W + 'x' + H + (flip ? 'f' : '');
      if (ptsKey !== key) { pts = probePoints(W, H).map(([x, y]) => [x, flip ? H - 1 - y : y]); ptsKey = key; }
      const prevRead = gl.getParameter(gl.READ_FRAMEBUFFER_BINDING);
      const prevDraw = gl.getParameter(gl.DRAW_FRAMEBUFFER_BINDING);
      const scissor = gl.isEnabled(gl.SCISSOR_TEST);
      if (scissor) gl.disable(gl.SCISSOR_TEST);
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, src);
      gl.framebufferTexture2D(gl.READ_FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, dst);
      if (!X.probeDiag) X.probeDiag = { status: gl.checkFramebufferStatus(gl.READ_FRAMEBUFFER), errBefore: gl.getError(), W, H };
      for (let i = 0; i < pts.length; i++) {
        const [x, y] = pts[i];
        gl.blitFramebuffer(x, y, x + 1, y + 1, i, 0, i + 1, 1, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      }
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, dst);
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, s.pbo);
      gl.readPixels(0, 0, N, 1, gl.RGBA, gl.UNSIGNED_BYTE, 0);
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
      if (X.probeDiag.errAfter === undefined) X.probeDiag.errAfter = gl.getError();
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, prevRead);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, prevDraw);
      if (scissor) gl.enable(gl.SCISSOR_TEST);
      s.sync = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      s.frame = frame;
      return true;
    },
    // One-time picture of what the texture holds, scaled to 960 px wide (LINEAR), as a PNG data URL.
    snap(tex, W, H, flip = false) {
      const w = 960, h = Math.round(960 * H / W);
      const r2 = gl.createRenderbuffer(), f2 = gl.createFramebuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, r2);
      gl.renderbufferStorage(gl.RENDERBUFFER, RBF, w, h);
      gl.bindRenderbuffer(gl.RENDERBUFFER, null);
      const prevRead = gl.getParameter(gl.READ_FRAMEBUFFER_BINDING);
      const prevDraw = gl.getParameter(gl.DRAW_FRAMEBUFFER_BINDING);
      const scissor = gl.isEnabled(gl.SCISSOR_TEST);
      if (scissor) gl.disable(gl.SCISSOR_TEST);
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, src);
      gl.framebufferTexture2D(gl.READ_FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, f2);
      gl.framebufferRenderbuffer(gl.DRAW_FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, r2);
      gl.blitFramebuffer(0, 0, W, H, 0, 0, w, h, gl.COLOR_BUFFER_BIT, gl.LINEAR);
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, f2);
      const px = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
      const err = gl.getError();
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, prevRead);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, prevDraw);
      if (scissor) gl.enable(gl.SCISSOR_TEST);
      gl.deleteFramebuffer(f2); gl.deleteRenderbuffer(r2);
      const c = document.createElement('canvas'); c.width = w; c.height = h;
      const cx = c.getContext('2d'), img = cx.createImageData(w, h);
      // Row 0 of the texture is the top of the video (WebGL default UNPACK_FLIP_Y false), so copy in order.
      img.data.set(px);
      cx.putImageData(img, 0, 0);
      if (P.cc) X.cc.webgl = { w, h, err, frame: recFrameNo, patches: samplePatches(px, w, h, { flipY: flip }) };
      return { w, h, err, png: c.toDataURL('image/png') };
    },
  };
}

function makeTimer(gl) {
  if (!P.tq) return null;
  const ext = gl.getExtension('EXT_disjoint_timer_query_webgl2');
  if (!ext) return null;
  const pending = [];
  return {
    begin() { const qq = gl.createQuery(); gl.beginQuery(ext.TIME_ELAPSED_EXT, qq); return qq; },
    end(qq, list) { gl.endQuery(ext.TIME_ELAPSED_EXT); pending.push([qq, list]); },
    poll() {
      while (pending.length) {
        const [qq, list] = pending[0];
        if (!gl.getQueryParameter(qq, gl.QUERY_RESULT_AVAILABLE)) break;
        const disjoint = gl.getParameter(ext.GPU_DISJOINT_EXT);
        const ns = gl.getQueryParameter(qq, gl.QUERY_RESULT);
        if (!disjoint && recording) list.push(+(ns / 1e6).toFixed(3));
        gl.deleteQuery(qq); pending.shift();
      }
    },
  };
}

function glErr(gl) {
  const e = gl.getError();
  if (e) R.glErrors[e] = (R.glErrors[e] || 0) + 1;
}

// ---------- session ----------
let session = null, refSpace = null;

async function startSession(gl) {
  const optionalFeatures = ['local', ...(P.handtracking ? ['hand-tracking'] : [])];
  ev('session-request', { optionalFeatures });
  session = await navigator.xr.requestSession('immersive-vr', { optionalFeatures });
  X.enabledFeatures = session.enabledFeatures ? [...session.enabledFeatures] : null;
  ev('session-start', { enabledFeatures: X.enabledFeatures });
  // One-shot: when the first XR frame of this session is delivered (restart cost, --sessions).
  session.requestAnimationFrame(() => ev('first-xr-frame'));
  trackInput(session, X, ev);
  session.addEventListener('visibilitychange', () => { ev('xr-visibility', { s: session.visibilityState }); R.vis.push([+performance.now().toFixed(1), session.visibilityState]); });
  session.addEventListener('end', () => { ev('session-end'); X.sessionEnded = true; });
  return session;
}

function layerInfo(layer) {
  const info = { fbW: layer.framebufferWidth, fbH: layer.framebufferHeight, antialias: layer.antialias, ignoreDepthValues: layer.ignoreDepthValues };
  try { info.nativeScale = XRWebGLLayer.getNativeFramebufferScaleFactor(session); } catch (e) { info.nativeScale = String(e); }
  info.sessionFrameRate = session.frameRate ?? null;
  info.supportedFrameRates = session.supportedFrameRates ? [...session.supportedFrameRates] : null;
  info.blendMode = session.environmentBlendMode;
  info.visibility = session.visibilityState;
  info.layersApi = typeof XRWebGLBinding !== 'undefined' && !!(XRWebGLBinding.prototype.createProjectionLayer);
  info.mediaBinding = typeof XRMediaBinding !== 'undefined';
  return info;
}

function beginRecording() {
  recording = true; recStart = performance.now(); recFrameNo = 0;
  pq0 = v.getVideoPlaybackQuality();
  X.mediaTime0 = v.currentTime;
  ev('record-start');
}
function stopRecording() {
  recording = false; recEnd = performance.now();
  pq1 = v.getVideoPlaybackQuality();
  X.mediaTime1 = v.currentTime;
  ev('record-stop');
}

// Per-frame bookkeeping shared by all variants. Returns true while the run continues.
function frameTick(tArg, frame, sinceStart) {
  if (!recording && sinceStart > P.warm * 1000 && !recEnd) beginRecording();
  if (recording && performance.now() - recStart > P.secs * 1000) { stopRecording(); finishRun(); return false; }
  return true;
}

async function startRaw() {
  const canvas = document.createElement('canvas');
  const gl = canvas.getContext('webgl2', { xrCompatible: true, antialias: false, alpha: P.alpha, depth: true });
  if (!gl) throw new Error('no webgl2');
  const s = await startSession(gl);
  const layerInit = { antialias: P.aa, alpha: P.alpha, depth: !P.msfbo };
  if (P.fbs) layerInit.framebufferScaleFactor = P.fbs;
  const layer = new XRWebGLLayer(s, gl, layerInit);
  s.updateRenderState({ baseLayer: layer, depthNear: 0.1, depthFar: 100 });
  refSpace = await s.requestReferenceSpace('local');
  X.layer = layerInfo(layer);
  const dbg = gl.getExtension('WEBGL_debug_renderer_info');
  X.renderer = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : null;
  X.timerQuery = !!gl.getExtension('EXT_disjoint_timer_query_webgl2');

  const p = prog(gl, `#version 300 es
in vec3 p; in vec2 uv; uniform mat4 proj, view; out vec2 vuv;
void main(){ vuv = uv; vec4 q = view * vec4(p, 0.0); gl_Position = proj * vec4(q.xyz, 1.0); }`,
  `#version 300 es
precision mediump float; uniform sampler2D t; in vec2 vuv; out vec4 o;
void main(){ o = texture(t, vuv); }`);
  const sph = makeSphere();
  const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
  const buf = (data, loc, n) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, n, gl.FLOAT, false, 0, 0); };
  buf(sph.pos, gl.getAttribLocation(p, 'p'), 3);
  buf(sph.uv, gl.getAttribLocation(p, 'uv'), 2);
  const ib = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, sph.idx, gl.STATIC_DRAW);
  const uProj = gl.getUniformLocation(p, 'proj'), uView = gl.getUniformLocation(p, 'view');
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([40, 0, 40, 255]));
  let allocated = null; // for 'sub'
  const prober = (P.ctr || P.snap) && P.probe ? makeProber(gl, P.ifmt === 'srgb8a8') : null;
  const timer = makeTimer(gl);
  const t0 = performance.now();

  function upload() {
    if (v.readyState < 2 || !v.videoWidth) return false;
    if (P.variant === 'rvfc') { if (!newFrame) return false; newFrame = false; }
    gl.bindTexture(gl.TEXTURE_2D, tex);
    if (P.flipy) {
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
      gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    }
    const ifmt = P.ifmt === 'rgba8' ? gl.RGBA8 : P.ifmt === 'srgb8a8' ? gl.SRGB8_ALPHA8 : gl.RGBA;
    if (P.variant === 'sub') {
      const key = v.videoWidth + 'x' + v.videoHeight;
      if (allocated !== key) {
        // texStorage2D storage is immutable; a new texture would be needed on a size change.
        gl.texStorage2D(gl.TEXTURE_2D, 1, ifmt === gl.RGBA ? gl.RGBA8 : ifmt, v.videoWidth, v.videoHeight);
        allocated = key;
      }
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, gl.RGBA, gl.UNSIGNED_BYTE, v);
    } else {
      gl.texImage2D(gl.TEXTURE_2D, 0, ifmt, gl.RGBA, gl.UNSIGNED_BYTE, v);
    }
    if (P.flipy) {
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.BROWSER_DEFAULT_WEBGL);
    }
    return true;
  }

  let msT = null;
  function msTarget() {
    const w = layer.framebufferWidth, h = layer.framebufferHeight;
    if (msT && msT.w === w && msT.h === h) return msT;
    const samples = Math.min(2, gl.getParameter(gl.MAX_SAMPLES));
    const rb = (fmt) => { const r = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, r); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, fmt, w, h); return r; };
    const fbo = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, rb(gl.RGBA8));
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_STENCIL_ATTACHMENT, gl.RENDERBUFFER, rb(gl.DEPTH24_STENCIL8));
    const rtex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, rtex); gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA8, w, h);
    const rfbo = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, rfbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, rtex, 0);
    X.msfbo = { w, h, samples, status: gl.checkFramebufferStatus(gl.FRAMEBUFFER) };
    msT = { w, h, fbo, rfbo };
    return msT;
  }

  function onXRFrame(tArg, frame) {
    const tNow = performance.now();
    s.requestAnimationFrame(onXRFrame);
    if (!frameTick(tArg, frame, tNow - t0)) return;
    burnCpu();
    xrFrameNo++;
    const fi = recording ? recFrameNo++ : -1;
    if (prober) prober.poll();
    if (timer) timer.poll();
    const finishSample = recording && P.finishEvery > 0 && fi % P.finishEvery === P.finishEvery - 1;
    let upMs = NaN, uploaded = false;
    if (finishSample) gl.finish();
    const tq = timer && recording ? timer.begin() : null;
    const u0 = performance.now();
    uploaded = upload();
    const u1 = performance.now();
    if (tq) timer.end(tq, R.tq);
    if (finishSample) { gl.finish(); if (uploaded) R.upGpu.push(+(performance.now() - u0).toFixed(3)); }
    if (uploaded) upMs = u1 - u0;
    // flipy=1 uploads with UNPACK_FLIP_Y: row 0 of the texture is the bottom of the video.
    if (prober && P.ctr && fi >= 0 && v.videoWidth) prober.probe(tex, v.videoWidth, v.videoHeight, fi, P.flipy);
    if (prober && P.snap && fi === P.snap && v.videoWidth) X.snap = prober.snap(tex, v.videoWidth, v.videoHeight, P.flipy);

    const pose = frame.getViewerPose(refSpace);
    const ms = P.msfbo ? msTarget() : null;
    gl.bindFramebuffer(gl.FRAMEBUFFER, ms ? ms.fbo : layer.framebuffer);
    gl.clearColor(0.1, 0, 0.1, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT | (ms ? gl.STENCIL_BUFFER_BIT : 0));
    if (pose) {
      const tqd = timer && recording ? timer.begin() : null;
      if (P.rawdepth) { gl.enable(gl.DEPTH_TEST); gl.depthMask(P.rawdepth === 1); gl.depthFunc(gl.LEQUAL); }
      gl.useProgram(p); gl.bindVertexArray(vao);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
      for (const view of pose.views) {
        const vp = layer.getViewport(view);
        gl.viewport(vp.x, vp.y, vp.width, vp.height);
        gl.uniformMatrix4fv(uProj, false, view.projectionMatrix);
        gl.uniformMatrix4fv(uView, false, view.transform.inverse.matrix);
        gl.drawElements(gl.TRIANGLES, sph.idx.length, gl.UNSIGNED_INT, 0);
      }
      // xdraws: separate draw calls of one small triangle, in the last eye's viewport
      for (let k = 0; k < P.xdraws; k++) gl.drawElements(gl.TRIANGLES, 3, gl.UNSIGNED_INT, 0);
      if (P.rawdepth) { gl.disable(gl.DEPTH_TEST); gl.depthMask(true); }
      if (P.rawinv) gl.invalidateFramebuffer(gl.FRAMEBUFFER, [gl.DEPTH_ATTACHMENT, gl.STENCIL_ATTACHMENT]);
      if (tqd) timer.end(tqd, R.tqDraw);
    } else if (recording) R.noPose = (R.noPose || 0) + 1;
    if (ms) {
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, ms.fbo);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, ms.rfbo);
      gl.blitFramebuffer(0, 0, ms.w, ms.h, 0, 0, ms.w, ms.h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, ms.fbo);
      gl.invalidateFramebuffer(gl.FRAMEBUFFER, [gl.COLOR_ATTACHMENT0, gl.DEPTH_ATTACHMENT, gl.STENCIL_ATTACHMENT]);
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, ms.rfbo);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, layer.framebuffer);
      gl.blitFramebuffer(0, 0, ms.w, ms.h, 0, 0, ms.w, ms.h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    }
    if (recording && fi % 60 === 0) glErr(gl);
    const pdt = frame.predictedDisplayTime;
    if (fi >= 0) R.xr.push([+tNow.toFixed(2), +tArg.toFixed(2), pdt != null ? +pdt.toFixed(2) : null, +(performance.now() - tNow).toFixed(3), uploaded ? +upMs.toFixed(3) : null, uploaded ? 1 : 0, finishSample ? 1 : 0]);
  }
  s.requestAnimationFrame(onXRFrame);
}

async function startThree() {
  for (let i = 0; i < 50 && !THREE; i++) await new Promise(r => setTimeout(r, 100));
  if (!THREE) throw new Error('three.js did not load');
  const s = await startSession(null);
  const renderer = new THREE.WebGLRenderer({ antialias: P.aa, alpha: P.alpha, precision: P.t3prec });
  if (!P.t3cs) renderer.outputColorSpace = THREE.LinearSRGBColorSpace;
  renderer.xr.enabled = true;
  renderer.xr.setReferenceSpaceType('local');
  if (P.fbs) renderer.xr.setFramebufferScaleFactor(P.fbs);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(90, 1, 0.1, 100);
  const geo = new THREE.SphereGeometry(20, 96, 48);
  geo.scale(-1, 1, 1);
  const vt = new THREE.VideoTexture(v);
  vt.colorSpace = P.t3cs ? THREE.SRGBColorSpace : THREE.NoColorSpace;
  const mat = new THREE.MeshBasicMaterial({ map: vt });
  if (!P.t3depth) { mat.depthTest = false; mat.depthWrite = false; }
  scene.add(new THREE.Mesh(geo, mat));
  if (P.xdraws) {
    // One small triangle 10 m ahead of the start pose, inside the sphere; each mesh is its
    // own draw call per eye. Same material settings (depth as the sphere's).
    const tri = new THREE.BufferGeometry();
    tri.setAttribute('position', new THREE.Float32BufferAttribute([-0.01, 0, -10, 0.01, 0, -10, 0, 0.01, -10], 3));
    const xm = new THREE.MeshBasicMaterial({ color: 0x202020 });
    if (!P.t3depth) { xm.depthTest = false; xm.depthWrite = false; }
    for (let k = 0; k < P.xdraws; k++) {
      const m = new THREE.Mesh(tri, xm);
      m.frustumCulled = false;
      scene.add(m);
    }
  }
  await renderer.xr.setSession(s);
  const gl = renderer.getContext();
  await new Promise(r => s.requestAnimationFrame(() => r()));
  const bl = s.renderState.baseLayer;
  X.layer = bl ? layerInfo(bl) : { projectionLayer: true, layers: s.renderState.layers && s.renderState.layers.length };
  X.layer.three = THREE.REVISION;
  const prober = (P.ctr || P.snap) && P.probe ? makeProber(gl) : null;
  const timer3 = makeTimer(gl);
  X.timerQuery = !!timer3;
  const t0 = performance.now();
  renderer.setAnimationLoop((tArg, frame) => {
    const tNow = performance.now();
    if (!frame) return;
    if (!frameTick(tArg, frame, tNow - t0)) { renderer.setAnimationLoop(null); return; }
    burnCpu();
    const fi = recording ? recFrameNo++ : -1;
    if (prober) prober.poll();
    const willUpload = vt.version !== (renderer.properties.get(vt).__version);
    if (timer3) timer3.poll();
    const tq3 = timer3 && recording ? timer3.begin() : null;
    const u0 = performance.now();
    renderer.render(scene, camera);
    if (P.t3inv && s.renderState.baseLayer) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, s.renderState.baseLayer.framebuffer);
      gl.invalidateFramebuffer(gl.FRAMEBUFFER, [gl.DEPTH_ATTACHMENT]);
      if (recording && fi % 60 === 0) glErr(gl);
    }
    const u1 = performance.now();
    if (tq3) timer3.end(tq3, willUpload ? R.tq3Up : R.tq3NoUp);
    const props = renderer.properties.get(vt);
    if (!X.threeTex && props.__webglTexture && fi > 5) {
      X.threeTex = { version: vt.version, propsVersion: props.__version, keys: Object.keys(props).join(','), colorSpace: vt.colorSpace, img: vt.image && vt.image.tagName };
    }
    if (prober && P.ctr && fi >= 0 && props.__webglTexture && v.videoWidth) prober.probe(props.__webglTexture, v.videoWidth, v.videoHeight, fi, vt.flipY);
    if (prober && P.snap && fi === P.snap && props.__webglTexture && v.videoWidth) X.snap = prober.snap(props.__webglTexture, v.videoWidth, v.videoHeight, vt.flipY);
    if (recording && fi % 60 === 0) glErr(gl);
    const pdt = frame.predictedDisplayTime;
    // three uploads inside render(): upMs here is the whole render() call.
    if (fi >= 0) R.xr.push([+tNow.toFixed(2), +tArg.toFixed(2), pdt != null ? +pdt.toFixed(2) : null, +(performance.now() - tNow).toFixed(3), +(u1 - u0).toFixed(3), willUpload ? 1 : 0, 0]);
  });
}

// ---------- statistics ----------
function stats(a) {
  const s = a.filter(x => x != null && !Number.isNaN(x)).sort((x, y) => x - y);
  if (!s.length) return null;
  const pct = p => s[Math.min(s.length - 1, Math.floor(p * s.length))];
  return { n: s.length, mean: +(s.reduce((x, y) => x + y, 0) / s.length).toFixed(3), p50: pct(0.5), p95: pct(0.95), p99: pct(0.99), max: s[s.length - 1] };
}
const r3 = x => x == null ? null : +x.toFixed(3);

// On-screen duration of each video frame (same algorithm as cadence() in tools/summarize.py).
// A run = consecutive XR frames whose texture showed the same counter value; counted only when
// bounded by read values on both sides (unread probes inside a run count as its value), first and
// last run left out. Refreshes per run use the rAF timestamps (Chromium derives them from the
// runtime's predicted display times). judder = share of video frames whose duration differs from
// the most common one (60 fps at 90 Hz: ~0.5 by construction, at 120 Hz: 0); offPattern = share
// whose refresh count is neither floor nor ceil of Hz/fps.
// Display period (ms) from per-XR-frame display timestamps: the median step, refined as the whole
// span / refreshes in it (rAF timestamps are rounded to 0.1 ms).
function displayPeriodMs(t) {
  const deltas = [];
  for (let i = 1; i < t.length; i++) if (t[i] != null && t[i - 1] != null && t[i] > t[i - 1]) deltas.push(t[i] - t[i - 1]);
  if (!deltas.length) return null;
  deltas.sort((a, b) => a - b);
  let period = deltas[Math.floor(deltas.length / 2)];
  const known = t.filter(x => x != null);
  const steps = deltas.reduce((a, d) => a + Math.max(1, Math.round(d / period)), 0);
  if (known.length > 1 && steps) period = (known[known.length - 1] - known[0]) / steps;
  return period;
}
const displayTimes = xr => xr.map(f => f[2] != null ? f[2] : f[1]);

function cadenceOf(xr, ctr, fps) {
  const n = Math.min(xr.length, ctr.length);
  if (n < 3) return null;
  const t = displayTimes(xr.slice(0, n));
  const period = displayPeriodMs(t);
  if (!period) return null;
  const hz = 1000 / period;
  const runs = [];
  let cur = null, len = 0, start = -1, clean = false, pending = 0;
  for (let i = 0; i < n; i++) {
    const c = ctr[i];
    if (c == null) { if (cur != null) pending++; continue; }
    if (cur == null) { cur = c; len = 1; start = i; clean = false; continue; }
    if (c === cur) { len += 1 + pending; pending = 0; continue; }
    const edgeUnknown = pending > 0;
    if (clean && !edgeUnknown) runs.push([len, t[i] != null && t[start] != null ? Math.round((t[i] - t[start]) / period) : null]);
    cur = c; len = 1; start = i; clean = !edgeUnknown; pending = 0;
  }
  if (!runs.length) return null;
  const hx = {}, hr = {};
  for (const [l, r] of runs) { hx[l] = (hx[l] || 0) + 1; if (r != null) hr[r] = (hr[r] || 0) + 1; }
  const mode = h => { let best = null; for (const k of Object.keys(h).map(Number)) if (best == null || h[k] > h[best] || (h[k] === h[best] && k < best)) best = k; return best; };
  const mx = mode(hx), mr = mode(hr);
  const ratio = fps ? hz / fps : null;
  const ideal = !ratio ? [] : Math.abs(ratio - Math.round(ratio)) < 0.02 ? [Math.round(ratio)] : [Math.floor(ratio), Math.floor(ratio) + 1];
  const nr = Object.values(hr).reduce((a, b) => a + b, 0);
  const sumIf = (h, f) => Object.keys(h).map(Number).filter(f).reduce((a, k) => a + h[k], 0);
  return {
    refreshHz: +hz.toFixed(1), videoFps: fps, videoFrames: runs.length,
    xrFramesPerVideoFrame: hx, refreshesPerVideoFrame: hr,
    judder: +(sumIf(hx, k => k !== mx) / runs.length).toFixed(4),
    judderRefreshes: nr ? +(sumIf(hr, k => k !== mr) / nr).toFixed(4) : null,
    idealRefreshes: ideal,
    offPattern: nr && ideal.length ? +(sumIf(hr, k => !ideal.includes(k)) / nr).toFixed(4) : null,
    sequence: runs.slice(0, 60).map(r => Math.min(r[0], 9)).join(''),
  };
}

function summarize() {
  const dur = (recEnd - recStart) / 1000;
  const xr = R.xr;
  // intervals between consecutive XR callbacks; drop those touching a gl.finish() sample
  const iv = [], ivAll = [];
  for (let i = 1; i < xr.length; i++) {
    const d = xr[i][0] - xr[i - 1][0];
    ivAll.push(d);
    if (!xr[i][6] && !xr[i - 1][6]) iv.push(d);
  }
  const ivp = []; // from predictedDisplayTime
  for (let i = 1; i < xr.length; i++) if (xr[i][2] != null && xr[i - 1][2] != null) ivp.push(xr[i][2] - xr[i - 1][2]);
  const intervalStats = stats(iv);
  const ups = xr.filter(f => f[5]).length;
  // video cadence from the counter read back from the texture
  let cad = null;
  if (P.ctr && P.probe) {
    const vals = R.ctr;
    const fps = X.clipFps || 60;
    let seen = 0, unique = 0, skipped = 0, backwards = 0, repeats = [], run = 1, prev = null, loops = 0;
    const totalFrames = Math.round((X.clipDur || 30) * fps);
    for (let i = 0; i < xr.length; i++) {
      const c = vals[i];
      if (c == null) continue;
      seen++;
      if (prev == null) { prev = c; unique = 1; continue; }
      if (c === prev) { run++; continue; }
      repeats.push(run); run = 1;
      let d = (c - prev + 4096) % 4096;
      if (c < 8 && prev > totalFrames - 8) { loops++; d = (c + totalFrames - prev); }
      if (d > 2048) backwards++;
      else { unique++; if (d > 1) skipped += d - 1; }
      prev = c;
    }
    repeats.push(run);
    const hist = {};
    for (const r of repeats) hist[r] = (hist[r] || 0) + 1;
    cad = {
      probedFrames: seen, uniqueVideoFrames: unique, uniquePerSec: r3(unique / dur),
      expectedVideoFrames: Math.round(fps * dur), skippedVideoFrames: skipped, backwardsSteps: backwards, loops,
      repeatRunHistogram: hist,
      cadence: cadenceOf(xr, R.ctr, fps),
      blackProbes: R.blackFrames || 0, unreadableProbes: R.unreadable || 0, badCornerProbes: R.badCorners || 0,
      samples: R.pix.slice(0, 12),
    };
  }
  const rv = R.rvfc;
  let rvs = null;
  if (rv.length > 1) {
    const fps = X.clipFps || 60;
    const md = [], gaps = [];
    for (let i = 1; i < rv.length; i++) { md.push(rv[i][2] - rv[i - 1][2]); gaps.push(rv[i][0] - rv[i - 1][0]); }
    let skippedByMediaTime = 0;
    for (const m of md) { const n = Math.round(m * fps); if (n > 1 && n < fps) skippedByMediaTime += n - 1; }
    rvs = {
      callbacks: rv.length, callbacksPerSec: r3(rv.length / dur),
      presentedFramesDelta: rv[rv.length - 1][1] - rv[0][1],
      presentedPerSec: r3((rv[rv.length - 1][1] - rv[0][1]) / dur),
      mediaTimeAdvance: r3(rv[rv.length - 1][2] - rv[0][2]),
      skippedByMediaTime, callbackGapMs: stats(gaps), mediaTimeDeltaMs: stats(md.map(x => x * 1000)),
    };
  }
  return {
    durationS: r3(dur),
    xr: {
      frames: xr.length, fps: r3(xr.length / dur), intervalMs: intervalStats, intervalAllMs: stats(ivAll),
      predictedDisplayIntervalMs: stats(ivp), callbackCpuMs: stats(xr.map(f => f[3])),
      // display rate the session ran at, from the median rAF timestamp step (derived from the
      // runtime's predicted display times)
      refreshHz: (() => { const p = displayPeriodMs(displayTimes(xr)); return p ? +(1000 / p).toFixed(1) : null; })(),
      noPose: R.noPose || 0,
    },
    upload: { count: ups, perSec: r3(ups / dur), cpuMs: stats(xr.map(f => f[4])), finishBracketMs: stats(R.upGpu), timerQueryMs: stats(R.tq), drawTimerQueryMs: stats(R.tqDraw),
              threeRenderGpuMs: R.tq3Up.length || R.tq3NoUp.length ? { withUpload: stats(R.tq3Up), withoutUpload: stats(R.tq3NoUp) } : undefined },
    videoCadence: cad,
    rvfc: rvs,
    playbackQuality: pq0 && pq1 ? { dropped: pq1.droppedVideoFrames - pq0.droppedVideoFrames, total: pq1.totalVideoFrames - pq0.totalVideoFrames, corrupted: (pq1.corruptedVideoFrames || 0) - (pq0.corruptedVideoFrames || 0) } : null,
    mediaTimeAdvance: r3(X.mediaTime1 - X.mediaTime0),
    windowRafPerSec: r3(R.winRaf / dur),
    glErrors: R.glErrors,
    xrVisibility: R.vis,
  };
}

function finishRun() {
  const res = { params: P, cc: X.cc, layer: X.layer, msfbo: X.msfbo, probeDiag: X.probeDiag, snap: X.snap, threeTex: X.threeTex, renderer: X.renderer, timerQuery: X.timerQuery, video: { w: v.videoWidth, h: v.videoHeight, duration: v.duration, fps: X.clipFps }, summary: null, events: X.events };
  try { res.summary = summarize(); } catch (e) { res.summaryError = String(e && e.stack || e); }
  res.raw = { xr: R.xr, ctr: R.ctr.slice(0, R.xr.length), rvfc: R.rvfc };
  X.result = res;
  X.state = 'done';
  log('done', JSON.stringify(res.summary && res.summary.xr));
  try { session && session.end(); } catch (e) { /* already ended */ }
}

// Colour check through a 2D canvas, a few seconds into the recording.
function scheduleCanvasCheck() {
  if (!P.cc) return;
  setTimeout(() => {
    try { X.cc.canvas = sampleVideoViaCanvas(v); } catch (e) { X.cc.canvas = { error: String(e) }; }
    ev('cc-canvas');
  }, (P.warm + Math.min(5, P.secs / 2)) * 1000);
}

// 'heavy' variant: no XR session and no video. A heavy 2D page: long text with generated
// images (decoded and composited), a CSS animation (transform + blur + shadow) and a canvas
// animation, the window scrolled continuously by `scroll` px per frame (wraps at the end).
// Records the window's requestAnimationFrame intervals for `secs` after `warm`.
async function startHeavy() {
  v.pause(); v.style.display = 'none';
  const W = Math.max(800, Math.min(1600, innerWidth - 40));
  const imgs = [];
  for (let i = 0; i < 12; i++) {
    const c = document.createElement('canvas'); c.width = 1280; c.height = 720;
    const g = c.getContext('2d');
    const gr = g.createLinearGradient(0, 0, 1280, 720);
    gr.addColorStop(0, `hsl(${i * 30},70%,40%)`); gr.addColorStop(1, `hsl(${i * 30 + 120},70%,60%)`);
    g.fillStyle = gr; g.fillRect(0, 0, 1280, 720);
    for (let k = 0; k < 400; k++) {
      g.fillStyle = `hsla(${(k * 37 + i * 11) % 360},80%,50%,0.5)`;
      g.beginPath(); g.arc((k * 97) % 1280, (k * 53) % 720, 10 + (k % 40), 0, 2 * Math.PI); g.fill();
    }
    imgs.push(await new Promise(r => c.toBlob(b => r(URL.createObjectURL(b)), 'image/jpeg', 0.9)));
  }
  const words = 'lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et dolore magna aliqua'.split(' ');
  const main = document.createElement('div');
  main.style.cssText = `width:${W}px;font:18px/1.5 serif;color:#ddd;background:#222;padding:20px`;
  for (let i = 0; i < 300; i++) {
    const para = document.createElement('p');
    let t = ''; for (let k = 0; k < 120; k++) t += words[(i * 7 + k * 3) % words.length] + ' ';
    para.textContent = `${i}. ${t}`;
    main.appendChild(para);
    if (i % 8 === 0) {
      const im = document.createElement('img'); im.src = imgs[(i / 8) % imgs.length];
      im.style.cssText = `width:${W - 40}px;height:auto;display:block;border-radius:12px`;
      main.appendChild(im);
    }
  }
  document.body.appendChild(main);
  const st = document.createElement('style');
  st.textContent = '@keyframes hv{from{transform:rotate(0deg) scale(1)}50%{transform:rotate(180deg) scale(1.3)}to{transform:rotate(360deg) scale(1)}}'
    + '.hvbox{position:fixed;right:60px;top:60px;width:240px;height:240px;border-radius:30px;'
    + 'background:linear-gradient(45deg,#f06,#48f);box-shadow:0 0 60px 20px rgba(255,255,255,.4);filter:blur(2px);'
    + 'animation:hv 3s linear infinite;z-index:5}';
  document.head.appendChild(st);
  const box = document.createElement('div'); box.className = 'hvbox'; document.body.appendChild(box);
  const cv = document.createElement('canvas'); cv.width = 640; cv.height = 400;
  cv.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:5;border:1px solid #888';
  document.body.appendChild(cv);
  const g = cv.getContext('2d');
  X.heavy = { width: W, height: document.documentElement.scrollHeight, images: imgs.length };
  X.state = 'running';
  const iv = []; let last = null, rec = false, frames = 0;
  const scrollPx = +(q.get('scroll') || 8);
  const tick = (t) => {
    frames++;
    g.fillStyle = '#000'; g.fillRect(0, 0, 640, 400);
    for (let k = 0; k < 300; k++) {
      g.fillStyle = `hsl(${(k * 3 + frames) % 360},80%,55%)`;
      const a = frames * 0.02 + k * 0.1;
      g.beginPath(); g.arc(320 + Math.cos(a) * (40 + k * 0.9), 200 + Math.sin(a * 1.3) * (30 + k * 0.5), 6, 0, 2 * Math.PI); g.fill();
    }
    if (scrollY + innerHeight + scrollPx >= document.documentElement.scrollHeight) scrollTo(0, 0); else scrollBy(0, scrollPx);
    if (rec && last !== null) iv.push(t - last);
    last = t;
    if (X.state === 'running') requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  setTimeout(() => {
    rec = true; recStart = performance.now(); ev('record-start');
    setTimeout(() => {
      rec = false; recEnd = performance.now(); ev('record-stop');
      const srt = iv.slice().sort((a, b) => a - b);
      const pct = (p) => srt.length ? +srt[Math.min(srt.length - 1, Math.floor(p * srt.length))].toFixed(2) : null;
      const med = pct(0.5);
      const secs = (recEnd - recStart) / 1000;
      X.result = { params: P, heavy: X.heavy, events: X.events, summary: { durationS: +secs.toFixed(3),
        raf: { frames: iv.length, fps: +(iv.length / secs).toFixed(2), p50: med, p90: pct(0.9), p95: pct(0.95), p99: pct(0.99),
               max: srt.length ? +srt[srt.length - 1].toFixed(2) : null,
               over1_5x: iv.filter(x => med && x > 1.5 * med).length, over50ms: iv.filter(x => x > 50).length,
               meanMs: iv.length ? +(iv.reduce((a, b) => a + b, 0) / iv.length).toFixed(3) : null } } };
      X.state = 'done';
    }, P.secs * 1000);
  }, P.warm * 1000);
  return 'running';
}

// 'check' variant (browser drawing-buffer checks, e.g. fork patch 0032): an XR session with no
// video drawing, on a WebGL 2 context or, with gl=1, a WebGL 1 context; antialias/alpha/fbs as
// for the raw variants. Every XR frame the page clears its framebuffer to a colour of its own
// (green, alpha 1), and records gl.getError() at the start of the next frame (errors from the
// browser's own calls on the context at frame end show up there too: a rejected resolve or
// copy is INVALID_OPERATION). Optional:
//   dbnone=1  the first recorded frame clears to green and then calls drawBuffers([NONE]) on
//             the XR framebuffer (Blink cannot undo that: on the opaque framebuffer, which has
//             no WebGL attachments, it sends NONE for every later drawBuffers() too). Every
//             later frame clears depth only and reads the framebuffer centre (readPixels inside
//             the frame). The browser clears the colour at frame start, so it must read 0,0,0
//             (alpha 0, or 255 for alpha=0), not the green of the first frame (stale).
//             WebGL 1 needs WEBGL_draw_buffers (else 'unsupported'). A multisampled framebuffer
//             (explicit resolve, i.e. MSRTT extensions off and aa=1) cannot be read: those
//             frames count as dbnone.unreadable (readError = the GL error), not as checks.
//   churn=N   every second, replace the session's base layer with a new XRWebGLLayer (N times);
//             window.gc() every second while the run lasts when the browser has it
//             (--js-flags=--expose-gc); a FinalizationRegistry counts the replaced layers that
//             were collected (churn.collected). run.py samples the GPU process's memory over
//             the run (result gpuMem) when churn is set.
// Result summary.check: {frames, glErrors: {code: count}, dbnone: {checks, stale, sample},
// churn: {done}}.
async function startCheck() {
  v.pause(); v.style.display = 'none';
  const canvas = document.createElement('canvas');
  const attrs = { xrCompatible: true, antialias: false, alpha: P.alpha, depth: true };
  const gl = canvas.getContext(P.gl === 1 ? 'webgl' : 'webgl2', attrs);
  if (!gl) throw new Error(`no ${P.gl === 1 ? 'webgl' : 'webgl2'} context`);
  const s = await startSession(gl);
  const layerInit = { antialias: P.aa, alpha: P.alpha, depth: true };
  if (P.fbs) layerInit.framebufferScaleFactor = P.fbs;
  let layer = new XRWebGLLayer(s, gl, layerInit);
  s.updateRenderState({ baseLayer: layer, depthNear: 0.1, depthFar: 100 });
  refSpace = await s.requestReferenceSpace('local');
  X.layer = layerInfo(layer);
  const dbg = gl.getExtension('WEBGL_debug_renderer_info');
  X.renderer = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : null;
  let drawBuffers = null, dbSet = false;
  if (P.dbnone) {
    if (P.gl === 1) {
      const e = gl.getExtension('WEBGL_draw_buffers');
      if (e) drawBuffers = (b) => e.drawBuffersWEBGL(b);
    } else drawBuffers = (b) => gl.drawBuffers(b);
  }
  const C = { frames: 0, glErrors: {}, dbnone: P.dbnone ? (drawBuffers ? { checks: 0, stale: 0, sample: null } : 'unsupported') : undefined,
              churn: P.churn ? { done: 0, errors: [], collected: 0 } : undefined };
  // Counts replaced layers whose JS wrapper the GC has collected (then the C++ XRWebGLLayer
  // goes in the same sweep, and its destructor releases the drawing buffer): tells a leak in
  // the browser's teardown apart from layers that were never collected.
  const fin = P.churn && typeof FinalizationRegistry === 'function'
    ? new FinalizationRegistry(() => { C.churn.collected++; ev('layer-collected', { n: C.churn.collected }); }) : null;
  if (P.churn && typeof window.gc === 'function') {
    const gcTimer = setInterval(() => { if (X.state === 'done') clearInterval(gcTimer); else window.gc(); }, 1000);
  }
  const px = new Uint8Array(4);
  let lastChurn = 0;
  const t0 = performance.now();
  const onFrame = (t, frame) => {
    s.requestAnimationFrame(onFrame);
    for (let e = gl.getError(), k = 0; e !== gl.NO_ERROR && k < 8; e = gl.getError(), k++) {
      if (recording) C.glErrors[e] = (C.glErrors[e] || 0) + 1;
    }
    const since = performance.now() - t0;
    if (!recording && since > P.warm * 1000 && !recEnd) { recording = true; recStart = performance.now(); ev('record-start'); }
    if (recording && performance.now() - recStart > P.secs * 1000) {
      recording = false; recEnd = performance.now(); ev('record-stop');
      X.result = { params: P, layer: X.layer, renderer: X.renderer, events: X.events,
                   summary: { durationS: +((recEnd - recStart) / 1000).toFixed(3), check: C } };
      X.state = 'done';
      try { s.end(); } catch (e) { /* already ended */ }
      return;
    }
    if (recording) C.frames++;
    if (P.churn && recording && C.churn.done < P.churn && performance.now() - lastChurn > 1000) {
      lastChurn = performance.now();
      try {
        if (fin) fin.register(layer, 0);
        layer = new XRWebGLLayer(s, gl, layerInit);
        s.updateRenderState({ baseLayer: layer });
        C.churn.done++;
        ev('churn', { n: C.churn.done });
      } catch (e) { C.churn.errors.push(String(e)); }
      return; // the new layer takes effect next frame
    }
    const base = s.renderState.baseLayer;
    gl.bindFramebuffer(gl.FRAMEBUFFER, base.framebuffer);
    if (drawBuffers && dbSet) {
      gl.clear(gl.DEPTH_BUFFER_BIT);
      while (gl.getError() !== gl.NO_ERROR) { /* errors before the read were counted at frame start */ }
      gl.readPixels(base.framebufferWidth >> 1, base.framebufferHeight >> 1, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      const re = gl.getError();
      if (re !== gl.NO_ERROR) {
        // A multisampled XR framebuffer (explicit resolve: a multisampled renderbuffer) cannot be
        // read; only an implicit-resolve (MSRTT) or aa=0 framebuffer can.
        C.dbnone.unreadable = (C.dbnone.unreadable || 0) + 1; C.dbnone.readError = re;
        return;
      }
      C.dbnone.checks++;
      if (px[0] || px[1] || px[2]) { C.dbnone.stale++; C.dbnone.sample = Array.from(px); }
      else if (!C.dbnone.sample) C.dbnone.sample = Array.from(px);
      return;
    }
    gl.clearColor(0, 0.8, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (drawBuffers && recording) { drawBuffers([gl.NONE]); dbSet = true; ev('dbnone-set'); }
  };
  s.requestAnimationFrame(onFrame);
  X.state = 'running';
  return 'running';
}

// 'flat' variant: no XR session; the <video> plays in the 2D page only (is the decoder itself fine?).
async function startFlat(playing) {
  Object.assign(v.style, { width: '1200px' });
  const t0 = performance.now();
  const timedOut = await Promise.race([playing.then(() => false), new Promise(r => setTimeout(() => r(true), 20000))]);
  ev(timedOut ? 'flat-not-playing' : 'flat-playing', { afterMs: Math.round(performance.now() - t0) });
  X.state = 'running';
  if (!timedOut) scheduleCanvasCheck();
  setTimeout(() => {
    pq0 = v.getVideoPlaybackQuality(); recording = true; recStart = performance.now(); ev('record-start');
    setTimeout(() => {
      recording = false; recEnd = performance.now(); pq1 = v.getVideoPlaybackQuality(); ev('record-stop');
      const secs = (recEnd - recStart) / 1000, rv = R.rvfc;
      X.result = { params: P, flat: true, cc: X.cc, events: X.events, readyState: v.readyState, currentTime: v.currentTime,
        error: timedOut ? `video did not start playing in 20 s: readyState=${v.readyState}` : undefined,
        summary: { durationS: +secs.toFixed(3),
          rvfc: { callbacks: rv.length, callbacksPerSec: +(rv.length / secs).toFixed(3),
                  presentedFramesDelta: rv.length ? rv[rv.length - 1][1] - rv[0][1] : 0,
                  mediaTimeAdvance: rv.length ? +(rv[rv.length - 1][2] - rv[0][2]).toFixed(3) : 0 },
          playbackQuality: { dropped: pq1.droppedVideoFrames - pq0.droppedVideoFrames, total: pq1.totalVideoFrames - pq0.totalVideoFrames } } };
      X.state = 'done';
    }, P.secs * 1000);
  }, (timedOut ? 0 : P.warm) * 1000);
  return 'running';
}

window.__start = async function () {
  if (X.state !== 'loading' && X.state !== 'ready') return 'already ' + X.state;
  X.state = 'starting';
  try {
    if (P.variant === 'heavy') return await startHeavy();
    if (!navigator.xr) throw new Error('no navigator.xr');
    if (P.variant === 'check') return await startCheck();
    if (P.variant === 'input') { v.pause(); v.removeAttribute('src'); v.style.display = 'none'; return await startInput({ X, P, ev, log, startSession }); }
    ev('supported-check');
    X.supported = await navigator.xr.isSessionSupported('immersive-vr');
    ev('supported', { v: X.supported });
    const m = P.clip.match(/_(\d+)(?:_10bit)?\.(mp4|webm)$/);
    X.clipFps = m ? +m[1] : 60;
    const playing = v.play().catch(e => ev('play-error', { e: String(e) }));
    if (P.variant === 'flat') return startFlat(playing);
    if (P.variant === 'three') await startThree(); else await startRaw();
    // A decoder that fails to start (e.g. iris refusing an 8K session) leaves play() pending forever.
    const timedOut = await Promise.race([playing.then(() => false), new Promise(r => setTimeout(() => r(true), 20000))]);
    if (timedOut) {
      const err = v.error ? `${v.error.code} ${v.error.message}` : 'none';
      throw new Error(`video did not start playing in 20 s: readyState=${v.readyState} networkState=${v.networkState} error=${err} currentTime=${v.currentTime}`);
    }
    X.clipDur = v.duration;
    X.state = 'running';
    scheduleCanvasCheck();
    return 'running';
  } catch (e) {
    X.state = 'error';
    X.error = String(e && e.stack || e);
    X.result = { params: P, error: X.error, events: X.events };
    return 'error: ' + X.error;
  }
};
X.state = 'ready';
document.getElementById('go').onclick = () => window.__start();
log('ready', JSON.stringify(P));
