"""Network: find out what blocks things, a faster DNS, and the fixes.

    python3 -m lennox.net check              what is wrong and why (it tests; it changes nothing)
    python3 -m lennox.net fix [--yes]        what the fixes would be / do them
    python3 -m lennox.net sites [SITE...]    can each site be found and reached? (default: popular sites + yours)
    python3 -m lennox.net dns bench          which DNS answers fastest from this laptop
    python3 -m lennox.net dns set NAME       cloudflare | google | quad9 | fastest   (all wired and Wi-Fi connections)
    python3 -m lennox.net dns apply          what Settings says (network.dns)
    python3 -m lennox.net dns reset          back to what the network hands out
    python3 -m lennox.net dns status

Lennox itself blocks nothing on the network. The one thing it can leave behind is focus mode's list of blocked
sites in /etc/hosts, which `fix` finds and removes (unless a focus session is running).

`fix --yes` does every fix it finds, in order: the focus leftover, a wrong clock (secure sites refuse it, so almost
everything looks blocked), name lookups pointing at a stopped service, a slow or failing DNS, encrypted DNS when the
network filters names, broken IPv6, a too-big packet size. Then it checks again and says what is still left.
"""

import email.utils
import http.client
import json
import os
import re
import socket
import statistics
import struct
import sys
import time
import urllib.error
import urllib.request

from . import settings as S
from . import sh

PROVIDERS = {
    "cloudflare": (["1.1.1.1", "1.0.0.1"], ["2606:4700:4700::1111", "2606:4700:4700::1001"]),
    "google": (["8.8.8.8", "8.8.4.4"], ["2001:4860:4860::8888", "2001:4860:4860::8844"]),
    "quad9": (["9.9.9.9", "149.112.112.112"], ["2620:fe::fe", "2620:fe::9"]),
}
DOMAINS = ["google.com", "youtube.com", "wikipedia.org", "github.com", "discord.com", "reddit.com", "amazon.com", "microsoft.com"]
SITES = ["https://www.google.com", "https://www.cloudflare.com", "https://discord.com", "https://github.com"]
HOSTS = os.environ.get("LENNOX_HOSTS_FILE", "/etc/hosts")
# What `lennox-net check` tries, by group (plus the sites you visit most, from your browsers)
CATEGORIES = {
    "Streaming": ["www.netflix.com", "www.youtube.com", "i.ytimg.com", "www.twitch.tv", "open.spotify.com",
                  "www.primevideo.com", "www.disneyplus.com", "shahid.mbc.net", "www.crunchyroll.com"],
    "Gaming": ["store.steampowered.com", "steamcommunity.com", "cdn.akamai.steamstatic.com", "www.epicgames.com",
               "www.fortnite.com", "www.minecraft.net", "sessionserver.mojang.com", "api.minecraftservices.com",
               "login.live.com", "www.roblox.com", "www.xbox.com", "www.ea.com"],
    "Chat & social": ["discord.com", "cdn.discordapp.com", "gateway.discord.gg", "web.whatsapp.com", "www.instagram.com",
                      "www.tiktok.com", "x.com", "www.reddit.com", "www.snapchat.com", "www.facebook.com", "t.me"],
    "Downloads & updates": ["archlinux.org", "geo.mirror.pkgbuild.com", "aur.archlinux.org", "flathub.org", "dl.flathub.org",
                            "github.com", "objects.githubusercontent.com", "raw.githubusercontent.com", "pypi.org",
                            "files.pythonhosted.org", "registry.npmjs.org", "static.crates.io", "download.nvidia.com"],
    "School & work": ["www.google.com", "mail.google.com", "drive.google.com", "docs.google.com", "classroom.google.com",
                      "www.microsoft.com", "outlook.live.com", "www.wikipedia.org", "zoom.us", "claude.ai",
                      "api.anthropic.com", "www.cloudflare.com"],
}
WATCH = [name for names in CATEGORIES.values() for name in names]
FAKE = {"::", "0.0.0.0", "::1"}
FOCUS_TOOL = os.environ.get("LENNOX_FOCUS_HOSTS_TOOL", "/usr/local/bin/lennox-focus-hosts")
FOCUS_MARK = "# >>> lennox focus"
SECUREDNS_CONF = os.environ.get("LENNOX_SECUREDNS_CONF", "/etc/systemd/resolved.conf.d/lennox-dns.conf")
RESOLV = os.environ.get("LENNOX_RESOLV_CONF", "/etc/resolv.conf")
CLOCK_SLACK = 300            # seconds: more than this off and secure sites start refusing
# NetworkManager says "ethernet" and "wifi" in newer versions, "802-3-ethernet" and "802-11-wireless" in older ones
LINK_TYPES = ("ethernet", "wifi", "802-3-ethernet", "802-11-wireless")
WIRED = ("ethernet", "802-3-ethernet")


# ---------------------------------------------------------------- DNS on the wire

def build_query(name, qid):
    header = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.rstrip(".").split("."))
    return header + labels + b"\0" + struct.pack(">HH", 1, 1)


def parse_response(data, qid):
    """{'rcode', 'answers'} for a DNS answer to query `qid`, else None."""
    if len(data) < 12:
        return None
    rid, flags, _qd, an = struct.unpack(">HHHH", data[:8])
    if rid != qid or not flags & 0x8000:
        return None
    return {"rcode": flags & 0xF, "answers": an}


def query_time(server, name, timeout=1.5, port=53):
    """Seconds this DNS server takes to answer (None: no good answer)."""
    qid = int.from_bytes(os.urandom(2), "big")
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            t0 = time.monotonic()
            s.sendto(build_query(name, qid), (server, port))
            data, _addr = s.recvfrom(2048)
            took = time.monotonic() - t0
    except OSError:
        return None
    r = parse_response(data, qid)
    return took if r and r["rcode"] == 0 and r["answers"] > 0 else None


def bench(candidates, domains=DOMAINS, port=53, timeout=1.5):
    """candidates: [(label, ip)] -> [{'label', 'ip', 'ms', 'fails'}] fastest first."""
    rows = []
    for label, ip in candidates:
        times = [query_time(ip, d, timeout, port) for d in domains]
        good = [t for t in times if t is not None]
        rows.append({"label": label, "ip": ip, "ms": statistics.median(good) * 1000 if good else None,
                     "fails": len(times) - len(good)})
    return sorted(rows, key=lambda r: (r["fails"] > len(domains) // 3, r["ms"] if r["ms"] is not None else 1e9))


def gateway():
    out = sh.out(["ip", "route", "show", "default"], 3).split()
    return out[out.index("via") + 1] if "via" in out else ""


def candidates():
    found = []
    gw = gateway()
    if gw and ":" not in gw:
        found.append(("your router", gw))
    for name, (v4, _v6) in PROVIDERS.items():
        found.append((name, v4[0]))
    return found


# ---------------------------------------------------------------- NetworkManager

def _split(line):
    return [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]


def connections(active_only=False):
    """[(name, device, type)] of wired and Wi-Fi connections."""
    args = ["nmcli", "-t", "-f", "NAME,DEVICE,TYPE", "connection", "show"] + (["--active"] if active_only else [])
    out = []
    for line in sh.out(args, 5).splitlines():
        parts = _split(line)
        if len(parts) >= 3 and parts[2] in LINK_TYPES:
            out.append((parts[0], parts[1], parts[2]))
    return out


def ipv6_on(name):
    """False when IPv6 is switched off on the connection: NetworkManager refuses IPv6 DNS servers there."""
    return sh.out(["nmcli", "-g", "ipv6.method", "connection", "show", name], 5) not in ("disabled", "ignore")


def set_dns(provider):
    """Fixed DNS servers for every wired and Wi-Fi connection (and now, without dropping the connection)."""
    v4, v6 = PROVIDERS[provider]
    done = []
    for name, _dev, _t in connections():
        args = ["nmcli", "connection", "modify", name, "ipv4.dns", " ".join(v4), "ipv4.ignore-auto-dns", "yes"]
        if ipv6_on(name):
            args += ["ipv6.dns", " ".join(v6), "ipv6.ignore-auto-dns", "yes"]
        code, _o, err = sh.run(args, 15)
        if code == 0:
            done.append(name)
        else:
            print(f"Couldn't change {name}: {err.strip()}", file=sys.stderr)
    for _name, dev, _t in connections(active_only=True):
        if dev:
            sh.run(["nmcli", "device", "reapply", dev], 15)
    return done


def reset_dns():
    done = []
    for name, dev, _t in connections():
        args = ["nmcli", "connection", "modify", name, "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"]
        if ipv6_on(name):
            args += ["ipv6.dns", "", "ipv6.ignore-auto-dns", "no"]
        code, _o, _e = sh.run(args, 15)
        if code == 0:
            done.append(name)
    for _name, dev, _t in connections(active_only=True):
        if dev:
            sh.run(["nmcli", "device", "reapply", dev], 15)
    return done


def find_mtu(works, high=1472, low=1200):
    """The biggest ping payload that gets through (works(size) -> bool), by halving. The connection's MTU is that + 28.
    None if even the smallest fails (then it isn't a size problem)."""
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


def default_device():
    out = sh.out(["ip", "route", "show", "default"], 3).split()
    return out[out.index("dev") + 1] if "dev" in out else ""


def mtu_now():
    """The packet size the default connection is set to now (1500 unless changed)."""
    raw = sh.read_text(f"/sys/class/net/{default_device()}/mtu") if default_device() else ""
    return int(raw) if raw.isdigit() else 1500


def ping_df(size, host="1.1.1.1"):
    return sh.run(["ping", "-c", "1", "-W", "2", "-M", "do", "-s", str(size), host], 6)[0] == 0


def set_mtu(mtu):
    """Sets the MTU on the active wired and Wi-Fi connections, and applies it now."""
    done = []
    for name, dev, kind in connections(active_only=True):
        prop = "802-3-ethernet.mtu" if kind in WIRED else "802-11-wireless.mtu"
        if sh.run(["nmcli", "connection", "modify", name, prop, str(mtu)], 15)[0] == 0:
            done.append(name)
            if dev:
                sh.run(["nmcli", "device", "reapply", dev], 15)
    return done


def global_ipv6(dev=""):
    """The global IPv6 addresses on a device (on every device when none is given)."""
    args = ["ip", "-6", "-o", "addr", "show"] + (["dev", dev] if dev else []) + ["scope", "global"]
    return [line for line in sh.out(args, 3).splitlines() if line.strip()]


def disable_ipv6(name):
    """Turns IPv6 off on a connection. IPv6 DNS servers and addresses must go in the same step (NetworkManager refuses
    'disabled' while they are set). Returns (worked, the error text)."""
    code, _o, err = sh.run(["nmcli", "connection", "modify", name, "ipv6.method", "disabled", "ipv6.dns", "",
                            "ipv6.ignore-auto-dns", "no", "ipv6.addresses", "", "ipv6.gateway", "", "ipv6.routes", ""], 15)
    if code != 0:
        return False, err.strip()
    # The address it already has stays until the connection restarts (a "reapply" doesn't remove it): restart it
    dev = next((d for n, d, _t in connections(active_only=True) if n == name), "")
    sh.run(["nmcli", "connection", "up", name], 30)
    if dev:
        for _ in range(8):                                                   # wait for the address to go
            if not global_ipv6(dev):
                return True, ""
            time.sleep(0.5)
        return False, "the change is saved, but the connection still has its IPv6 address: unplug the cable for a second and plug it back in"
    return True, ""


# ---------------------------------------------------------------- what is wrong

def focus_block_present(text):
    return FOCUS_MARK in text


def focus_active():
    try:
        with open(os.path.join(S.STATE_DIR, "focus.json"), encoding="utf-8") as f:
            return json.load(f).get("phase") == "focus"
    except (OSError, ValueError, AttributeError):
        return False


def remove_focus_block():
    """The stuck block comes out through the same root helper focus mode itself uses."""
    return sh.run(["pkexec", FOCUS_TOOL, "off"], 20)[0] == 0


def clock_skew(host="1.1.1.1", port=80, timeout=4):
    """Seconds this laptop's clock is off (positive: ahead), from a web server's Date header over plain HTTP, which
    works even while every secure site fails because of the clock. None: no answer."""
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("HEAD", "/", headers={"User-Agent": "Lennox"})
        date = conn.getresponse().getheader("Date")
        conn.close()
        return time.time() - email.utils.parsedate_to_datetime(date).timestamp()
    except (OSError, http.client.HTTPException, TypeError, ValueError):
        return None


def say_skew(seconds):
    """3 hours ahead, 2 days behind…"""
    n = abs(seconds)
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if n >= size:
            k = round(n / size)
            return f"{k} {unit}{'s' if k != 1 else ''} {'ahead' if seconds > 0 else 'behind'}"
    return f"{n:.0f} seconds {'ahead' if seconds > 0 else 'behind'}"


def resolv_broken(path=None):
    """/etc/resolv.conf points at systemd-resolved, but it isn't running: no name can be looked up at all."""
    target = os.path.realpath(path or RESOLV)
    return "/run/systemd/resolve/" in target and not os.path.exists(target)


def fix_clock():
    """Sets the clock from the web now and turns on automatic time (one password prompt)."""
    skew = clock_skew()
    cmd = "timedatectl set-ntp true"
    if skew is not None:
        cmd = f"date -s @{int(time.time() - skew)} >/dev/null && (hwclock --systohc --utc 2>/dev/null || true); " + cmd
    return sh.run(["pkexec", "sh", "-c", cmd], 120)[0] == 0


def fix_resolv():
    return sh.run(["pkexec", "sh", "-c", "systemctl enable --now systemd-resolved && systemctl restart NetworkManager"], 120)[0] == 0


def securedns_on():
    """Encrypted DNS for the whole laptop (lennox-securedns, run as root so it asks for the password once)."""
    code, out, err = sh.run(["pkexec", "env", "LENNOX_SECUREDNS_QUICK=1", sh.bin_path("lennox-securedns"), "on"], 240)
    lines = (out or err).strip().splitlines()
    return code == 0, lines[-1] if lines else ""                       # its verdict; `fix` checks every site after


def securedns_mode(path=None):
    """'yes' (strict), 'opportunistic', or None when encrypted DNS is off."""
    try:
        with open(path or SECUREDNS_CONF, encoding="utf-8") as f:
            for line in f:
                if line.startswith("DNSOverTLS="):
                    return line.split("=", 1)[1].strip() or None
    except OSError:
        return None
    return None


def dot_ok():
    """Encrypted DNS (port 853) gets out of this network."""
    return tcp_ok("1.1.1.1", 853) or tcp_ok("9.9.9.9", 853)


def securedns_repair():
    code, out, err = sh.run(["pkexec", sh.bin_path("lennox-securedns"), "repair"], 240)
    lines = (out or err).strip().splitlines()
    return code == 0, lines[-1] if lines else ""


def wait_online(seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if tcp_ok("1.1.1.1", timeout=2):
            return True
        time.sleep(1)
    return False


def tcp_ok(host, port=443, timeout=3):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
        return True
    except OSError:
        return False


def https_ok(url, timeout=6):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Lennox"})
        with urllib.request.urlopen(req, timeout=timeout):                    # noqa: S310  fixed https addresses
            return True
    except urllib.error.HTTPError:
        return True                                                           # the site answered: not blocked
    except (OSError, ValueError):
        return False


def system_dns_ms(domain="github.com"):
    t0 = time.monotonic()
    try:
        socket.getaddrinfo(domain, 443, socket.AF_INET)
    except OSError:
        return None
    return (time.monotonic() - t0) * 1000


def link_info():
    """Wired devices: [{'dev', 'up', 'speed', 'duplex'}]"""
    out = []
    base = "/sys/class/net"
    try:
        devs = sorted(os.listdir(base))
    except OSError:
        return out
    for dev in devs:
        if not (dev.startswith(("en", "eth")) and os.path.isdir(os.path.join(base, dev, "device"))):
            continue
        speed = sh.read_text(os.path.join(base, dev, "speed"))
        out.append({"dev": dev, "up": sh.read_text(os.path.join(base, dev, "operstate")) == "up",
                    "speed": int(speed) if speed.lstrip("-").isdigit() else None, "duplex": sh.read_text(os.path.join(base, dev, "duplex"))})
    return out


def fake_answer(addrs):
    """True when a lookup only gave fake addresses (::, 0.0.0.0, 127.x): the DNS blocked the name."""
    return bool(addrs) and all(a in FAKE or a.startswith("127.") for a in addrs)


def dns_blocked(names=None, resolve=None):
    """Names the DNS answers with a fake address."""
    def lookup(name):
        try:
            return {info[4][0] for info in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)}
        except (OSError, UnicodeError):
            return set()
    resolve = resolve or lookup
    return [n for n in (names or WATCH) if fake_answer(resolve(n))]


def probe(name, timeout=4.0, resolve=None, connect=None):
    """One site: "ok", "dns-fake" (the DNS answered a fake address), "dns-none" (no address at all),
    "intercepted" (something answered with the wrong certificate) or "unreachable" (no secure connection)."""
    import ssl

    def lookup(n):
        try:
            return {info[4][0] for info in socket.getaddrinfo(n, 443, proto=socket.IPPROTO_TCP)}
        except (OSError, UnicodeError):
            return set()

    def tls(n):
        ctx = ssl.create_default_context()
        try:
            with socket.create_connection((n, 443), timeout=timeout) as raw:
                with ctx.wrap_socket(raw, server_hostname=n):
                    return "ok"
        except ssl.SSLCertVerificationError:
            return "intercepted"
        except (OSError, ssl.SSLError):
            return "unreachable"

    addrs = (resolve or lookup)(name)
    if not addrs:
        return "dns-none"
    if fake_answer(addrs):
        return "dns-fake"
    return (connect or tls)(name)


def probe_all(names, workers=24, **kw):
    """{name: state} for every name, many at once (a few seconds for a hundred)."""
    from concurrent.futures import ThreadPoolExecutor
    names = list(dict.fromkeys(names))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip(names, pool.map(lambda n: probe(n, **kw), names)))


def _hosts_from_urls(urls):
    import ipaddress
    from urllib.parse import urlsplit
    out = []
    for url in urls:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if not host or "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".ts.net")) or host == "localhost":
            continue
        try:
            ipaddress.ip_address(host)
            continue                                   # a bare address (your router, your Pi): not a site
        except ValueError:
            pass
        if host not in out:
            out.append(host)
    return out


def browser_sites(limit=40, home=None):
    """The sites you visit most, from Zen, Firefox and the Lennox Browser (read from copies; nothing is changed)."""
    import glob
    import shutil
    import sqlite3
    import tempfile
    home = home or os.path.expanduser("~")
    queries = []
    for pattern in (".zen/*/places.sqlite", ".mozilla/firefox/*/places.sqlite",
                    ".var/app/app.zen_browser.zen/.zen/*/places.sqlite"):
        for path in glob.glob(os.path.join(home, pattern)):
            queries.append((path, "SELECT url FROM moz_places WHERE visit_count > 0 ORDER BY frecency DESC LIMIT 400"))
    lennox = os.path.join(home, ".local", "share", "lennox", "browser", "browser.sqlite")
    if os.path.exists(lennox):
        queries.append((lennox, "SELECT url FROM history ORDER BY visits DESC LIMIT 400"))
    urls = []
    for path, sql in queries:
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "db.sqlite")
            try:
                shutil.copyfile(path, copy)
                if os.path.exists(path + "-wal"):
                    shutil.copyfile(path + "-wal", copy + "-wal")
                with sqlite3.connect(copy) as db:
                    urls += [row[0] for row in db.execute(sql)]
            except (OSError, sqlite3.Error):
                continue
    return _hosts_from_urls(urls)[:limit]


def snapshot():
    try:
        with open(HOSTS, encoding="utf-8") as f:
            hosts = f.read()
    except OSError:
        hosts = ""
    v6_addr = bool(global_ipv6(default_device()))                           # the connection in use, not every device
    mine = [n for n in browser_sites() if n not in WATCH]
    states = probe_all(WATCH + mine)
    s = {
        "probe": states, "mine": mine,
        "dns_blocked": [n for n, st in states.items() if st == "dns-fake"],
        "hosts_blocked": focus_block_present(hosts), "focus_active": focus_active(),
        "system_dns_ms": system_dns_ms(), "public_dns_ok": query_time("1.1.1.1", "google.com") is not None,
        "ip_ok": tcp_ok("1.1.1.1"), "sites": {u: https_ok(u) for u in SITES},
        "ipv6_addr": v6_addr, "ipv6_ok": tcp_ok("2606:4700:4700::1111") if v6_addr else None,
        "mtu_now": mtu_now(), "mtu_ok": ping_df(mtu_now() - 28), "mtu_best": None,
        "links": link_info(), "proxy": [k for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") if os.environ.get(k)],
        "firewalls": [u for u in ("ufw", "firewalld", "nftables", "iptables") if sh.out(["systemctl", "is-active", u], 3) == "active"],
        "clock_skew": clock_skew(), "resolv_broken": resolv_broken(), "securedns": os.path.exists(SECUREDNS_CONF),
        "securedns_mode": securedns_mode(),
    }
    if s["securedns"] and s["system_dns_ms"] is None:
        s["dot_ok"] = dot_ok()
    return s


def diagnose(s):
    """[(problem, what it means / what to do, fixable by `lennox-net fix`?)] from a snapshot."""
    out = []
    if s["hosts_blocked"] and not s["focus_active"]:
        out.append(("Sites are blocked on this laptop by Lennox's focus mode (a list in /etc/hosts that was never taken out)",
                    "Nothing to do with your network: lennox-net fix removes it", True))
    elif s["hosts_blocked"]:
        out.append(("A focus session is running, so its sites are blocked on purpose", "Stop it: lennox-focus stop", False))
    skew = s.get("clock_skew")
    if skew is not None and abs(skew) > CLOCK_SLACK:
        out.append((f"The clock is wrong: {say_skew(skew)}",
                    "Secure sites refuse a wrong clock, so almost everything looks blocked. lennox-net fix sets it", True))
    if s.get("resolv_broken"):
        out.append(("Name lookups go to a service that isn't running (systemd-resolved), so no name can be found",
                    "lennox-net fix starts it", True))
    if not s["ip_ok"]:
        out.append(("No connection to the internet at all (even by number)", "Check the cable and the router; run: nmcli device status", False))
    else:
        dns_dead = s["system_dns_ms"] is None and s["public_dns_ok"]
        if dns_dead and s.get("securedns"):
            if s.get("dot_ok") is False:
                out.append(("Encrypted DNS is on, but this network blocks it (port 853), so no name can be looked up",
                            "lennox-net fix makes it encrypted where possible and plain otherwise, so names work again", True))
            else:
                out.append(("Encrypted DNS is on, but no name can be looked up",
                            "lennox-net fix restarts it, and goes back to the network's own DNS if that doesn't help", True))
        elif dns_dead:
            out.append(("This laptop can't look up names with the DNS it was given, but a public DNS works",
                        "Switch to a public DNS: lennox-net fix", True))
        elif s["system_dns_ms"] is not None and s["system_dns_ms"] > 150:
            out.append((f"Looking up a name takes {s['system_dns_ms']:.0f} ms (slow)", "A faster DNS: lennox-net fix", True))
        if s.get("dns_blocked"):
            out.append((f"The DNS answers a fake address (:: or 0.0.0.0) for: {', '.join(s['dns_blocked'])}",
                        "Something on the network (router, Pi-hole, provider) filters names. "
                        + ("Encrypted DNS is on, so the filter sits somewhere it can't go around" if s.get("securedns") else
                           "Encrypted DNS goes around it: lennox-net fix turns it on"), not s.get("securedns")))
        probe_states = s.get("probe", {})
        clock_bad = skew is not None and abs(skew) > CLOCK_SLACK       # then every secure site fails: the clock line says why
        intercepted = [n for n, st in probe_states.items() if st == "intercepted" and not clock_bad]
        unreachable = [n for n, st in probe_states.items() if st == "unreachable" and not clock_bad]
        nameless = [n for n, st in probe_states.items() if st == "dns-none"]
        if intercepted:
            out.append((f"Something answers with the wrong certificate for: {', '.join(intercepted)}",
                        "Traffic to these is intercepted (a filter or a captive portal). Check the router's filters; "
                        "encrypted DNS alone can't go around this", False))
        if unreachable:
            out.append((f"No secure connection to: {', '.join(unreachable)}",
                        "The name looks up fine but the site doesn't answer. If it's only one or two, the site may be down; "
                        "if many, the router or the provider blocks them by address. A DNS change can't go around that; "
                        "a VPN can, for example Cloudflare's free WARP (yay -S cloudflare-warp-bin, then warp-cli connect)", False))
        if nameless and len(nameless) < len(probe_states):
            out.append((f"No address at all for: {', '.join(nameless)}",
                        "The DNS says these don't exist. " + ("Encrypted DNS is on already" if s.get("securedns") else
                                                               "Encrypted DNS usually fixes it: lennox-net fix turns it on"),
                        not s.get("securedns")))
        failed = [u for u, ok in s["sites"].items() if not ok]
        if failed and len(failed) < len(s["sites"]):
            out.append((f"Some sites don't open: {', '.join(u.split('//')[1] for u in failed)}",
                        "Often IPv6 or a packet-size problem on this cable: see below", False))
        elif failed and not dns_dead:                                    # no names: the line above says why
            out.append(("No site opens, although the connection works", "Probably the DNS or a proxy: lennox-net fix", True))
        if s["ipv6_addr"] and s["ipv6_ok"] is False:
            out.append(("IPv6 is set up but doesn't work (sites try it first, wait, then fall back: slow or 'blocked')",
                        "Turn IPv6 off for this connection: lennox-net fix", True))
        if not s["mtu_ok"]:
            best = s.get("mtu_best")
            out.append(("Big packets don't get through: this connection can only carry smaller ones than normal"
                        + (f" (the biggest that works: {best})" if best else ""),
                        "Some sites hang halfway or load only partly. " + ("lennox-net fix sets that size on this laptop" if best
                                                                           else "Set the router's MTU to 1500, or check the cable"), bool(best)))
    for link in s["links"]:
        if link["up"] and link["speed"] is not None and 0 < link["speed"] < 1000:
            out.append((f"The cable runs at only {link['speed']} Mb/s on {link['dev']}", "A damaged cable or a worn port: try another cable", False))
        if link["up"] and link["duplex"] == "half":
            out.append((f"The cable is in half duplex on {link['dev']}", "That causes drops and slowness: try another cable or port", False))
    if s["proxy"]:
        out.append((f"A proxy is set in the environment ({', '.join(s['proxy'])})", "Programs started from here go through it: unset it", False))
    if s["firewalls"]:
        out.append((f"A firewall is running here: {', '.join(s['firewalls'])}", "Lennox doesn't change it. See its rules: sudo ufw status, or sudo nft list ruleset", False))
    return out


STATE_WORDS = {"dns-fake": "blocked by DNS", "dns-none": "no address", "intercepted": "intercepted",
               "unreachable": "no connection"}


def site_lines(s):
    """One line per group: "Streaming 9/9 ok" or which ones fail and how."""
    states = s.get("probe")
    if not states:
        return ["  sites: " + ", ".join(f"{u.split('//')[1]} {'ok' if ok else 'BLOCKED'}" for u, ok in s["sites"].items())]
    groups = dict(CATEGORIES)
    if s.get("mine"):
        groups["Your sites"] = s["mine"]
    total = sum(1 for st in states.values() if st == "ok")
    lines = ["", f"Sites ({total} of {len(states)} work):"]
    for group, names in groups.items():
        names = [n for n in names if n in states]
        bad = [f"{n} ({STATE_WORDS.get(states[n], states[n])})" for n in names if states[n] != "ok"]
        lines.append(f"  {group:<20} {len(names) - len(bad)}/{len(names)} ok" + (": " + ", ".join(bad) if bad else ""))
    return lines


def report(s):
    found = diagnose(s)
    lines = ["Connection:"]
    for link in s["links"]:
        lines.append(f"  {link['dev']}: {'connected' if link['up'] else 'no cable'}" + (f", {link['speed']} Mb/s {link['duplex']}" if link["up"] and link["speed"] else ""))
    lines.append(f"  internet: {'yes' if s['ip_ok'] else 'NO'}  ·  looking up a name: " + (f"{s['system_dns_ms']:.0f} ms" if s["system_dns_ms"] is not None else "fails")
                 + "  ·  IPv6: " + ("works" if s["ipv6_ok"] else "broken" if s["ipv6_ok"] is False else "none"))
    lines += site_lines(s)
    lines += ["", "What I found:"]
    lines += [f"  - {p}\n      -> {w}" for p, w, _f in found] or ["  - Nothing is wrong that I can see"]
    if any(f for _p, _w, f in found):
        lines += ["", "Fix it: lennox-net fix --yes"]
    return "\n".join(lines)


def plan_fix(s):
    """The steps `fix` would do, from a snapshot: [(key, text)]."""
    steps = []
    if s["hosts_blocked"] and not s["focus_active"]:
        steps.append(("hosts", "Take focus mode's leftover site block out of /etc/hosts"))
    skew = s.get("clock_skew")
    if skew is not None and abs(skew) > CLOCK_SLACK:
        steps.append(("clock", f"Set the clock (it is {say_skew(skew)}) and keep it right automatically"))
    if s.get("resolv_broken"):
        steps.append(("resolv", "Start the name lookup service (systemd-resolved) that /etc/resolv.conf points at"))
    dns_dead = s["system_dns_ms"] is None and s["public_dns_ok"]
    if s.get("securedns"):
        # The connections' DNS is ignored while encrypted DNS is on (NetworkManager hands DNS to it), so
        # changing it does nothing: repair encrypted DNS itself
        if dns_dead:
            steps.append(("securedns-repair", "Encrypted DNS can't get through this network (port 853 is blocked): "
                                              "encrypted where possible, plain otherwise" if s.get("dot_ok") is False else
                          "Restart encrypted DNS, or go back to the network's own DNS if that doesn't help"))
    elif dns_dead or (s["system_dns_ms"] or 0) > 150 or any(not ok for ok in s["sites"].values()):
        steps.append(("dns", "Use the fastest DNS for every wired and Wi-Fi connection"))
    states = s.get("probe") or {}
    filtered = [n for n, st in states.items() if st == "dns-fake"] or s.get("dns_blocked") or []
    nameless = [n for n, st in states.items() if st == "dns-none"]
    if not s.get("securedns") and (filtered or (nameless and len(nameless) < len(states))):
        steps.append(("securedns", f"Encrypted DNS for the whole laptop: the network filters names ({len(filtered) + len(nameless)} blocked)"))
    if s["ipv6_addr"] and s["ipv6_ok"] is False:
        steps.append(("ipv6", "Turn IPv6 off on the connections (it is set up but doesn't work)"))
    if not s["mtu_ok"] and s.get("mtu_best") and s["mtu_best"] < s.get("mtu_now", 1500):
        steps.append(("mtu", f"Use the packet size that works on this connection (MTU {s['mtu_best']}) so nothing hangs halfway"))
    return steps


def apply_dns_choice(choice):
    """choice: auto | fastest | a provider name."""
    if choice == "auto":
        return reset_dns(), "automatic (what the network hands out)"
    if choice == "fastest":
        ranked = [r for r in bench(candidates()) if r["label"] in PROVIDERS]       # a router's DNS can't be set on other networks
        choice = ranked[0]["label"] if ranked else "cloudflare"
    return set_dns(choice), choice


def main(argv):
    mode = argv[1] if len(argv) > 1 else "check"
    if mode == "sites":
        names = argv[2:] or WATCH + [n for n in browser_sites() if n not in WATCH]
        states = probe_all(names)
        for name in names:
            state = states[name]
            print(f"  {'ok  ' if state == 'ok' else 'FAIL'}  {name}" + ("" if state == "ok" else f"  ({STATE_WORDS.get(state, state)})"))
        bad = sum(1 for st in states.values() if st != "ok")
        print(f"\n{len(states) - bad} of {len(states)} work." + (" Blocked by DNS? Try: lennox-securedns on" if
              any(st in ("dns-fake", "dns-none") for st in states.values()) else ""))
        return 1 if bad else 0
    if mode == "check":
        s = snapshot()
        if not s["mtu_ok"]:
            s["mtu_best"] = find_mtu(ping_df, high=s["mtu_now"] - 29)
        print(report(s))
    elif mode == "fix":
        s = snapshot()
        if not s["mtu_ok"]:
            print("Measuring the packet size that works…")
            s["mtu_best"] = find_mtu(ping_df, high=s["mtu_now"] - 29)
        steps = plan_fix(s)
        if not steps:
            print("Nothing to fix.")
            return 0
        print("\n".join(f"  - {t}" for _k, t in steps))
        if "--yes" not in argv:
            print("\nNothing was changed. To do it: lennox-net fix --yes")
            return 0
        for key, _t in steps:
            if key == "hosts":
                print("Block removed." if remove_focus_block() else "Couldn't remove the block (needs your approval: run again).")
            elif key == "clock":
                print("Clock set; it stays right by itself now." if fix_clock() else "Couldn't set the clock (needs your approval: run again).")
            elif key == "resolv":
                print("Name lookups work again." if fix_resolv() else "Couldn't start systemd-resolved (needs your approval: run again).")
                wait_online()
            elif key == "securedns-repair":
                print("Repairing encrypted DNS (asks for your password once)…", flush=True)
                worked, said = securedns_repair()
                print(said if said else ("Names work again." if worked else "Couldn't repair it (needs your approval: run again)."))
                wait_online()
            elif key == "securedns":
                print("Turning on encrypted DNS (asks for your password once)…", flush=True)
                worked, said = securedns_on()
                print(said if said else ("Encrypted DNS is on." if worked else "Couldn't turn on encrypted DNS (needs your approval: run again)."))
                wait_online()
            elif key == "dns":
                done, name = apply_dns_choice("fastest")
                print(f"DNS: {name} on {len(done)} connection(s).")
                S.set_value("network.dns", "fastest")
            elif key == "ipv6":
                active = connections(active_only=True)
                names = []
                for n, _d, _t in active:
                    worked, err = disable_ipv6(n)
                    if worked:
                        names.append(n)
                    else:
                        print(f"Couldn't turn IPv6 off on {n}: {err}")
                if names:
                    print("IPv6 off on: " + ", ".join(names))
                elif not active:
                    print("No active connection to change (is the cable connected?)")
            elif key == "mtu":
                names = set_mtu(s["mtu_best"])
                print(f"Packet size {s['mtu_best']} on: " + ", ".join(names) if names else "No active connection to change")
        wait_online()
        print("\nChecking again…", flush=True)
        after = snapshot()
        print("\n".join(site_lines(after)))
        left = diagnose(after)
        print("\nStill left:\n" + "\n".join(f"  - {p}\n      -> {w}" for p, w, _f in left) if left else "\nEverything works now.")
    elif mode == "dns":
        sub = argv[2] if len(argv) > 2 else "status"
        if sub == "bench":
            for r in bench(candidates()):
                print(f"  {r['label']:12} {r['ip']:16} " + (f"{r['ms']:5.1f} ms" if r["ms"] is not None else "no answer") + f"  ({r['fails']} failed)")
        elif sub in ("set", "apply", "reset"):
            choice = "auto" if sub == "reset" else (argv[3] if sub == "set" and len(argv) > 3 else S.load()["network"]["dns"])
            if sub == "set" and choice not in (*PROVIDERS, "fastest", "auto"):
                print("usage: lennox-net dns set cloudflare|google|quad9|fastest", file=sys.stderr)
                return 2
            done, name = apply_dns_choice(choice)
            print(f"DNS: {name} on {len(done)} connection(s).")
            if sub == "set":
                S.set_value("network.dns", choice)
        else:
            print(sh.out(["resolvectl", "status"], 5) or sh.out(["cat", "/etc/resolv.conf"], 3))
    else:
        print("usage: lennox-net check | fix [--yes] | dns bench|set NAME|apply|reset|status", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
