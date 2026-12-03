#!/usr/bin/env python3
"""A pretend nmcli for the Wi-Fi tests. State lives in the JSON file $FAKE_NM; every call is logged to $FAKE_NM.log."""
import json
import os
import sys

PATH = os.environ["FAKE_NM"]
with open(PATH, encoding="utf-8") as f:
    s = json.load(f)
a = sys.argv[1:]
with open(PATH + ".log", "a", encoding="utf-8") as f:
    f.write(" ".join(a) + "\n")


def save():
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(s, f)


def esc(v):
    return v.replace("\\", "\\\\").replace(":", "\\:")


def fail(msg, code=4):
    print(msg, file=sys.stderr)
    sys.exit(code)


if a[:2] == ["radio", "wifi"]:
    if len(a) == 2:
        print(s["radio"])
    else:
        s["radio"] = "enabled" if a[2] == "on" else "disabled"
        if a[2] == "off":
            s["connected"] = ""
        save()
elif a[-1:] == ["device"] and "DEVICE,TYPE,STATE,CONNECTION" in a:
    print("lo:loopback:unmanaged:--")
    up = s["connected"] and s["radio"] == "enabled"
    print(f"wlan0:wifi:{'connected' if up else 'disconnected'}:{esc(s['connected']) if up else '--'}")
elif "IP4.ADDRESS" in a:
    print("IP4.ADDRESS[1]:192.168.1.20/24")
elif "NAME,TYPE" in a:
    for name in s["saved"]:
        print(f"{esc(name)}:802-11-wireless")
    print("Wired connection 1:802-3-ethernet")
elif a[-4:-2] == ["list", "--rescan"] or "IN-USE,SSID,SIGNAL,SECURITY,FREQ" in a:
    if s["radio"] != "enabled":
        sys.exit(0)
    for ssid, signal, security, freq in s["aps"]:
        mark = "*" if ssid and ssid == s["connected"] else ""
        print(f"{mark}:{esc(ssid)}:{signal}:{esc(security)}:{freq} MHz")
elif a[:3] == ["device", "wifi", "connect"]:
    ssid = a[3]
    pw = a[a.index("password") + 1] if "password" in a else None
    ap = next((x for x in s["aps"] if x[0] == ssid), None)
    if ap is None and "hidden" not in a:
        fail(f"Error: No network with SSID '{ssid}' found.", 10)
    want = s["passwords"].get(ssid)
    if want and pw != want:
        fail("Error: Connection activation failed: (7) Secrets were required, but not provided.")
    s["connected"] = ssid
    if ssid not in s["saved"]:
        s["saved"].append(ssid)
    save()
    print(f"Device 'wlan0' successfully activated with '{ssid}'.")
elif a[:3] == ["connection", "up", "id"]:
    s["connected"] = a[3]
    save()
elif a[:3] == ["connection", "modify", "id"]:
    s["passwords"][a[3]] = a[a.index("wifi-sec.psk") + 1]
    save()
elif a[:3] == ["connection", "delete", "id"]:
    if a[3] not in s["saved"]:
        fail(f"Error: unknown connection '{a[3]}'.", 10)
    s["saved"].remove(a[3])
    if s["connected"] == a[3]:
        s["connected"] = ""
    save()
elif a[:2] == ["device", "disconnect"]:
    s["connected"] = ""
    save()
else:
    fail("Error: fake nmcli does not know: " + " ".join(a), 2)
