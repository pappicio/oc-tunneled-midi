"""The service with the real commands of the API Server and a simulated printer.
python3 tests/test_midi.py API_SERVER_DIR PLAYER [OC_MIDI (of a PC): same macros, same reading of the files]"""
import http.server, json, os, re, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request

R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); API, PLAYER = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
W = tempfile.mkdtemp(prefix="octm."); H = W + "/home/printer_data"; OC = W + "/creator"; fails = []
sys.path.insert(0, R + "/app"); sys.dont_write_bytecode = True
import macros, midifile
def check(name, good, extra=""):
    print(("PASS " if good else "FAIL ") + name + ("" if good else "   " + str(extra)[:900]))
    if not good: fails.append(name)
def wait(ok, s=12):
    end = time.time() + s
    while time.time() < end and not ok(): time.sleep(0.05)
    return ok()
def rd(p):
    try:
        with open(p, "rb") as f: return f.read().decode("latin1")
    except FileNotFoundError: return None
def wr(p, t):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f: f.write(t)
CRE = {"mode": "tunneled", "up": True, "old": False, "cmds": []}


class Moon(http.server.BaseHTTPRequestHandler):
    """Moonraker, one here and one on the printer"""
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def out(self, d, code=200):
        b = json.dumps(d).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def frame(self):
        head = self.rfile.read(2); size = head[1] & 0x7F
        size = int.from_bytes(self.rfile.read(2), "big") if size == 126 else size
        mask = self.rfile.read(4); data = bytes(b ^ mask[k & 3] for k, b in enumerate(self.rfile.read(size)))
        return json.loads(data) if head[0] & 15 == 1 else self.frame()
    def tell(self, m):
        raw = json.dumps(m).encode(); self.wfile.write(b"\x81" + (bytes([len(raw)]) if len(raw) < 126 else b"\x7e" + len(raw).to_bytes(2, "big")) + raw); self.wfile.flush()
    def do_GET(self):
        k = self.server.k
        if self.path == "/websocket":
            self.send_response(101); self.end_headers(); self.close_connection = True; self.frame(); k["agent"] += 1; me = k["agent"]
            self.tell({"jsonrpc": "2.0", "result": {"connection_id": 1}, "id": 1})
            while k["agent"] == me:
                if k["ask"]: self.tell(dict(k["ask"].pop(0), jsonrpc="2.0", id=77)); k["said"].append(self.frame())
                time.sleep(0.02)
            return
        if "help" in self.path: return self.out({"result": {"PLAY_MIDI": "x", "G28": "y"}})
        if "list" in self.path: return self.out({"result": {"objects": ["toolhead", "gcode_macro Other_One"]}})
        st = {"print_stats": {"state": k["print"]}}
        if k["rev"]: st["gcode_macro _OC_MIDI"] = {"rev": k["rev"]}
        if k["name"] == "creator" and k["rev"]: st["creator5_midi"] = {"playing": k["playing"]}
        self.out({"result": {"status": st}})
    def do_POST(self):
        k = self.server.k; b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/printer/restart":
            m = re.search(r"variable_rev: (\d+)", rd(k["cfg"]) or ""); k["rev"] = int(m[1]) if m else 0; k["restarts"] += 1; return self.out({"result": "ok"})
        s = b["script"]; k["gcode"].append(s)
        if s == "C5_MIDI_STOP": k["playing"] = None
        elif k["print"] == "printing": return self.out({"error": {"message": "Not while printing"}}, 400)
        elif k["playing"]: return self.out({"error": {"message": "Already playing %s; C5_MIDI_STOP first" % k["playing"]}}, 400)
        else:
            f = re.search('FILE="(.*?)"', s)[1]
            if not os.path.isfile(OC + "/klipper/config/midi/" + f): return self.out({"error": {"message": "No " + f}}, 400)
            k["playing"] = f
        self.out({"result": "ok"})


class Api(http.server.BaseHTTPRequestHandler):
    """The API Server: status, board, bridge with the real commands"""
    board = {}
    def log_message(self, *a): pass
    def out(self, d, code=200):
        b = json.dumps(d).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if not CRE["up"]: return self.connection.close()
        if self.path == "/api/status": return self.out({"mode": CRE["mode"], "screen": "happy"})
        k = self.path.split("/")[-1]; self.out({"value": self.board[k]}) if k in self.board else self.out({}, 404)
    def do_POST(self):
        b = self.rfile.read(int(self.headers["Content-Length"])).decode(); name = self.path.split("/")[-1]
        if not CRE["up"]: return self.connection.close()
        if "/data/" in self.path: self.board[name] = b; return self.out({"success": True})
        CRE["cmds"].append((name, b))
        if name == "oc-happyscreen": return self.out({"success": True, "stdout": "The printer has its own oc-midi: its page is left alone." if CRE.pop("own", 0) else "page"})
        if CRE["old"]: return self.out({}, 404)
        cmd = [PLAYER] if name == "oc-midi-play" else [sys.executable, "-I", API + "/bridge/" + name]
        r = subprocess.run(cmd, input=b, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=PENV)
        self.out({"success": r.returncode == 0, "stdout": r.stdout, "stderr": r.stderr})


def serve(h, port=0, **k):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", port), h); s.k = k; s.daemon_threads = True; threading.Thread(target=s.serve_forever, daemon=True).start(); return s
kinds = dict(print="standby", rev=0, playing=None, restarts=0)
def moon(name, cfg): return serve(Moon, name=name, cfg=cfg, gcode=[], agent=0, ask=[], said=[], **kinds)
SCFG, CCFG = H + "/config/mode-monitor/oc-tunneled-midi.cfg", OC + "/klipper/config/api-server/oc-tunneled-midi.cfg"
sbc, creator, api = moon("sbc", SCFG), moon("creator", CCFG), serve(Api); S, C = sbc.k, creator.k; ME = 18796
wr(H + "/config/printer.cfg", "x"); wr(H + "/config/config.json", '{"creator_ip": "127.0.0.1"}'); wr(H + "/config/mode-monitor/mode-monitor.cfg", "# x\n"); wr(H + "/config/mode-monitor/oc-midi.cfg", "# Written by the oc-midi plugin: x\n")
wr(OC + "/klipper/config/api-server/api-server.cfg", "# x\n"); os.makedirs(OC + "/bridge"); wr(OC + "/klipper/config/midi/mine.mid", "mine"); wr(OC + "/klipper/config/api-server/oc-midi.cfg", "# Written by the oc-midi plugin: x\n")
wr(W + "/bin/cmd_pwm", '#!/bin/sh\n[ $1 != config ]\n'); os.chmod(W + "/bin/cmd_pwm", 0o755); mark = W + "/tunneled.sh"; wr(mark, ""); os.chmod(mark, 0o755); os.makedirs(W + "/tmp")
PENV = dict(os.environ, OC_API_BASE_DIR=OC, OC_BRIDGE_PEER="127.0.0.1", OC_MIDI_TMP=W + "/tmp", OC_MIDI_TUNNEL_MARK=mark, OC_MIDI_MOON_PORT=str(sbc.server_port), PATH=W + "/bin:" + os.environ["PATH"], OC_MIDI_PWM_DUMP=W + "/pwm", OC_MIDI_PWM_WAIT="1")
ENV = dict(os.environ, HOME=W + "/home", OC_MIDI_PORT=str(ME), OC_PRINTER_API_PORT=str(api.server_port), OC_PRINTER_MOONRAKER_PORT=str(creator.server_port), OC_MOONRAKER_URL="http://127.0.0.1:%d" % sbc.server_port, OC_MIDI_FRESH="0.2", PYTHONDONTWRITEBYTECODE="1", OC_PRINTER_MIDI_PORT="9")
for k in ("OC_CONFIG_DIR", "OC_MIDI_DATA"): ENV.pop(k, None)
APP = [sys.executable, R + "/app/midi.py"]
def hand(*a, **e): r = subprocess.run(APP + list(a), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=dict(ENV, **e), timeout=60); return r.returncode, r.stdout
def call(path, body=None, own=True):
    r = urllib.request.Request("http://127.0.0.1:%d/api/%s" % (ME, path), body.encode() if isinstance(body, str) else body, {"X-OC-Midi": "1"} if own else {})
    try:
        with urllib.request.urlopen(r, timeout=40) as x: d = x.read(); return x.status, json.loads(d) if d[:1] == b"{" else d
    except urllib.error.HTTPError as e: return e.code, json.load(e)
    except OSError: return 0, {}
def st(): return call("state")[1]
def songs(): return {s["file"]: s for s in call("songs")[1]["songs"]}
def on_creator(): return sorted(os.listdir(OC + "/klipper/config/midi"))
def touch(k, method, **p): n = len(k["said"]); k["ask"].append({"method": method, "params": p}); wait(lambda: len(k["said"]) > n); return k["said"][-1]

old = sys.argv[3] if len(sys.argv) > 3 else None
INCLUDED = sorted(os.listdir(R + "/midi")); logf = open(W + "/log", "w"); p = None
try:
    a = open(R + "/app/macros.py").read(); b = open(API + "/bridge/oc-midi-files").read(); same = lambda t: t[t.index("# --- the same"):t.index("# --- to here")]
    check("the same build() on the printer", same(a) == same(b))
    check("install", hand("--install")[0] == 0 and rd(SCFG) and rd(H + "/config/mode-monitor/oc-midi.cfg") is None and rd(H + "/oc_midi_data/first") == "")
    CRE["mode"] = "soc"; os.chmod(mark, 0o644)
    p = subprocess.Popen(APP, env=ENV, stdout=logf, stderr=subprocess.STDOUT)
    check("starts, included songs", wait(lambda: call("songs")[0] == 200, 20) and sorted(songs()) == INCLUDED and all(s["notes"] > 0 and s["sec"] > 0 for s in songs().values()))
    check("SoC: copied to the printer, the others stay", wait(lambda: rd(CCFG)) and on_creator() == sorted(INCLUDED + ["mine.mid"]) and rd(OC + "/klipper/config/api-server/oc-midi.cfg") is None, on_creator())
    check("SoC: its Klipper loads them at the first installation", wait(lambda: C["restarts"] == 1) and wait(lambda: st().get("loaded") and st()["module"] and st()["synced"]), st())
    check("SoC: play, another one, stop", call("play?file=jingle_bells.mid", "")[0] == 200 and st()["playing"] == "jingle_bells.mid" and call("play?file=avvio.mid", "")[0] == 200 and st()["playing"] == "avvio.mid" and call("stop", "")[0] == 200 and not st()["playing"], st())
    C["print"] = "printing"; code, d = call("play?file=avvio.mid", ""); check("SoC: not while printing", code == 502 and d["error"] == "Not while printing" and call("restart", "")[0] == 409); C["print"] = "standby"
    check("a macro for a song, one that plays at the end", call("song?file=jingle_bells.mid", "macro=jingle&speed=1.5&level=60&transpose=0&channel=0&event=complete")[0] == 200 and wait(lambda: "[gcode_macro JINGLE]" in rd(CCFG) and "[gcode_macro JINGLE]" in rd(SCFG) and st()["synced"]))
    check("on the printer C5_MIDI, here the service", 'C5_MIDI FILE="jingle_bells.mid" SPEED=1.5 LEVEL=60 TRANSPOSE=0 CHANNEL=0' in rd(CCFG) and "curl" not in rd(CCFG) and "http://127.0.0.1:%d/api/play?file=jingle_bells.mid" % ME in rd(SCFG) and "C5_MIDI " not in rd(SCFG))
    check("not loaded: the page says it", not st()["loaded"] and call("restart", "")[0] == 200 and st()["loaded"])
    if old:
        d = W + "/cmp"; shutil.copytree(H + "/config/midi", d + "/c/midi"); shutil.copytree(H + "/oc_midi_data", d + "/d"); wr(d + "/c/printer.cfg", ""); wr(d + "/c/api-server/api-server.cfg", "")
        subprocess.run([old, "--dir", R, "--install"], env=dict(os.environ, OC_MIDI_DATA=d + "/d", OC_MIDI_CONFIG=d + "/c"), check=True, stdout=subprocess.DEVNULL)
        strip = lambda t: re.sub(r"folder: .*", "", re.sub(r"variable_rev: \d+", "", t.split("\n\n", 1)[1]))
        check("the same macros as oc-midi", strip(rd(d + "/c/api-server/oc-midi.cfg")) == strip(rd(CCFG)), rd(d + "/c/api-server/oc-midi.cfg"))
        q = subprocess.Popen([old, "--dir", R, "--port", "18797"], env=dict(os.environ, OC_MIDI_DATA=d + "/d", OC_MIDI_CONFIG=d + "/c", OC_MIDI_TUNNEL_MARK="/no"), stdout=subprocess.DEVNULL)
        def theirs():
            try: return json.load(urllib.request.urlopen("http://127.0.0.1:18797/api/songs"))
            except OSError: return None
        wait(theirs); t = {s["file"]: s for s in theirs()["songs"]}
        check("the same reading of the files", all((t[f]["notes"], s["macro"], s["event"]) == (s["notes"], t[f]["macro"], t[f]["event"]) and abs(t[f]["sec"] - s["sec"]) < 0.11 for f, s in songs().items()), t)
        shutil.copytree(H, W + "/h2/printer_data", ignore=shutil.ignore_patterns("oc_midi_data", "midi")); code, said = hand("--import", HOME=W + "/h2", OC_PRINTER_MIDI_PORT="18797")
        conf = lambda x: sorted((rd(x) or "").split("\n")); check("songs copied from the one of the printer", code == 0 and "12 songs" in said and conf(W + "/h2/printer_data/oc_midi_data/songs.conf") == conf(H + "/oc_midi_data/songs.conf") and hand("--import", HOME=W + "/h2", OC_PRINTER_MIDI_PORT="18797")[1] == "", said)
        q.terminate()
    check("names", [call("song?file=avvio.mid", "macro=" + m)[0] for m in ("A", "1AB", "G28", "PLAY_MIDI", "OTHER_ONE", "MIDI_STOP", "JINGLE", "_ABC", "AB%0A")] == [400, 400, 400, 409, 409, 409, 409, 400, 400], [call("song?file=avvio.mid", "macro=" + m) for m in ("A", "1AB", "G28", "PLAY_MIDI", "OTHER_ONE", "MIDI_STOP", "JINGLE", "_ABC", "AB%0A")])
    data = open(R + "/midi/avvio.mid", "rb").read()
    code, d = call("import?name=" + urllib.parse.quote("Mia Canzone (1).MID"), data); check("import", code == 200 and d["file"] == "mia_canzone_1.mid" and call("import?name=mia%20canzone%201", data)[1]["file"] == "mia_canzone_1_2.mid" and wait(lambda: "mia_canzone_1_2.mid" in on_creator()), (d, on_creator()))
    check("not a MIDI", call("import?name=x", b"zzz")[0] == 400 and call("file?file=../printer.cfg")[0] == 404 and call("export?file=avvio.mid")[1] == data)
    wr(H + "/config/midi/Brutto Nome.mid", ""); shutil.copy(R + "/midi/errore.mid", H + "/config/midi/Brutto Nome.mid")
    check("a name put there by hand", call("songs")[1]["badnames"] == ["Brutto Nome.mid"] and call("rename?file=Brutto%20Nome.mid", "")[0] == 200 and "brutto_nome.mid" in songs() and call("rename?file=..%2Fprinter.cfg&to=x", "")[0] == 400)
    check("rename keeps macro and event", call("rename?file=jingle_bells.mid&to=campane", "")[0] == 200 and songs()["campane.mid"]["macro"] == "JINGLE" and songs()["campane.mid"]["event"] == "complete")
    call("delete?file=mia_canzone_1.mid", ""); check("deleted here and on the printer, never the ones of others", wait(lambda: "mia_canzone_1.mid" not in on_creator() and "jingle_bells.mid" not in on_creator() and "campane.mid" in on_creator()) and "mine.mid" in on_creator(), on_creator())
    check("only from the page", call("stop", "", own=False)[0] == 403)
    # touchscreen
    got = call("screen")[1]; check("touchscreen: off, what can be ticked", not got["on"] and [x["id"] for x in got["parts"]] == ["stop"] + sorted(songs()))
    CRE["own"] = 1; call("screen", '{"on": true, "items": ["stop", "campane.mid"]}'); check("touchscreen: agent on the printer in SoC", wait(lambda: C["agent"] == 1) and ("oc-happyscreen", '{"install": "oc-midi"}') in CRE["cmds"])
    touch(C, "buttons"); check("touchscreen: page asked again after the printer's own is gone", wait(lambda: CRE["cmds"].count(("oc-happyscreen", '{"install": "oc-midi"}')) == 2), CRE["cmds"])
    b = touch(C, "buttons")["result"]; check("touchscreen: ticked ones", [i["id"] for i in b["items"]] == ["stop", "campane.mid"] and b["items"][1]["text"] == "Campane" and b["hidden"] == ["stop"] and b["line"]["text"] == "Tap a song", b)
    touch(C, "tap", id="campane.mid"); check("touchscreen: play", wait(lambda: touch(C, "state")["result"]["line"]["text"] == "Playing: Campane") and C["playing"] == "campane.mid"); touch(C, "tap", id="stop"); check("touchscreen: stop", wait(lambda: not C["playing"]))
    check("touchscreen: only the ticked ones", "error" in touch(C, "tap", id="avvio.mid"))
    # tunneled
    CRE["mode"] = "tunneled"; os.chmod(mark, 0o755); n = len(C["gcode"]); wait(lambda: st()["mode"] == "tunneled"); m = re.search(r"variable_rev: (\d+)", rd(SCFG)); S["rev"] = int(m[1])
    check("tunneled: ready", st()["loaded"] and st()["module"] and not st()["error"], st())
    check("tunneled: the printer plays, not its Klipper", call("play?file=avvio.mid", "")[0] == 200 and st()["playing"] == "avvio.mid" and len(C["gcode"]) == n, st())
    check("tunneled: another one, stop", call("play?file=campane.mid", "")[0] == 200 and st()["playing"] == "campane.mid" and call("stop", "")[0] == 200 and not st()["playing"])
    line = re.search(r"CMD=oc_midi PARAMS=\"(http://\S+campane.mid)\"", rd(SCFG))[1]; subprocess.run(["curl", "-s", "-S", "-m", "8", "-X", "POST", "-H", "X-OC-Midi:1", "-d", "x", line], stdout=subprocess.DEVNULL)
    check("tunneled: as its macro does", st()["playing"] == "campane.mid"); S["print"] = "printing"; check("tunneled: a print starts, silence", wait(lambda: not st()["playing"])); check("tunneled: not while printing", call("play?file=avvio.mid", "")[1]["error"] == "Not while printing"); S["print"] = "standby"
    check("touchscreen: agent here in tunneled mode", wait(lambda: S["agent"] >= 1)); touch(S, "tap", id="campane.mid"); check("touchscreen: tunneled", wait(lambda: touch(S, "state")["result"]["line"]["text"] == "Playing: Campane")); call("stop", "")
    call("song?file=avvio.mid", "macro=PARTENZA&event=start"); check("tunneled: written on the printer too", wait(lambda: "PARTENZA" in rd(CCFG) and "_OC_MIDI_START" in rd(CCFG)))
    CRE["up"] = False; time.sleep(0.5); call("song?file=avvio.mid", "macro=DOPO_TUTTO"); t = time.time(); x = st(); check("printer off: the page works", x["ok"] and not x["synced"] and time.time() - t < 8 and call("play?file=avvio.mid", "")[1]["error"] == "The printer does not answer", x)
    CRE["up"] = True; check("printer back: written by itself", wait(lambda: "DOPO_TUTTO" in rd(CCFG), 25))
    CRE["old"] = True; check("old API Server: it is said", "1.32.0" in call("play?file=avvio.mid", "")[1]["error"]); CRE["old"] = False
    os.makedirs(OC + "/plugins/oc-midi"); call("song?file=avvio.mid", "macro=UNO_DUE"); check("the printer has its own: refused", wait(lambda: "its own" in st().get("sbcerr", "")) and "UNO_DUE" not in rd(CCFG), st()); shutil.rmtree(OC + "/plugins")
    p.terminate(); check("stops", p.wait(6) == 0)
    code, said = hand("--uninstall"); check("uninstall", code == 0 and rd(SCFG) is None and rd(CCFG) is None and "campane.mid" in on_creator() and rd(H + "/oc_midi_data/songs.conf"), said)
    logf.flush(); check("log", "Traceback" not in rd(W + "/log"), rd(W + "/log")[-1500:])
finally:
    if p: p.kill()
    subprocess.run(["pkill", "-x", "oc-midi-play"]); shutil.rmtree(W, 1)
print("%d FAILURES" % len(fails) if fails else "ALL OK"); sys.exit(bool(fails))
