#!/bin/bash
# Renders misc/social-preview.png, the picture a site shows when somebody shares
# the repository's link. GitHub does not read it from the repository: upload it
# under Settings -> Social preview after every change.
#
#   misc/make_social_preview.sh
#
# 1280x640 pixels, the size GitHub recommends. A shared link is shown much
# smaller, about 550 pixels wide on LinkedIn and 400 in Slack, so the type is
# large: 76 px for the name, 34 px for the description, 26 px for the trace
# lines. The trace lines are real: the tree that tools/runtime_eyes/cslg_digest.py
# prints for tests/tools/samples/traces/uncaught_exception.trace, cut off where
# the panel ends.
#
# Needs ImageMagick 7 (the `magick` command) and two fonts. The defaults are
# DejaVu Sans and JetBrains Mono as Fedora installs them; set CSLG_SANS_FONT,
# CSLG_BOLD_FONT and CSLG_MONO_FONT to other font files if needed.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/.." && pwd)
sans=${CSLG_SANS_FONT:-/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf}
bold=${CSLG_BOLD_FONT:-/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf}
mono=${CSLG_MONO_FONT:-/usr/share/fonts/jetbrains-mono-fonts/JetBrainsMono-Regular.otf}
out=$here/social-preview.png

title='Call Stack Logger'
line1='Traces every function call of a C++ program on Linux:'
line2='the call tree, the calls that led up to a crash, every exception.'

background='#15191f'
panel='#0d1117'
text_w=1136   # the width of the trace lines inside the panel
text_h=352
pitch=43      # distance between two trace lines

# The digest prints two header lines, a thread line, the tree and a last line
# about what was hidden; the tree is what the picture shows.
mapfile -t tree < <(python3 "$root/tools/runtime_eyes/cslg_digest.py" \
    "$root/tests/tools/samples/traces/uncaught_exception.trace" | sed -n '/^\[/p;/^  *|/p' | head -8)

lines=()
y=30
for text in "${tree[@]}"; do
    color='#d7dde3'
    case $text in
        *'[  pending ]'*) color='#ffb86b' ;;
        *'!! '*) color='#ff7b72' ;;
    esac
    lines+=(-fill "$color" -annotate "+0+$y" "${text//%/%%}")
    y=$((y + pitch))
done

magick -size 1280x640 "xc:$background" \
    -font "$bold" -pointsize 76 -fill '#f3f5f7' -annotate +54+112 "$title" \
    -font "$sans" -pointsize 34 -fill '#c5ccd4' -annotate +57+166 "$line1" -annotate +57+210 "$line2" \
    -fill "$panel" -draw 'roundrectangle 48,236 1232,606 16,16' \
    \( -size "${text_w}x${text_h}" xc:none -font "$mono" -pointsize 26 "${lines[@]}" \) \
    -geometry +72+246 -composite \
    \( -size "${text_h}x110" "gradient:none-$panel" -rotate 270 \) \
    -geometry "+$((72 + text_w - 110))+246" -composite \
    -depth 8 -strip "$out"
magick identify "$out"
