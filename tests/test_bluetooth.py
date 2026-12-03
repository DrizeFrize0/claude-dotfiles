"""The Bluetooth app against a pretend bluetoothctl. Run: xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/python3.12 tests/test_bluetooth.py [SHOT_DIR]"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
T = tempfile.mkdtemp()
os.makedirs(os.path.join(T, "bin"))
os.makedirs(os.path.join(T, "run"))
shutil.copy(os.path.join(HERE, "fake_bluetoothctl.py"), os.path.join(T, "bin", "bluetoothctl"))
os.chmod(os.path.join(T, "bin", "bluetoothctl"), 0o755)
with open(os.path.join(T, "bin", "rfkill"), "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\nexit 0\n")
os.chmod(os.path.join(T, "bin", "rfkill"), 0o755)
STATE = os.path.join(T, "bt.json")
os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1", FAKE_BT=STATE,
                  PATH=os.path.join(T, "bin") + os.pathsep + os.environ["PATH"])
BUDS, MOUSE, PAD, NEW, ANON = ("AA:11:22:33:44:55", "BB:11:22:33:44:55", "CC:11:22:33:44:55", "DD:11:22:33:44:55",
                               "EE:11:22:33:44:55")


def state(**kw):
    s = {"adapter": True, "powered": True, "devices": {
        BUDS: {"name": "Galaxy Buds", "icon": "audio-headphones", "paired": True, "connected": True, "battery": 85},
        MOUSE: {"name": "MX Mouse", "icon": "input-mouse", "paired": True, "connected": False, "off": True},
        PAD: {"name": "Wireless Controller", "icon": "input-gaming", "paired": False, "seen": False},
        NEW: {"name": "JBL Flip", "icon": "audio-card", "paired": False, "seen": False},
        ANON: {"name": "", "paired": False, "seen": False}}}
    s.update(kw)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(s, f)


state()
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import bluetooth as B  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


check(B.adapter() == (True, True), "the adapter is found and on")
devs = B.devices()
check([d["name"] for d in devs] == ["Galaxy Buds", "MX Mouse"], "known devices, connected first")
buds = devs[0]
check(buds["battery"] == 85 and B.kind(buds)[0] == "audio-headphones-symbolic" and B.meta(buds) == "Connected · Battery 85%",
      "battery, icon and the line under the name")
ok, msg = B.connect(MOUSE)
check(not ok and msg.startswith("Couldn't reach it"), f"a device that's off: explained ({msg})")
B.scan(1)
found = {d["mac"]: d for d in B.devices()}
check(PAD in found and NEW in found and ANON in found and B.unnamed(found[ANON]) and not B.unnamed(found[PAD]),
      "a search finds new devices; nameless ones are recognised")
ok, msg = B.pair(NEW)
check(ok and not msg and B.parse_info(NEW, B.bt(["info", NEW])[1])["connected"], "pair = pair + trust + connect")
check(B.forget(NEW)[0] and NEW not in {d["mac"] for d in B.devices()}, "forget removes it")
state(adapter=False)
check(B.adapter() == (False, False) and B.snapshot()["devices"] == [], "no adapter: nothing to list, no crash")
state()

# ---------------------------------------------------------------- the window
app, holder = B.run_window()
app.register(None)
app.activate()
win = holder["win"]
from gi.repository import GLib  # noqa: E402
ctx = GLib.MainContext.default()


def until(cond, s=6):
    end = time.time() + s
    while time.time() < end and not cond():
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


check(until(lambda: win.state is not None) and win.sub.get_label() == "Galaxy Buds connected", "the window reads the state")
check(set(win.rows) == {BUDS, MOUSE} and win.switch.get_active(), "my devices listed, the switch on")
win.search()
check(until(lambda: not win.scanning and NEW in win.rows, 20), "Search finds devices in pairing mode")
check(ANON not in win.rows and PAD in win.rows, "devices without a name are hidden")
if SHOTS:
    until(lambda: False, 0.4)
    subprocess.run(["import", "-window", "root", "-crop", "560x700+0+0", os.path.join(SHOTS, "bluetooth.png")], check=False)
win.act("pair", win.rows[PAD].dev)
check(until(lambda: PAD in win.rows and win.rows[PAD].dev["paired"] and win.rows[PAD].dev["connected"], 10),
      "Pair: it moves to my devices, connected")
check("Paired with Wireless Controller" in win.toasts.last, "…and a toast says so")
win.act("disconnect", win.rows[BUDS].dev)
check(until(lambda: not win.rows[BUDS].dev["connected"]), "Disconnect")
win.act("forget", win.rows[MOUSE].dev)
check(until(lambda: MOUSE not in win.rows), "Forget")
win.switch.set_active(False)
check(until(lambda: win.empty.get_visible() and win.sub.get_label() == "Bluetooth is off"), "off: a 'turn on' card")
win.close()
until(lambda: False, 0.2)

print("FAILED: " + ", ".join(fails) if fails else "OK bluetooth")
sys.exit(1 if fails else 0)
