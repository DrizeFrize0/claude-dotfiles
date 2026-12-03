"""The Games window and its library. Run: xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/python3.12 tests/test_gamehub.py [SHOT_DIR]"""
import os
import subprocess
import sys
import tempfile
import time

T = tempfile.mkdtemp()
os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  XDG_STATE_HOME=os.path.join(T, "state"), GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1",
                  LENNOX_FN_ROOT=os.path.join(T, "fnroot"))
os.makedirs(os.path.join(T, "run"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotfiles", ".local", "share",
                                "lennox", "python"))
from lennox import gamelib as L, gamehub as H  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


def write(path, text):
    path = os.path.join(T, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def acf(appid, name, flags=4):
    return (f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"StateFlags"\t\t"{flags}"\n'
            f'\t"UserConfig"\n\t{{\n\t\t"name"\t\t"not this"\n\t}}\n}}\n')


S = ".local/share/Steam"
write(f"{S}/steamapps/appmanifest_730.acf", acf(730, "Counter-Strike 2"))
write(f"{S}/steamapps/appmanifest_1493710.acf", acf(1493710, "Proton Experimental"))
write(f"{S}/steamapps/appmanifest_1070560.acf", acf(1070560, "Steam Linux Runtime 1.0 (scout)"))
write(f"{S}/steamapps/appmanifest_413150.acf", acf(413150, "Stardew Valley", flags=1026))     # still downloading
write(f"{S}/steamapps/libraryfolders.vdf", f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{T}/{S}"\n\t}}\n'
                                             f'\t"1"\n\t{{\n\t\t"path"\t\t"{T}/games/SteamLibrary"\n\t}}\n}}\n')
write("games/SteamLibrary/steamapps/appmanifest_1091500.acf", acf(1091500, "Cyberpunk 2077"))
write(f"{S}/appcache/librarycache/730/library_600x900.jpg", "")      # replaced with a real image below
subprocess.run(["convert", "-size", "300x450", "gradient:#334477-#aa3355",
                os.path.join(T, S, "appcache/librarycache/730/library_600x900.jpg")], check=False)
write(".local/share/PrismLauncher/instances/Survival/instance.cfg", "InstanceType=OneSix\nname=Survival 1.21\niconKey=grass\n")
subprocess.run(["convert", "-size", "64x64", "xc:#55aa33", os.path.join(T, ".local/share/PrismLauncher/icons/grass.png")],
               check=False) if os.makedirs(os.path.join(T, ".local/share/PrismLauncher/icons"), exist_ok=True) is None else None
write(".local/share/PrismLauncher/instances/_LAUNCHER_TEMP/instance.cfg", "name=temp\n")
write(".config/heroic/legendaryConfig/legendary/installed.json",
      '{"Fortnite": {"title": "Fortnite"}, "Sugar": {"title": "Rocket League"}}')

games = L.all_games(T)
names = {g["name"]: g for g in games}
check("Counter-Strike 2" in names and "Cyberpunk 2077" in names, "Steam games from every library folder")
check(not any(n.startswith(("Proton", "Steam Linux")) for n in names), "Steam's own tools are not games")
check("Stardew Valley" not in names, "a game still downloading is left out")
check(names["Counter-Strike 2"]["cmd"] == ["steam", "steam://rungameid/730"], "Steam games start through steam://")
check(names["Counter-Strike 2"]["cover"].endswith("730/library_600x900.jpg"), "Steam cover art is found")
check(names.get("Survival 1.21", {}).get("cmd") == ["prismlauncher", "-l", "Survival"]
      and "temp" not in names, "Minecraft instances start with prismlauncher -l; temp folders are skipped")
check(names["Survival 1.21"]["cover"].endswith("icons/grass.png"), "a Minecraft instance's icon is found")
css = H.cover_css(games)
check(css.count("background-image") == 2 and "file://" in css and H.cover_name(names["Counter-Strike 2"]) in css,
      "cover art is one CSS rule per game with a picture")
check("Rocket League" in names and "Fortnite" not in names, "Epic games come from Heroic, Fortnite is left to its own tile")
check(names["Rocket League"]["cmd"][1].startswith("heroic://launch?appName=Sugar"), "Epic games start through Heroic")
check(L.all_games(os.path.join(T, "nobody")) == [], "no stores: an empty list, no crash")

played = os.path.join(T, "state", "lennox", "games_played.json")
L.record_played("steam:1091500", when=time.time() - 86400 * 3, path=played)
L.record_played("prism:Survival", when=time.time(), path=played)
order = [g["id"] for g in L.ordered(games, L.load_played(played))]
check(order[:2] == ["prism:Survival", "steam:1091500"], "recently played first")
check(L.last_played_text(time.time() - 86400 * 3) == "Played 3 days ago" and L.last_played_text(time.time()) == "Played today"
      and L.last_played_text(0) == "", "played-ago text")
check(L.initials("Counter-Strike 2") == "CS" and L.initials("Minecraft") == "M" and L.initials("Survival 1.21") == "S" and L.initials("!!") == "?", "initials")
check(L.matches(names["Cyberpunk 2077"], "cyber") and not L.matches(names["Cyberpunk 2077"], "", "Epic"), "search and filter")
check(H.fortnite_buttons("ready")[0][:2] == ("Play", "lennox-fortnite play")
      and H.fortnite_buttons("setup")[0][2] is True and H.fortnite_buttons("blocked")[0][0] == "Play in the cloud",
      "the Fortnite buttons follow its state (setup runs in a terminal, blocked offers the cloud)")
check(H.store_buttons(lambda c: c == "steam") == [("Open Steam", "steam")], "empty library: offers the installed stores")
state, line = H.fortnite_state()
check(state in ("setup", "blocked") and line, "the Fortnite check runs without a real PC (fake root)")

# ---------------------------------------------------------------- the window
app, holder = H.run_window(dry=True, games=games, fn=("setup", "Next: add the CachyOS repositories"))
app.register(None)
app.activate()
win = holder["win"]
from lennox import overlay as O  # noqa: E402
ctx = O.GLib.MainContext.default()


def pump(s):
    end = time.time() + s
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.01)


pump(0.5)
check(len(win.tiles) == len(games) and len(win.shown()) == len(games), "one tile per game, all shown")
check(not win.empty.get_visible(), "no empty message when there are games")
check(win.fn_line.get_label().startswith("Next:") and win.fn_dot.has_css_class("setup"), "the Fortnite card shows its state")
labels = []
c = win.fn_actions.get_first_child()
while c:
    labels.append(c.get_label())
    c = c.get_next_sibling()
check(labels == ["Set up next step", "Play in the cloud", "Details"], f"Fortnite buttons: {labels}")
if SHOTS:
    pump(0.3)
    subprocess.run(["import", "-window", "root", "-crop", "1120x760+0+0", os.path.join(SHOTS, "games.png")], check=False)
win.search.set_text("cyber")
pump(0.4)
check([g["name"] for g in win.shown()] == ["Cyberpunk 2077"], "typing searches")
win.play_first()
check(win.launched[-1] == "steam:1091500" and win.toast_box.get_reveal_child(), "Enter plays the first match and says so")
win.search.set_text("")
win.chips["Minecraft"].set_active(True)
pump(0.2)
check([g["source"] for g in win.shown()] == ["Minecraft"], "the Minecraft chip shows only Minecraft")
win.search.set_text("zzz")
pump(0.4)
check(win.empty.get_visible() and win.empty_title.get_label() == "Nothing matches", "no match: says so")
win.show_fortnite("ready", "Ready to play")
c = win.fn_actions.get_first_child()
c.emit("clicked")
check(win.launched[-1] == "lennox-fortnite play", "ready: Play runs lennox-fortnite play directly")
win.show_fortnite("restart", "Restart into the Fortnite boot")
win.fn_actions.get_first_child().emit("clicked")
check(win.launched[-1].startswith("kitty --class lennox-floating --hold lennox-fortnite play"), "restart: asks in a terminal")
win.close()
pump(0.2)

app2, holder2 = H.run_window(dry=True, games=[], fn=("blocked", "No TPM"))
app2.register(None)
app2.activate()
pump(0.3)
w2 = holder2["win"]
check(w2.empty.get_visible() and w2.empty_title.get_label() == "No games yet", "no games: a friendly empty page")
check(w2.count.get_label().startswith("Your Steam"), "no games: the subtitle explains")
w2.close()
pump(0.1)

app3, holder3 = H.run_window(dry=True, games=games[:1])
app3.register(None)
start = time.time()
app3.activate()
opened = time.time() - start
w3 = holder3["win"]
for _ in range(100):
    pump(0.05)
    if w3.fn_state:
        break
check(opened < 1.0 and w3.fn_state in ("setup", "blocked") and w3.fn_line.get_label() != "Checking your PC…",
      f"the real Fortnite check runs in the background and fills the card ({opened:.2f}s to open)")
w3.close()
pump(0.1)

print("FAILED: " + ", ".join(fails) if fails else "OK gamehub")
sys.exit(1 if fails else 0)
