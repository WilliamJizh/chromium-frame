# Licence texts

| File | Applies to |
|---|---|
| [`../LICENSE`](../LICENSE) | This repository's own work (BSD-3-Clause): build configuration, `tools/`, documentation, and the changes the patches make. Three parts of `tools/` are not under it; they are the next three rows. |
| CC0-1.0 (https://creativecommons.org/publicdomain/zero/1.0/) | `tools/packaging/files/app.metainfo.xml.in`, the AppStream metadata template, and the metainfo file built from it (its `<metadata_license>` element, line 6). |
| MIT: [`../patches/LICENSES/FramePlayer-LICENSE-MIT.txt`](../patches/LICENSES/FramePlayer-LICENSE-MIT.txt) | `tools/extensions/frame-controllers/`, adapted from FramePlayer's `video-controllers.js` (MIT OR Apache-2.0, used here under MIT; Copyright (c) 2026 yellkell). The notice is also in the header of `controllers.js`. |
| MIT: [`../tools/test-xr/page/vendor/three-LICENSE`](../tools/test-xr/page/vendor/three-LICENSE) | `tools/test-xr/page/vendor/`, unmodified three.js r187 files (Copyright 2010-2026 three.js authors). |
| [`Chromium-BSD-3-Clause.txt`](Chromium-BSD-3-Clause.txt) | Chromium, which the patches modify (Copyright The Chromium Authors). |
| [`../patches/LICENSES/`](../patches/LICENSES/) | Notices of the projects individual patches were ported from (FramePlayer, IWFDK: MIT; chromium-webxr-steam-frame: BSD-3-Clause / Chromium's licence). Its README lists which patch carries which notice. |

A built browser also contains Chromium's third-party components (their licences are shown at
`chrome://credits` in the browser). A Flatpak bundle built with `tools/packaging/build-flatpak.sh`
additionally contains zypak (BSD-3-Clause), whose licence the build script copies into the bundle.
