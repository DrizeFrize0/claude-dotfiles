"""pi/pi-doctor.py: DNS on the wire, the proxy checks against a pretend DNS server, the pure helpers, fix order."""
import importlib.util
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "pi", "pi-doctor.py")
spec = importlib.util.spec_from_file_location("pidoctor", SCRIPT)
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


class FakeDNS:
    """Answers A queries on 127.0.0.1:<port>: `fake` names get 0.0.0.0, `drop` names no answer, `nx` names NXDOMAIN."""

    def __init__(self, fake=(), drop=(), nx=()):
        self.fake, self.drop, self.nx = set(fake), set(drop), set(nx)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(512)
            except OSError:
                return
            qid = data[:2]
            off, labels = 12, []
            while data[off]:
                labels.append(data[off + 1:off + 1 + data[off]].decode())
                off += data[off] + 1
            name, question = ".".join(labels), data[12:off + 5]
            if name in self.drop:
                continue
            if name in self.nx:
                self.sock.sendto(qid + struct.pack(">HHHHH", 0x8183, 1, 0, 0, 0) + question, addr)
                continue
            ip = "0.0.0.0" if name in self.fake else "93.184.216.34"
            answer = struct.pack(">HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton(ip)
            self.sock.sendto(qid + struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0) + question + answer, addr)

    def close(self):
        self.sock.close()


class Wire(unittest.TestCase):
    def test_parse_a_and_aaaa_with_pointers(self):
        q = D.build_query("example.com", 7)
        a = struct.pack(">HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton("1.2.3.4")
        aaaa = struct.pack(">HHHIH", 0xC00C, 28, 1, 60, 16) + socket.inet_pton(socket.AF_INET6, "2606:4700::1")
        resp = struct.pack(">HHHHHH", 7, 0x8180, 1, 2, 0, 0) + q[12:] + a + aaaa
        self.assertEqual(D.parse_answers(resp, 7), (0, ["1.2.3.4", "2606:4700::1"]))
        self.assertIsNone(D.parse_answers(resp, 8))                          # someone else's answer

    def test_verdicts_from_a_real_socket(self):
        dns = FakeDNS(fake={"blocked.test"}, drop={"slow.test"}, nx={"gone.test"})
        try:
            self.assertEqual(D.verdict(D.ask("127.0.0.1", "fine.test", dns.port)), "ok")
            self.assertEqual(D.verdict(D.ask("127.0.0.1", "blocked.test", dns.port)), "fake")
            self.assertEqual(D.verdict(D.ask("127.0.0.1", "gone.test", dns.port)), "none")
            self.assertEqual(D.verdict(D.ask("127.0.0.1", "slow.test", dns.port, timeout=0.5)), "fail")
        finally:
            dns.close()


class Helpers(unittest.TestCase):
    def test_throttled(self):
        self.assertEqual(D.throttled_words(0x50005), ["under-voltage now", "slowed down now", "under-voltage since it started",
                                                      "slowed down since it started"])
        self.assertEqual(D.throttled_words(0), [])

    def test_dnsmasq_upstreams(self):
        text = "no-resolv\nserver=127.0.0.1#5300\nserver=/lan/192.168.1.1\nserver=9.9.9.9\n# server=8.8.8.8\n"
        self.assertEqual(D.dnsmasq_upstreams([text]), [("127.0.0.1", 5300), ("9.9.9.9", 53)])

    def test_which_service_runs_it(self):
        self.assertEqual(D.unit_from_cgroup("0::/system.slice/dohproxy.service\n"), ("system", "dohproxy.service"))
        self.assertEqual(D.unit_from_cgroup("0::/user.slice/user-1000.slice/user@1000.service/app.slice/doh.service\n"),
                         ("user", "doh.service"))
        self.assertEqual(D.unit_from_cgroup("0::/system.slice/cron.service\n"), (None, None))          # started by cron
        self.assertEqual(D.unit_from_cgroup("0::/user.slice/user-1000.slice/session-3.scope\n"), (None, None))   # by hand

    def test_filtering_doh(self):
        self.assertEqual(D.filtering(["https://family.cloudflare-dns.com/dns-query", "https://cloudflare-dns.com/dns-query",
                                      "https://dns.quad9.net/dns-query", "https://dns.adguard-dns.com/dns-query"]),
                         ["https://family.cloudflare-dns.com/dns-query", "https://dns.adguard-dns.com/dns-query"])

    def test_docker_json_keeps_other_settings(self):
        self.assertEqual(json.loads(D.merge_daemon_json('{"log-driver": "local"}', ["172.17.0.1"])),
                         {"log-driver": "local", "dns": ["172.17.0.1"]})
        self.assertEqual(json.loads(D.merge_daemon_json("", ["172.17.0.1"])), {"dns": ["172.17.0.1"]})

    def test_old_autostart_is_commented_out(self):
        tab = "@reboot /usr/bin/python3 /home/j/dohproxy/doh_proxy.py\n# @reboot old\n0 3 * * * backup\n"
        new, n = D.comment_out(tab, "/home/j/dohproxy/doh_proxy.py", "pi-doctor")
        self.assertEqual(n, 1)
        self.assertIn("# pi-doctor: @reboot /usr/bin/python3", new)
        self.assertIn("0 3 * * * backup", new)

    def test_the_network_says_its_size(self):
        self.assertEqual(D.told_mtu("From 192.168.10.1 icmp_seq=1 Frag needed and DF set (mtu = 1492)"), 1492)
        self.assertEqual(D.told_mtu("ping: local error: message too long, mtu=1492"), 1492)
        self.assertIsNone(D.told_mtu("2 packets transmitted, 0 received, 100% packet loss"))

    def test_clock_words_and_mtu_search(self):
        self.assertEqual(D.say_secs(-7200), "2 hours behind")
        self.assertEqual(D.find_mtu(lambda size: size <= 1444), 1472)
        self.assertIsNone(D.find_mtu(lambda size: False))


class Proxy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.script = os.path.join(self.tmp, "doh_proxy.py")
        self.lines = []

    def doctor(self, dns, kind=None, url="https://cloudflare-dns.com/dns-query"):
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(f'UPSTREAM = "{url}"\n')
        D.listener = lambda port, proto="udp": {"pid": 999999, "cmd": ["/usr/bin/python3", self.script], "user": "root",
                                                "kind": kind, "unit": "doh.service" if kind else None}
        doc = D.Doctor(self.lines.append)
        doc.check_proxy("127.0.0.1", dns.port)
        return doc

    def keys(self, doc):
        return [x["key"] for x in doc.problems]

    def test_a_healthy_service(self):
        dns = FakeDNS()
        try:
            doc = self.doctor(dns, kind="user")
        finally:
            dns.close()
        self.assertEqual(self.keys(doc), [])
        self.assertTrue(any("It keeps up" in line for line in self.lines))
        self.assertTrue(any("cloudflare-dns.com" in line for line in self.lines))

    def test_unsupervised_filtering_and_dropping(self):
        dns = FakeDNS(fake={"discord.com"}, drop=set(D.SITES[:8]))
        try:
            doc = self.doctor(dns, kind=None, url="https://family.cloudflare-dns.com/dns-query")
        finally:
            dns.close()
        keys = self.keys(doc)
        for key in ("doh-filter", "proxy-unsupervised", "proxy-struggles", "proxy-fake"):
            self.assertIn(key, keys)
        order = [x["key"] for x in D.fixable(doc.problems)]
        self.assertEqual(order, ["proxy-unsupervised", "doh-filter", "proxy-struggles"])   # a service first, then its settings


class Fixes(unittest.TestCase):
    """The fixes that change files, on a pretend filesystem with pretend systemctl and crontab."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.root, "calls.log")
        for name, body in (("systemctl", ""), ("ss", ""),
                           ("crontab", 'if [ "$1" = "-l" ]; then printf "@reboot python3 /home/j/doh/doh_proxy.py\\n"; '
                                       'else cat > "$LOG.crontab"; fi')):
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f'#!/bin/sh\necho "{name} $*" >> "$LOG"\n{body}\n')
            os.chmod(path, 0o755)
        self.old = (D.ROOT, os.environ.get("PATH"))
        D.ROOT = self.root
        os.environ.update(PATH=self.bin + os.pathsep + os.environ["PATH"], LOG=self.log)

    def tearDown(self):
        D.ROOT = self.old[0]
        os.environ["PATH"] = self.old[1]

    def calls(self):
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def test_the_proxy_becomes_a_service(self):
        doc = D.Doctor(lambda *_a: None)
        said = doc.fix_proxy_service({"pid": 999999, "cmd": ["/usr/bin/python3", "/home/j/doh/doh_proxy.py"], "user": "root",
                                      "kind": None, "unit": None})
        with open(os.path.join(self.root, "etc/systemd/system/doh-proxy.service"), encoding="utf-8") as f:
            unit = f.read()
        self.assertIn("ExecStart=/usr/bin/python3 /home/j/doh/doh_proxy.py", unit)
        self.assertIn("Restart=always", unit)
        self.assertIn("User=root", unit)
        self.assertIn("systemctl enable --now doh-proxy.service", self.calls())
        with open(self.log + ".crontab", encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("# pi-doctor: now doh-proxy.service: @reboot"))
        self.assertIn("doh-proxy.service", said)

    def test_backup_dns_and_docker_settings(self):
        os.makedirs(os.path.join(self.root, "etc/dnsmasq.d"))
        with open(os.path.join(self.root, "etc/dnsmasq.conf"), "w", encoding="utf-8") as f:
            f.write("no-resolv\nserver=127.0.0.1#5300\n")
        D.Doctor(lambda *_a: None).fix_dns_backup()
        with open(os.path.join(self.root, "etc/dnsmasq.d/pi-doctor-backup.conf"), encoding="utf-8") as f:
            self.assertIn("server=1.1.1.1", f.read())
        self.assertIn("systemctl restart dnsmasq", self.calls())
        D.Doctor(lambda *_a: None).fix_unit_restart("doh.service")
        with open(os.path.join(self.root, "etc/systemd/system/doh.service.d/pi-doctor.conf"), encoding="utf-8") as f:
            self.assertIn("Restart=always", f.read())


class Command(unittest.TestCase):
    def test_help_and_container_probe(self):
        env = dict(os.environ, PI_DOCTOR_NO_SUDO="1")
        self.assertIn("pi-doctor.py --check", subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True,
                                                             text=True, env=env, timeout=30).stdout)
        dns = FakeDNS(fake={"blocked.test"})
        try:
            # what a container's probe prints: one verdict per name, through the DNS server it was given
            code = ("import importlib.util,json,sys;s=importlib.util.spec_from_file_location('d',sys.argv[1]);"
                    "d=importlib.util.module_from_spec(s);s.loader.exec_module(d);"
                    "print(json.dumps({n: d.verdict(d.ask('127.0.0.1', n, int(sys.argv[2]))) for n in sys.argv[3:]}))")
            res = subprocess.run([sys.executable, "-c", code, SCRIPT, str(dns.port), "fine.test", "blocked.test"],
                                 capture_output=True, text=True, timeout=30)
        finally:
            dns.close()
        self.assertEqual(json.loads(res.stdout), {"fine.test": "ok", "blocked.test": "fake"})


if __name__ == "__main__":
    unittest.main()
