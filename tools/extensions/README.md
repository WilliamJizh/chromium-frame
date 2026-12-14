# Bundled extensions

Unpacked Chrome extensions (manifest v3, content scripts only, no permissions)
that the launcher loads by default with `--load-extension` (config key
`extensions`, see the launcher's header in `tools/chromium-frame.sh`). The
Flatpak installs them read-only at `/app/chromium-frame/extensions/`; a
directory install has them in `extensions/` next to `chromium-frame.sh`.

- `frame-recenter/` ("recenter"): in a WebXR session, hold B or Y (gamepad
  button 5 on either controller) for half a second to recentre the view on
  where you are looking. Head upright: only the heading changes. Lying down:
  the full orientation, so the page's forward becomes the line of sight. The
  page needs no support for it: the script hands the browser offset reference
  spaces in place of the page's own.
- `frame-controllers/` ("controllers"): a page that asks for `hand-tracking`
  only as an optional feature gets its session without it, so it sees the
  controllers as controllers (the Steam Frame has no camera hand tracking;
  SteamVR derives hand joints from the controllers, and pages given hands
  often ignore the buttons). A page that requires hand tracking keeps it.

Origins and licences:

- `frame-controllers/controllers.js` is adapted from FramePlayer's
  `tools/webxr/frame-title/frame-browsing/video-controllers.js`
  (https://github.com/yellkell/frameplayer, commit
  973ad060fb8d03a6c85a64b4221b72ba4a18b128; MIT OR Apache-2.0, used here
  under MIT, Copyright (c) 2026 yellkell; licence text in
  `patches/LICENSES/FramePlayer-LICENSE-MIT.txt`). Changed: it applies to
  every page, not only pages containing a `<video>` element. The file carries
  the same notice in its header (`SPDX-License-Identifier: MIT`).
- `frame-recenter/` is this project's own code under the repository licence.
- Loading page helpers as extensions from the launcher (`--load-extension`)
  follows the idea of FramePlayer's Chromium XR `launch.sh`
  (`tools/webxr/frame-title/launch.sh`, same commit).

Both run in the page's main world at `document_start` in all frames. Both
were tested on the Steam Frame with a WebXR video player (frame-recenter's
B/Y recentre confirmed on build 10).
