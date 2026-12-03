"""All your games in one list: Steam, Minecraft (Prism Launcher) and Epic (Heroic). No GTK here.

    python3 -m lennox.gamelib list         every game found, one per line (id, source, name)
    python3 -m lennox.gamelib play ID      start one game and remember it as played
"""

import glob
import json
import os
import re
import subprocess
import sys
import time

from . import settings as S

PLAYED = os.path.join(S.STATE_DIR, "games_played.json")
STEAM_ROOTS = ((".local/share/Steam", ["steam"]),
               (".steam/steam", ["steam"]),
               (".var/app/com.valvesoftware.Steam/.local/share/Steam", ["flatpak", "run", "com.valvesoftware.Steam"]))
PRISM_ROOTS = ((".local/share/PrismLauncher", ["prismlauncher"]),
               (".var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher",
                ["flatpak", "run", "org.prismlauncher.PrismLauncher"]))
HEROIC_ROOTS = (".config/heroic", ".var/app/com.heroicgameslauncher.hgl/config/heroic")
# Steam installs its own tools as "apps"; they are not games.
TOOLS = re.compile(r"^(proton|steam linux runtime|steamworks common|steam runtime|steamvr)", re.I)
KV = re.compile(r'"([^"]+)"\s+"([^"]*)"')
SOURCES = ("Steam", "Minecraft", "Epic")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def game(gid, name, source, cmd, cover=None):
    return {"id": gid, "name": name, "source": source, "cmd": cmd, "cover": cover}


# ---------------------------------------------------------------- Steam

def steam_libraries(home):
    """[(steam_root, launcher_cmd, library_path)] for every Steam install and every extra library folder."""
    found, seen = [], set()
    roots = set()
    for rel, cmd in STEAM_ROOTS:
        root = os.path.realpath(os.path.join(home, rel))
        if root in roots or not os.path.isdir(os.path.join(root, "steamapps")):
            continue
        roots.add(root)
        paths = [root] + re.findall(r'"path"\s+"([^"]+)"', _read(os.path.join(root, "steamapps", "libraryfolders.vdf")))
        for path in paths:
            real = os.path.realpath(path.replace("\\\\", "\\"))
            if real not in seen:
                seen.add(real)
                found.append((root, cmd, real))
    return found


def steam_cover(root, appid):
    base = os.path.join(root, "appcache", "librarycache")
    for pattern in (f"{appid}_library_600x900.jpg", f"{appid}/library_600x900.jpg", f"{appid}/*/library_600x900.jpg",
                    f"{appid}_header.jpg", f"{appid}/header.jpg", f"{appid}/*/header.jpg"):
        hits = sorted(glob.glob(os.path.join(base, pattern)))
        if hits:
            return hits[0]
    return None


def manifest(text):
    """The top-level keys of an appmanifest (first value wins, so nested blocks can't overwrite them)."""
    out = {}
    for key, value in KV.findall(text):
        out.setdefault(key.lower(), value)
    return out


def steam_games(home):
    games = []
    for root, cmd, lib in steam_libraries(home):
        for path in sorted(glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf"))):
            info = manifest(_read(path))
            appid, name = info.get("appid", ""), info.get("name", "")
            if not appid.isdigit() or not name or TOOLS.match(name):
                continue
            try:
                ready = int(info.get("stateflags", "4")) & 4      # 4 = fully installed
            except ValueError:
                ready = True
            if ready:
                games.append(game(f"steam:{appid}", name, "Steam", cmd + [f"steam://rungameid/{appid}"],
                                  steam_cover(root, appid)))
    return games


# ---------------------------------------------------------------- Minecraft (Prism Launcher)

def prism_games(home):
    games = []
    for rel, cmd in PRISM_ROOTS:
        base = os.path.join(home, rel)
        try:
            folders = sorted(os.listdir(os.path.join(base, "instances")))
        except OSError:
            continue
        for folder in folders:
            if folder.startswith((".", "_")):
                continue
            cfg = _read(os.path.join(base, "instances", folder, "instance.cfg"))
            if not cfg:
                continue
            values = dict(line.split("=", 1) for line in cfg.splitlines() if "=" in line)
            icon = values.get("iconKey", "")
            cover = None
            for candidate in (os.path.join(base, "instances", folder, icon + ".png"),
                              os.path.join(base, "icons", icon + ".png")):
                if icon and os.path.isfile(candidate):
                    cover = candidate
                    break
            games.append(game(f"prism:{folder}", values.get("name") or folder, "Minecraft", cmd + ["-l", folder], cover))
    return games


# ---------------------------------------------------------------- Epic (Heroic)

def heroic_games(home):
    games = []
    for rel in HEROIC_ROOTS:
        try:
            data = json.loads(_read(os.path.join(home, rel, "legendaryConfig", "legendary", "installed.json")) or "{}")
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        for app, info in sorted(data.items()):
            title = (info or {}).get("title") or app
            if app.lower() == "fortnite" or title.lower() == "fortnite":
                continue                       # Fortnite has its own tile: it needs Epic's launcher and the EAC boot
            games.append(game(f"epic:{app}", title, "Epic",
                              ["xdg-open", f"heroic://launch?appName={app}&runner=legendary"]))
    return games


# ---------------------------------------------------------------- the library

def all_games(home=None):
    home = home or os.path.expanduser("~")
    out, seen = [], set()
    for g in steam_games(home) + prism_games(home) + heroic_games(home):
        if g["id"] not in seen:
            seen.add(g["id"])
            out.append(g)
    return out


def load_played(path=PLAYED):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def record_played(gid, when=None, path=PLAYED):
    played = load_played(path)
    played[gid] = when if when is not None else time.time()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(played, f)
    os.replace(tmp, path)


def ordered(games, played):
    """Recently played first, then A to Z."""
    return sorted(games, key=lambda g: (-played.get(g["id"], 0), g["name"].casefold()))


def matches(g, text="", source="All"):
    return (source == "All" or g["source"] == source) and text.casefold().strip() in g["name"].casefold()


def initials(name):
    words = re.findall(r"[^\W\d_][\w']*", name)
    if not words:
        return "?"
    return "".join(w[0] for w in words[:2]).upper()


def last_played_text(when, now=None):
    if not when:
        return ""
    days = int(((now or time.time()) - when) // 86400)
    return "Played today" if days <= 0 else "Played yesterday" if days == 1 else f"Played {days} days ago"


def start(g, path=PLAYED):
    """Starts a game in the background and remembers it. Game profiles switch on by themselves when its window opens."""
    subprocess.Popen(g["cmd"], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    record_played(g["id"], path=path)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "list"
    games = ordered(all_games(), load_played())
    if cmd == "list":
        for g in games:
            print(f"{g['id']}\t{g['source']}\t{g['name']}")
        if not games:
            print("No games found yet. Install some in Steam, Prism Launcher (Minecraft) or Heroic (Epic).")
        return 0
    if cmd == "play" and len(argv) > 2:
        for g in games:
            if g["id"] == argv[2]:
                start(g)
                return 0
        print(f"No game with id {argv[2]} (see: lennox-gamehub list)", file=sys.stderr)
        return 1
    print("usage: lennox-gamehub [list | play ID]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
