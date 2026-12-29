#!/bin/sh
# Removes only what this plugin wrote: the macros here and on the printer, the menu entry, the page on the touchscreen.
set -u
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
midi --uninstall || true
menu remove
echo "MIDI files stay in config/midi, settings in $DATA_DIR"
exit 0
