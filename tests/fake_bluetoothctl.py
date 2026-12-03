#!/usr/bin/env python3
"""A pretend bluetoothctl for the Bluetooth tests. State in the JSON file $FAKE_BT; calls logged to $FAKE_BT.log."""
import json
import os
import sys

PATH = os.environ["FAKE_BT"]
with open(PATH, encoding="utf-8") as f:
    s = json.load(f)
a = sys.argv[1:]
with open(PATH + ".log", "a", encoding="utf-8") as f:
    f.write(" ".join(a) + "\n")
if a[:1] == ["--timeout"]:
    a = a[2:]


def save():
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(s, f)


def fail(msg):
    print(msg)
    sys.exit(1)


devs = s["devices"]
cmd, mac = (a + ["", ""])[:2]
if cmd == "show":
    if not s["adapter"]:
        print("No default controller available")
    else:
        print(f"Controller 00:1A:7D:DA:71:13 (public)\n\tName: lennox\n\tPowered: {'yes' if s['powered'] else 'no'}")
elif cmd == "power":
    s["powered"] = mac == "on"
    save()
    print(f"Changing power {mac} succeeded")
elif cmd == "devices":
    for m, d in devs.items():
        if d.get("seen", True):
            print(f"Device {m} {d.get('name') or m.replace(':', '-')}")
elif cmd == "info":
    d = devs.get(mac)
    if not d:
        fail(f"Device {mac} not available")
    print(f"Device {mac} (public)")
    if d.get("name"):
        print(f"\tName: {d['name']}\n\tAlias: {d['name']}")
    else:
        print(f"\tAlias: {mac.replace(':', '-')}")
    if d.get("icon"):
        print(f"\tIcon: {d['icon']}")
    for k in ("paired", "trusted", "connected"):
        print(f"\t{k.capitalize()}: {'yes' if d.get(k) else 'no'}")
    if d.get("battery") is not None:
        print(f"\tBattery Percentage: 0x{d['battery']:02x} ({d['battery']})")
elif cmd == "scan":
    for d in devs.values():
        d["seen"] = True
    save()
    print("Discovery started")
elif cmd == "connect":
    d = devs[mac]
    if d.get("off"):
        fail(f"Attempting to connect to {mac}\nFailed to connect: org.bluez.Error.Failed br-connection-page-timeout")
    d["connected"] = True
    save()
    print(f"Attempting to connect to {mac}\nConnection successful")
elif cmd == "disconnect":
    devs[mac]["connected"] = False
    save()
    print(f"Attempting to disconnect from {mac}\nSuccessful disconnected")
elif cmd == "remove":
    del devs[mac]
    save()
    print("Device has been removed")
elif cmd == "pair":
    devs[mac]["paired"] = True
    save()
    print(f"Attempting to pair with {mac}\nPairing successful")
elif cmd == "trust":
    devs[mac]["trusted"] = True
    save()
    print(f"Changing {mac} trust succeeded")
else:
    fail("Invalid command")
