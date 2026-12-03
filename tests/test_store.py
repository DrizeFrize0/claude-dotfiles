"""The App Store against a pretend Flathub catalog, pacman and flatpak.
Run: xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/python3.12 tests/test_store.py [SHOT_DIR]"""
import datetime
import gzip
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
T = tempfile.mkdtemp()
BIN, STREAM, DB, ROOT, REPO = (os.path.join(T, d) for d in ("bin", "appstream", "pacman", "root", "repo"))
for d in (BIN, os.path.join(STREAM, "icons", "128x128"), DB, os.path.join(ROOT, "usr/share/applications"),
          os.path.join(REPO, "setup/packages"), os.path.join(T, ".config/lennox"), os.path.join(T, "run")):
    os.makedirs(d, exist_ok=True)


def write(path, text, mode=0o644):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


# ---------------------------------------------------------------- a pretend Flathub catalog
XML = """<?xml version="1.0" encoding="UTF-8"?>
<components version="0.8" origin="flathub">
  <component type="desktop-application">
    <id>com.discordapp.Discord</id>
    <name>Discord</name><name xml:lang="ar">ديسكورد</name>
    <summary>Messaging, voice and video client</summary><summary xml:lang="ar">رسائل</summary>
    <description><p>Discord is the easiest way to talk.</p><p xml:lang="ar">عربي</p>
      <ul><li>Voice channels</li><li>Screen share</li></ul></description>
    <categories><category>Network</category><category>InstantMessaging</category></categories>
    <developer_name>Discord Inc.</developer_name>
    <icon type="cached" width="64" height="64">com.discordapp.Discord.png</icon>
    <icon type="cached" width="128" height="128">com.discordapp.Discord.png</icon>
    <screenshots><screenshot type="default">
      <image type="source">https://example.invalid/discord-full.png</image>
      <image type="thumbnail" width="224" height="126">https://example.invalid/discord-224.png</image>
      <image type="thumbnail" width="752" height="423">https://example.invalid/discord-752.png</image>
    </screenshot></screenshots>
    <url type="homepage">https://discord.com</url>
    <project_license>LicenseRef-proprietary</project_license>
    <releases><release version="0.0.71" timestamp="1"/></releases>
    <bundle type="flatpak">app/com.discordapp.Discord/x86_64/stable</bundle>
  </component>
  <component type="desktop-application">
    <id>org.prismlauncher.PrismLauncher.desktop</id>
    <name>Prism Launcher</name><summary>A custom launcher for Minecraft</summary>
    <categories><category>Game</category></categories>
    <bundle type="flatpak">app/org.prismlauncher.PrismLauncher/x86_64/stable</bundle>
  </component>
  <component type="desktop-application">
    <id>org.kde.krita</id><name>Krita</name><summary>Digital painting</summary>
    <categories><category>Graphics</category><category>RasterGraphics</category></categories>
  </component>
  <component type="runtime"><id>org.freedesktop.Platform</id><name>Freedesktop Platform</name></component>
</components>
"""
with gzip.open(os.path.join(STREAM, "appstream.xml.gz"), "wt", encoding="utf-8") as f:
    f.write(XML)
subprocess.run(["convert", "-size", "128x128", "xc:#5865F2", os.path.join(STREAM, "icons/128x128/com.discordapp.Discord.png")],
               check=False)

# ---------------------------------------------------------------- pretend pacman, flatpak, yay, checkupdates
write(os.path.join(BIN, "flatpak"), r"""#!/bin/bash
case "$1 $2" in
  "list --app") [[ "$*" == *name* ]] && printf 'com.discordapp.Discord\tDiscord\t0.0.70\n' || echo com.discordapp.Discord ;;
  "remote-ls --updates") printf 'com.discordapp.Discord\tDiscord\t0.0.71\n' ;;
  search*) [[ "${*: -1}" == *prism* ]] && printf 'Prism Launcher\tA custom launcher for Minecraft\torg.prismlauncher.PrismLauncher\t9.0\tflathub\n' ;;
esac
exit 0
""", 0o755)
write(os.path.join(BIN, "pacman"), r"""#!/bin/bash
case "$1" in
  -Qmq) echo heroic-games-launcher-bin ;;
  -Ss) [[ "$*" == *prism* ]] && printf 'extra/prismlauncher 9.0-1\n    Minecraft launcher with mods\n' ;;
  -Q) [[ -z "$2" ]] && printf 'kitty 0.40-1\ngimp 2.10-1\nheroic-games-launcher-bin 2.15-1\n' || grep -qx "$2" <<<$'kitty\ngimp' ;;
esac
""", 0o755)
write(os.path.join(BIN, "yay"), "#!/bin/bash\n[[ $1 == -Qua ]] && echo 'heroic-games-launcher-bin 2.15-1 -> 2.16-1'\nexit 0\n", 0o755)
write(os.path.join(BIN, "checkupdates"), "#!/bin/bash\nprintf 'linux 6.17-1 -> 6.18-1\\nmesa 25.1-1 -> 25.2-1\\n'\n", 0o755)


def package(name, version, desktop, app_name, reason=None):
    folder = os.path.join(DB, f"{name}-{version}")
    os.makedirs(folder)
    write(os.path.join(folder, "desc"), f"%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%DESC%\nThe {name} package\n\n"
          + (f"%REASON%\n{reason}\n\n" if reason else ""))
    write(os.path.join(folder, "files"), f"%FILES%\nusr/\nusr/bin/{name}\nusr/share/applications/{desktop}\n")
    write(os.path.join(ROOT, "usr/share/applications", desktop),
          f"[Desktop Entry]\nType=Application\nName={app_name}\nComment={app_name} app\nIcon={name}\nExec={name}\n"
          "[Desktop Action new]\nName=Another name\n")


package("kitty", "0.40-1", "kitty.desktop", "kitty")
package("gimp", "2.10-1", "gimp.desktop", "GIMP")
package("heroic-games-launcher-bin", "2.15-1", "heroic.desktop", "Heroic Games Launcher")
package("qt6-tools", "6.9-1", "assistant.desktop", "Qt Assistant", reason=1)
os.makedirs(os.path.join(DB, "zlib-1.3-1"))
write(os.path.join(DB, "zlib-1.3-1", "files"), "%FILES%\nusr/lib/libz.so\n")
write(os.path.join(REPO, "setup/packages/core.txt"), "# Base tools\nkitty\n")
write(os.path.join(T, ".config/lennox/repo"), REPO)

os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  XDG_CACHE_HOME=os.path.join(T, ".cache"), GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1",
                  LENNOX_APPSTREAM_DIR=STREAM, LENNOX_PACMAN_DB=DB, LENNOX_STORE_ROOT=ROOT,
                  PATH=BIN + os.pathsep + os.environ["PATH"])
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import appstore as A  # noqa: E402
from lennox import store as S  # noqa: E402

A.AUR_RPC = "http://127.0.0.1:9/{}"                  # no AUR in tests
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


# ---------------------------------------------------------------- the catalog
cat = S.catalog()
check(sorted(cat) == ["com.discordapp.Discord", "org.kde.krita", "org.prismlauncher.PrismLauncher"],
      "apps read, runtimes skipped, '.desktop' ids fixed by the bundle")
d = cat["com.discordapp.Discord"]
check(d["name"] == "Discord" and d["summary"] == "Messaging, voice and video client", "English name and line, not Arabic")
check(d["description"] == ["Discord is the easiest way to talk.", "• Voice channels", "• Screen share"],
      "description: paragraphs and bullet points")
check(d["screenshots"] == ["https://example.invalid/discord-752.png"], "a screenshot thumbnail big enough to look good")
check(d["icon"].endswith("icons/128x128/com.discordapp.Discord.png") and d["developer"] == "Discord Inc."
      and d["version"] == "0.0.71", "icon file, developer, version")
check(os.path.exists(os.path.join(T, ".cache/lennox/store-catalog.json")) and S.catalog() == cat, "kept in the cache")
check([t for t, _a in S.shelves(cat)] == ["Games and launchers", "Chat with friends", "Make things"],
      "shelves only show apps Flathub really has")
check(len(S.shelves({})) == len(S.SHELVES) and S.hero({})["name"], "without a catalog the shelves still show")
check(S.hero(cat, datetime.date(2026, 12, 3))["id"] in cat, "today's pick is an app from the catalog")
check([a["id"] for a in S.in_category(cat, "games")] == ["org.prismlauncher.PrismLauncher"], "a category's apps")

apps = {a["id"]: a for a in S.installed_apps(cat)}
check(set(apps) == {"com.discordapp.Discord", "kitty", "gimp", "heroic-games-launcher-bin", "qt6-tools"},
      "installed: Flatpaks and packages that add an app (not libraries)")
check(apps["gimp"]["removable"] and apps["gimp"]["source"] == "arch", "GIMP may be removed")
check(not apps["kitty"]["removable"] and apps["kitty"]["why"] == "Part of Lennox", "Lennox's own apps can't be removed")
check(not apps["qt6-tools"]["removable"] and apps["qt6-tools"]["why"] == "Needed by another app", "dependencies can't")
check(apps["heroic-games-launcher-bin"]["source"] == "aur" and apps["heroic-games-launcher-bin"]["name"] == "Heroic Games Launcher",
      "AUR apps are recognised, with their real name")
ups, system = S.updates(cat)
check([(u["source"], u["id"]) for u in ups] == [("flathub", "com.discordapp.Discord"), ("aur", "heroic-games-launcher-bin")]
      and len(system) == 2, "updates: Flatpaks and the AUR; system updates counted apart")
found = S.enrich(A.search(["prism"]), cat)
check({(r["source"], r["id"]) for r in found} == {("flathub", "org.prismlauncher.PrismLauncher"), ("arch", "prismlauncher")},
      "search: Flathub and Arch together")
check(next(r for r in found if r["source"] == "arch")["summary"] == "Minecraft launcher with mods", "Arch results get a line")

# ---------------------------------------------------------------- the window
app, holder = S.run_window(dry=True)
app.register(None)
app.activate()
win = holder["win"]
from gi.repository import GLib  # noqa: E402
ctx = GLib.MainContext.default()


def until(cond, s=8):
    end = time.time() + s
    while time.time() < end and not cond():
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


def shot(name):
    if SHOTS:
        until(lambda: False, 0.5)
        subprocess.run(["import", "-window", "root", "-crop", "1060x780+0+0", os.path.join(SHOTS, name)], check=False)


check(until(lambda: win.loaded) and win.shelf_names == ["Games and launchers", "Chat with friends", "Make things"],
      "Explore: today's pick and the shelves")
check(win.is_installed(S.pick(win.cat, "com.discordapp.Discord")) and not win.is_installed(S.pick(win.cat, "org.kde.krita")),
      "installed Flatpaks are known")
shot("store-explore.png")
win.open_category("games", "Games")
check(win.current == "category" and [a["id"] for a in win.category_apps] == ["org.prismlauncher.PrismLauncher"],
      "a category opens")
win.open_detail(S.pick(win.cat, "com.discordapp.Discord"))
check(win.current == "detail" and win.back.get_visible(), "an app's page, with a back button")
shot("store-detail.png")
win.go_back()
check(win.current == "category", "Back goes back")
win.act("install", S.pick(win.cat, "org.kde.krita"))
check(until(lambda: win.busy is None) and ("install", "flathub", "org.kde.krita") in win.calls
      and "Krita installed" in win.toasts.last, "Install runs the install")
win.search.set_text("prism")
check(until(lambda: getattr(win, "search_results", None)) and win.current == "search"
      and {r["source"] for r in win.search_results} == {"flathub", "arch"}, "typing searches")
shot("store-search.png")
win.show_tab("installed")
check(until(lambda: getattr(win, "installed_list", None)) and len(win.installed_list) == 5
      and win.tab_buttons["installed"].has_css_class("active"), "Installed tab")
shot("store-installed.png")
win.launch(win.installed_list[0])
check(("open", win.installed_list[0]["id"]) in win.calls, "Open")
win.show_tab("updates")
check(until(lambda: getattr(win, "update_list", None) is not None) and win.update_count == 4
      and win.tab_buttons["updates"].get_label() == "Updates (4)", "Updates tab counts them")
win.update_all()
check(("update-all",) in win.calls, "Update everything")
win.show_tab("explore")
check(win.current == "explore" and not win.search.get_text(), "back to Explore clears the search")
win.close()
until(lambda: False, 0.2)

print("FAILED: " + ", ".join(fails) if fails else "OK store")
sys.exit(1 if fails else 0)
