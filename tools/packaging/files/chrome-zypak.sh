#!/bin/bash
# Starts Chromium through zypak (https://github.com/refi64/zypak, BSD-3-Clause,
# taken from the Flathub Google Chrome app, licence in
# /app/share/licenses/@APP_ID@/zypak). Inside Flatpak Chromium cannot make
# its own namespaces (the Flatpak seccomp filter refuses nested user
# namespaces), so zypak makes Chromium believe its setuid sandbox helper is
# present and starts the sandboxed zygote through the Flatpak portal's Spawn
# (a sub-sandbox without network or files); Chromium's seccomp-BPF policies
# apply inside as usual. Same settings as the Flathub Chrome app.
export ZYPAK_SANDBOX_FILENAME=chrome-sandbox
export ZYPAK_ZYGOTE_STRATEGY_SPAWN=${ZYPAK_ZYGOTE_STRATEGY_SPAWN:-1}
exec /app/bin/zypak-wrapper.sh /app/chromium-frame/chrome "$@"
