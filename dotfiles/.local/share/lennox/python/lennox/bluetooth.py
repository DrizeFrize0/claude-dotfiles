"""Bluetooth: your headphones, mouse and controller in one window; find and pair new ones.

    lennox-bluetooth            open the window
    lennox-bluetooth list       print your devices
    lennox-bluetooth on|off     turn Bluetooth on or off

Works through BlueZ (bluetoothctl). Pairing codes, when a device asks for one, are shown by the
Bluetooth helper that starts with Lennox.
"""

import re
import sys

from . import sh

MAC = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$", re.I)
KINDS = {                     # BlueZ "Icon" -> (icon, what it is)
    "audio-headset": ("audio-headset-symbolic", "Headset"),
    "audio-headphones": ("audio-headphones-symbolic", "Headphones"),
    "audio-card": ("audio-speakers-symbolic", "Speaker"),
    "input-mouse": ("input-mouse-symbolic", "Mouse"),
    "input-keyboard": ("input-keyboard-symbolic", "Keyboard"),
    "input-gaming": ("input-gaming-symbolic", "Controller"),
    "input-tablet": ("input-tablet-symbolic", "Drawing tablet"),
    "phone": ("phone-symbolic", "Phone"),
    "computer": ("computer-symbolic", "Computer"),
    "video-display": ("video-display-symbolic", "Screen"),
}
CSS = """
.scan-spinner {{ color: {primary}; }}
"""


# ---------------------------------------------------------------- BlueZ

def bt(args, timeout=12):
    return sh.run(["bluetoothctl"] + args, timeout)


def adapter():
    """(there is an adapter, it is powered)."""
    code, out, _err = bt(["show"], 5)
    if code != 0 or "No default controller" in out or "Controller" not in out:
        return False, False
    return True, bool(re.search(r"^\s*Powered:\s*yes", out, re.M))


def set_power(on):
    if on:
        sh.run(["rfkill", "unblock", "bluetooth"], 5)
    code, out, err = bt(["power", "on" if on else "off"], 8)
    ok = code == 0 and "Failed" not in out
    return ok, "" if ok else friendly(out + err)


def parse_info(mac, text):
    info = {"mac": mac, "name": "", "icon": "", "paired": False, "connected": False, "trusted": False, "battery": None}
    for line in text.splitlines():
        key, _sep, value = line.strip().partition(": ")
        value = value.strip()
        if key == "Alias" or key == "Name" and not info["name"]:
            info["name"] = value
        elif key == "Icon":
            info["icon"] = value
        elif key in ("Paired", "Connected", "Trusted"):
            info[key.lower()] = value == "yes"
        elif key == "Battery Percentage":
            m = re.search(r"\((\d+)\)", value)
            info["battery"] = int(m.group(1)) if m else None
    return info


def unnamed(dev):
    """BlueZ names a device that never told its name after its address (AA-BB-CC-...)."""
    name = dev["name"].replace("-", ":")
    return not dev["name"] or bool(MAC.match(name))


def devices():
    """Every device BlueZ knows (paired or just seen in a search), connected first."""
    out = []
    for line in bt(["devices"], 6)[1].splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 2 and parts[0] == "Device" and MAC.match(parts[1]):
            dev = parse_info(parts[1], bt(["info", parts[1]], 5)[1])
            if not dev["name"] and len(parts) == 3:
                dev["name"] = parts[2]
            out.append(dev)
    return sorted(out, key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))


def kind(dev):
    return KINDS.get(dev["icon"], ("bluetooth-symbolic", "Device"))


def meta(dev):
    if dev["connected"]:
        parts = ["Connected"]
    elif dev["paired"]:
        parts = ["Not connected"]
    else:
        parts = [kind(dev)[1]]
    if dev["battery"] is not None:
        parts.append(f"Battery {dev['battery']}%")
    return " · ".join(parts)


def friendly(text):
    low = (text or "").lower()
    if "br-connection-profile-unavailable" in low or "profile-unavailable" in low:
        return "It's on, but not in pairing/connect mode. Turn it off and on, then try again."
    if "page-timeout" in low or "timeout" in low or "not available" in low or "host is down" in low:
        return "Couldn't reach it. Make sure it's on and close by."
    if "authenticationfailed" in low or "authentication" in low:
        return "Pairing was refused. Put the device in pairing mode and try again."
    if "alreadyexists" in low:
        return "Already paired."
    if "blocked" in low or "rfkill" in low:
        return "Bluetooth is blocked. Turn it on first."
    for line in (text or "").splitlines():
        if "Failed" in line or "Error" in line:
            return line.strip()
    return "Something went wrong."


def _done(code, out, err, good):
    text = out + err
    ok = code == 0 and "Failed" not in text and "Error" not in text
    return ok or good in text, text


def connect(mac):
    ok, text = _done(*bt(["connect", mac], 25), "Connection successful")
    return ok, "" if ok else friendly(text)


def disconnect(mac):
    ok, text = _done(*bt(["disconnect", mac], 10), "Successful disconnected")
    return ok, "" if ok else friendly(text)


def forget(mac):
    ok, text = _done(*bt(["remove", mac], 10), "Device has been removed")
    return ok, "" if ok else friendly(text)


def pair(mac):
    """Pair, trust (so it reconnects by itself next time), connect."""
    ok, text = _done(*bt(["pair", mac], 40), "Pairing successful")
    if not ok and "alreadyexists" not in text.lower():
        return False, friendly(text)
    bt(["trust", mac], 8)
    ok, text = _done(*bt(["connect", mac], 25), "Connection successful")
    return True, "" if ok else "Paired. Connect it when you're ready."


def scan(seconds=10):
    bt(["--timeout", str(seconds), "scan", "on"], seconds + 5)


def snapshot():
    have, on = adapter()
    return {"adapter": have, "on": on, "devices": devices() if have and on else []}


# ---------------------------------------------------------------- window

def run_window(dry=False):
    from . import appkit as K
    Gtk, GLib = K.Gtk, K.GLib

    class Bluetooth(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Bluetooth", default_width=560, default_height=700)
            self.add_css_class("lennox-app")
            K.style(CSS)
            self.dry = dry
            self.calls = []
            self.state = None
            self.busy = set()                                    # devices with a pair/connect running
            self.scanning = False

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=26, margin_bottom=26,
                           margin_start=26, margin_end=26)
            self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text="Bluetooth on or off")
            self.switch_handler = self.switch.connect("notify::active", lambda s, _p: self.power(s.get_active()))
            more = K.round_button("emblem-system-symbolic", lambda: self.launch("blueman-manager"),
                                  "More settings: file sending, audio profiles")
            head, self.sub = K.header("Bluetooth", "Looking…", more, self.switch)
            page.append(head)
            self.mine_label = Gtk.Label(label="MY DEVICES", xalign=0, css_classes=["section"])
            page.append(self.mine_label)
            self.mine = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["lennox-list"])
            page.append(self.mine)
            near_head = Gtk.Box(spacing=10)
            near_head.append(Gtk.Label(label="NEARBY", xalign=0, css_classes=["section"], hexpand=True))
            self.spinner = Gtk.Spinner(css_classes=["scan-spinner"], valign=Gtk.Align.CENTER)
            near_head.append(self.spinner)
            self.scan_button = K.pill("Search", self.search, tooltip="Find devices in pairing mode")
            near_head.append(self.scan_button)
            self.near_head = near_head
            page.append(near_head)
            self.near = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["lennox-list"])
            page.append(self.near)
            self.empty = K.empty("Bluetooth is off", "Turn it on to use your headphones, mouse or controller.",
                                 K.pill("Turn on", lambda: self.power(True), primary=True))
            page.append(self.empty)

            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            scroll.set_child(page)
            self.toasts = K.Toasts(scroll)
            self.set_child(self.toasts.overlay)
            K.escape_closes(self)
            self.refresh()
            self.timer = GLib.timeout_add_seconds(5, self._tick)
            self.connect("close-request", lambda *_: GLib.source_remove(self.timer) and False)

        def refresh(self):
            K.background(snapshot, self.show)

        def _tick(self):
            if not self.busy and not self.scanning:
                self.refresh()
            return True

        def show(self, st):
            self.state = st
            self.switch.handler_block(self.switch_handler)
            self.switch.set_active(st["on"])
            self.switch.handler_unblock(self.switch_handler)
            self.switch.set_sensitive(st["adapter"])
            mine = [d for d in st["devices"] if d["paired"]]
            near = [d for d in st["devices"] if not d["paired"] and not unnamed(d)]
            connected = [d for d in mine if d["connected"]]
            if not st["adapter"]:
                self.sub.set_label("No Bluetooth adapter found")
            elif not st["on"]:
                self.sub.set_label("Bluetooth is off")
            elif connected:
                self.sub.set_label(", ".join(d["name"] for d in connected) + " connected")
            else:
                self.sub.set_label("On · nothing connected")
            off = not st["adapter"] or not st["on"]
            self.empty.set_visible(off)
            self.empty.title.set_label("No Bluetooth adapter" if not st["adapter"] else "Bluetooth is off")
            for w in (self.mine_label, self.mine, self.near_head, self.near):
                w.set_visible(not off)
            K.clear(self.mine)
            K.clear(self.near)
            self.rows = {}
            for d in mine:
                self.mine.append(self._row(d))
            if not mine:
                self.mine.append(K.list_row("bluetooth-symbolic", "No devices yet",
                                            "Put your headphones or controller in pairing mode and press Search"))
            for d in near:
                self.near.append(self._row(d))
            if not near:
                self.near.append(K.list_row("system-search-symbolic", "Searching…" if self.scanning else "Nothing new nearby",
                                            "" if self.scanning else "Press Search to look for devices"))
            return False

        def _row(self, d):
            icon, _what = kind(d)
            ends = []
            if d["mac"] in self.busy:
                ends.append(Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER))
            elif d["paired"]:
                if d["connected"]:
                    ends.append(K.pill("Disconnect", lambda: self.act("disconnect", d)))
                else:
                    ends.append(K.pill("Connect", lambda: self.act("connect", d), primary=True))
                ends.append(K.round_button("user-trash-symbolic", lambda: self.act("forget", d), f"Forget {d['name']}"))
            else:
                ends.append(K.pill("Pair", lambda: self.act("pair", d), primary=True))
            row = K.list_row(icon, d["name"], meta(d), *ends, on=d["connected"])
            row.dev = d
            self.rows[d["mac"]] = row
            return row

        # ------------------------------------------------------------ actions
        def act(self, what, d):
            self.calls.append((what, d["mac"]))
            if self.dry:
                return
            work = {"connect": connect, "disconnect": disconnect, "forget": forget, "pair": pair}[what]
            words = {"connect": "Connecting to", "disconnect": "Disconnecting", "forget": "Forgetting", "pair": "Pairing with"}
            done_words = {"connect": "Connected to", "disconnect": "Disconnected", "forget": "Forgot", "pair": "Paired with"}
            self.busy.add(d["mac"])
            self.toasts.say(f"{words[what]} {d['name']}…", 40)
            if self.state:
                self.show(self.state)

            def done(result):
                ok, message = result
                self.busy.discard(d["mac"])
                self.toasts.say(f"{done_words[what]} {d['name']}" if ok and not message else message)
                self.refresh()
            K.background(lambda: work(d["mac"]), done)

        def search(self):
            if self.scanning or self.dry:
                self.calls.append(("scan",))
                return
            self.scanning = True
            self.spinner.start()
            self.scan_button.set_sensitive(False)
            if self.state:
                self.show(self.state)

            def done(_result):
                self.scanning = False
                self.spinner.stop()
                self.scan_button.set_sensitive(True)
                self.refresh()
            K.background(lambda: scan(10), done)

            def peek():                                          # show finds while the search runs
                if not self.scanning:
                    return False
                self.refresh()
                return True
            GLib.timeout_add_seconds(3, peek)

        def launch(self, command):
            self.calls.append(("launch", command))
            if not self.dry:
                K.spawn(command)

        def power(self, on):
            self.calls.append(("power", on))
            if self.dry:
                return
            K.background(lambda: set_power(on), lambda r: (r[0] or self.toasts.say(r[1]), self.refresh()))

    return K.single_window("dev.lennox.Bluetooth", Bluetooth)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "list":
        have, on = adapter()
        if not have:
            print("No Bluetooth adapter found")
            return 1
        print(f"Bluetooth is {'on' if on else 'off'}")
        for d in devices() if on else []:
            if d["paired"] or not unnamed(d):
                print(f"{'*' if d['connected'] else ' '} {d['name']}  ({meta(d)})  {d['mac']}")
        return 0
    if cmd in ("on", "off"):
        ok, message = set_power(cmd == "on")
        print(f"Bluetooth {cmd}" if ok else message)
        return 0 if ok else 1
    if cmd:
        print("usage: lennox-bluetooth [list | on | off]", file=sys.stderr)
        return 2
    app, _holder = run_window()
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
