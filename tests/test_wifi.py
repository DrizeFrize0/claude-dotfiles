"""The Wi-Fi app against a pretend nmcli. Run: xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/python3.12 tests/test_wifi.py [SHOT_DIR]"""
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
shutil.copy(os.path.join(HERE, "fake_nmcli.py"), os.path.join(T, "bin", "nmcli"))
os.chmod(os.path.join(T, "bin", "nmcli"), 0o755)
STATE = os.path.join(T, "nm.json")
os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1", FAKE_NM=STATE,
                  PATH=os.path.join(T, "bin") + os.pathsep + os.environ["PATH"])
with open(STATE, "w", encoding="utf-8") as f:
    json.dump({"radio": "enabled", "connected": "Home", "saved": ["Home"], "passwords": {"Cafe": "secret123"},
               "aps": [["Home", 82, "WPA2", 5180], ["Home", 40, "WPA2", 2437], ["Cafe", 61, "WPA2", 2412],
                       ["Lab:5G", 35, "WPA3", 5500], ["Library", 20, "", 2462], ["", 70, "WPA2", 2412]]}, f)
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import wifi as W  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


def log():
    with open(STATE + ".log", encoding="utf-8") as f:
        return f.read()


check(W.fields(r"*:Lab\:5G:35:WPA3:5500 MHz") == ["*", "Lab:5G", "35", "WPA3", "5500 MHz"]
      and W.fields(r"a\\b:c") == ["a\\b", "c"], "nmcli -t lines with ':' and '\\' in a name")
nets = W.networks()
names = [n["ssid"] for n in nets]
check(names[0] == "Home" and nets[0]["active"] and nets[0]["saved"], "the network you're on comes first")
check(names.count("Home") == 1 and nets[0]["signal"] == 82 and nets[0]["band"] == "5 GHz",
      "one entry per name, with its strongest access point")
check("" not in names and "Lab:5G" in names, "hidden networks are skipped; a ':' in a name survives")
lib = next(n for n in nets if n["ssid"] == "Library")
check(not lib["secure"] and W.meta(lib) == "Open · 2.4 GHz" and W.meta(nets[0]) == "Saved · Secured · 5 GHz", "meta line")
check(W.signal_icon(82).endswith("excellent-symbolic") and W.signal_icon(30).endswith("ok-symbolic")
      and W.signal_icon(0).endswith("none-symbolic"), "signal icons")
ok, msg = W.connect("Cafe", "wrong")
check(not ok and W.needs_password(msg), f"a wrong password says so ({msg})")
ok, msg = W.connect("Cafe", "secret123")
check(ok and msg == "Connected to Cafe" and "Cafe" in W.saved(), "the right password joins and is saved")
ok, _msg = W.connect("Home")
check(ok and "connection up id Home" in log(), "a saved network joins without a password")
ok, msg = W.connect("Faraway")
check(not ok and msg == "That network is out of range.", "out of range")
check(W.forget("Cafe")[0] and "Cafe" not in W.saved(), "forget")
check(W.friendly("Error: Timeout expired (90 seconds)").startswith("It took too long"), "timeouts are explained")

# ---------------------------------------------------------------- the window (real flow, pretend nmcli)
app, holder = W.run_window()
app.register(None)
app.activate()
win = holder["win"]
from gi.repository import GLib  # noqa: E402
ctx = GLib.MainContext.default()


def pump(s):
    end = time.time() + s
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.01)


def until(cond, s=6):
    end = time.time() + s
    while time.time() < end and not cond():
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


check(until(lambda: win.state is not None) and win.sub.get_label() == "Connected to Home", "the window reads the state")
check(win.hero.get_visible() and win.switch.get_active(), "connected: the card at the top, the switch on")
pump(1.2)                                                   # the rescan after opening
check([r.net["ssid"] for r in win.rows] == ["Cafe", "Lab:5G", "Library"], "the other networks are listed, strongest first")
if SHOTS:
    pump(0.3)
    subprocess.run(["import", "-window", "root", "-crop", "560x720+0+0", os.path.join(SHOTS, "wifi.png")], check=False)
cafe = win.rows[0]
cafe.button.emit("clicked")
check(win.typing == "Cafe" and cafe.reveal.get_reveal_child(), "a new secured network asks for its password")
cafe.entry.set_text("nope")
cafe.entry.emit("activate")
check(until(lambda: "Wrong password" in win.toasts.last), "wrong password: says so")
check(until(lambda: win.typing == "Cafe"), "…and the password box stays open")
row = next(r for r in win.rows if r.net["ssid"] == "Cafe")
row.entry.set_text("secret123")
row.entry.emit("activate")
check(until(lambda: win.sub.get_label() == "Connected to Cafe"), "the right password: connected")
check(win.typing is None and "Connected to Cafe" in win.toasts.last, "the box closes and a toast confirms")
win.switch.set_active(False)
check(until(lambda: win.empty.get_visible()), "Wi-Fi off: a 'turn on' card instead of the list")
check(not win.list.get_visible() and win.sub.get_label() == "Wi-Fi is off", "…and the list is hidden")
win.empty.get_last_child().get_first_child().emit("clicked")
check(until(lambda: win.state["on"] and not win.empty.get_visible()), "Turn on brings the list back")
win.hidden_name.set_text("Secret Lab")
win.hidden_pw.set_text("")
win._join_hidden()
check(until(lambda: "connect Secret Lab" in log() and "hidden yes" in log()), "a hidden network joins with 'hidden yes'")
win.close()
pump(0.2)

print("FAILED: " + ", ".join(fails) if fails else "OK wifi")
sys.exit(1 if fails else 0)
