// Controller input for test-xr.
//
// trackInput(session, ev): input report for every session the page starts (all
// variants). Per input source (keyed by handedness and the order it was added):
// handedness, targetRayMode, profiles, button and axis counts, and per gamepad
// slot whether it was ever pressed / touched, the largest value and the number of
// presses; per axis min/max. Every press (a slot going from released to pressed)
// is logged with its slot number in X.input.presses as [t ms, hand, slot, value];
// inputsourceschange events in X.input.changes. run.py reads window.__xr.input.
//
// startInput(...): the "input" variant. No video: a head-locked panel in the
// headset shows every source's profiles and live button state (white = pressed,
// grey = touched) and the last presses with their slot numbers. It asks for the
// Steam Frame's right-hand A, B, X and Y one at a time and records which slots each
// press reached (X.input.steps); run.py checks them (input_verdicts). After the
// four buttons the rest of the run (until secs) is a free test: every press is
// logged with its slot.

const KEEP_PRESSES = 400;

export function trackInput(session, X, ev) {
  const I = X.input = { sources: {}, changes: [], presses: [], frames: 0, firstFrameT: null };
  let added = 0;
  const keyOf = new Map();  // XRInputSource -> key
  const describe = (src) => ({ hand: src.handedness, mode: src.targetRayMode, profiles: [...(src.profiles || [])],
                               buttons: src.gamepad ? src.gamepad.buttons.length : null,
                               axes: src.gamepad ? src.gamepad.axes.length : null,
                               mapping: src.gamepad ? src.gamepad.mapping : null });
  const addSource = (src, t) => {
    const key = `${src.handedness}#${added++}`;
    keyOf.set(src, key);
    I.sources[key] = { ...describe(src), addedT: t, removedT: null, slots: [], axisRange: [], prev: [] };
    return key;
  };
  session.addEventListener('inputsourceschange', (e) => {
    const t = +performance.now().toFixed(1);
    const added = [...e.added].map(s => ({ key: keyOf.get(s) || addSource(s, t), ...describe(s) }));
    const r = [...e.removed].map(s => { const k = keyOf.get(s); if (k) I.sources[k].removedT = t; return k || `${s.handedness}#?`; });
    const a = added.map(x => x.key);
    I.changes.push({ t, added, removed: r });
    ev('inputsourceschange', { added: a, removed: r });
  });
  const poll = (t, frame) => {
    session.requestAnimationFrame(poll);
    I.frames++;
    if (I.firstFrameT === null) I.firstFrameT = +performance.now().toFixed(1);
    const now = +performance.now().toFixed(1);
    for (const src of session.inputSources) {
      const key = keyOf.get(src) || addSource(src, now);
      const S = I.sources[key];
      const d = describe(src);
      // A source's profiles / gamepad can change without a new source (should not, but record it).
      if (JSON.stringify(d.profiles) !== JSON.stringify(S.profiles) || d.buttons !== S.buttons) {
        S.changed = (S.changed || 0) + 1;
        Object.assign(S, d);
      }
      const gp = src.gamepad;
      if (!gp) continue;
      gp.buttons.forEach((b, i) => {
        const s = S.slots[i] || (S.slots[i] = { pressed: false, touched: false, maxValue: 0, presses: 0 });
        if (b.pressed) s.pressed = true;
        if (b.touched) s.touched = true;
        if (b.value > s.maxValue) s.maxValue = +b.value.toFixed(3);
        if (b.pressed && !S.prev[i]) {
          s.presses++;
          I.presses.push([now, src.handedness, i, +b.value.toFixed(3)]);
          if (I.presses.length > KEEP_PRESSES) I.presses.shift();
        }
        S.prev[i] = b.pressed;
      });
      gp.axes.forEach((v, i) => {
        const r = S.axisRange[i] || (S.axisRange[i] = [v, v]);
        if (v < r[0]) r[0] = +v.toFixed(3);
        if (v > r[1]) r[1] = +v.toFixed(3);
      });
    }
  };
  session.requestAnimationFrame(poll);
  return I;
}

// Live state of every current source: [{hand, profiles, pressed:[i], touched:[i], values, axes}]
function liveState(session) {
  return [...session.inputSources].map(src => {
    const gp = src.gamepad;
    return { hand: src.handedness, profiles: [...(src.profiles || [])],
             buttons: gp ? gp.buttons.map(b => (b.pressed ? 2 : b.touched ? 1 : 0)) : [],
             values: gp ? gp.buttons.map(b => b.value) : [], axes: gp ? [...gp.axes] : [] };
  }).sort((a, b) => (a.hand < b.hand ? -1 : 1));
}

const STEPS = [
  { key: 'A', text: 'Press and release A (right controller)' },
  { key: 'B', text: 'Press and release B (right controller)' },
  { key: 'X', text: 'Press and release X (right controller)' },
  { key: 'Y', text: 'Press and release Y (right controller)' },
];

function mat4mul(a, b) {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    let s = 0;
    for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
    o[c * 4 + r] = s;
  }
  return o;
}

export async function startInput({ X, P, ev, log, startSession, finish }) {
  const canvas = document.createElement('canvas');
  const gl = canvas.getContext('webgl2', { xrCompatible: true, antialias: false, alpha: false, depth: true });
  if (!gl) throw new Error('no webgl2 context');
  const s = await startSession(gl);
  const layer = new XRWebGLLayer(s, gl, { antialias: true, alpha: false, depth: true });
  s.updateRenderState({ baseLayer: layer, depthNear: 0.1, depthFar: 100 });
  const ref = await s.requestReferenceSpace('local');

  // Panel: a 2D canvas as a texture on a 1.6 m x 1.0 m quad 1.6 m in front of the eyes,
  // head-locked (it follows the head, so it is in view lying down too).
  const pc = document.createElement('canvas'); pc.width = 1280; pc.height = 800;
  const g = pc.getContext('2d');
  document.body.appendChild(Object.assign(pc, { style: 'width:640px;height:400px;display:block' }));
  const vs = `#version 300 es
    in vec2 p; uniform mat4 uP, uV; out vec2 uv;
    void main() { uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5); gl_Position = uP * uV * vec4(p.x * 0.8, p.y * 0.5, -1.6, 1.0); }`;
  const fs = `#version 300 es
    precision mediump float; in vec2 uv; uniform sampler2D t; out vec4 o; void main() { o = texture(t, uv); }`;
  const sh = (type, src) => { const x = gl.createShader(type); gl.shaderSource(x, src); gl.compileShader(x);
    if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
  const prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(prog);
  const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
  const vb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, vb);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  const uP = gl.getUniformLocation(prog, 'uP'), uV = gl.getUniformLocation(prog, 'uV');
  const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);

  const I = X.input;
  I.steps = STEPS.map(st => ({ key: st.key, slots: null, t: null }));
  let step = 0, stepSeen = new Set(), stepPressT = null, releasedSince = null;
  let freeUntil = null, done = false, lastPanel = '';
  const t0 = performance.now();
  const end = (why) => {
    if (done) return;
    done = true;
    X.result = { params: P, events: X.events,
                 summary: { durationS: +((performance.now() - t0) / 1000).toFixed(3), ended: why, stepsDone: step } };
    X.state = 'done';
    finish && finish();
    try { s.end(); } catch (e) { /* already ended */ }
  };
  s.addEventListener('end', () => end(step < STEPS.length ? 'session ended before the four buttons' : 'session ended'));
  ev('input-start');

  const draw = (live) => {
    const left = Math.max(0, Math.ceil((t0 + P.secs * 1000 - performance.now()) / 1000));
    const head = step < STEPS.length ? `${step + 1}/4  ${STEPS[step].text}` : `Free test: press any button (slots are logged). Ends in ${left} s`;
    const presses = I.presses.slice(-8).map(p => `${(p[0] / 1000).toFixed(1)}s ${p[1]} slot ${p[2]}`);
    const key = JSON.stringify([head, live.map(l => [l.hand, l.profiles, l.buttons, l.axes.map(a => a.toFixed(1))]), presses]);
    if (key === lastPanel) return false;
    lastPanel = key;
    g.fillStyle = '#101418'; g.fillRect(0, 0, pc.width, pc.height);
    g.fillStyle = '#ffd24a'; g.font = 'bold 40px sans-serif'; g.fillText(head, 30, 60);
    let y = 120;
    for (const l of live) {
      g.fillStyle = '#9fd'; g.font = 'bold 30px sans-serif';
      g.fillText(`${l.hand}: ${l.profiles.join(', ') || '(no profiles)'}  [${l.buttons.length} buttons]`, 30, y); y += 46;
      l.buttons.forEach((b, i) => {
        const x = 30 + i * 88;
        g.fillStyle = b === 2 ? '#fff' : b === 1 ? '#667' : '#2a3038'; g.fillRect(x, y - 30, 80, 44);
        g.fillStyle = b === 2 ? '#000' : '#cde'; g.font = '28px monospace'; g.fillText(String(i), x + 28, y);
      });
      y += 40;
      g.fillStyle = '#aab'; g.font = '24px monospace';
      g.fillText('axes ' + l.axes.map(a => a.toFixed(2)).join(' '), 30, y); y += 50;
    }
    g.fillStyle = '#ccc'; g.font = '26px monospace';
    g.fillText('last presses:', 30, y); y += 34;
    for (const p of presses) { g.fillText(p, 50, y); y += 30; }
    return true;
  };

  const onFrame = (t, frame) => {
    if (done) return;
    s.requestAnimationFrame(onFrame);
    const live = liveState(s);
    // Guided steps: a step starts at the first press of a slot >= 4 and ends once every
    // button has been released for 0.3 s; all slots pressed in between belong to it.
    if (step < STEPS.length) {
      let any = false;
      for (const l of live) l.buttons.forEach((b, i) => { if (b === 2 && i >= 4) { any = true; stepSeen.add(`${l.hand}:${i}`); } });
      if (any) { stepPressT = stepPressT || performance.now(); releasedSince = null; }
      else if (stepPressT) {
        releasedSince = releasedSince || performance.now();
        if (performance.now() - releasedSince > 300) {
          I.steps[step] = { key: STEPS[step].key, slots: [...stepSeen].sort(), t: +(stepPressT - t0).toFixed(0) };
          ev('input-step', I.steps[step]);
          log(`step ${STEPS[step].key}: ${[...stepSeen].join(' ')}`);
          step++; stepSeen = new Set(); stepPressT = null; releasedSince = null;
        }
      }
    }
    if (performance.now() - t0 > P.secs * 1000) { end(step < STEPS.length ? 'time up before the four buttons' : 'time up'); return; }
    if (draw(live)) { gl.bindTexture(gl.TEXTURE_2D, tex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, pc); }
    const pose = frame.getViewerPose(ref);
    gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    gl.clearColor(0.02, 0.02, 0.05, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!pose) return;
    gl.useProgram(prog); gl.bindVertexArray(vao); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
    for (const view of pose.views) {
      const vp = layer.getViewport(view);
      gl.viewport(vp.x, vp.y, vp.width, vp.height);
      gl.uniformMatrix4fv(uP, false, view.projectionMatrix);
      // head-locked: eye-from-world x world-from-head
      gl.uniformMatrix4fv(uV, false, mat4mul(view.transform.inverse.matrix, pose.transform.matrix));
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  };
  s.requestAnimationFrame(onFrame);
  X.state = 'running';
  return 'running';
}
