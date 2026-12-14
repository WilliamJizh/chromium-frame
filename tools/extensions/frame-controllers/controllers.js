// Controllers, not generic hands.
//
// Adapted from FramePlayer's tools/webxr/frame-title/frame-browsing/
// video-controllers.js (https://github.com/yellkell/frameplayer, commit
// 973ad060fb8d03a6c85a64b4221b72ba4a18b128; MIT OR Apache-2.0, used here
// under MIT, licence text in patches/LICENSES/FramePlayer-LICENSE-MIT.txt).
// Changed: applies to every page, not only pages containing a <video>
// element; wrapped in a function; comments rewritten.
// Copyright (c) 2026 yellkell
// SPDX-License-Identifier: MIT
//
// The Steam Frame has no camera hand tracking: SteamVR derives hand joints
// from the controllers' finger sensors. A page that is given hand tracking
// treats the controllers as hands and many then ignore their buttons. Leave
// hand tracking out when a page asks for it only as an option; a page that
// requires it keeps it. (The original does this only for pages that have a
// <video> in the document, which misses players that keep their video
// element out of the page.)
(() => {
  'use strict';
  const xr = globalThis.XRSystem && XRSystem.prototype;
  if (!xr || !xr.requestSession) return;
  const requestSession = xr.requestSession;
  xr.requestSession = function (mode, init) {
    if (init && Array.isArray(init.optionalFeatures) && init.optionalFeatures.includes('hand-tracking')) {
      init = { ...init, optionalFeatures: init.optionalFeatures.filter((f) => f !== 'hand-tracking') };
    }
    return requestSession.call(this, mode, init);
  };
})();
