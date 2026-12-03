#!/usr/bin/env python3
"""Pi doctor: finds everything that makes sites, Discord or Minecraft look blocked on a Raspberry Pi
(or any Debian server), then fixes what it safely can and checks again.

    sudo python3 pi-doctor.py            check everything, then ask once and fix what it found
    sudo python3 pi-doctor.py --check    only check (changes nothing)
    sudo python3 pi-doctor.py --yes      check and fix without asking

What it looks at: the power supply, the clock, the network paths (two networks at once, packet loss,
Wi-Fi power saving, IPv6, packet size), the DNS chain (dnsmasq, your DNS-over-HTTPS proxy, how it is
started, whether it keeps up), DNS that something on the network answers or filters, Docker's DNS,
firewalls, Tailscale, disk and memory, about 50 sites (Minecraft, Discord, downloads), and the error
log of your Minecraft and bot services and containers.

Every run is saved to ~/pi-doctor-last.txt (send that file when asking for help).
"""

import concurrent.futures
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import time

VERSION = "1.1"
ROOT = os.environ.get("PI_DOCTOR_ROOT", "")          # tests point this at a pretend filesystem
FAKE = {"0.0.0.0", "::", "::1"}
GROUPS = {
    "Minecraft": ["sessionserver.mojang.com", "api.mojang.com", "api.minecraftservices.com", "textures.minecraft.net",
                  "libraries.minecraft.net", "piston-meta.mojang.com", "piston-data.mojang.com",
                  "resources.download.minecraft.net", "login.microsoftonline.com", "user.auth.xboxlive.com",
                  "xsts.auth.xboxlive.com", "www.minecraft.net"],
    "Discord": ["discord.com", "gateway.discord.gg", "cdn.discordapp.com", "media.discordapp.net", "discordapp.com",
                "status.discord.com", "discord.gg", "latency.discord.media", "dl.discordapp.net"],
    "Server downloads": ["api.papermc.io", "fill-data.papermc.io", "hangar.papermc.io", "www.spigotmc.org", "modrinth.com",
                         "cdn.modrinth.com", "repo1.maven.org", "repo.papermc.io", "github.com", "objects.githubusercontent.com",
                         "raw.githubusercontent.com", "deb.debian.org", "archive.raspberrypi.com", "pypi.org",
                         "files.pythonhosted.org", "registry-1.docker.io", "production.cloudflare.docker.com",
                         "controlplane.tailscale.com"],
    "Everyday": ["www.google.com", "www.youtube.com", "www.cloudflare.com", "www.netflix.com", "store.steampowered.com",
                 "www.roblox.com", "www.epicgames.com", "www.tiktok.com", "t.me", "web.whatsapp.com", "claude.ai",
                 "api.anthropic.com"],
}
SITES = [n for names in GROUPS.values() for n in names]
TEST_NAMES = ["discord.com", "sessionserver.mojang.com", "api.minecraftservices.com", "www.netflix.com",
              "store.steampowered.com", "www.roblox.com"]
FILTERING_DOH = ("family", "security.cloudflare", "1.1.1.2", "1.1.1.3", "1.0.0.2", "1.0.0.3", "adguard", "cleanbrowsing",
                 "nextdns", "opendns", "familyshield", "safe", "kids", "child", "block")
SERVICE_WORDS = re.compile(r"smp|minecraft|\bmc|paper|purpur|spigot|velocity|bungee|waterfall|fabric|forge|discord|bot", re.I)
NET_ERRORS = re.compile(r"UnknownHost|Temporary failure in name resolution|Name or service not known|timed out|"
                        r"Connection refused|Failed to verify username|SSLHandshake|PKIX|No route to host|"
                        r"Network is unreachable|Connection reset|could not resolve|getaddrinfo|ENOTFOUND|EAI_AGAIN", re.I)


# ---------------------------------------------------------------- small helpers

def run(argv, timeout=15, data=None):
    """(exit code, stdout, stderr); 127 when the program isn't there."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, input=data, check=False)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]}: took too long"
    except OSError as e:
        return 1, "", str(e)


def out(argv, timeout=15):
    return run(argv, timeout)[1].strip()


def p(path):
    return ROOT + path


def read(path, default=""):
    try:
        with open(p(path), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return default


def write(path, text, mode=0o644):
    full = p(path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    if os.path.exists(full) and not os.path.exists(full + ".pi-doctor.bak"):
        shutil.copy2(full, full + ".pi-doctor.bak")                    # the first original is kept
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(full, mode)


def tcp_ok(host, port=443, timeout=4):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- DNS on the wire

def build_query(name, qid, qtype=1):
    header = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    labels = b"".join(bytes([len(x)]) + x.encode() for x in name.rstrip(".").split("."))
    return header + labels + b"\0" + struct.pack(">HH", qtype, 1)


def skip_name(data, off):
    while True:
        n = data[off]
        if n == 0:
            return off + 1
        if n & 0xC0 == 0xC0:                                            # a pointer ends the name
            return off + 2
        off += n + 1


def parse_answers(data, qid):
    """(rcode, [addresses]) from a DNS answer to query `qid`; None when it isn't one."""
    if len(data) < 12:
        return None
    rid, flags, qd, an = struct.unpack(">HHHH", data[:8])
    if rid != qid or not flags & 0x8000:
        return None
    off, addrs = 12, []
    try:
        for _ in range(qd):
            off = skip_name(data, off) + 4
        for _ in range(an):
            off = skip_name(data, off)
            rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            rdata = data[off:off + rdlen]
            if rtype == 1 and rdlen == 4:
                addrs.append(socket.inet_ntoa(rdata))
            elif rtype == 28 and rdlen == 16:
                addrs.append(socket.inet_ntop(socket.AF_INET6, rdata))
            off += rdlen
    except (IndexError, struct.error):
        pass
    return flags & 0xF, addrs


def ask(server, name, port=53, timeout=2.5, qtype=1):
    """{'rcode', 'addrs', 'secs'} from one DNS server, or None when it doesn't answer."""
    qid = int.from_bytes(os.urandom(2), "big")
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            t0 = time.monotonic()
            s.sendto(build_query(name, qid, qtype), (server, port))
            end = t0 + timeout
            while True:
                s.settimeout(max(0.05, end - time.monotonic()))
                data, _a = s.recvfrom(4096)
                r = parse_answers(data, qid)
                if r:
                    return {"rcode": r[0], "addrs": r[1], "secs": time.monotonic() - t0}
    except OSError:
        return None


def verdict(answer):
    """ok | fake | none (no such name / no address) | fail (no answer / server failure)"""
    if answer is None or answer["rcode"] == 2:
        return "fail"
    if answer["rcode"] == 3 or not answer["addrs"]:
        return "none"
    if all(a in FAKE or a.startswith("127.") for a in answer["addrs"]):
        return "fake"
    return "ok"


def probe(name, timeout=5):
    """One site through the system's own lookups: ok | dns-fake | dns-none | intercepted | unreachable."""
    try:
        addrs = {i[4][0] for i in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError):
        return "dns-none"
    if all(a in FAKE or a.startswith("127.") for a in addrs):
        return "dns-fake"
    try:
        with socket.create_connection((name, 443), timeout=timeout) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=name):
                return "ok"
    except ssl.SSLCertVerificationError:
        return "intercepted"
    except (OSError, ssl.SSLError):
        return "unreachable"


def many(fn, items, workers=16):
    with concurrent.futures.ThreadPoolExecutor(workers) as ex:
        return dict(zip(items, ex.map(fn, items)))


# ---------------------------------------------------------------- facts about this machine

def throttled_words(value):
    """What `vcgencmd get_throttled` means, in words."""
    words = []
    for bit, text in ((0, "under-voltage now"), (2, "slowed down now"), (3, "too hot now"),
                      (16, "under-voltage since it started"), (18, "slowed down since it started"),
                      (19, "too hot since it started")):
        if value & (1 << bit):
            words.append(text)
    return words


def dnsmasq_files():
    files = [p("/etc/dnsmasq.conf")]
    folder = p("/etc/dnsmasq.d")
    if os.path.isdir(folder):
        files += [os.path.join(folder, f) for f in sorted(os.listdir(folder))
                  if not f.endswith((".dpkg-dist", ".dpkg-old", ".dpkg-new", ".bak", "~")) and not f.startswith(".")]
    return [f for f in files if os.path.isfile(f)]


def dnsmasq_upstreams(texts):
    """[(ip, port)] from server= lines (not the ones for one domain only)."""
    found = []
    for text in texts:
        for line in text.splitlines():
            m = re.match(r"\s*server=([0-9a-fA-F:.]+)(?:#(\d+))?\s*$", line)
            if m:
                found.append((m.group(1), int(m.group(2) or 53)))
    return found


def unit_from_cgroup(text):
    """The systemd service a process runs in: ('system', name) / ('user', name) / (None, None)."""
    for line in text.splitlines():
        path = line.split(":", 2)[-1]
        names = [n for n in re.findall(r"/([^/]+\.service)(?=/|$)", path) if not n.startswith(("user@", "session-"))]
        if names and names[-1] not in ("cron.service", "crond.service", "rc-local.service", "ssh.service", "sshd.service"):
            return ("user" if "/user.slice/" in path else "system"), names[-1]
    return None, None


def listener(port, proto="udp"):
    """The process listening on a local port: {'pid', 'cmd', 'user', 'kind', 'unit'} or None."""
    text = out(["ss", "-H", "-lnp" + ("u" if proto == "udp" else "t"), f"sport = :{port}"])
    m = re.search(r"pid=(\d+)", text)
    if not m:
        return None
    pid = int(m.group(1))
    cmd = read(f"/proc/{pid}/cmdline").split("\0")
    uid = re.search(r"^Uid:\s+(\d+)", read(f"/proc/{pid}/status"), re.M)
    try:
        user = pwd.getpwuid(int(uid.group(1))).pw_name if uid else "root"
    except KeyError:
        user = "root"
    kind, unit = unit_from_cgroup(read(f"/proc/{pid}/cgroup"))
    try:
        cwd = os.readlink(p(f"/proc/{pid}/cwd"))
    except OSError:
        cwd = "/"
    cmd = [os.path.join(cwd, c) if c.endswith(".py") and not c.startswith("/") else c for c in cmd if c]
    return {"pid": pid, "cmd": cmd, "user": user, "kind": kind, "unit": unit}


def dnsmasq_texts():
    return [read(f[len(ROOT):] if ROOT else f) for f in dnsmasq_files()]


def doh_urls(cmd):
    """The https:// addresses inside the proxy's script (its DNS-over-HTTPS servers)."""
    urls = []
    for part in cmd:
        if part.endswith(".py") and os.path.isfile(p(part)):
            urls += re.findall(r"https://[^\s'\"<>]+", read(part))
        elif part.startswith("https://"):
            urls.append(part)
    return list(dict.fromkeys(urls))


def filtering(urls):
    return [u for u in urls if any(w in u.lower() for w in FILTERING_DOH)]


def default_dev():
    m = re.search(r"\bdev (\S+)", out(["ip", "route", "get", "1.1.1.1"]))
    return m.group(1) if m else ""


def nm_connection(dev):
    for line in out(["nmcli", "-t", "-f", "NAME,DEVICE,TYPE", "connection", "show", "--active"]).splitlines():
        parts = line.rsplit(":", 2)
        if len(parts) == 3 and parts[1] == dev:
            return parts[0], parts[2]
    return None, None


def ping_stats(host="1.1.1.1", count=10):
    text = out(["ping", "-n", "-c", str(count), "-i", "0.2", "-W", "2", host], 30)
    loss = re.search(r"([\d.]+)% packet loss", text)
    rtt = re.search(r"= [\d.]+/([\d.]+)/", text)
    return (float(loss.group(1)) if loss else None), (float(rtt.group(1)) if rtt else None)


def ping_df(size, host="1.1.1.1"):
    return run(["ping", "-n", "-c", "1", "-W", "2", "-M", "do", "-s", str(size), host], 8)[0] == 0


def told_mtu(text):
    """The size the network says it takes ("Frag needed ... mtu = 1492" or "message too long, mtu=1492"), or None
    when big packets just vanish (then programs can't find out by themselves)."""
    m = re.search(r"mtu\s*=\s*(\d+)", text)
    return int(m.group(1)) if m else None


def lan_ip(dev):
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out(["ip", "-4", "-o", "addr", "show", "dev", dev])) if dev else None
    return m.group(1) if m else ""


def find_mtu(works, high=1472, low=1200):
    if not works(low):
        return None
    lo, hi = low, high
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if works(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo + 28


def clock_skew(hosts=("1.1.1.1", "1.0.0.1")):
    """Seconds this clock is ahead (+) or behind (-), from a web server's Date header over plain HTTP."""
    import email.utils
    import http.client
    for host in hosts:
        try:
            conn = http.client.HTTPConnection(host, 80, timeout=5)
            conn.request("HEAD", "/", headers={"User-Agent": "pi-doctor"})
            date = conn.getresponse().getheader("Date")
            conn.close()
            return time.time() - email.utils.parsedate_to_datetime(date).timestamp()
        except (OSError, http.client.HTTPException, TypeError, ValueError):
            continue
    return None


def say_secs(seconds):
    n = abs(seconds)
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if n >= size:
            k = round(n / size)
            return f"{k} {unit}{'s' if k != 1 else ''} {'ahead' if seconds > 0 else 'behind'}"
    return f"{n:.0f} seconds {'ahead' if seconds > 0 else 'behind'}"


def merge_daemon_json(text, dns):
    try:
        conf = json.loads(text) if text.strip() else {}
    except ValueError:
        conf = {}
    conf["dns"] = dns
    return json.dumps(conf, indent=2) + "\n"


def comment_out(text, needle, why):
    """Lines that start `needle` get commented out; (new text, how many)."""
    lines, n = [], 0
    for line in text.splitlines():
        if needle in line and not line.lstrip().startswith("#"):
            lines.append(f"# {why}: {line}")
            n += 1
        else:
            lines.append(line)
    return "\n".join(lines) + ("\n" if text.endswith("\n") else ""), n


# ---------------------------------------------------------------- the doctor

class Doctor:
    def __init__(self, say=print):
        self.say = say
        self.ok, self.notes, self.problems = [], [], []
        self.facts = {}

    def good(self, text):
        self.ok.append(text)
        self.say(f"  ok    {text}")

    def note(self, text):
        self.notes.append(text)
        self.say(f"  note  {text}")

    def bad(self, key, title, detail, fix=None, fix_text=""):
        self.problems.append({"key": key, "title": title, "detail": detail, "fix": fix, "fix_text": fix_text})
        self.say(f"  BAD   {title}" + (f"\n          {detail}" if detail else ""))

    def section(self, name):
        self.say(f"\n{name}")

    # -------------------------------------------------------- 1. the Pi itself

    def check_power(self):
        self.section("The Pi itself")
        raw = out(["vcgencmd", "get_throttled"])
        m = re.search(r"0x([0-9a-fA-F]+)", raw)
        if m:
            words = throttled_words(int(m.group(1), 16))
            if any("under-voltage" in w for w in words):
                self.bad("power", "The power supply is too weak (" + ", ".join(words) + ")",
                         "Under-voltage makes the network and USB drop out now and then. A Pi 5 needs the official "
                         "27 W USB-C supply (5 V 5 A); phone chargers and long thin cables are not enough.")
            elif words:
                self.bad("heat", "The Pi slows itself down (" + ", ".join(words) + ")",
                         "Give it a fan or the official Active Cooler; a hot Pi answers slowly.")
            else:
                self.good("Power and temperature: no under-voltage, no slowing down")
        temp = re.search(r"([\d.]+)", out(["vcgencmd", "measure_temp"]))
        if temp and float(temp.group(1)) >= 80:
            self.bad("hot", f"It is hot: {temp.group(1)} °C", "Above 80 °C the Pi slows down. Add cooling.")
        disk = shutil.disk_usage(p("/") or "/")
        used = disk.used / disk.total * 100 if disk.total else 0
        (self.bad("disk", f"The disk is {used:.0f}% full", "Programs fail in strange ways when the disk fills up. "
                  "Free space: sudo journalctl --vacuum-size=200M; sudo apt clean; docker system prune")
         if used >= 95 else self.good(f"Disk: {used:.0f}% used"))
        mem = dict(re.findall(r"^(\w+):\s+(\d+)", read("/proc/meminfo"), re.M))
        if mem.get("MemTotal") and int(mem.get("MemAvailable", 0)) / int(mem["MemTotal"]) < 0.05:
            self.bad("memory", "Almost no free memory", "Something uses all the memory; programs get killed or stall. "
                     "See what: top (press M)")

    # -------------------------------------------------------- 2. the clock

    def check_clock(self):
        self.section("The clock")
        skew = clock_skew()
        self.facts["skew"] = skew
        synced = out(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
        if skew is not None and abs(skew) > 120:
            self.bad("clock", f"The clock is wrong: {say_secs(skew)}",
                     "Secure connections refuse a wrong clock, so the DNS proxy, Discord and Minecraft logins all fail.",
                     self.fix_clock, "set the clock from the web and keep it synced")
        elif synced == "no":
            self.bad("ntp", "The clock isn't kept in sync", "It is right now, but it drifts and the Pi 5 forgets the time "
                     "without a battery. Then every secure site fails after a restart.", self.fix_clock,
                     "turn on automatic time")
        else:
            self.good("Clock: right" + (f" (off by {abs(skew):.0f} s)" if skew is not None else ""))

    def fix_clock(self):
        skew = clock_skew()
        if skew is not None and abs(skew) > 2:
            run(["date", "-s", f"@{int(time.time() - skew)}"])
            run(["hwclock", "-w"])
        if shutil.which("timedatectl"):
            run(["timedatectl", "set-ntp", "true"])
        return "clock set, automatic time on"

    # -------------------------------------------------------- 3. the network paths

    def check_paths(self):
        self.section("The network")
        defaults = [line for line in out(["ip", "-4", "route", "show", "default"]).splitlines() if line.strip()]
        devs = sorted({m.group(1) for line in defaults for m in [re.search(r"\bdev (\S+)", line)] if m})
        used = default_dev()
        self.facts["dev"] = used
        if len(devs) > 1:
            self.bad("two-networks", f"Connected to {len(devs)} networks at once ({', '.join(devs)}); traffic leaves through "
                     f"{used or '?'}", "If one of them filters or is slow, things break depending on which one wins. Unplug "
                     "the one you don't need, or tell me which one should be used.")
        elif used:
            self.good(f"One way out to the internet: {used}")
        if not tcp_ok("1.1.1.1") and not tcp_ok("8.8.8.8"):
            self.bad("offline", "No internet at all (not even by number)", "Check the cable or Wi-Fi first: ip -br addr")
            return False
        loss, rtt = ping_stats()
        self.facts["rtt"] = rtt
        if loss is not None and loss >= 3:
            self.bad("loss", f"{loss:.0f}% of packets get lost", "Downloads stall and games lag. On Wi-Fi: move closer or "
                     "use a cable. On a cable: try another cable or router port.")
        elif loss is not None:
            self.good(f"Packet loss {loss:.0f}%" + (f", ping {rtt:.0f} ms" if rtt else ""))
        self.check_wifi()
        self.check_ipv6()
        self.check_mtu()
        return True

    def check_wifi(self):
        for dev in sorted(os.listdir(p("/sys/class/net")) if os.path.isdir(p("/sys/class/net")) else []):
            if not os.path.isdir(p(f"/sys/class/net/{dev}/wireless")) or "inet " not in out(["ip", "-4", "addr", "show", "dev", dev]):
                continue
            if "on" in out(["iw", "dev", dev, "get", "power_save"]).lower():
                self.bad("wifi-ps", f"Wi-Fi power saving is on ({dev})", "The Wi-Fi naps between packets: lag spikes, dropped "
                         "Discord connections, players timing out.", lambda d=dev: self.fix_wifi_ps(d), "turn it off for good")
            else:
                self.good(f"Wi-Fi power saving off ({dev})")

    def fix_wifi_ps(self, dev):
        run(["iw", "dev", dev, "set", "power_save", "off"])
        name, _t = nm_connection(dev)
        if name:
            run(["nmcli", "connection", "modify", name, "802-11-wireless.powersave", "2"])
        return f"power saving off on {dev}" + (" (stays off after a restart)" if name else "")

    def check_ipv6(self):
        routes = [r for r in out(["ip", "-6", "route", "show", "default"]).splitlines() if r.strip() and "tailscale" not in r]
        if not routes:
            self.good("IPv6: not in use (fine)")
            return
        if tcp_ok("2606:4700:4700::1111") or tcp_ok("2001:4860:4860::8888"):
            self.good("IPv6: works")
            return
        dev = (re.search(r"\bdev (\S+)", routes[0]) or [None, ""])[1]
        self.bad("ipv6", "IPv6 is set up but doesn't work", "Programs try IPv6 first, wait, then fall back: slow or "
                 "'blocked' connections.", lambda d=dev: self.fix_ipv6(d), f"turn IPv6 off on {dev}")

    def fix_ipv6(self, dev):
        name, _t = nm_connection(dev)
        if not name:
            write("/etc/sysctl.d/90-pi-doctor-ipv6.conf", f"net.ipv6.conf.{dev}.disable_ipv6 = 1\n")
            run(["sysctl", "-w", f"net.ipv6.conf.{dev}.disable_ipv6=1"])
            return f"IPv6 off on {dev}"
        run(["nmcli", "connection", "modify", name, "ipv6.method", "disabled"])
        run(["nmcli", "connection", "up", name], 40)
        return f"IPv6 off on {name} (the connection restarted)"

    def check_mtu(self):
        dev = self.facts.get("dev")
        raw = read(f"/sys/class/net/{dev}/mtu").strip() if dev else ""
        mtu = int(raw) if raw.isdigit() else 1500
        code, o, e = run(["ping", "-n", "-c", "2", "-W", "2", "-M", "do", "-s", str(mtu - 28), "1.1.1.1"], 10)
        if code == 0:
            self.good(f"Packet size: {mtu} gets through")
            return
        told = told_mtu(o + e)
        if told:
            self.good(f"Packet size: the internet line takes {told} (fiber with PPPoE does that); the router says so, "
                      "so programs adjust by themselves")
            return
        best = find_mtu(ping_df, high=mtu - 29)
        if best:
            self.bad("mtu", f"Packets of {mtu} don't get through; {best} is the biggest that does",
                     "Big downloads and some sites hang halfway.", lambda: self.fix_mtu(dev, best), f"use {best} on {dev}")

    def fix_mtu(self, dev, mtu):
        name, kind = nm_connection(dev)
        if name:                                     # NetworkManager puts its own size back, so it has to be told
            prop = "802-11-wireless.mtu" if "wireless" in (kind or "") else "802-3-ethernet.mtu"
            run(["nmcli", "connection", "modify", name, prop, str(mtu)])
            run(["nmcli", "device", "reapply", dev], 30)
        else:
            run(["ip", "link", "set", "dev", dev, "mtu", str(mtu)])
        now = read(f"/sys/class/net/{dev}/mtu").strip()
        if now == str(mtu):
            return f"packet size {mtu} on {dev}"
        return f"saved; it takes effect when {dev} reconnects (sudo nmcli connection up \"{name}\")" if name else \
            f"couldn't set it on {dev}"

    # -------------------------------------------------------- 4. the DNS chain

    def check_dns(self):
        self.section("Name lookups (DNS)")
        resolv = [l.split()[1] for l in read("/etc/resolv.conf").splitlines() if l.startswith("nameserver") and len(l.split()) > 1]
        self.good("This Pi asks: " + (", ".join(resolv) or "nothing?"))
        texts = dnsmasq_texts()
        ups = dnsmasq_upstreams(texts)
        self.facts["dnsmasq"] = bool(texts) and shutil.which("dnsmasq") is not None
        local_ns = next((r for r in resolv if r.startswith("127.")), None)
        if local_ns:
            a = many(lambda n: ask(local_ns, n), TEST_NAMES[:3])
            if all(verdict(x) == "fail" for x in a.values()):
                self.bad("dns-down", "The DNS on this Pi (port 53) doesn't answer", "Nothing can be found by name. "
                         "Is dnsmasq running? sudo systemctl status dnsmasq",
                         self.fix_dnsmasq_restart, "restart dnsmasq")
        local = [(ip, port) for ip, port in ups if ip.startswith("127.") or ip == "::1"]
        for ip, port in local:
            self.check_proxy(ip, port)
        self.check_plain_dns(bool(local))

    def fix_dnsmasq_restart(self):
        run(["systemctl", "restart", "dnsmasq"], 30)
        return "dnsmasq restarted"

    def check_proxy(self, ip, port):
        who = listener(port)
        self.facts["proxy"] = who
        name = f"{ip}#{port}"
        if not who:
            self.bad("proxy-down", f"dnsmasq forwards to {name}, but nothing listens there", "Every lookup fails until "
                     "the DNS proxy runs again. Start it (or restart the Pi) and run this again.")
            return
        script = next((c for c in who["cmd"] if c.endswith(".py")), " ".join(who["cmd"])[:60])
        self.good(f"DNS proxy on {name}: {script} (user {who['user']}, pid {who['pid']})")
        urls = doh_urls(who["cmd"])
        self.facts["doh_urls"] = urls
        if urls:
            self.good("It asks: " + ", ".join(urls[:3]))
        bad_urls = filtering(urls)
        if bad_urls:
            self.bad("doh-filter", "Your DNS proxy asks a filtering DNS: " + ", ".join(bad_urls),
                     "Family / security DNS services block games, chat and more on purpose. That alone explains blocked "
                     "Discord or Minecraft.", lambda: self.fix_doh_url(who, bad_urls),
                     "switch it to Cloudflare's normal DNS (1.1.1.1, no filter)")
        if who["kind"] is None:
            self.bad("proxy-unsupervised", "The DNS proxy isn't a service: if it crashes, nothing restarts it",
                     "Then every lookup fails (everything looks blocked) until the next restart.",
                     lambda: self.fix_proxy_service(who), "make it a service that restarts by itself")
        elif who["kind"] == "system":
            restart = out(["systemctl", "show", "-p", "Restart", "--value", who["unit"]])
            if restart == "no":
                self.bad("proxy-norestart", f"{who['unit']} isn't restarted when it crashes", "Then every lookup fails until "
                         "the next restart.", lambda: self.fix_unit_restart(who["unit"]), "restart it automatically")
            else:
                self.good(f"It runs as {who['unit']} (restarts: {restart or '?'})")
        else:
            self.good(f"It runs as your user service {who['unit']}")
        # Does it keep up? Every site at once, straight to the proxy (no cache in between)
        t0 = time.monotonic()
        answers = many(lambda n: ask(ip, n, port, timeout=4), SITES)
        took = time.monotonic() - t0
        fails = [n for n, a in answers.items() if verdict(a) == "fail"]
        secs = sorted(a["secs"] for a in answers.values() if a)
        slow = secs[int(len(secs) * 0.9)] if secs else None
        fake = [n for n, a in answers.items() if verdict(a) == "fake"]
        self.facts["proxy_fails"] = len(fails)
        if fails and len(fails) >= max(2, len(SITES) // 20):
            self.bad("proxy-struggles", f"The DNS proxy failed {len(fails)} of {len(SITES)} lookups at once",
                     f"For example: {', '.join(fails[:4])}. When it misses, sites and logins fail now and then.",
                     self.fix_dns_backup, "add a backup DNS in dnsmasq for when the proxy misses")
        elif slow and slow > 1.5:
            self.bad("proxy-slow", f"The DNS proxy is slow: 1 in 10 lookups takes {slow:.1f} s",
                     "Logins and downloads time out. A backup DNS answers when the proxy is slow.",
                     self.fix_dns_backup, "add a backup DNS in dnsmasq")
        else:
            self.good(f"It keeps up: {len(SITES) - len(fails)}/{len(SITES)} at once in {took:.1f} s")
        if fake:
            self.bad("proxy-fake", "The DNS proxy gives fake addresses for: " + ", ".join(fake[:8]),
                     "It (or the DNS it asks) filters those names.")

    def fix_doh_url(self, who, urls):
        script = next((c for c in who["cmd"] if c.endswith(".py")), None)
        if not script:
            return "couldn't find the proxy's script: change its DNS address by hand"
        text = read(script)
        for u in urls:
            text = text.replace(u, "https://cloudflare-dns.com/dns-query")
        write(script, text, os.stat(p(script)).st_mode & 0o777)
        os.chown(p(script), pwd.getpwnam(who["user"]).pw_uid, pwd.getpwnam(who["user"]).pw_gid)
        self.restart_proxy()
        return "the proxy now asks Cloudflare's normal DNS (the old script is kept as .pi-doctor.bak)"

    def restart_proxy(self):
        port = self.dnsmasq_proxy_port()
        who = (listener(port) if port else None) or self.facts.get("proxy")
        if who and who.get("unit") and who["kind"] == "system":
            run(["systemctl", "restart", who["unit"]], 30)
        elif who:
            self.fix_proxy_service(who)

    def dnsmasq_proxy_port(self):
        for ip, port in dnsmasq_upstreams(dnsmasq_texts()):
            if ip.startswith("127."):
                return port
        return None

    def fix_unit_restart(self, unit):
        write(f"/etc/systemd/system/{unit}.d/pi-doctor.conf", "[Service]\nRestart=always\nRestartSec=3\n")
        run(["systemctl", "daemon-reload"])
        return f"{unit} now restarts by itself"

    def fix_proxy_service(self, who):
        """The proxy becomes doh-proxy.service (same program, same user), the old way of starting it is switched off."""
        cmd = who["cmd"]
        script = next((c for c in cmd if c.endswith(".py")), cmd[-1])
        unit = "[Unit]\nDescription=DNS-over-HTTPS proxy for dnsmasq (made a service by pi-doctor)\n" \
               "After=network-online.target\nWants=network-online.target\nBefore=dnsmasq.service\n\n" \
               f"[Service]\nUser={who['user']}\nWorkingDirectory={os.path.dirname(script) or '/'}\n" \
               f"ExecStart={shlex.join(cmd)}\nRestart=always\nRestartSec=3\n\n[Install]\nWantedBy=multi-user.target\n"
        write("/etc/systemd/system/doh-proxy.service", unit)
        why = "pi-doctor: now doh-proxy.service"
        switched = []
        for user in {who["user"], "root"}:
            code, tab, _e = run(["crontab", "-l", "-u", user])
            if code == 0 and script in tab:
                new, n = comment_out(tab, script, why)
                if n and run(["crontab", "-u", user, "-"], data=new)[0] == 0:
                    switched.append(f"{user}'s crontab")
        if script in read("/etc/rc.local"):
            new, n = comment_out(read("/etc/rc.local"), script, why)
            write("/etc/rc.local", new, 0o755)
            switched.append("/etc/rc.local")
        if [c for c in read(f"/proc/{who['pid']}/cmdline").split("\0") if c][-1:] == who["cmd"][-1:]:
            try:
                os.kill(who["pid"], signal.SIGTERM)
            except OSError:
                pass
        for _ in range(20):
            if not listener(self.dnsmasq_proxy_port() or 0):
                break
            time.sleep(0.25)
        run(["systemctl", "daemon-reload"])
        run(["systemctl", "enable", "--now", "doh-proxy.service"], 30)
        return "the proxy runs as doh-proxy.service now" + (f" (old start switched off in {', '.join(switched)})"
                                                             if switched else "")

    def fix_dns_backup(self):
        conf = "/etc/dnsmasq.d/pi-doctor-backup.conf"
        main = read("/etc/dnsmasq.conf")
        if "conf-dir" not in main and not os.path.isdir(p("/etc/dnsmasq.d")):
            conf = "/etc/dnsmasq.conf"
        block = ("# pi-doctor: when the DNS proxy misses, dnsmasq asks these too (and keeps the fastest)\n"
                 "server=1.1.1.1\nserver=9.9.9.9\n")
        if conf == "/etc/dnsmasq.conf":
            if "pi-doctor: when the DNS proxy" not in main:
                write(conf, main.rstrip("\n") + "\n" + block)
        else:
            write(conf, block)
        run(["systemctl", "restart", "dnsmasq"], 30)
        return "backup DNS added (1.1.1.1 and 9.9.9.9), dnsmasq restarted"

    def check_plain_dns(self, have_proxy):
        """DNS that skips the proxy (Docker, anything asking 8.8.8.8 itself): does the network answer or filter it?"""
        hijack = ask("192.0.2.53", "discord.com", timeout=2)            # no DNS server lives there
        self.facts["hijack"] = hijack is not None
        caught = "Your network catches every normal DNS lookup (it answered one sent to an address with no DNS server)"
        if hijack is not None and have_proxy:
            self.note(caught + ". Your proxy goes around it for this Pi.")
        elif hijack is not None:
            self.bad("hijack", caught, "The router (or the provider) answers instead of the DNS you chose. Only encrypted "
                     "DNS goes around it (DNS over HTTPS, like a small proxy for dnsmasq).")
        plain = many(lambda n: ask("8.8.8.8", n), TEST_NAMES)
        bad = [n for n, a in plain.items() if verdict(a) in ("fake", "none")]
        self.facts["plain_filtered"] = bad
        if bad:
            self.note("Normal (unencrypted) DNS is filtered on this network: " + ", ".join(bad)
                      + ". Anything that skips your proxy (Docker containers, programs with their own DNS) gets blocked.")
            ip = lan_ip(self.facts.get("dev"))
            if have_proxy and ip:
                self.note(f"Other devices at home (laptop, phone, console) get this Pi's unfiltered answers if they use "
                          f"{ip} as their DNS.")
        elif any(verdict(a) == "fail" for a in plain.values()):
            self.note("Normal DNS to 8.8.8.8 doesn't answer here (blocked on this network)")
        else:
            self.good("Normal DNS isn't filtered on this network")

    # -------------------------------------------------------- 5. Docker

    def check_docker(self):
        if not shutil.which("docker"):
            return
        ids = out(["docker", "ps", "-q"]).split()
        self.section(f"Docker ({len(ids)} running)")
        if not ids:
            self.good("No containers running")
            return
        broken = []
        for cid in ids:
            info = out(["docker", "inspect", "-f", "{{.Name}} {{.State.Pid}}", cid]).split()
            if len(info) != 2 or not info[1].isdigit():
                continue
            name, pid = info[0].lstrip("/"), info[1]
            if out(["docker", "inspect", "-f", "{{.HostConfig.NetworkMode}}", cid]) == "host":
                self.good(f"{name}: uses the Pi's own network and DNS")
                continue
            servers = [l.split()[1] for l in read(f"/proc/{pid}/root/etc/resolv.conf").splitlines()
                       if l.startswith("nameserver") and len(l.split()) > 1]
            code, text, _e = run(["nsenter", "-t", pid, "-n", sys.executable, os.path.abspath(__file__), "--dns-probe",
                                  servers[0] if servers else "127.0.0.11"] + TEST_NAMES, 60)
            try:
                res = json.loads(text) if code == 0 else {}
            except ValueError:
                res = {}
            bad = [n for n, v in res.items() if v != "ok"]
            if not res:
                self.note(f"{name}: couldn't test its DNS")
            elif bad:
                broken.append(name)
                self.bad(f"docker-{name}", f"Container {name}: DNS fails or is filtered for " + ", ".join(bad),
                         f"It asks {', '.join(servers) or '?'}, not your proxy, so it gets the network's filtered answers.")
            else:
                self.good(f"{name}: DNS works ({', '.join(servers) or '?'})")
        if broken:
            self.problems.append({"key": "docker-dns", "title": "Containers use DNS that skips your proxy",
                                  "detail": "", "fix": lambda ids=ids: self.fix_docker_dns(ids),
                                  "fix_text": "make every container ask the Pi's dnsmasq (Docker restarts, containers "
                                              "come back in about 10 seconds)"})

    def fix_docker_dns(self, running):
        bridge = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out(["ip", "-4", "addr", "show", "docker0"]))
        ip = bridge.group(1) if bridge else "172.17.0.1"
        write("/etc/docker/daemon.json", merge_daemon_json(read("/etc/docker/daemon.json"), [ip]))
        run(["systemctl", "restart", "docker"], 120)
        time.sleep(3)
        still = set(out(["docker", "ps", "-q"]).split())
        again = [c for c in running if c not in still]
        if again:
            run(["docker", "start"] + again, 120)
        return f"containers now ask {ip} (your dnsmasq, then the proxy)" + (f"; started {len(again)} again" if again else "")

    # -------------------------------------------------------- 6. firewall, Tailscale

    def check_firewall(self):
        self.section("Firewall and VPN")
        ufw = out(["ufw", "status", "verbose"])
        if "Status: active" in ufw and re.search(r"deny \(outgoing\)|reject \(outgoing\)", ufw):
            self.bad("ufw-out", "ufw blocks outgoing traffic by default", "Only what has an allow rule gets out. See: "
                     "sudo ufw status numbered")
        rules = out(["nft", "list", "ruleset"], 20)
        if re.search(r"hook output[^;]*;\s*policy drop", rules):
            self.bad("nft-out", "The firewall (nftables) drops outgoing traffic by default", "See: sudo nft list ruleset")
        elif ufw or rules:
            self.good("Firewall: nothing blocks outgoing traffic by default")
        ts = run(["tailscale", "status", "--json"])
        if ts[0] == 0:
            try:
                st = json.loads(ts[1])
            except ValueError:
                st = {}
            exit_node = st.get("ExitNodeStatus")
            if exit_node:
                self.note("All traffic goes through a Tailscale exit node" + ("" if exit_node.get("Online") else " that is OFFLINE")
                          + ". If that machine's network blocks things, so does this Pi: tailscale set --exit-node=")
            else:
                self.good("Tailscale: on, no exit node (normal traffic goes straight out)")

    # -------------------------------------------------------- 7. sites

    def check_sites(self):
        self.section("Sites (through this Pi's own DNS)")
        states = many(probe, SITES)
        again = [n for n, st in states.items() if st != "ok"]
        if again:                                                       # one miss can be chance: try those once more
            states.update(many(probe, again))
        words = {"dns-fake": "fake address", "dns-none": "not found", "intercepted": "intercepted", "unreachable": "no connection"}
        for group, names in GROUPS.items():
            bad = [f"{n} ({words[states[n]]})" for n in names if states[n] != "ok"]
            line = f"{group:<17} {len(names) - len(bad)}/{len(names)} ok" + (": " + ", ".join(bad) if bad else "")
            (self.bad("sites-" + group, line, "") if bad else self.good(line))
        self.facts["sites"] = states
        dns = [n for n, s in states.items() if s in ("dns-fake", "dns-none")]
        conn = [n for n, s in states.items() if s in ("unreachable", "intercepted")]
        if conn:
            self.note("Sites that are found but don't connect are blocked by address (the provider or router), not by name. "
                      "No DNS change helps there; a VPN does (for example a Tailscale exit node outside this network).")
        if dns:
            self.note("Sites that aren't found or get a fake address are filtered by name: see the DNS section above.")

    # -------------------------------------------------------- 8. services and their errors

    def check_services(self):
        self.section("Your servers and bots (errors in the last 24 hours)")
        units = [l.split()[0] for l in out(["systemctl", "list-units", "--type=service", "--state=running", "--no-legend",
                                            "--plain"]).splitlines() if l.strip()]
        found = 0
        for unit in units:
            if not SERVICE_WORDS.search(unit) or unit.startswith(("doh-proxy", "dnsmasq")):
                continue
            found += 1
            self.report_errors(unit, out(["journalctl", "-u", unit, "--since", "-24h", "--no-pager", "-o", "cat", "-n", "5000"], 60))
        if shutil.which("docker"):
            for line in out(["docker", "ps", "--format", "{{.ID}} {{.Names}}"]).splitlines():
                cid, _s, name = line.partition(" ")
                found += 1
                code, o, e = run(["docker", "logs", "--since", "24h", "--tail", "5000", cid], 60)
                self.report_errors(f"container {name}", o + e)
        if not found:
            self.good("No Minecraft, Discord or bot services found by name")

    def report_errors(self, name, text):
        hits = [l.strip() for l in text.splitlines() if NET_ERRORS.search(l)]
        if hits:
            self.bad("errors-" + name, f"{name}: {len(hits)} network errors", "Last ones:\n          "
                     + "\n          ".join(h[:160] for h in hits[-3:]))
        else:
            self.good(f"{name}: no network errors")

    # -------------------------------------------------------- all of it

    def safely(self, check):
        try:
            return check()
        except Exception as e:                                          # noqa: BLE001  report it and go on
            self.note(f"couldn't finish {check.__name__.replace('check_', '')}: {type(e).__name__}: {e}")
            return None

    def run_all(self):
        self.say(f"Pi doctor {VERSION}: checking everything (about a minute)…")
        self.safely(self.check_power)
        self.safely(self.check_clock)
        online = self.safely(self.check_paths) is not False
        if online:
            for check in (self.check_dns, self.check_docker, self.check_firewall, self.check_sites):
                self.safely(check)
        self.safely(self.check_services)
        return self.problems


ORDER = ["clock", "ntp", "wifi-ps", "ipv6", "mtu", "dns-down", "proxy-unsupervised", "proxy-norestart", "doh-filter",
         "proxy-struggles", "proxy-slow", "docker-dns"]


def fixable(problems):
    """The problems this script can fix, in the order to fix them (the clock first: it breaks everything else)."""
    return sorted((x for x in problems if x["fix"]), key=lambda x: ORDER.index(x["key"]) if x["key"] in ORDER else len(ORDER))


def summary(doc, say):
    by_hand = [x for x in doc.problems if not x["fix"] and not x["key"].startswith("sites-")]
    say("")
    if not doc.problems:
        say("Nothing wrong found.")
    else:
        say(f"Found {len(doc.problems)} problem(s).")
    for x in by_hand:
        say(f"  - {x['title']}" + (f"\n      {x['detail']}" if x["detail"] else ""))
    return fixable(doc.problems)


def log_path():
    user = os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
    try:
        home = pwd.getpwnam(user).pw_dir
    except KeyError:
        home, user = os.path.expanduser("~"), None
    return os.path.join(home, "pi-doctor-last.txt"), user


def main(argv):
    if argv[:1] == ["--dns-probe"]:                                    # run inside a container's network (Docker check)
        server, names = argv[1], argv[2:]
        print(json.dumps({n: verdict(ask(server, n, timeout=3)) for n in names}))
        return 0
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__.strip())
        return 0
    if os.geteuid() != 0 and not os.environ.get("PI_DOCTOR_NO_SUDO"):
        print("Pi doctor needs to look at system settings: asking for your password.")
        os.execvp("sudo", ["sudo", sys.executable, os.path.abspath(__file__)] + argv)
    lines = []

    def say(text=""):
        print(text, flush=True)
        lines.append(text)

    doc = Doctor(say)
    doc.run_all()
    todo = summary(doc, say)
    fixed = []
    if todo and "--check" not in argv:
        say(f"\nI can fix {len(todo)}:")
        for i, x in enumerate(todo, 1):
            say(f"  {i}. {x['title']}\n       -> {x['fix_text']}")
        go = "--yes" in argv
        if not go:
            try:
                go = input("\nFix these now? [Y/n] ").strip().lower() in ("", "y", "yes")
            except EOFError:
                go = False
        if go:
            for x in todo:
                say(f"\nFixing: {x['title']}")
                try:
                    say("  " + x["fix"]())
                    fixed.append(x["key"])
                except Exception as e:                                  # noqa: BLE001  one fix failing must not stop the rest
                    say(f"  couldn't: {e}")
            time.sleep(3)
            say("\n================ checking again ================")
            again = Doctor(say)
            again.run_all()
            summary(again, say)
            left = fixable(again.problems)
            if left:
                say("Still fixable on another run: " + ", ".join(x["title"] for x in left))
    elif todo:
        say("\nTo fix them: sudo python3 pi-doctor.py")
    path, user = log_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        if user:
            ids = pwd.getpwnam(user)
            os.chown(path, ids.pw_uid, ids.pw_gid)
        print(f"\nSaved to {path}")
    except (OSError, KeyError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
