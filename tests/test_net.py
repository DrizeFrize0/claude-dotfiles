"""lennox-net: DNS on the wire, ranking, diagnosis, the leftover focus block, NetworkManager changes."""
import os
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import net  # noqa: E402


def fake_dns(delay=0.0, rcode=0, answers=1):
    """A DNS server on a local port that answers every query after `delay` seconds. Returns (port, stop)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.2)
    running = [True]

    def serve():
        while running[0]:
            try:
                data, addr = sock.recvfrom(512)
            except OSError:
                continue
            time.sleep(delay)
            qid = struct.unpack(">H", data[:2])[0]
            sock.sendto(struct.pack(">HHHHHH", qid, 0x8180 | rcode, 1, answers, 0, 0) + data[12:], addr)
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return sock.getsockname()[1], lambda: (running.__setitem__(0, False), sock.close())


class Wire(unittest.TestCase):
    def test_query_and_response(self):
        q = net.build_query("example.com", 0x1234)
        self.assertEqual(q[:2], b"\x12\x34")
        self.assertIn(b"\x07example\x03com\x00", q)
        reply = struct.pack(">HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0) + q[12:]
        self.assertEqual(net.parse_response(reply, 0x1234), {"rcode": 0, "answers": 1})
        self.assertIsNone(net.parse_response(reply, 0x9999))                # someone else's answer
        self.assertIsNone(net.parse_response(b"short", 1))

    def test_timing_and_failures(self):
        port, stop = fake_dns(delay=0.05)
        try:
            t = net.query_time("127.0.0.1", "x.test", 1.0, port)
            self.assertTrue(0.04 < t < 0.5)
        finally:
            stop()
        port, stop = fake_dns(rcode=3)                                       # NXDOMAIN counts as no good answer
        try:
            self.assertIsNone(net.query_time("127.0.0.1", "x.test", 1.0, port))
        finally:
            stop()
        self.assertIsNone(net.query_time("127.0.0.1", "x.test", 0.2, 9))      # nothing listens

    def test_ranking(self):
        fast, stop_fast = fake_dns(0.0)
        slow, stop_slow = fake_dns(0.08)
        try:
            rows = []
            for label, port in (("slow", slow), ("fast", fast)):
                rows += net.bench([(label, "127.0.0.1")], ["a.test", "b.test", "c.test"], port=port, timeout=1.0)
            ranked = sorted(rows, key=lambda r: r["ms"])
            self.assertEqual([r["label"] for r in ranked], ["fast", "slow"])
            dead = net.bench([("dead", "127.0.0.1")], ["a.test"], port=9, timeout=0.2)[0]
            self.assertEqual((dead["ms"], dead["fails"]), (None, 1))
        finally:
            stop_fast()
            stop_slow()


def snap(**kw):
    base = {"hosts_blocked": False, "focus_active": False, "system_dns_ms": 20.0, "public_dns_ok": True, "ip_ok": True,
            "sites": {"https://www.google.com": True, "https://discord.com": True}, "ipv6_addr": True, "ipv6_ok": True, "mtu_now": 1500, "mtu_ok": True, "mtu_best": None,
            "links": [{"dev": "enp3s0", "up": True, "speed": 1000, "duplex": "full"}], "proxy": [], "firewalls": []}
    base.update(kw)
    return base


def text(s):
    return " | ".join(f"{p} -> {w}" for p, w, _f in net.diagnose(s))


class Diagnose(unittest.TestCase):
    def test_healthy(self):
        self.assertEqual(net.diagnose(snap()), [])

    def test_leftover_focus_block(self):
        d = net.diagnose(snap(hosts_blocked=True))
        self.assertIn("focus mode", d[0][0])
        self.assertTrue(d[0][2])
        self.assertIn("running", text(snap(hosts_blocked=True, focus_active=True)))      # on purpose during a session

    def test_dns_problems(self):
        self.assertIn("can't look up names", text(snap(system_dns_ms=None)))
        self.assertIn("slow", text(snap(system_dns_ms=400.0)))
        self.assertNotIn("slow", text(snap(system_dns_ms=40.0)))

    def test_broken_ipv6(self):
        self.assertIn("IPv6 is set up but doesn't work", text(snap(ipv6_ok=False)))
        self.assertNotIn("IPv6", text(snap(ipv6_addr=False, ipv6_ok=None)))

    def test_partly_blocked_sites_and_no_internet(self):
        self.assertIn("Some sites don't open: discord.com", text(snap(sites={"https://www.google.com": True, "https://discord.com": False})))
        self.assertIn("No connection to the internet", text(snap(ip_ok=False)))

    def test_bad_cable_and_firewall_and_proxy(self):
        t = text(snap(links=[{"dev": "enp3s0", "up": True, "speed": 100, "duplex": "half"}], firewalls=["ufw"], proxy=["https_proxy"]))
        for word in ("100 Mb/s", "half duplex", "ufw", "proxy"):
            self.assertIn(word, t)

    def test_plan_only_what_is_needed(self):
        self.assertEqual(net.plan_fix(snap()), [])
        keys = [k for k, _t in net.plan_fix(snap(hosts_blocked=True, system_dns_ms=None, ipv6_ok=False))]
        self.assertEqual(keys, ["hosts", "dns", "ipv6"])
        self.assertEqual([k for k, _t in net.plan_fix(snap(hosts_blocked=True, focus_active=True))], [])


class DnsBlock(unittest.TestCase):
    def test_fake_answers(self):
        self.assertTrue(net.fake_answer({"::"}))
        self.assertTrue(net.fake_answer({"0.0.0.0", "::"}))
        self.assertFalse(net.fake_answer({"52.1.1.1"}))
        self.assertFalse(net.fake_answer(set()))                     # no answer is a different problem
        answers = {"www.netflix.com": {"::"}, "discord.com": {"162.159.1.1"}}
        self.assertEqual(net.dns_blocked(["www.netflix.com", "discord.com"], lambda n: answers[n]), ["www.netflix.com"])

    def test_diagnose_names_them(self):
        found = net.diagnose(snap(dns_blocked=["www.netflix.com"]))
        self.assertTrue(any("www.netflix.com" in p and "lennox-net fix turns it on" in w for p, w, _f in found))
        self.assertEqual(net.diagnose(snap()), [])


class SiteProbe(unittest.TestCase):
    def test_states(self):
        real, fake = (lambda n: {"52.1.1.1"}), (lambda n: {"::"})
        self.assertEqual(net.probe("a.com", resolve=fake, connect=lambda n: "ok"), "dns-fake")
        self.assertEqual(net.probe("a.com", resolve=lambda n: set(), connect=lambda n: "ok"), "dns-none")
        self.assertEqual(net.probe("a.com", resolve=real, connect=lambda n: "intercepted"), "intercepted")
        self.assertEqual(net.probe("a.com", resolve=real, connect=lambda n: "ok"), "ok")

    def test_probe_all_keeps_order_and_drops_repeats(self):
        states = net.probe_all(["b.com", "a.com", "b.com"], resolve=lambda n: {"1.2.3.4"}, connect=lambda n: "ok")
        self.assertEqual(list(states), ["b.com", "a.com"])

    def test_every_group_has_sites_and_no_repeats(self):
        self.assertGreaterEqual(len(net.WATCH), 50)
        self.assertEqual(len(net.WATCH), len(set(net.WATCH)))
        self.assertIn("www.netflix.com", net.CATEGORIES["Streaming"])

    def test_hosts_from_urls_skips_home_addresses(self):
        urls = ["https://www.netflix.com/browse", "http://192.168.1.20:8080/", "https://jado-pi.local/",
                "about:blank", "https://www.netflix.com/title/1", "https://hub.tail1234.ts.net/", "https://Modrinth.com/mods"]
        self.assertEqual(net._hosts_from_urls(urls), ["www.netflix.com", "modrinth.com"])

    def test_browser_sites_reads_zen_and_lennox_browser(self):
        import sqlite3
        import tempfile
        home = tempfile.mkdtemp()
        zen = os.path.join(home, ".zen", "abc.Default")
        os.makedirs(zen)
        with sqlite3.connect(os.path.join(zen, "places.sqlite")) as db:
            db.execute("CREATE TABLE moz_places (url TEXT, visit_count INTEGER, frecency INTEGER)")
            db.executemany("INSERT INTO moz_places VALUES (?, ?, ?)", [("https://modrinth.com/", 5, 900),
                           ("https://www.netflix.com/", 9, 2000), ("https://never.example/", 0, 5000)])
        lb = os.path.join(home, ".local", "share", "lennox", "browser")
        os.makedirs(lb)
        with sqlite3.connect(os.path.join(lb, "browser.sqlite")) as db:
            db.execute("CREATE TABLE history (url TEXT PRIMARY KEY, title TEXT, visits INTEGER, last INTEGER)")
            db.execute("INSERT INTO history VALUES ('https://www.curseforge.com/', 't', 3, 1)")
        self.assertEqual(net.browser_sites(home=home), ["www.netflix.com", "modrinth.com", "www.curseforge.com"])

    def test_report_lines_and_diagnosis(self):
        states = {n: "ok" for n in net.WATCH}
        states["www.netflix.com"] = "dns-fake"
        states["www.roblox.com"] = "unreachable"
        states["modrinth.com"] = "ok"
        s = snap(probe=states, mine=["modrinth.com"], dns_blocked=["www.netflix.com"])
        lines = "\n".join(net.site_lines(s))
        self.assertIn(f"Sites ({len(states) - 2} of {len(states)} work)", lines)
        self.assertIn("www.netflix.com (blocked by DNS)", lines)
        self.assertIn("Your sites", lines)
        found = text(s)
        self.assertIn("No secure connection to: www.roblox.com", found)
        self.assertIn("lennox-net fix turns it on", found)


class FocusBlock(unittest.TestCase):
    def test_marker(self):
        self.assertTrue(net.focus_block_present("127.0.0.1 localhost\n# >>> lennox focus (sites blocked while focusing) >>>\n0.0.0.0 youtube.com\n"))
        self.assertFalse(net.focus_block_present("127.0.0.1 localhost\n"))


class NetworkManager(unittest.TestCase):
    def run_with(self, wired, wifi, action):
        """Runs action() with a fake nmcli that names the connection types `wired` and `wifi`. Returns (result, nmcli calls)."""
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "calls")
            tool = os.path.join(d, "nmcli")
            with open(tool, "w", encoding="utf-8") as f:
                f.write(f'''#!/bin/sh
echo "$@" >> {log}
case "$*" in
  *"-g ipv6.method"*"Home: Wi-Fi"*) echo disabled ;;
  *"-g ipv6.method"*) echo auto ;;
  *"connection show --active"*) printf 'Wired connection 1:eno1:{wired}\\nHome\\\\: Wi-Fi:wlan0:{wifi}\\nlo:lo:loopback\\n' ;;
  *"connection show"*) printf 'Wired connection 1:eno1:{wired}\\nHome\\\\: Wi-Fi:wlan0:{wifi}\\nvpn:--:wireguard\\n' ;;
esac
''')
            os.chmod(tool, os.stat(tool).st_mode | stat.S_IEXEC)
            old = os.environ["PATH"]
            os.environ["PATH"] = d + ":" + old
            try:
                result = action()
                calls = open(log, encoding="utf-8").read()
            finally:
                os.environ["PATH"] = old
        return result, calls

    def test_dns_commands_with_either_naming(self):
        for wired, wifi in (("ethernet", "wifi"), ("802-3-ethernet", "802-11-wireless")):      # newer and older NetworkManager
            done, calls = self.run_with(wired, wifi, lambda: net.set_dns("cloudflare"))
            self.assertEqual(done, ["Wired connection 1", "Home: Wi-Fi"], (wired, wifi))      # the VPN and loopback are left alone
            self.assertIn("connection modify Wired connection 1 ipv4.dns 1.1.1.1 1.0.0.1 ipv4.ignore-auto-dns yes", calls)
            self.assertIn("ipv6.dns 2606:4700:4700::1111 2606:4700:4700::1001", calls)
            self.assertIn("device reapply eno1", calls)
            self.assertNotIn("wireguard", calls)

    def test_ipv6_off_finds_the_connections_and_clears_what_blocks_it(self):
        names, calls = self.run_with("ethernet", "wifi", lambda: [n for n, _d, _t in net.connections(active_only=True) if net.disable_ipv6(n)[0]])
        self.assertEqual(names, ["Wired connection 1", "Home: Wi-Fi"])
        # IPv6 DNS servers and addresses go in the same command: NetworkManager refuses "disabled" while they are set
        self.assertIn("connection modify Wired connection 1 ipv6.method disabled ipv6.dns  ipv6.ignore-auto-dns no ipv6.addresses", calls)
        self.assertIn("connection up Wired connection 1", calls)                      # restarted, so the old address goes

    def test_dns_skips_ipv6_where_ipv6_is_off(self):
        _done, calls = self.run_with("ethernet", "wifi", lambda: net.set_dns("cloudflare"))
        wifi = [line for line in calls.splitlines() if "connection modify Home: Wi-Fi" in line][0]
        wired = [line for line in calls.splitlines() if "connection modify Wired connection 1" in line][0]
        self.assertNotIn("ipv6.dns", wifi)                                             # IPv6 off there: only the IPv4 part
        self.assertIn("ipv6.dns", wired)

    def test_mtu_goes_to_the_right_property(self):
        done, calls = self.run_with("ethernet", "wifi", lambda: net.set_mtu(1492))
        self.assertEqual(len(done), 2)
        self.assertIn("connection modify Wired connection 1 802-3-ethernet.mtu 1492", calls)
        self.assertIn("connection modify Home: Wi-Fi 802-11-wireless.mtu 1492", calls)
        self.assertIn("device reapply eno1", calls)


class Ipv6(unittest.TestCase):
    def fake_ip(self, d, v6_after_up):
        """A fake `ip` (and nmcli) in folder d. The IPv6 address is gone only after the connection was brought up again."""
        log = os.path.join(d, "calls")
        with open(os.path.join(d, "nmcli"), "w", encoding="utf-8") as f:
            f.write(f'''#!/bin/sh
echo "$@" >> {log}
case "$*" in
  *"connection up"*) touch {d}/restarted ;;
  *"connection show --active"*) printf 'Wired connection 1:eno1:ethernet\\n' ;;
esac
''')
        with open(os.path.join(d, "ip"), "w", encoding="utf-8") as f:
            f.write(f'''#!/bin/sh
case "$*" in
  *"route show default"*) echo "default via 192.168.1.1 dev eno1 proto dhcp metric 100" ;;
  *"-6 -o addr show dev eno1"*) if [ -f {d}/restarted ] && [ "{v6_after_up}" = "gone" ]; then :; else echo "2: eno1    inet6 2001:db8::5/64 scope global"; fi ;;
  *"-6 -o addr show"*) echo "3: wlan0    inet6 2001:db8:1::9/64 scope global" ;;
esac
''')
        for n in ("nmcli", "ip"):
            os.chmod(os.path.join(d, n), 0o755)

    def test_it_restarts_the_connection_and_waits_for_the_address_to_go(self):
        with tempfile.TemporaryDirectory() as d:
            self.fake_ip(d, "gone")
            old = os.environ["PATH"]
            os.environ["PATH"] = d + ":" + old
            try:
                worked, err = net.disable_ipv6("Wired connection 1")
                calls = open(os.path.join(d, "calls"), encoding="utf-8").read()
            finally:
                os.environ["PATH"] = old
        self.assertEqual((worked, err), (True, ""))
        self.assertIn("connection up Wired connection 1", calls)

    def test_it_says_so_when_the_address_stays(self):
        with tempfile.TemporaryDirectory() as d:
            self.fake_ip(d, "stays")
            old = os.environ["PATH"]
            os.environ["PATH"] = d + ":" + old
            time_sleep, net.time.sleep = net.time.sleep, lambda _s: None
            try:
                worked, err = net.disable_ipv6("Wired connection 1")
            finally:
                os.environ["PATH"] = old
                net.time.sleep = time_sleep
        self.assertFalse(worked)
        self.assertIn("unplug the cable", err)

    def test_only_the_connection_in_use_counts(self):
        with tempfile.TemporaryDirectory() as d:
            self.fake_ip(d, "gone")
            open(os.path.join(d, "restarted"), "w", encoding="utf-8").close()           # eno1 has no IPv6 now; wlan0 does
            old = os.environ["PATH"]
            os.environ["PATH"] = d + ":" + old
            try:
                self.assertEqual(net.global_ipv6(net.default_device()), [])
                self.assertEqual(len(net.global_ipv6("")), 1)                            # all devices: only wlan0
            finally:
                os.environ["PATH"] = old


class Mtu(unittest.TestCase):
    def test_finds_the_biggest_payload(self):
        for limit, expect in ((1472, 1500), (1464, 1492), (1400, 1428), (1200, 1228)):
            self.assertEqual(net.find_mtu(lambda size, limit=limit: size <= limit), expect, limit)

    def test_not_a_size_problem(self):
        self.assertIsNone(net.find_mtu(lambda size: False))                    # nothing gets through: not about size

    def test_a_connection_already_set_to_the_right_size_is_fine(self):
        s = snap(mtu_now=1492, mtu_ok=True)                    # the check pings with the size it is set to now
        self.assertEqual(net.diagnose(s), [])
        self.assertEqual(net.plan_fix(s), [])

    def test_search_starts_below_the_failing_size(self):
        self.assertEqual(net.find_mtu(lambda size: size <= 1440, high=1492 - 29), 1468)
        self.assertEqual(net.find_mtu(lambda size: size <= 1440, high=1471), 1468)

    def test_diagnose_and_plan_with_a_best_size(self):
        s = snap(mtu_ok=False, mtu_best=1492)
        self.assertIn("1492", text(s))
        self.assertIn("mtu", [k for k, _t in net.plan_fix(s)])
        self.assertNotIn("mtu", [k for k, _t in net.plan_fix(snap(mtu_ok=False, mtu_best=None))])    # unknown size: only advice
        self.assertNotIn("mtu", [k for k, _t in net.plan_fix(snap())])



class MaximumFix(unittest.TestCase):
    def test_a_wrong_clock_explains_everything(self):
        self.assertEqual(net.say_skew(7200), "2 hours ahead")
        self.assertEqual(net.say_skew(-3 * 86400), "3 days behind")
        states = {n: "intercepted" for n in ("www.google.com", "discord.com")}
        d = net.diagnose(snap(clock_skew=7200.0, probe=states))
        self.assertIn("The clock is wrong: 2 hours ahead", d[0][0])
        self.assertTrue(d[0][2])
        self.assertNotIn("wrong certificate", text(snap(clock_skew=7200.0, probe=states)))   # not a filter: the clock
        self.assertIn("wrong certificate", text(snap(clock_skew=4.0, probe=states)))
        self.assertEqual(net.diagnose(snap(clock_skew=30.0)), [])

    def test_clock_from_a_web_servers_date(self):
        import email.utils
        import http.server

        class Behind(http.server.BaseHTTPRequestHandler):
            def date_time_string(self, timestamp=None):
                return email.utils.formatdate(time.time() - 3 * 3600, usegmt=True)

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), Behind)
        threading.Thread(target=srv.handle_request, daemon=True).start()
        skew = net.clock_skew("127.0.0.1", srv.server_address[1])
        srv.server_close()
        self.assertTrue(abs(skew - 3 * 3600) < 5, skew)
        self.assertIsNone(net.clock_skew("127.0.0.1", 9, timeout=1))

    def test_resolv_pointing_at_a_stopped_resolved(self):
        d = tempfile.mkdtemp()
        broken, fine, target = (os.path.join(d, n) for n in ("broken", "fine", "real.conf"))
        os.symlink("/run/systemd/resolve/lennox-test-missing.conf", broken)
        open(target, "w").close()
        os.symlink(target, fine)
        self.assertTrue(net.resolv_broken(broken))
        self.assertFalse(net.resolv_broken(fine))
        self.assertIn("systemd-resolved", text(snap(resolv_broken=True)))

    def test_encrypted_dns_when_names_are_filtered(self):
        filtered = {"www.netflix.com": "dns-fake", "www.google.com": "ok"}
        self.assertIn("securedns", [k for k, _t in net.plan_fix(snap(probe=filtered))])
        self.assertNotIn("securedns", [k for k, _t in net.plan_fix(snap(probe=filtered, securedns=True))])
        self.assertNotIn("securedns", [k for k, _t in net.plan_fix(snap(probe={"a.com": "dns-none"}))])   # nothing resolves: not a filter
        self.assertIn("lennox-net fix turns it on", text(snap(probe=filtered, dns_blocked=["www.netflix.com"])))

    def test_encrypted_dns_that_cant_get_through(self):
        dead = {"www.google.com": "dns-none", "discord.com": "dns-none"}
        s = snap(securedns=True, system_dns_ms=None, dot_ok=False, probe=dead,
                 sites={"https://www.google.com": False, "https://discord.com": False})
        self.assertEqual([k for k, _t in net.plan_fix(s)], ["securedns-repair"])     # not "dns": NetworkManager's is ignored
        self.assertIn("blocks it (port 853)", text(s))
        self.assertNotIn("No site opens", text(s))                                  # the DNS line already says why
        self.assertNotIn("dns", [k for k, _t in net.plan_fix(snap(securedns=True, system_dns_ms=400.0))])
        self.assertIn("goes back to the network's own DNS", text(snap(securedns=True, system_dns_ms=None, dot_ok=True)))
        conf = os.path.join(tempfile.mkdtemp(), "lennox-dns.conf")
        with open(conf, "w", encoding="utf-8") as f:
            f.write("[Resolve]\nDNSOverTLS=opportunistic\n")
        self.assertEqual(net.securedns_mode(conf), "opportunistic")
        self.assertIsNone(net.securedns_mode(conf + ".missing"))

    def test_every_fix_in_order(self):
        s = snap(hosts_blocked=True, clock_skew=-90000.0, resolv_broken=True, system_dns_ms=None, ipv6_ok=False,
                 probe={"www.netflix.com": "dns-fake", "www.google.com": "ok"})
        self.assertEqual([k for k, _t in net.plan_fix(s)], ["hosts", "clock", "resolv", "dns", "securedns", "ipv6"])


if __name__ == "__main__":
    unittest.main()
