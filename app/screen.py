"""The page on the touchscreen of the printer: the ticked songs and a stop. The same page and choice as oc-midi on the Creator."""
import threading
import time

from happypage import HappyPage
from printer import PORT


def nice(file):
    """jingle_bells.mid -> Jingle bells"""
    name = file.rpartition(".")[0].replace("_", " ").replace("-", " ")
    return name[:1].upper() + name[1:]


class Screen(HappyPage):
    def __init__(self, app, version, path, stop):
        self.app, self.last, self.state, self.state_at = app, "", None, -9.0
        super().__init__("oc-midi", "oc-midi-screen", "oc_midi", version, path, app.printer.ip, app.printer.moonraker, self.once, stop, PORT)

    def once(self, text):
        """The printer may be off for days: the same line is written once."""
        if text != self.last:
            self.last = text
            self.app.log(text)

    def parts(self):
        out = {"stop": ("button", "Stop", {"colour": "danger"})}
        out.update((s["file"], ("button", nice(s["file"]), {})) for s in self.app.songs())
        return out

    def first(self):
        return list(self.parts())[:self.most]

    def now_playing(self):
        """Asked once for each question of the page"""
        if time.monotonic() - self.state_at > 0.5:
            self.state = self.app.state()
            self.state_at = time.monotonic()
        return self.state

    def values(self):
        return {}

    def hidden(self):
        return [] if self.now_playing()["playing"] else ["stop"]

    def line(self):
        s = self.now_playing()
        if s["playing"]:
            return "Playing: " + nice(s["playing"]), "success"
        if s["error"]:
            return s["error"], "danger"
        if s["print"] in ("printing", "paused"):
            return "No music during a print", "dim"
        return "Tap a song", "dim"

    def tap(self, ident, value):
        self.later("Stopping..." if ident == "stop" else "Starting...", lambda: self.app.stop() if ident == "stop" else self.app.play(ident))

    def later(self, busy, work):
        """As in happypage.py, but only an error stays on the line: the rest is the state itself."""
        with self.lock:
            if self.busy:
                return
            self.busy = busy

        def go():
            try:
                work()
            except Exception as e:
                self.said, self.said_at = (str(e)[:160] or type(e).__name__, "danger"), time.monotonic()
            self.state_at, self.busy = -9.0, ""
        threading.Thread(target=go, daemon=True).start()

    def renamed(self, old, new):
        if old in self.now["items"]:
            self.set({"items": [new if i == old else i for i in self.now["items"]]})
        self.edited()
