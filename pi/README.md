# Pi doctor

One script that finds everything that makes sites, Discord or Minecraft look blocked on a Raspberry Pi
(or any Debian server), fixes what it safely can, and checks again.

On the Pi:

```
u=raw_githubusercontent_com; curl -fsSL "https://${u//_/.}/DrizeFrize0/claude-dotfiles/refs/heads/claude/lennox-arch-dotfiles-izl6m6/pi/pi-doctor.py" -o pi-doctor.py
sudo python3 pi-doctor.py
```

(The address is spelled with underscores so a chat app can't turn it into a link while you copy it.)

- `sudo python3 pi-doctor.py --check` only looks and changes nothing.
- `sudo python3 pi-doctor.py --yes` fixes without asking.
- Every run is saved to `~/pi-doctor-last.txt`.

What it checks:

- The power supply (under-voltage) and the temperature.
- Disk space and memory.
- The clock, and whether it stays in sync.
- The network: two networks at once, packet loss, Wi-Fi power saving, IPv6 and packet size.
- Your DNS chain: dnsmasq, the DNS-over-HTTPS proxy behind it, how the proxy is started, whether it keeps up with many lookups at once, and whether it asks a filtering DNS.
- Whether the network answers or filters normal DNS.
- Docker containers' DNS.
- Firewalls and a Tailscale exit node.
- About 50 sites: Minecraft logins and downloads, Discord, server downloads and everyday sites.
- Network errors in the last 24 hours of your Minecraft, Discord and bot services and containers.

What it can fix (it asks first):

- Sets the clock.
- Turns off Wi-Fi power saving and broken IPv6.
- Sets a packet size that fits the connection.
- Restarts a DNS that doesn't answer.
- Makes the DNS proxy a service that restarts by itself.
- Switches the proxy away from a filtering DNS.
- Adds a backup DNS when the proxy misses.
- Points Docker containers at your own DNS.

Every file it changes is copied first, with the ending `.pi-doctor.bak`.
