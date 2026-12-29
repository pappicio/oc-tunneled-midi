#!/usr/bin/env python3
"""OC Tunneled MIDI: MIDI files on the buzzer of the Creator 5, from a web page. For the SBC, Python standard library only.

The songs, their settings and the page are here. The buzzer is on the printer:
  tunneled mode   the API Server of the printer plays (its command oc-midi-play, that ends with the song): it takes the song from here
  SoC mode        [creator5_midi] of OpenCreator plays, in the Klipper of the printer. Songs and macros are copied there at every
                  change, in both modes, by oc-midi-files of the API Server

usage: midi.py                 the service (page on port 8795)
       midi.py --import        copies songs and settings of the oc-midi of the printer, if there are none here
       midi.py --install       the included songs, and the macros in the Klipper config of this SBC
       midi.py --uninstall     takes the macros away, here and on the printer. Songs and settings stay"""
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macros  # noqa: E402
import midifile  # noqa: E402
from printer import MoonError, OPENER, Printer, Refused, moon  # noqa: E402

VERSION = "1.0.1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("OC_MIDI_PORT") or 8795)
DATA = os.environ.get("OC_MIDI_DATA") or os.path.expanduser("~/printer_data/oc_midi_data")
CONFIG = os.environ.get("OC_CONFIG_DIR") or os.path.expanduser("~/printer_data/config")
FOLDER = os.path.join(CONFIG, "midi")
SIGN = os.path.join(CONFIG, "mode-monitor", "mode-monitor.cfg")          # the Mode Monitor loads that folder
CFG = os.path.join(CONFIG, "mode-monitor", "oc-tunneled-midi.cfg")
OLD = os.path.join(CONFIG, "mode-monitor", "oc-midi.cfg")                # of the oc-midi of the printer
FIRST = os.path.join(DATA, "first")
MAX_MIDI, MAX_SONGS = 1 << 20, 300
QUERY = "/printer/objects/query?print_stats=state&creator5_midi=playing&gcode_macro%20_OC_MIDI=rev"
STOP = threading.Event()


def log(text):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + text, flush=True)


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write(path, data):
    with open(path + ".new", "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


class Wrong(ValueError):
    def __init__(self, text, code=400):
        super().__init__(text)
        self.code = code


def safe_name(name):
    name = re.sub(r"(?i)\.midi?$", "", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower().encode("ascii", "replace").decode()).strip("_")[:79].rstrip("_") or "song"


def number(text, default, low, high, whole=True):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return default
    if v != v:
        return default
    v = min(max(v, low), high)
    return int(v) if whole else round(v, 4)


def fresh(file):
    return {"file": file, "macro": "", "speed": 1.0, "level": 80, "transpose": 12, "channel": 0, "event": "none"}


class App:
    def __init__(self):
        self.log, self.printer = log, Printer()
        self.lock = threading.RLock()                   # the files; never held while the printer is asked
        self.syncing = threading.Lock()
        self.info = {}                                  # {file: ((mtime, size), crc, notes, s, error)}
        self.playing, self.until, self.checked, self.wrong = "", 0.0, 0.0, ""
        self.wake, self.pending, self.sync_error = threading.Event(), True, ""
        self.screen = None
        os.makedirs(DATA, exist_ok=True)
        os.makedirs(FOLDER, exist_ok=True)

    # ------------------------------------------------------------ songs: songs.conf is the one of oc-midi

    def songs(self):
        with self.lock:
            out = {f: fresh(f) for f in sorted(os.listdir(FOLDER)) if macros.FILE.fullmatch(f)}
            for line in (read(os.path.join(DATA, "songs.conf")) or b"").decode("utf-8", "replace").splitlines():
                f = line.split("|")
                if len(f) == 7 and f[0] in out:
                    s = out[f[0]]
                    s["macro"] = f[1] if macros.MACRO.fullmatch(f[1]) else ""
                    self.change(s, dict(zip(("speed", "level", "transpose", "channel"), f[2:6])))
                    s["event"] = macros.EVENTS[number(f[6], 0, 0, 4)]
            return list(out.values())[:MAX_SONGS]

    @staticmethod
    def change(s, new):
        s["speed"] = number(new.get("speed"), s["speed"], 0.1, 10, False)
        for k, low, high in (("level", 1, 100), ("transpose", -48, 48), ("channel", 0, 16)):
            s[k] = number(new.get(k), s[k], low, high)

    def save(self, songs, edited=True):
        text = "".join("%s|%s|%g|%d|%d|%d|%d\n" % (s["file"], s["macro"], s["speed"], s["level"], s["transpose"], s["channel"],
                                                   macros.EVENTS.index(s["event"])) for s in songs)
        write(os.path.join(DATA, "songs.conf"), text.encode())
        self.local(songs)
        if edited:
            self.pending = True
            self.wake.set()
            if self.screen:
                self.screen.edited()

    def about(self, file):
        """(crc, notes, seconds, error)"""
        path = os.path.join(FOLDER, file)
        st = os.stat(path)
        known = self.info.get(file)
        if known and known[0] == (st.st_mtime_ns, st.st_size):
            return known[1:]
        data, notes, ms, wrong = b"", -1, 0, ""
        if st.st_size <= MAX_MIDI:
            data = read(path) or b""
            try:
                notes, ms = midifile.info(data)
            except ValueError as e:
                wrong = str(e)
        else:
            wrong = "cannot read"
        self.info[file] = ((st.st_mtime_ns, st.st_size), zlib.crc32(data), notes, ms / 1000, wrong)
        return self.info[file][1:]

    def for_printer(self):
        out = []
        for s in self.songs():
            crc, _, _, wrong = self.about(s["file"])
            if not wrong:
                out.append(dict(s, crc=crc))
        return out

    def seed(self):
        """The included songs, each one only once: deleted ones don't come back"""
        path = os.path.join(DATA, "included.txt")
        done = (read(path) or b"").decode().split()
        for f in sorted(os.listdir(os.path.join(ROOT, "midi"))):
            if macros.FILE.fullmatch(f) and f not in done:
                if not os.path.exists(os.path.join(FOLDER, f)):
                    write(os.path.join(FOLDER, f), read(os.path.join(ROOT, "midi", f)))
                done.append(f)
        write(path, ("\n".join(done) + "\n").encode())

    # ------------------------------------------------------------ the Klipper config, here and on the printer

    def text(self, local):
        return macros.build(self.songs() if local else self.for_printer(), "127.0.0.1:%d" % PORT if local else "")

    def local(self, songs):
        """The macros in the Klipper of this SBC"""
        if not os.path.isfile(SIGN):
            return False
        new = macros.build(songs, "127.0.0.1:%d" % PORT)[0].encode()
        if read(CFG) != new:
            write(CFG, new)
        if (read(OLD) or b"").startswith(b"# Written by the oc-midi plugin"):
            os.unlink(OLD)
        return True

    def sync(self):
        """Songs and macros on the printer, in both modes"""
        with self.syncing:
            self.pending = False
            try:
                said = self.printer.command("oc-midi-files", json.dumps({"port": PORT}), 90)
                got = json.loads(said)
                if got["changed"] or got["songs"] or got["removed"]:
                    log("printer: macros and songs up to date (%d copied, %d removed)" % (got["songs"], got["removed"]))
                self.sync_error = ""
            except (OSError, ValueError, KeyError) as e:
                self.pending = True
                if str(e) != self.sync_error:
                    log("printer not up to date: %s" % e)
                self.sync_error = str(e)
                raise

    def first_time(self):
        """Just installed: in SoC mode the Klipper of the printer loads the macros now, if it has nothing to do. Later there is
        the button on the page."""
        if os.path.exists(FIRST):
            os.unlink(FIRST)
            if not self.printer.tunneled():
                self.restart()
                log("Klipper of the printer restarted: it has the macros now")

    def run_sync(self):
        """At start, after every change, and when the printer comes back"""
        was = False
        while not STOP.is_set():
            self.printer.look()
            there = self.printer.there
            if there and (self.pending or not was):
                try:
                    self.sync()
                    self.first_time()
                except (OSError, ValueError, KeyError):
                    pass
            was = there
            again = 60 if self.pending and there else 10
            if self.wake.wait(again):
                self.wake.clear()
                STOP.wait(1)            # several changes in a row: once

    # ------------------------------------------------------------ playing

    def play(self, file):
        song = next((s for s in self.songs() if s["file"] == file), None)
        if not song:
            raise Wrong("song not found", 404)
        self.wrong = ""
        if self.printer.tunneled():
            if self.print_state(moon(self.printer.moonraker(), "/printer/objects/query?print_stats=state")) in ("printing", "paused"):
                raise Refused("Not while printing")
            said = self.printer.command("oc-midi-play", "play %d %s %g %d %d %d" % (
                PORT, file, song["speed"], song["level"], song["transpose"], song["channel"]))
            seconds = number(said.rpartition(" ")[2], 0, 0, 36000, False)
            self.playing, self.until, self.checked = file, time.monotonic() + seconds + 1, time.monotonic()
            log("playing %s (%.0f s)" % (file, seconds))
            return
        if self.pending:
            self.sync()
        script = 'C5_MIDI FILE="%s" SPEED=%g LEVEL=%d TRANSPOSE=%d CHANNEL=%d' % (
            file, song["speed"], song["level"], song["transpose"], song["channel"])
        for again in range(4):              # another song may need a moment to stop
            try:
                moon(self.printer.moonraker(), "/printer/gcode/script", {"script": script}, 15)
                return
            except MoonError as e:
                if "Already playing" not in str(e) or again == 3:
                    raise
            self.gcode("C5_MIDI_STOP")
            time.sleep(0.25)

    def gcode(self, script):
        moon(self.printer.moonraker(), "/printer/gcode/script", {"script": script}, 15)

    def stop(self):
        self.wrong = ""
        if self.printer.tunneled():
            self.printer.command("oc-midi-play", "stop")
            self.playing = ""
        else:
            self.gcode("C5_MIDI_STOP")

    def on_printer(self):
        """Tunneled mode: is it still playing? It is asked only while a song should be on."""
        now = time.monotonic()
        if self.playing and now - self.checked > 2:
            self.checked = now
            try:
                said = self.printer.command("oc-midi-play", "state", 5)
                if not said.startswith("playing "):
                    self.playing = ""
                    if said.startswith("error "):
                        self.wrong = said[6:]
            except OSError:
                pass
        if self.playing and now > self.until + 5:
            self.playing = ""
        return self.playing

    @staticmethod
    def print_state(result):
        return ((result or {}).get("status", {}).get("print_stats") or {}).get("state") or ""

    def state(self):
        tunneled = self.printer.tunneled()
        out = {"ok": True, "version": VERSION, "mode": "tunneled" if tunneled else "soc", "installed": True, "module": False,
               "loaded": False, "playing": "", "print": "", "error": "", "sbc": self.printer.address or "", "synced": not self.pending}
        try:
            got = moon(self.printer.moonraker(), QUERY)
            status = (got or {}).get("status", {})
            out["print"] = self.print_state(got)
            out["module"] = tunneled or "creator5_midi" in status and "playing" in status["creator5_midi"]
            if not tunneled:
                out["playing"] = status.get("creator5_midi", {}).get("playing") or ""
            out["loaded"] = (status.get("gcode_macro _OC_MIDI") or {}).get("rev") == self.text(tunneled)[1]
        except MoonError as e:
            out["error"] = str(e)
        if tunneled:
            out["playing"] = self.on_printer()
            if not os.path.isfile(SIGN):
                out["error"] = out["error"] or "Update oc-tunneled-mode-monitor: it loads the macros"
        out["error"] = out["error"] or self.wrong
        if self.sync_error:
            out["sbcerr"] = self.sync_error
        return out

    def restart(self):
        url = self.printer.moonraker()
        if self.print_state(moon(url, "/printer/objects/query?print_stats=state")) in ("printing", "paused"):
            raise Wrong("the printer is printing: restart Klipper when it's done", 409)
        if self.pending and not self.printer.tunneled():
            self.sync()
        moon(url, "/printer/restart", {}, 20)

    # ------------------------------------------------------------ the page

    def list(self):
        rows = []
        for s in self.songs():
            _, notes, seconds, wrong = self.about(s["file"])
            rows.append(dict(s, notes=notes, sec=round(seconds, 1), error=wrong))
        bad = [f for f in sorted(os.listdir(FOLDER)) if re.search(r"(?i)\.midi?$", f) and not macros.FILE.fullmatch(f)]
        return {"ok": True, "folder": FOLDER, "songs": rows, "badnames": bad}

    def free(self, base):
        for i in range(1, 1000):
            file = base + (".mid" if i == 1 else "_%d.mid" % i)
            if not os.path.exists(os.path.join(FOLDER, file)):
                return file
        raise Wrong("too many files with this name")

    def add(self, name, data):
        with self.lock:
            if len(self.songs()) >= MAX_SONGS:
                raise Wrong("too many files")
            midifile.info(data)
            file = self.free(safe_name(name))
            write(os.path.join(FOLDER, file), data)
            log("imported %s" % file)
            self.save(self.songs())
            return file

    def rename(self, old, to):
        if "/" in old or old.startswith(".") or not re.search(r"(?i)\.midi?$", old):
            raise Wrong("name not valid")
        base = safe_name(to or old)
        if base + ".mid" == old:
            return
        with self.lock:
            songs = self.songs()
            file = self.free(base)
            try:
                os.rename(os.path.join(FOLDER, old), os.path.join(FOLDER, file))
            except OSError:
                raise Wrong("cannot rename the file", 404) from None
            for s in songs:
                if s["file"] == old:
                    s["file"] = file
            self.save(sorted(songs, key=lambda s: s["file"]))
        if self.screen:
            self.screen.renamed(old, file)

    def delete(self, file):
        with self.lock:
            songs = self.songs()
            if file not in [s["file"] for s in songs]:
                raise Wrong("song not found", 404)
            os.unlink(os.path.join(FOLDER, file))
            log("deleted %s" % file)
            self.save([s for s in songs if s["file"] != file])

    def taken(self, macro):
        """Does Klipper have a command or macro with this name that is not one of ours?"""
        if macro in ("MIDI_STOP", "_OC_MIDI"):
            return True
        if "[gcode_macro %s]\n" % macro in (read(CFG) or b"").decode("utf-8", "replace"):
            return False
        try:
            url = self.printer.moonraker()
            if macro in (moon(url, "/printer/gcode/help", None, 10) or {}):
                return True
            names = (moon(url, "/printer/objects/list", None, 10) or {}).get("objects", [])
            return ("gcode_macro " + macro).lower() in [n.lower() for n in names]
        except MoonError:
            return False

    def edit(self, file, new):
        macro = new.get("macro")
        if macro is not None:
            macro = macro.upper()
            if macro and not macros.MACRO.fullmatch(macro):
                raise Wrong("macro name: letters and _, digits only at the end")
            was = next((s["macro"] for s in self.songs() if s["file"] == file), None)
            if macro and macro != was and self.taken(macro):
                raise Wrong("this macro already exists: choose another name", 409)
        with self.lock:
            songs = self.songs()
            s = next((x for x in songs if x["file"] == file), None)
            if not s:
                raise Wrong("song not found", 404)
            if macro and any(x is not s and x["macro"] == macro for x in songs):
                raise Wrong("this macro already exists: choose another name", 409)
            if macro is not None:
                s["macro"] = macro
            self.change(s, new)
            if new.get("event") in macros.EVENTS:
                s["event"] = new["event"]
            for x in songs:             # one song for each moment
                if x is not s and x["event"] == s["event"]:
                    x["event"] = "none"
            self.save(songs)


class Page(BaseHTTPRequestHandler):
    app = None
    timeout = 20

    def log_message(self, *a):
        pass

    def out(self, code, data, kind="application/json", more=()):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), *more):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer(b"")

    def do_POST(self):
        if not self.headers.get("X-OC-Midi"):       # only this page sends it: other web sites can't start the music from a browser
            return self.out(403, {"ok": False, "error": "missing X-OC-Midi header"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_MIDI:
            return self.out(413, {"ok": False, "error": "file too large"})
        body = self.rfile.read(size)
        if len(body) == size:
            self.answer(body)

    def answer(self, body):
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        try:
            self.route(url.path, q, body)
        except Wrong as e:
            self.out(e.code, {"ok": False, "error": str(e)})
        except BrokenPipeError:
            pass
        except ValueError as e:
            self.out(400, {"ok": False, "error": str(e)})
        except OSError as e:
            self.out(502, {"ok": False, "error": str(e)})

    def route(self, path, q, body):
        app, file = self.app, q.get("file", "")
        done = {"ok": True}
        if self.command == "GET":
            if path in ("/", "/index.html"):
                return self.out(200, read(os.path.join(ROOT, "web", "index.html")), "text/html; charset=utf-8")
            if path == "/api/state":
                return self.out(200, app.state())
            if path == "/api/songs":
                return self.out(200, app.list())
            if path == "/api/printer":
                return self.out(200, {"songs": app.for_printer()})
            if path == "/api/screen":
                return self.out(200, app.screen.for_web(app.screen.fresh()))
            if path in ("/api/file", "/api/export"):
                data = read(os.path.join(FOLDER, file)) if macros.FILE.fullmatch(file) else None
                if data is None:
                    raise Wrong("song not found", 404)
                return self.out(200, data, "audio/midi", [("Content-Disposition", 'attachment; filename="%s"' % file)]
                                if path == "/api/export" else ())
        elif path == "/api/screen":
            asked = json.loads(body or b"null")
            if not isinstance(asked, dict):
                raise Wrong("bad json")
            return self.out(200, app.screen.for_web(app.screen.set(asked)))
        elif path == "/api/import":
            return self.out(200, dict(done, file=app.add(q.get("name", ""), body)))
        else:
            form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()} \
                if path == "/api/song" else {}
            work = {"/api/play": lambda: app.play(file), "/api/stop": app.stop, "/api/restart": app.restart,
                    "/api/rename": lambda: app.rename(file, q.get("to", "")), "/api/delete": lambda: app.delete(file),
                    "/api/song": lambda: app.edit(file, form)}.get(path)
            if work:
                work()
                return self.out(200, done)
        raise Wrong("not found", 404)


class Server(ThreadingHTTPServer):
    daemon_threads = True


def serve():
    from screen import Screen
    app = App()
    app.seed()
    app.local(app.songs())
    app.screen = Screen(app, VERSION, os.path.join(DATA, "screen.json"), STOP)
    Page.app = app
    server = Server(("0.0.0.0", PORT), Page)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: STOP.set())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=app.run_sync, daemon=True).start()
    app.screen.start()
    log("OC Tunneled MIDI %s on port %d, songs in %s" % (VERSION, PORT, FOLDER))
    STOP.wait()
    if app.playing:
        try:
            app.stop()
        except OSError:
            pass
    server.shutdown()
    log("stopped")
    return 0


def copy_from_printer():
    app = App()
    if os.path.exists(os.path.join(DATA, "songs.conf")):
        return 0
    ip = app.printer.ip()
    if not ip:
        return 0
    base = "http://%s:%d/api/" % (ip, int(os.environ.get("OC_PRINTER_MIDI_PORT") or 8795))

    def get(path):
        with OPENER.open(urllib.request.Request(base + path), timeout=8) as r:
            return r.read(MAX_MIDI + 1)
    try:
        songs, files = [], {}
        for s in json.loads(get("songs"))["songs"]:
            s = macros.checked(dict(s, crc=0))
            files[s["file"]] = get("file?file=" + s["file"])
            songs.append(s)
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    for file, data in files.items():
        write(os.path.join(FOLDER, file), data)
    # the included ones that were deleted there must not come back here
    write(os.path.join(DATA, "included.txt"), ("\n".join(sorted(os.listdir(os.path.join(ROOT, "midi")))) + "\n").encode())
    app.save(songs, False)
    print("Songs, macros and settings of the oc-midi on the printer copied here (%d songs)." % len(songs))
    return 0


def main(args):
    if not args:
        return serve()
    if args == ["--import"]:
        return copy_from_printer()
    if args == ["--install"]:
        app = App()
        app.seed()
        if not os.path.exists(CFG):
            write(FIRST, b"")
        if not app.local(app.songs()):
            print("WARNING: %s not found, no macros here: update oc-tunneled-mode-monitor, then this plugin." % SIGN)
        app.save(app.songs(), False)
        return 0
    if args == ["--uninstall"]:
        if (read(CFG) or b"").startswith(macros.HEAD.encode()):
            os.unlink(CFG)
            print("Macros removed from the Klipper config of this SBC.")
        app = App()
        for name, text in (("oc-midi-files", '{"remove": true}'), ("oc-midi-play", "stop"), ("oc-happyscreen", '{"remove": "oc-midi"}')):
            try:
                print("Printer: " + (app.printer.command(name, text) or "nothing to remove"))
            except OSError as e:
                print("WARNING: %s: %s" % (name, e))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
