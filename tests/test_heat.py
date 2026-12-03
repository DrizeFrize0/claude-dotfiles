"""lennox-heat: the diagnosis picks the right causes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import heat  # noqa: E402


def snap(**kw):
    base = {"temp": 99.0, "load": 5.0, "procs": [(3.0, "spotify", "spotify")], "freq": 1500, "power_mode": "balanced", "game_mode": False,
            "turbo_off": False, "cap": 100, "epp": "balance_performance", "fans": [3200], "gpu_awake": False, "throttled": 0,
            "extras": [], "livewall": False}
    base.update(kw)
    return base


def whats(s):
    return " | ".join(f"{w} -> {t}" for w, t in heat.diagnose(s))


class Diagnose(unittest.TestCase):
    def test_busy_process(self):
        self.assertIn("firefox is using 180%", whats(snap(procs=[(180.0, "firefox", "firefox")])))

    def test_max_mode_and_game_mode(self):
        w = whats(snap(power_mode="max", game_mode=True))
        self.assertIn("Max performance", w)
        self.assertIn("Game mode is on", w)

    def test_fast_clock_at_idle(self):
        self.assertIn("GHz while almost nothing", whats(snap(freq=4200)))
        self.assertNotIn("GHz while", whats(snap(freq=4200, turbo_off=True)))

    def test_extras_and_wallpaper_and_gpu(self):
        w = whats(snap(extras=["pet", "cursorfx"], livewall=True, gpu_awake=True))
        for word in ("pet, cursorfx", "live (video) wallpaper", "NVIDIA"):
            self.assertIn(word, w)

    def test_hardware_hint_only_when_nothing_else(self):
        self.assertIn("points at the hardware", whats(snap()))
        self.assertNotIn("points at the hardware", whats(snap(game_mode=True)))
        self.assertNotIn("points at the hardware", whats(snap(temp=50.0)))

    def test_fans(self):
        self.assertIn("doesn't report its fan", whats(snap(fans=[])))
        self.assertIn("0 rpm", whats(snap(fans=[0])))

    def test_throttling(self):
        self.assertIn("slowed itself down", whats(snap(throttled=42)))

    def test_lennox_part_is_named(self):
        import subprocess
        orig = heat.sh.out
        heat.sh.out = lambda *a, **k: "94.0 python3 python3 -m lennox.screensaver stars\n 3.0 spotify spotify\n"
        try:
            rows = heat.top_processes()
        finally:
            heat.sh.out = orig
        self.assertEqual(rows[0][1], "lennox screensaver")
        self.assertEqual(rows[1][1], "spotify")
        self.assertTrue(subprocess)

    def test_summary_short_spikes(self):
        samples = [(50.0, "spotify", 8.0)] * 40 + [(98.0, "firefox", 150.0)] * 4 + [(52.0, "spotify", 8.0)] * 16
        text = "\n".join(heat.summarize(samples))
        self.assertIn("highest 98", text)
        self.assertIn("firefox", text)
        self.assertIn("SHORT spikes", text)
        self.assertIn("lennox-fan set cool", text)

    def test_summary_lasting_heat(self):
        samples = [(97.0, "vesktop", 80.0)] * 50
        text = "\n".join(heat.summarize(samples))
        self.assertIn("The heat lasts", text)
        self.assertNotIn("SHORT spikes", text)

    def test_summary_no_spike_and_no_sensor(self):
        self.assertIn("No real spike", "\n".join(heat.summarize([(48.0, "x", 1.0)] * 20)))
        self.assertIn("doesn't report", "\n".join(heat.summarize([(None, "x", 1.0)] * 5)))

    def test_report_mentions_hardware_tips_when_hot(self):
        self.assertIn("thermal paste", heat.report(snap()))
        self.assertNotIn("thermal paste", heat.report(snap(temp=45.0)))


class LastLog(unittest.TestCase):
    def log(self, rows):
        import tempfile
        f = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        f.write("\n".join(rows) + "\n")
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_hot_before_the_end(self):
        rows = [f"20:00:{i:02d} cpu={96 + i % 3} cap=50 game=1 gpu=84,1200,45.0,100,0x0000000000000000" for i in range(10)]
        text = heat.last(self.log(rows))
        self.assertIn("very hot", text)
        self.assertIn("game mode on", text)

    def test_graphics_card_slowing_down_counts(self):
        rows = [f"20:00:{i:02d} cpu=80 cap=90 game=1 gpu=79,900,40.0,100,0x0000000000000040" for i in range(5)]
        self.assertIn("slowing itself down", heat.last(self.log(rows)))

    def test_fine_at_the_end_points_elsewhere(self):
        rows = [f"20:00:{i:02d} cpu=70 cap=100 game=1 gpu=65,1500,38.0,99,0x0000000000000000" for i in range(10)]
        text = heat.last(self.log(rows))
        self.assertIn("wasn't heat", text)
        self.assertIn("journalctl", text)

    def test_a_stall_is_reported_with_its_time(self):
        rows = ["22:19:15 cpu=61 cap=80 game=1 gpu=54,1785,21,100,0x0000000000000001",
                "22:19:19 cpu=53 cap=80 game=1 gpu=54,1785,21,100,0x0000000000000001",
                "22:19:36 cpu=53 cap=80 game=1 gpu=50,300,1,0,0x0000000000000001",
                "22:19:40 cpu=58 cap=80 game=1 gpu=50,300,1,0,0x0000000000000001"]
        text = heat.last(self.log(rows))
        self.assertIn("no reading for 17 seconds after 22:19:19", text)
        self.assertIn("graphics driver hang", text)
        self.assertNotIn("Stall", heat.last(self.log([f"22:19:{i:02d} cpu=50 cap=80 game=1 gpu=none" for i in range(0, 40, 4)])))

    def test_idle_bit_is_not_a_slowdown(self):
        rows = [f"20:00:{i:02d} cpu=60 cap=100 game=0 gpu=50,300,10.0,5,0x0000000000000001" for i in range(5)]
        self.assertNotIn("slowing itself down", heat.last(self.log(rows)))

    def test_missing_and_empty_logs(self):
        self.assertIn("No heat log yet", heat.last("/nonexistent/heat.log"))
        self.assertIn("empty", heat.last(self.log([""])))

    def test_odd_lines_do_not_crash(self):
        text = heat.last(self.log(["garbage", "20:00:00 cpu=?? cap=1 game=0 gpu=none", "20:00:01 cpu=70 cap=100 game=0 gpu=a,b"]))
        self.assertIn("Last reading", text)


if __name__ == "__main__":
    unittest.main()
