#!/bin/sh
# OC Tunneled MIDI - run by oc-plugin on the SBC.   install.sh [--update]
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
[ ! -d /usr/data/opencreator ] || { say "ERROR: this is the printer, and this plugin is for the SBC."; exit 1; }
[ "$(id -u)" != 0 ] || { say "ERROR: log in as the normal user (for example pi), not as root."; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { say "ERROR: Python 3.9 or newer is needed."; exit 1; }
[ -f "$CONFIG_DIR/printer.cfg" ] || { say "ERROR: no Klipper config in $CONFIG_DIR"; exit 1; }

# the songs of the one on the printer, if this one has none: done now, because that one must be removed
COPIED="$(midi --import || true)"
[ -z "$COPIED" ] || say "$COPIED"
sh "$PLUGIN_DIR/scripts/oc-side.sh" only oc-midi "OpenCreator MIDI" 8795 "${1:-}"

say "[1/3] The printer and the SBC: mDNS, API Server, Mode Monitor"
sh "$PLUGIN_DIR/scripts/oc-peer.sh" sbc "${1:-}" || true
say "[2/3] Songs and macros"
midi --install
say "[3/3] Menu of Mainsail"
menu add
say "Done. Page: http://$MY_NAME:8795/   The service copies songs and macros to the printer by itself."
