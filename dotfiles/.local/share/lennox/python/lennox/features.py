"""Features: turn off what you don't use. Background helpers only run while their feature is on.

    lennox-features              every feature, on or off, and the memory the helpers use
    lennox-features sync         start or stop the background helpers to match the settings (login, Settings)
    lennox-features slim         turn every optional extra off (remembers what was on)
    lennox-features unslim       put back what slim mode turned off
    lennox-features --json       the same list as JSON (Lennox Settings > Features)

Nothing is uninstalled: every feature comes back with its switch. Heat alerts stay on in slim mode, because they
protect the laptop.
"""

import json
import os
import signal
import subprocess
import sys

from . import settings as S

BIN = os.path.join(os.path.expanduser("~"), ".local", "bin")
SLIM_SAVE = os.path.join(S.STATE_DIR, "slim-saved.json")
KDECONNECTD = "/usr/lib/kdeconnectd"

# Background helpers: id -> (title, what it does, settings that turn it on, command, text in its command line)
HELPERS = {
    "phone": ("Phone link", "KDE Connect: your phone's notifications, files and battery",
              ["features.phone"], [KDECONNECTD], "kdeconnectd"),
    "clips": ("Game clips", "Keeps the last minutes of a game, ready to save (SUPER + ALT + R)",
              ["clips.mode"], ["lennox-clips", "watch"], "lennox-clips watch"),
    "care": ("Daily care", "Heat alerts, water reminders and prayer times",
             ["care.heat", "care.water", "care.prayer"], ["lennox-care", "watch"], "lennox.care watch"),
    "auto": ("Automatic profiles", "Profiles by Wi-Fi network or time of day",
             ["auto.on"], ["lennox-autoprofile", "watch"], "lennox.autoprofile watch"),
    "game_profiles": ("Game profiles", "Each game's own settings, and game mode by itself when a game opens",
                      ["features.game_profiles"], ["lennox-gameprofile", "watch"], "lennox.gameprofiles watch"),
}

# Extras: on/off settings that only change how the desktop looks or greets you
EXTRAS = [
    ("corners.on", "Rounded screen corners"),
    ("pet.on", "Desktop pet"),
    ("visualizer.on", "Music visualizer on the wallpaper"),
    ("musiccolors.on", "Colors follow the song's cover"),
    ("cursorfx.on", "Cursor effects"),
    ("dynwall.on", "Wallpaper follows the time and weather"),
    ("seasons.on", "Seasonal colors (Ramadan, Eid, ...)"),
    ("lyrics.on", "Lyrics in the island"),
    ("greeting.on", "A hello after you log in"),
    ("features.login_animation", "The welcome animation when you log in"),
    ("mood.on", "Evening mood question"),
    ("tidy.on", "Sort new downloads into folders"),
    ("screensaver.on", "Screensaver"),
]

# What slim mode turns off (heat alerts stay: they protect the laptop)
SLIM = {"features.phone": False, "clips.mode": "off", "care.water": False, "care.prayer": False, "auto.on": False,
        "features.game_profiles": False, **{path: False for path, _title in EXTRAS}}


def get(settings, path):
    section, _, key = path.partition(".")
    return settings.get(section, {}).get(key)


def helper_on(hid, settings):
    if hid == "clips":
        return get(settings, "clips.mode") != "off"
    if hid == "phone" and not os.path.exists(KDECONNECTD):
        return False
    return any(bool(get(settings, path)) for path in HELPERS[hid][2])


def switch_values(hid, on):
    """The settings that turn a helper on or off."""
    if hid == "clips":
        return {"clips.mode": "gaming" if on else "off"}
    if hid == "care":
        return {"care.heat": True} if on else {"care.heat": False, "care.water": False, "care.prayer": False}
    return {HELPERS[hid][2][0]: on}


# ---------------------------------------------------------------- processes

def processes(proc="/proc"):
    """[(pid, command line, memory in KB)] for this user's processes."""
    out = []
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return out
    uid = os.getuid()
    for pid in pids:
        try:
            if os.stat(os.path.join(proc, pid)).st_uid != uid:
                continue
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
            rss = 0
            with open(os.path.join(proc, pid, "status"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1])
                        break
        except (OSError, ValueError):
            continue
        if cmd:
            out.append((int(pid), cmd, rss))
    return out


def matching(procs, text):
    return [p for p in procs if text in p[1] and "lennox-features" not in p[1] and "lennox.features" not in p[1]]


def plan(settings, procs):
    """(helpers to start, helpers to stop) so that what runs matches the settings."""
    start, stop = [], []
    for hid, (_t, _d, _paths, _cmd, text) in HELPERS.items():
        running = bool(matching(procs, text))
        wanted = helper_on(hid, settings)
        if wanted and not running:
            start.append(hid)
        elif running and not wanted:
            stop.append(hid)
    return start, stop


def memory(procs):
    """KB used by Lennox's background helpers and the extras (python and shell scripts with lennox in their name)."""
    total = {hid: sum(p[2] for p in matching(procs, HELPERS[hid][4])) for hid in HELPERS}
    total["all"] = sum(p[2] for p in matching(procs, "lennox")) + sum(p[2] for p in matching(procs, "kdeconnectd"))
    return total


def sync(settings=None, procs=None, dry=False):
    settings = settings or S.load()
    procs = processes() if procs is None else procs
    start, stop = plan(settings, procs)
    if dry:
        return start, stop
    env = dict(os.environ, PATH=BIN + os.pathsep + os.environ.get("PATH", ""))
    for hid in stop:
        if hid == "clips":
            continue                    # the clips watcher stops the recorder itself, then exits
        for pid, _cmd, _rss in matching(procs, HELPERS[hid][4]):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    for hid in start:
        try:
            subprocess.Popen(HELPERS[hid][3], env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    return start, stop


# ---------------------------------------------------------------- slim mode

def set_values(values):
    settings = S.load()
    for path, value in values.items():
        section, _, key = path.partition(".")
        settings.setdefault(section, {})[key] = value
    S.save(settings)


def slim(path=SLIM_SAVE):
    """Turns every optional extra off; remembers the old values (only the first time). Returns what changed."""
    settings = S.load()
    before = {p: get(settings, p) for p in SLIM}
    changed = {p: v for p, v in SLIM.items() if before[p] != v}
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(before, f)
    set_values(SLIM)
    return changed


def is_slim(path=SLIM_SAVE):
    return os.path.exists(path)


def unslim(path=SLIM_SAVE):
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return {}
    saved = {p: v for p, v in saved.items() if p in SLIM and v is not None}
    set_values(saved)
    os.remove(path)
    return saved


def apply_parts(paths):
    parts = []
    for p in paths:
        for part in S.parts_for(p):
            if part not in parts:
                parts.append(part)
    return parts


def report(settings=None, procs=None):
    settings = settings or S.load()
    procs = processes() if procs is None else procs
    mem = memory(procs)
    return {
        "slim": is_slim(),
        "memory_mb": round(mem["all"] / 1024),
        "helpers": [{"id": hid, "title": t, "what": d, "on": helper_on(hid, settings),
                     "running": bool(matching(procs, text)), "memory_mb": round(mem[hid] / 1024),
                     "available": hid != "phone" or os.path.exists(KDECONNECTD)}
                    for hid, (t, d, _p, _c, text) in HELPERS.items()],
        "extras": [{"path": p, "title": t, "on": bool(get(settings, p))} for p, t in EXTRAS],
    }


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "list"
    if cmd in ("list", "--json"):
        data = report()
        if cmd == "--json" or "--json" in argv:
            print(json.dumps(data))
            return 0
        print(f"Lennox helpers use {data['memory_mb']} MB right now" + ("  (slim mode)" if data["slim"] else ""))
        for h in data["helpers"]:
            state = "on " if h["on"] else "off"
            mem = f"  {h['memory_mb']} MB" if h["running"] else ""
            print(f"  [{state}] {h['title']}: {h['what']}{mem}")
        for e in data["extras"]:
            print(f"  [{'on ' if e['on'] else 'off'}] {e['title']}")
        return 0
    if cmd == "sync":
        start, stop = sync()
        for hid in start:
            print(f"started {HELPERS[hid][0]}")
        for hid in stop:
            print(f"stopped {HELPERS[hid][0]}")
        return 0
    if cmd in ("slim", "unslim"):
        changed = slim() if cmd == "slim" else unslim()
        if not changed:
            print("Nothing to change." if cmd == "slim" else "Slim mode is not on.")
            return 0
        from . import apply
        apply.main(apply_parts(changed))
        sync()
        print("Slim mode on: extras and helpers you can live without are off. Undo: lennox-features unslim"
              if cmd == "slim" else "Back as it was before slim mode.")
        return 0
    print("usage: lennox-features [list | sync | slim | unslim | --json]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
