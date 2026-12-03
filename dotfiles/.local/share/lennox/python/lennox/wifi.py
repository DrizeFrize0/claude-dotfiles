"""Wi-Fi: the networks around you, join one with its password, forget one.

    lennox-wifi            open the window
    lennox-wifi list       print the networks (yours first, then the strongest)
    lennox-wifi on|off     turn Wi-Fi on or off

Works through NetworkManager (nmcli). Saved networks join without asking again.
"""

import sys

from . import sh

CSS = """
.signal-big {{ color: {on_primary_container}; }}
.pw-box {{ margin: 4px 0 4px 54px; }}
"""


# ---------------------------------------------------------------- NetworkManager

def fields(line):
    """One line of `nmcli -t`: values split on ':', where '\\:' and '\\\\' are a literal ':' and '\\'."""
    out, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def nm(args, timeout=15):
    return sh.run(["nmcli"] + args, timeout)


def radio_on():
    return sh.out(["nmcli", "radio", "wifi"]) == "enabled"


def set_radio(on):
    code, _out, err = nm(["radio", "wifi", "on" if on else "off"])
    return code == 0, friendly(err)


def device():
    """(Wi-Fi card, connection on it or ""); ("", "") when there is no Wi-Fi card."""
    for line in sh.out(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]).splitlines():
        f = fields(line)
        if len(f) >= 4 and f[1] in ("wifi", "802-11-wireless"):
            up = f[2].startswith("connected") and f[3] not in ("", "--")
            return f[0], f[3] if up else ""
    return "", ""


def ip_address(dev):
    for line in sh.out(["nmcli", "-t", "-f", "IP4.ADDRESS", "device", "show", dev]).splitlines():
        value = line.split(":", 1)[-1]
        if value:
            return value.split("/")[0]
    return ""


def saved():
    names = set()
    for line in sh.out(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"]).splitlines():
        f = fields(line)
        if len(f) >= 2 and f[1] in ("802-11-wireless", "wifi"):
            names.add(f[0])
    return names


def band(freq):
    try:
        mhz = int(str(freq).split()[0])
    except (ValueError, IndexError):
        return ""
    return "2.4 GHz" if mhz < 3000 else "5 GHz" if mhz < 5925 else "6 GHz"


def networks(rescan=False):
    """[{ssid, signal, secure, band, active, saved}]: one entry per name (its strongest access point)."""
    code, out, _err = nm(["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,FREQ", "device", "wifi", "list",
                          "--rescan", "yes" if rescan else "no"], 30 if rescan else 10)
    known = saved() if code == 0 else set()
    best = {}
    for line in out.splitlines():
        f = fields(line)
        if len(f) < 5 or not f[1].strip():
            continue                                             # hidden networks have no name
        try:
            signal = int(f[2])
        except ValueError:
            signal = 0
        net = {"ssid": f[1], "signal": signal, "secure": f[3].strip() not in ("", "--"), "band": band(f[4]),
               "active": f[0].strip() == "*", "saved": f[1] in known}
        old = best.get(f[1])
        if old is None:
            best[f[1]] = net
        else:
            old["active"] = old["active"] or net["active"]
            if signal > old["signal"]:
                old.update(signal=signal, band=net["band"])
    return sorted(best.values(), key=lambda n: (not n["active"], not n["saved"], -n["signal"], n["ssid"].lower()))


def friendly(err):
    text = (err or "").strip()
    low = text.lower()
    if "secrets were required" in low or "psk" in low or "password" in low and "invalid" in low:
        return "Wrong password. Try again."
    if "no network with ssid" in low:
        return "That network is out of range."
    if "timeout" in low or "timed out" in low:
        return "It took too long. Move closer to the router and try again."
    if "not running" in low:
        return "NetworkManager is not running."
    return text.splitlines()[0].replace("Error: ", "") if text else ""


def connect(ssid, password=None, hidden=False):
    """(ok, message). A saved network joins by itself; a new password is stored in its profile."""
    if ssid in saved() and not hidden:
        if password:
            code, _o, err = nm(["connection", "modify", "id", ssid, "wifi-sec.key-mgmt", "wpa-psk",
                                "wifi-sec.psk", password])
            if code != 0:
                return False, friendly(err)
        code, out, err = nm(["connection", "up", "id", ssid], 60)
    else:
        args = ["device", "wifi", "connect", ssid]
        if password:
            args += ["password", password]
        if hidden:
            args += ["hidden", "yes"]
        code, out, err = nm(args, 60)
    if code == 0:
        return True, f"Connected to {ssid}"
    return False, friendly(err or out) or "Could not connect."


def needs_password(message):
    return message.startswith("Wrong password")


def disconnect(dev):
    code, _o, err = nm(["device", "disconnect", dev])
    return code == 0, friendly(err)


def forget(name):
    code, _o, err = nm(["connection", "delete", "id", name])
    return code == 0, friendly(err)


def snapshot(rescan=False):
    """Everything the window shows, read in one go (in a thread)."""
    dev, conn = device()
    on = radio_on()
    nets = networks(rescan) if dev and on else []
    return {"device": dev, "connection": conn, "on": on, "ip": ip_address(dev) if conn else "", "networks": nets}


def signal_icon(signal):
    for limit, name in ((75, "excellent"), (50, "good"), (25, "ok"), (1, "weak")):
        if signal >= limit:
            return f"network-wireless-signal-{name}-symbolic"
    return "network-wireless-signal-none-symbolic"


def signal_word(signal):
    return "Excellent" if signal >= 75 else "Good" if signal >= 50 else "Fair" if signal >= 25 else "Weak"


def meta(net):
    parts = []
    if net["saved"]:
        parts.append("Saved")
    parts.append("Secured" if net["secure"] else "Open")
    if net["band"]:
        parts.append(net["band"])
    return " · ".join(parts)


# ---------------------------------------------------------------- window

def run_window(dry=False, data=None):
    """dry: record commands instead of running them; data: a fixed snapshot for tests (no nmcli)."""
    from . import appkit as K
    Gtk, GLib = K.Gtk, K.GLib

    class Wifi(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Wi-Fi", default_width=560, default_height=720)
            self.add_css_class("lennox-app")
            K.style(CSS)
            self.dry = dry
            self.calls = []
            self.state = None
            self.busy = False
            self.typing = None                                    # the network whose password box is open

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=26, margin_bottom=26,
                           margin_start=26, margin_end=26)
            self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text="Wi-Fi on or off")
            self.switch_handler = self.switch.connect("notify::active", self._switched)
            self.refresh_button = K.round_button("view-refresh-symbolic", lambda: self.refresh(rescan=True),
                                                 "Look for networks again")
            more = K.round_button("emblem-system-symbolic", lambda: self.launch("nm-connection-editor"),
                                  "More settings: school/work logins, VPN, hotspot, wired")
            head, self.sub = K.header("Wi-Fi", "Looking…", self.refresh_button, more, self.switch)
            page.append(head)
            self.hero = Gtk.Box(spacing=18, css_classes=["hero"])
            page.append(self.hero)
            self.section = Gtk.Label(label="NETWORKS AROUND YOU", xalign=0, css_classes=["section"])
            page.append(self.section)
            self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["lennox-list"])
            page.append(self.list)
            self.hidden_row = self._hidden_row()
            page.append(self.hidden_row)
            self.empty = K.empty("Wi-Fi is off", "Turn it on to see the networks around you.",
                                 K.pill("Turn on", lambda: self.set_power(True), primary=True))
            page.append(self.empty)

            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            scroll.set_child(page)
            self.toasts = K.Toasts(scroll)
            self.set_child(self.toasts.overlay)
            K.escape_closes(self, self._close_prompts)

            if data is not None:
                self.show(data)
            else:
                self.refresh(rescan=False)
                GLib.timeout_add(600, lambda: self.refresh(rescan=True) and False)
                self.timer = GLib.timeout_add_seconds(10, self._tick)
                self.connect("close-request", lambda *_: GLib.source_remove(self.timer) and False)

        # ------------------------------------------------------------ parts
        def _hidden_row(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            toggle = Gtk.Button(label="Join a hidden network…", css_classes=["pill"], halign=Gtk.Align.START)
            form = Gtk.Box(spacing=8)
            self.hidden_name = Gtk.Entry(placeholder_text="Network name", css_classes=["field"], hexpand=True)
            self.hidden_pw = Gtk.PasswordEntry(placeholder_text="Password (empty if open)", show_peek_icon=True,
                                               css_classes=["field"], hexpand=True)
            join = K.pill("Join", self._join_hidden, primary=True)
            self.hidden_pw.connect("activate", lambda *_: self._join_hidden())
            for w in (self.hidden_name, self.hidden_pw, join):
                form.append(w)
            self.hidden_form = Gtk.Revealer(child=form, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            toggle.connect("clicked", lambda _b: self.hidden_form.set_reveal_child(not self.hidden_form.get_reveal_child()))
            box.append(toggle)
            box.append(self.hidden_form)
            return box

        def _hero(self, st):
            K.clear(self.hero)
            net = next((n for n in st["networks"] if n["active"]), None)
            self.hero.set_visible(bool(st["connection"]))
            if not st["connection"]:
                return
            signal = net["signal"] if net else 0
            self.hero.append(Gtk.Image(icon_name=signal_icon(signal), pixel_size=44, css_classes=["signal-big"],
                                       valign=Gtk.Align.CENTER))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(Gtk.Label(label="CONNECTED", xalign=0, css_classes=["hero-eyebrow"]))
            text.append(Gtk.Label(label=st["connection"], xalign=0, css_classes=["hero-name"], wrap=True))
            bits = [f"{signal_word(signal)} signal"] if net else []
            bits += [net["band"]] if net and net["band"] else []
            bits += [st["ip"]] if st["ip"] else []
            text.append(Gtk.Label(label=" · ".join(bits), xalign=0, css_classes=["hero-line"]))
            buttons = Gtk.Box(spacing=8, margin_top=10)
            buttons.append(K.pill("Disconnect", self.disconnect))
            buttons.append(K.pill("Forget", lambda: self.forget(st["connection"])))
            buttons.append(K.pill("Check sites", lambda: self.launch("kitty --class lennox-floating --hold lennox-net check")))
            text.append(buttons)
            self.hero.append(text)

        def _row(self, net):
            button = K.pill("Connect", lambda: self.join(net))
            row = K.list_row(signal_icon(net["signal"]), net["ssid"], meta(net), button)
            outer = row.get_child()
            row.set_child(None)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(outer)
            form = Gtk.Box(spacing=8, css_classes=["pw-box"])
            entry = Gtk.PasswordEntry(placeholder_text=f"Password for {net['ssid']}", show_peek_icon=True,
                                      css_classes=["field"], hexpand=True)
            entry.connect("activate", lambda *_: self.join(net, entry.get_text()))
            form.append(entry)
            form.append(K.pill("Join", lambda: self.join(net, entry.get_text()), primary=True))
            reveal = Gtk.Revealer(child=form, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            box.append(reveal)
            row.set_child(box)
            row.net, row.button, row.reveal, row.entry = net, button, reveal, entry
            return row

        # ------------------------------------------------------------ state
        def refresh(self, rescan=False):
            if data is not None or self.busy:
                return
            K.background(lambda: snapshot(rescan), self.show)

        def _tick(self):
            if not self.busy and self.typing is None:
                self.refresh()
            return True

        def show(self, st):
            self.state = st
            self.switch.handler_block(self.switch_handler)
            self.switch.set_active(st["on"])
            self.switch.handler_unblock(self.switch_handler)
            if not st["device"]:
                self.sub.set_label("No Wi-Fi card found (is NetworkManager running?)")
            elif not st["on"]:
                self.sub.set_label("Wi-Fi is off")
            elif st["connection"]:
                self.sub.set_label(f"Connected to {st['connection']}")
            else:
                self.sub.set_label("Not connected")
            self._hero(st)
            off = not st["device"] or not st["on"]
            self.empty.set_visible(off)
            self.empty.title.set_label("No Wi-Fi card" if not st["device"] else "Wi-Fi is off")
            for w in (self.section, self.list, self.hidden_row, self.refresh_button):
                w.set_visible(not off)
            self.switch.set_sensitive(bool(st["device"]))
            if self.typing is not None:
                return False                                     # don't wipe a password being typed
            K.clear(self.list)
            self.rows = []
            for net in st["networks"]:
                if net["active"]:
                    continue
                row = self._row(net)
                self.list.append(row)
                self.rows.append(row)
            if not self.rows and not off:
                self.list.append(K.list_row("network-wireless-no-route-symbolic", "No other networks found",
                                            "Press ↻ to look again"))
            return False

        # ------------------------------------------------------------ actions
        def _run(self, work, done, toast=None):
            if toast:
                self.toasts.say(toast, 30)
            self.busy = True

            def finish(result):
                self.busy = False
                done(result)
                return False
            if self.dry:
                self.busy = False
                return
            K.background(work, finish)

        def join(self, net, password=None):
            row = next((r for r in getattr(self, "rows", []) if r.net["ssid"] == net["ssid"]), None)
            if net["secure"] and not net["saved"] and not password:
                self._open_password(row)
                return
            self.calls.append(("connect", net["ssid"], bool(password)))
            if row:
                row.button.set_label("Connecting…")
                row.button.set_sensitive(False)

            def done(result):
                ok, message = result
                self.typing = None
                self.toasts.say(message)
                if not ok and needs_password(message) and row:
                    row.button.set_label("Connect")
                    row.button.set_sensitive(True)
                    self._open_password(row)
                    return
                self.refresh()
            self._run(lambda: connect(net["ssid"], password), done, f"Connecting to {net['ssid']}…")

        def _open_password(self, row):
            if row is None:
                return
            for r in self.rows:
                if r is not row:
                    r.reveal.set_reveal_child(False)
            row.reveal.set_reveal_child(True)
            row.entry.set_text("")
            row.entry.grab_focus()
            self.typing = row.net["ssid"]

        def _join_hidden(self):
            name = self.hidden_name.get_text().strip()
            if not name:
                self.toasts.say("Type the network's name first")
                return
            password = self.hidden_pw.get_text() or None
            self.calls.append(("connect-hidden", name, bool(password)))

            def done(result):
                ok, message = result
                self.toasts.say(message)
                if ok:
                    self.hidden_form.set_reveal_child(False)
                    self.hidden_pw.set_text("")
                    self.refresh()
            self._run(lambda: connect(name, password, hidden=True), done, f"Joining {name}…")

        def _close_prompts(self):
            if self.typing is not None:
                for r in self.rows:
                    r.reveal.set_reveal_child(False)
                self.typing = None
                return True
            if self.hidden_form.get_reveal_child():
                self.hidden_form.set_reveal_child(False)
                return True
            return False

        def disconnect(self):
            self.calls.append(("disconnect", self.state["device"]))
            self._run(lambda: disconnect(self.state["device"]),
                      lambda r: (self.toasts.say("Disconnected" if r[0] else r[1]), self.refresh()))

        def forget(self, name):
            self.calls.append(("forget", name))
            self._run(lambda: forget(name),
                      lambda r: (self.toasts.say(f"Forgot {name}" if r[0] else r[1]), self.refresh()))

        def set_power(self, on):
            self.calls.append(("radio", on))
            self._run(lambda: set_radio(on), lambda r: (r[0] or self.toasts.say(r[1]), self.refresh(rescan=on)))

        def _switched(self, switch, _param):
            self.set_power(switch.get_active())

        def launch(self, command):
            self.calls.append(("launch", command))
            if not self.dry:
                K.spawn(command)

    return K.single_window("dev.lennox.Wifi", Wifi)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "list":
        dev, conn = device()
        if not dev:
            print("No Wi-Fi card found (is NetworkManager running?)")
            return 1
        for net in networks(rescan="--rescan" in argv):
            mark = "*" if net["active"] else " "
            print(f"{mark} {net['signal']:3d}%  {net['ssid']}  ({meta(net)})")
        return 0
    if cmd in ("on", "off"):
        ok, message = set_radio(cmd == "on")
        print(f"Wi-Fi {cmd}" if ok else message)
        return 0 if ok else 1
    if cmd:
        print("usage: lennox-wifi [list | on | off]", file=sys.stderr)
        return 2
    app, _holder = run_window()
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
