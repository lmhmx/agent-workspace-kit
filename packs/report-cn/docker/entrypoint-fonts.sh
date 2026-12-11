#!/bin/sh
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-/tmp/.cache}"
mkdir -p "$XDG_CACHE_HOME/fontconfig" 2>/dev/null || true
fc-cache -f /usr/local/share/fonts/hostfonts >>/tmp/kit-entrypoint.log 2>&1 || true
