#!/bin/bash
# Render one subtitle with the package's subtitle renderer, the helper the
# preview starts (--subtitle-render-worker): proof that QtWebEngine and its
# Chromium are in the package and run, sandboxed or (where the sandbox
# cannot start) not.
#
#   smoke-render.sh <theme.html> <command> [args...]
#
# <command> is the package's Subtitld; <theme.html>, the Classic theme in it
# (themes/classic.html), as an absolute path (the helper refuses a theme at
# any other URL).
# Passes if a layer of the subtitle comes back within 60 seconds, wide enough
# to hold its text: "Smoke test" at 60px of a 1080p picture is some 120px of
# this 640x360 one, and a layer with the box alone (no font, no text) is not.
set -u

template=$1
shift
log=${SMOKE_RENDER_LOG:-smoke-render.log}

job='{"cmd": "render", "id": 1, "size": [640, 360], "urgent": true, "page": {"html": "Smoke test", "align": 2,
  "vars": {"--font-family": "\"Montserrat\"", "--font-size": "60px", "--color": "#ffffff",
           "--shadow-x": "2px", "--shadow-y": "2px", "--shadow-color": "#000000",
           "--backgroundbox-padding": "10px", "--backgroundbox-border-radius": "5px",
           "--backgroundbox-color": "rgba(0, 0, 0, 0.333)"},
  "attrs": {"data-shadow-enabled": "1", "data-backgroundbox-enabled": "1"},
  "aspect": 1.7778, "safe": [0.1, 0.1], "offset": 0, "duration": 1000, "pad": 0.03}}'
job=$(echo "$job" | tr -d '\n')
# macOS has no timeout(1); the loop below stops the helper after 60s anyway.
# (An empty array written so that bash 3.2, macOS's, takes it under set -u.)
limit=()
command -v timeout > /dev/null && limit=(timeout 60)

for attempt in 1 2; do
    # Where Chromium's sandbox cannot start, the helper stops before a page
    # is ready; Subtitld then starts it again without it, and so does this.
    { printf '{"cmd": "template", "path": "%s"}\n%s\n' "$template" "$job"; exec sleep 60; } \
        | SUBTITLD_DEBUG=1 ${limit[@]+"${limit[@]}"} "$@" --subtitle-render-worker ${no_sandbox:-} > "$log.out" 2> "$log" &
    pid=$!
    for ((i = 1; i <= 60; i++)); do
        sleep 1
        if grep -aq '"id": 1, "rect": \[' "$log.out" 2>/dev/null; then
            # The helper, and the commands' keep-alive before it.
            kill "$pid" 2>/dev/null
            pkill -P $$ 2>/dev/null || true
            reply=$(grep -a '"id": 1' "$log.out" | head -1 | cut -c1-120)
            echo "$reply"
            width=$(echo "$reply" | sed -n 's/.*"w": \([0-9]*\).*/\1/p')
            if [ "${width:-0}" -lt 100 ]; then
                tail -30 "$log"
                echo "::error::the subtitle renderer gave a layer ${width:-0}px wide: its text is not there"
                exit 1
            fi
            echo "rendered a subtitle after ${i}s"
            exit 0
        fi
        kill -0 "$pid" 2>/dev/null || break
    done
    kill "$pid" 2>/dev/null
    wait "$pid"
    code=$?
    if [ "$attempt" = 1 ] && ! grep -aq '"ready": true' "$log.out"; then
        echo "Chromium's sandbox cannot start here: again without it"
        no_sandbox=--no-sandbox
        continue
    fi
    tail -30 "$log"
    echo "::error::the subtitle renderer gave no layer (exit $code)"
    exit 1
done
