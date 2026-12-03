"""Features: helpers run only while their feature is on; slim mode turns extras off and back. Run: python3 tests/test_features.py"""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp()
os.environ.update(HOME=T, XDG_CONFIG_HOME=os.path.join(T, ".config"), XDG_STATE_HOME=os.path.join(T, "state"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotfiles", ".local", "share",
                                "lennox", "python"))
from lennox import features as F, settings as S  # noqa: E402

fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


s = S.load()
check(all(S.get(s, p) is not None for p in F.SLIM), "every slim switch is a real setting")
check(all(part in __import__("lennox.apply", fromlist=["PARTS"]).PARTS for p in F.SLIM for part in S.parts_for(p)),
      "every slim switch has its apply part")
check(F.helper_on("clips", s) and F.helper_on("care", s) and not F.helper_on("auto", s), "defaults: clips and heat on, auto profiles off")

procs = [(10, "python3 -m lennox.autoprofile watch", 20000), (11, "bash /h/.local/bin/lennox-clips watch", 3000),
         (12, "python3 -m lennox.gameprofiles watch", 18000), (13, "firefox", 900000),
         (14, "python3 -m lennox.features sync", 15000)]
start, stop = F.plan(s, procs)
check("care" in start and "clips" not in start and "game_profiles" not in start, f"starts what is on but not running: {start}")
check(stop == ["auto"], f"stops what runs but is off: {stop}")
check(F.matching(procs, "lennox.features") == [], "never counts itself")
mem = F.memory(procs)
check(mem["auto"] == 20000 and mem["all"] == 41000, f"memory of the helpers, not other apps: {mem}")

s2 = json.loads(json.dumps(s))
s2["clips"]["mode"] = "off"
check("clips" in F.plan(s2, procs)[1], "clips off: the watcher is told to stop")
started, stopped = F.sync(s2, procs, dry=True)
check("clips" in stopped, "dry sync reports the plan")

check(F.switch_values("clips", False) == {"clips.mode": "off"} and F.switch_values("clips", True) == {"clips.mode": "gaming"},
      "the clips switch sets the clips mode")
check(F.switch_values("care", False) == {"care.heat": False, "care.water": False, "care.prayer": False}
      and F.switch_values("auto", True) == {"auto.on": True}, "care off turns all its reminders off")

# slim mode
s = S.load()
s["pet"]["on"] = True
s["care"]["prayer"] = True
S.save(s)
changed = F.slim()
after = S.load()
check(F.is_slim() and not after["pet"]["on"] and not after["corners"]["on"] and after["clips"]["mode"] == "off",
      "slim turns the extras and helpers off")
check(after["care"]["heat"] is True, "slim keeps heat alerts (they protect the laptop)")
check("pet.on" in changed and "care.prayer" in changed, "slim says what it changed")
F.slim()
back = F.unslim()
restored = S.load()
check(not F.is_slim() and restored["pet"]["on"] and restored["care"]["prayer"] and restored["clips"]["mode"] == "gaming"
      and restored["corners"]["on"], "unslim brings back exactly what was on, even after slimming twice")
check(back and F.unslim() == {}, "unslim twice: nothing to do")
check("overlays" in F.apply_parts(["pet.on", "corners.on"]) and "features" in F.apply_parts(["clips.mode"]),
      "the right parts apply after slim")

r = F.report(procs=procs)
check(r["memory_mb"] == 40 and len(r["helpers"]) == len(F.HELPERS) and len(r["extras"]) == len(F.EXTRAS), "the report")
check(F.processes() and all(isinstance(p[0], int) for p in F.processes()), "reads real processes")
check(F.main(["x", "bogus"]) == 2, "unknown command: usage")

print("FAILED: " + ", ".join(fails) if fails else "OK features")
sys.exit(1 if fails else 0)
