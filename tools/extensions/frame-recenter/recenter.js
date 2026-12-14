// Recentre for WebXR pages: hold B or Y (gamepad button 5 on either
// controller) for half a second.
//
// A page draws the world relative to a reference space it asked the session
// for. This script keeps, for each of those spaces, a replacement that is
// offset so that the head's pose at the moment of the long press becomes
// "looking straight ahead" at the same position, and hands the replacement to
// the browser whenever the page asks for a pose in the original space. The
// page keeps its own objects and needs no support for any of this.
//
// Head upright (within 25 degrees): only the heading changes, the world stays
// level. Head tilted further (lying down): the full orientation is used, so
// what was straight ahead is now where the user is looking.
(() => {
  'use strict';
  const g = globalThis;
  if (!g.XRFrame || !g.XRSession || !g.XRReferenceSpace || !g.XRRigidTransform) return;

  const HOLD_MS = 500;
  const BUTTON = 5;
  const UPRIGHT_COS = Math.cos(25 * Math.PI / 180);

  const spaces = new WeakMap();    // XRReferenceSpace -> record
  const sessions = new WeakMap();  // XRSession -> state

  const origRequest = XRSession.prototype.requestReferenceSpace;
  const origOffset = XRReferenceSpace.prototype.getOffsetReferenceSpace;
  const origViewerPose = XRFrame.prototype.getViewerPose;
  const origPose = XRFrame.prototype.getPose;
  const origJointPose = XRFrame.prototype.getJointPose;
  const origFillPoses = XRFrame.prototype.fillPoses;

  const log = (...parts) => { try { console.log('[frame-recenter] ' + parts.join(' ')); } catch (e) {} };

  const stateOf = (session) => {
    let s = sessions.get(session);
    if (!s) {
      s = { gen: 0, roots: [], since: 0, fired: false, lastFrame: null };
      sessions.set(session, s);
    }
    return s;
  };

  const rotate = (q, v) => {
    // v' = q v q^-1 for a unit quaternion.
    const ix = q.w * v.x + q.y * v.z - q.z * v.y;
    const iy = q.w * v.y + q.z * v.x - q.x * v.z;
    const iz = q.w * v.z + q.x * v.y - q.y * v.x;
    const iw = -q.x * v.x - q.y * v.y - q.z * v.z;
    return {
      x: ix * q.w + iw * -q.x + iy * -q.z - iz * -q.y,
      y: iy * q.w + iw * -q.y + iz * -q.x - ix * -q.z,
      z: iz * q.w + iw * -q.z + ix * -q.y - iy * -q.x,
    };
  };

  // The rotation the new origin gets: the head's own when it is tilted, its
  // heading alone when it is upright.
  const pickRotation = (q) => {
    const up = rotate(q, { x: 0, y: 1, z: 0 });
    if (up.y < UPRIGHT_COS) return { x: q.x, y: q.y, z: q.z, w: q.w };
    const f = rotate(q, { x: 0, y: 0, z: -1 });
    const half = Math.atan2(-f.x, -f.z) / 2;
    return { x: 0, y: Math.sin(half), z: 0, w: Math.cos(half) };
  };

  // The space to use in place of |space|: itself unless it, or the space it
  // was derived from, has been recentred.
  const resolve = (space) => {
    const rec = space && spaces.get(space);
    if (!rec) return space;
    if (rec.kind === 'root') return rec.mapped || space;
    const s = sessions.get(rec.session);
    const gen = s ? s.gen : 0;
    if (rec.gen !== gen) {
      const parent = resolve(rec.parent);
      rec.mapped = parent === rec.parent ? null : origOffset.call(parent, rec.offset);
      rec.gen = gen;
    }
    return rec.mapped || space;
  };

  const recentre = (frame, s) => {
    let done = 0;
    let tilted = false;
    s.roots = s.roots.filter((ref) => ref.deref());
    for (const ref of s.roots) {
      const root = ref.deref();
      const rec = root && spaces.get(root);
      if (!rec) continue;
      let pose = null;
      try { pose = origViewerPose.call(frame, root); } catch (e) {}
      if (!pose) continue;
      const p = pose.transform.position;
      const r = pickRotation(pose.transform.orientation);
      tilted = r.x !== 0 || r.z !== 0;
      const rp = rotate(r, p);
      // New origin, in the old space: x -> r x + (p - r p). The head keeps its
      // position and gets the orientation r^-1 q.
      rec.mapped = origOffset.call(root, new XRRigidTransform(
          { x: p.x - rp.x, y: p.y - rp.y, z: p.z - rp.z }, r));
      done++;
    }
    if (done) s.gen++;
    log('recentre', done ? (tilted ? 'tilted' : 'level') : 'no-pose', 'spaces', done);
  };

  // Once per frame: is button 5 held on either controller, and for how long.
  const poll = (frame) => {
    const session = frame.session;
    const s = stateOf(session);
    if (s.lastFrame === frame) return;
    s.lastFrame = frame;
    let down = false;
    for (const source of session.inputSources) {
      const pad = source.gamepad;
      if (pad && pad.buttons.length > BUTTON && pad.buttons[BUTTON].pressed) { down = true; break; }
    }
    if (!down) { s.since = 0; s.fired = false; return; }
    const now = performance.now();
    if (!s.since) { s.since = now; return; }
    if (!s.fired && now - s.since >= HOLD_MS) {
      s.fired = true;
      recentre(frame, s);
    }
  };

  XRSession.prototype.requestReferenceSpace = function (type) {
    const session = this;
    const promise = origRequest.apply(this, arguments);
    promise.then((space) => {
      if (type === 'viewer' || spaces.has(space)) return;
      spaces.set(space, { session, kind: 'root', mapped: null });
      stateOf(session).roots.push(new WeakRef(space));
    }, () => {});
    return promise;
  };

  XRReferenceSpace.prototype.getOffsetReferenceSpace = function (offset) {
    const derived = origOffset.apply(this, arguments);
    const parent = spaces.get(this);
    if (parent) {
      spaces.set(derived, { session: parent.session, kind: 'derived', parent: this, offset, gen: 0, mapped: null });
    }
    return derived;
  };

  XRFrame.prototype.getViewerPose = function (space) {
    try { poll(this); } catch (e) {}
    return origViewerPose.call(this, resolve(space));
  };

  XRFrame.prototype.getPose = function (space, base) {
    return origPose.call(this, resolve(space), resolve(base));
  };

  if (origJointPose) {
    XRFrame.prototype.getJointPose = function (joint, base) {
      return origJointPose.call(this, joint, resolve(base));
    };
  }

  if (origFillPoses) {
    XRFrame.prototype.fillPoses = function (list, base, out) {
      return origFillPoses.call(this, list, resolve(base), out);
    };
  }
})();
