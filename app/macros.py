"""The Klipper config of the songs: macros, songs that start by themselves. Same build() as bridge/oc-midi-files of the API Server
(it makes the one of the printer): keep them equal. The text is the one of oc-midi on the Creator."""
import re

# --- the same in both files, from here
HEAD = "# Written by OC Tunneled MIDI"
FILE = re.compile(r"(?i)[a-z0-9][a-z0-9._-]{0,85}\.midi?")
MACRO = re.compile(r"(?=.{3,40}$)(?!_)[A-Z_]{2,}[0-9]*")
EVENTS = ("none", "complete", "cancelled", "error", "start")
SONGS_ON_PRINTER = "/usr/data/opencreator/klipper/config/midi"


def checked(s):
    """A song of a list from outside, or ValueError"""
    out = {"file": s["file"], "macro": s["macro"], "event": s["event"], "crc": s["crc"], "speed": round(float(s["speed"]), 4)}
    out.update((k, int(s[k])) for k in ("level", "transpose", "channel"))
    if not (FILE.fullmatch(out["file"]) and (out["macro"] == "" or MACRO.fullmatch(out["macro"])) and out["event"] in EVENTS
            and type(out["crc"]) is int and 0.1 <= out["speed"] <= 10 and 1 <= out["level"] <= 100 and -48 <= out["transpose"] <= 48
            and 0 <= out["channel"] <= 16):
        raise ValueError("song not valid: %.40r" % out["file"])
    return out


def build(songs, local=""):
    """(text, rev). local: "" for the Klipper of the printer; for the one of the SBC, the address of the service that is asked to play.
    rev: a number that changes with the text, to see if Klipper has loaded it."""
    def play(s):
        if local:
            return 'RUN_SHELL_COMMAND CMD=oc_midi PARAMS="http://%s/api/play?file=%s"' % (local, s["file"])
        return 'C5_MIDI FILE="%s" SPEED=%g LEVEL=%d TRANSPOSE=%d CHANNEL=%d' % (
            s["file"], s["speed"], s["level"], s["transpose"], s["channel"])
    if local:
        c = ("# The songs are here, and the buzzer is on the printer: the service sends them there.\n[gcode_shell_command oc_midi]\n"
             "command: curl -s -S -m 15 -X POST -H X-OC-Midi:1 -d x\ntimeout: 17\nverbose: False\n\n"
             "[gcode_macro MIDI_STOP]\ndescription: MIDI: stop\ngcode:\n"
             "    RUN_SHELL_COMMAND CMD=oc_midi PARAMS=\"http://%s/api/stop\"\n" % local)
    else:
        c = ("[creator5_midi]\nlevel: 80\nfolder: %s\n\n[gcode_macro MIDI_STOP]\ndescription: MIDI: stop\ngcode:\n"
             "    C5_MIDI_STOP\n" % SONGS_ON_PRINTER)
    for s in songs:
        if s["macro"]:
            c += "\n[gcode_macro %s]\ndescription: MIDI: %s\ngcode:\n    %s\n" % (s["macro"], s["file"], play(s))
    by = {}
    for s in songs:
        by.setdefault(s["event"], s)
    if "start" in by:
        c += "\n# Klipper started\n[delayed_gcode _OC_MIDI_START]\ninitial_duration: 8\ngcode:\n    %s\n" % play(by["start"])
    if any(e in by for e in EVENTS[1:4]):
        c += ("\n# Songs that start when a print ends. The timer is set again before playing: a missing file\n"
              "# must not stop it.\n[delayed_gcode _OC_MIDI_WATCH]\ninitial_duration: 5\ngcode:\n"
              "    {% set now = printer.print_stats.state %}\n"
              "    {% set last = printer['gcode_macro _OC_MIDI'].last %}\n"
              "    UPDATE_DELAYED_GCODE ID=_OC_MIDI_WATCH DURATION=3\n"
              "    {% if now != last %}\n"
              "        SET_GCODE_VARIABLE MACRO=_OC_MIDI VARIABLE=last VALUE=\"'{now}'\"\n")
        for e in EVENTS[1:4]:
            if e in by:
                c += ("        {%% if now == '%s' and last in ['printing', 'paused'] %%}\n            %s\n        {%% endif %%}\n"
                      % (e, play(by[e])))
        c += "    {% endif %}\n"
    rev = 5381
    for b in c.encode():
        rev = (rev * 33 + b) & 0xFFFFFFFF
    rev %= 1000000000
    return ("%s: change it from its page, edits here are replaced.\n"
            "# Loaded by the API Server (printer) or the Mode Monitor (SBC); removed when the plugin is uninstalled.\n\n"
            "[gcode_macro _OC_MIDI]\nvariable_rev: %d\nvariable_last: ''\ngcode:\n    M400\n\n%s" % (HEAD, rev, c)), rev
# --- to here
