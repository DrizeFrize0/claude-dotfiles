# Fortnite on Lennox

Fortnite runs on Linux since 2 December 2026 (beta). It runs through Proton, and Epic's new anti-cheat,
Easy Anti-Cheat Linux v2, lets it play online. The anti-cheat only says yes when the whole boot is
locked down:

| Requirement | What it means |
| --- | --- |
| Secure Boot | on, with a key Epic recognises |
| TPM 2.0 | the security chip (Intel PTT on your HP) |
| Signed kernel and modules | only signed drivers load (the normal NVIDIA DKMS driver can't) |
| Measured boot | the boot is recorded in the TPM |
| IOMMU | VT-d on, no passthrough |
| Kernel lockdown | integrity mode |
| kexec | switched off |
| BPF security module | on |

Plain Arch kernels aren't signed by a key Epic knows. CachyOS, an Arch-based distro Epic tested, ships a
signed "EAC kernel" with signed NVIDIA drivers, plus a tool (`eac-setup`) that makes a separate boot
entry for it. Lennox uses exactly that. Your normal Lennox boot doesn't change. When you want to play,
Lennox restarts into the Fortnite boot. Microsoft's keys stay enrolled even without Windows: the laptop's own
firmware parts (like the graphics chip's start-up code) are signed with them, and without them the screen can
stay black at boot.

## Before you start

- **Plug in the charger.**
- `lennox-fortnite check` shows where you are at any time.

## Set it up

Run `lennox-fortnite setup`. Each run does the next step and tells you what comes after. Run it again
after every restart.

1. **CachyOS repositories.** A restore point is taken, then CachyOS's own script adds their repositories.
2. **EAC tools.** Installs `cachyos-settings` (which has `eac-setup`) and updates the system.
3. **Clear the Secure Boot keys (BIOS).** Run `systemctl reboot --firmware-setup`, or press F10 at the HP
   logo. On a Victus, Omen or Pavilion open System Configuration > Boot Options (on an EliteBook or ProBook:
   Advanced or Security > Secure Boot Configuration). Keep Secure Boot *Disabled* and choose
   *Clear All Secure Boot Keys*. Save with F10. **On the restart HP shows a 4-digit code: type it and press
   Enter**, or HP cancels the change. Check with `sudo sbctl status`: it should say *Setup Mode: Enabled*.
4. **eac-setup.** It enrolls your key, Microsoft's keys and the CachyOS EAC key. It also installs the
   signed kernel and NVIDIA driver, signs your normal kernel and makes the Fortnite boot entry.
5. **Secure Boot on (BIOS).** Back in the same menu, set Secure Boot to *Enabled* (and type the 4-digit
   code on the restart). Never choose *Load HP Factory Default Keys* or *Restore factory keys*: that removes
   the CachyOS key.
6. **The launcher.** Lennox downloads Epic's Linux launcher (Launcher Preview, AppImage) into ~/Applications.

## Play

Run `lennox-fortnite play`, use the Play Fortnite button in Settings > Game Center, or search "Fortnite"
with SUPER + /. From the normal boot it restarts into the Fortnite boot. Inside it, it opens the launcher
and turns on game mode. The first time, the launcher installs the anti-cheat service and asks for your
password.

Inside the Fortnite boot, `sudo eac-status` must end with "All checks passed". If it doesn't, Fortnite says
the system isn't supported (Epic says you are not banned for that, you just get an error).

## Good to know

- **Fortnite boot only.** Don't start the EAC kernel from the GRUB menu. Always use `lennox-fortnite play`,
  which runs `sudo eac-setup boot`, or pick *CachyOS EAC* in the F9 boot menu.
- **No DKMS drivers there.** The normal NVIDIA DKMS driver can't load in the Fortnite boot. It uses the
  signed `linux-cachyos-eac-nvidia-open` driver instead.
- **Bad-RAM block.** The Fortnite entry copies your kernel line, including the `memmap=` block.
  `lennox-fortnite check` warns if it's missing.
- **Tournaments.** They aren't supported on Linux yet (Epic).
- **No setup at all.** `lennox-fortnite cloud` opens GeForce NOW or Xbox Cloud Gaming, which work in the
  browser today.

## It freezes after a few seconds

Run `lennox-heat last` right after (before you restart). If the temperatures were fine and it shows a stall, the
graphics driver hung. Confirm with `journalctl -k -b 0 | grep -i xid`: **Xid 109 (CTX SWITCH TIMEOUT)** names it.
Things to try, one at a time:

1. `grep -o 'memmap=[^ ]*' /proc/cmdline`: with a bad-RAM block set in your normal boot it must show here too, or
   the graphics card can be handed the bad memory. If it's missing, run `sudo eac-setup` again from the normal boot.
2. Lock the graphics clock range so the card stops changing power state in the middle of a match, before you start
   the game: `sudo nvidia-smi -lgc 1200,1785` (back to normal with `sudo nvidia-smi -rgc`, or restart).
3. Fortnite: Performance rendering mode (DirectX 11), low settings, frame limit 60.

## Undo

Run `lennox-fortnite undo` for the steps: remove the EAC packages, then remove the CachyOS repositories
with their script's `--remove`. You can also boot the "Before Fortnite setup" restore point.

Sources: Epic's EAC Linux v2 announcement (December 2026) and the CachyOS wiki pages "Easy Anti-Cheat
(Linux v2)" and "Secure Boot Setup".
