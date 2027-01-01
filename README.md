# OC Tunneled MIDI

The [OpenCreator MIDI](https://github.com/pappicio/oc-midi) for the **SBC** (Raspberry, Radxa, Orange Pi, Banana Pi...) of a
Creator 5: a web page for the MIDI files that play on the buzzer of the printer, in tunneled and in SoC mode. In Python, standard
library only: nothing to compile, and nothing stays in memory on the printer.

> **Disclaimer**
>
> This plugin is provided "as is", without warranty of any kind, express or implied. Whoever installs or uses it does so entirely at
> their own risk and under their own full responsibility. To the maximum extent permitted by law, the author accepts no
> liability of any kind for any damage, loss or injury, direct or indirect, to the printer, to prints, to property, to data or
> to people, arising from installing it, using it or not being able to use it. By installing it you accept these terms.

```sh
oc-plugin install https://github.com/pappicio/oc-tunneled-midi
```

Page: `http://<SBC IP>:8795/`, also in the menu of Mainsail. Italian / English.

- play and stop, with volume, speed, transposition and channel for each file; listen on the PC first
- import, export, rename and delete MIDI files (format 0 and 1); **Clean for the buzzer** keeps only the melody
- give a file its own Klipper macro, to use from Mainsail, G-code or other macros. `MIDI_STOP` stops the music
- let a file play by itself: print finished, print cancelled, print error, Klipper start
- a **MIDI** page on the touchscreen: turn on **Add to HappyScreen** and tick the songs (HappyScreen 0.8.0 or newer)
- 12 files included: 8 Christmas and classic tunes, all traditional or public domain, and 4 short signals

The buzzer does not play during a print, and a song stops if a print starts.

## Printer or SBC?

**One is enough**: the installer stops if the printer has its own. Before stopping it copies songs, macros and settings here, so to
move it: install it here (it stops), `oc-plugin remove oc-midi` on the printer, install it here again.

## How it works

| Printer mode | Who plays |
|---|---|
| **Tunneled** | `oc-midi-play`, a small program of the [API Server](https://github.com/pappicio/api-server) of the printer: it takes the song from this SBC, plays it and ends. The notes do not travel one by one on the network |
| **SoC** | OpenCreator's own `[creator5_midi]`, in the Klipper of the printer |

Songs and macros are copied to the printer at every change, in both modes; if it is off, as soon as it comes back. In SoC mode the
macros therefore work with the SBC off too: only this page and the one on the touchscreen need it. Klipper sees new or changed macros
after a restart (button on the page, refused during a print).

## Files

| Where | Path | What |
|---|---|---|
| SBC | `~/printer_data/config/midi/` | the MIDI files; the included ones are copied there once each |
| SBC | `~/printer_data/config/mode-monitor/oc-tunneled-midi.cfg` | the macros, loaded by the Mode Monitor |
| SBC | `~/printer_data/oc_midi_data/` | settings |
| Printer | `klipper/config/midi/` | copies of the songs; other files there are never touched |
| Printer | `klipper/config/api-server/oc-tunneled-midi.cfg` | `[creator5_midi]` and the macros, loaded by the API Server |

`my-printer.cfg` is not used. Uninstalling removes the two `.cfg`, the menu entry and the page on the touchscreen; songs and settings
stay. Log: `oc-plugin logs oc-tunneled-midi`

## What it installs or checks

The OpenCreator plugins work together, so installing or updating any of them checks that these are present on both
machines, and installs the missing ones:

| Machine | Plugin | What it is for |
|---|---|---|
| Creator 5 | [api-server](https://github.com/pappicio/api-server) (**1.32.0 or later**) | the player and the copies on the printer |
| SBC | [oc-tunneled-mode-monitor](https://github.com/pappicio/oc-tunneled-mode-monitor) (2.13.0 or later) | loads the macros on the SBC |

The two machines find each other with OpenCreator's own link ([oc-plugin link](https://opencreatorcfw.github.io/cfw/rpi-klipper/link/)): mDNS is not needed any more. The plugins opencreator-mdns and oc-tunneled-mdns are removed when all the plugins on both machines are up to date.

- After `oc-plugin link` nothing asks for a password. Without the link the installer asks user, SSH port and password of the
  other machine; the password goes to `ssh` only and is not stored.
- **An update asks nothing** when everything is there. During a print nothing is installed on the other machine.
- **Uninstalling** removes only this plugin, never the ones in the table.

## Thanks

The sound comes from the work of the authors of OpenCreator (`creator5_midi`, `c5_buzzer.c`, GPLv3). License: GPLv3.

## Tests

`python3 tests/test_midi.py API_SERVER_DIR PLAYER [OC_MIDI]`: the service with the real commands of the API Server, on a simulated
printer. PLAYER is `native/midi/oc_midi_play.c` of the API Server built for the PC as `oc-midi-play`; OC_MIDI is oc-midi built for the PC.
