"""Fortnite on Lennox: Epic's anti-cheat (Easy Anti-Cheat Linux v2, beta since December 2026) checked, set up
and played from one command.

    python3 -m lennox.fortnite check [--json]   every requirement, in plain words, with the next step
    python3 -m lennox.fortnite setup            do the next setup step (run it again after each restart)
    python3 -m lennox.fortnite play             in the Fortnite boot: open the launcher; otherwise restart into it
    python3 -m lennox.fortnite launcher         download / update Epic's Linux launcher (AppImage)
    python3 -m lennox.fortnite cloud            play in the browser instead (GeForce NOW / Xbox Cloud Gaming)
    python3 -m lennox.fortnite undo             how to take it all out again

How it works. Epic only lets Fortnite online when the whole boot chain is locked down: Secure Boot with a key
it recognises, a TPM 2.0 chip, a signed kernel that only loads signed modules, kernel lockdown, the BPF
security module, kexec off and the IOMMU on. Plain Arch kernels are not signed by a key Epic knows, but
CachyOS (an Arch-based distro Epic tested) ships a signed "EAC kernel" with signed NVIDIA modules, and its
eac-setup tool builds a separate boot entry for it. Lennox borrows exactly that: your normal Lennox boot
stays as it is, and you restart into the Fortnite entry when you want to play. Microsoft's keys stay
enrolled even without Windows: the laptop's own firmware parts (the graphics chip's start-up code) are signed
with them, and removing them can leave the screen black at boot.

Before you start, a restore point is taken.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from . import sh

ROOT = os.environ.get("LENNOX_FN_ROOT", "")             # tests point this at a fake system
EFI_GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
APPS = os.path.join(os.path.expanduser("~"), "Applications")
LAUNCHER_URL = ("https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/installer/download/"
                "EpicGamesLauncher-x86_64.AppImage")
CACHYOS_REPO_URL = "https://mirror.cachyos.org/cachyos-repo.tar.xz"
EAC_KERNEL = "linux-cachyos-eac"
CLOUD = [("GeForce NOW", "https://play.geforcenow.com"), ("Xbox Cloud Gaming", "https://www.xbox.com/play")]
NVIDIA_EAC = "linux-cachyos-eac-nvidia-open"     # Turing and newer (the GTX 1650 is Turing)


def p(path):
    return ROOT + path


def read(path, default=""):
    return sh.read_text(p(path), default)


def efi_flag(name):
    """True / False for a one-byte UEFI variable (SecureBoot, SetupMode), None when it can't be read."""
    try:
        with open(p(f"/sys/firmware/efi/efivars/{name}-{EFI_GUID}"), "rb") as f:
            data = f.read()
    except OSError:
        return None
    return bool(data[4]) if len(data) >= 5 else None


def cmdline():
    return read("/proc/cmdline")


def kernel_release():
    return read("/proc/sys/kernel/osrelease") or os.uname().release


def has_nvidia():
    for dev in glob.glob(p("/sys/bus/pci/devices/*")):
        if sh.read_text(os.path.join(dev, "vendor")) == "0x10de" and sh.read_text(os.path.join(dev, "class")).startswith("0x03"):
            return True
    return False


def installed(pkg, run=sh.run):
    return run(["pacman", "-Q", pkg], 5)[0] == 0


def find_launcher():
    """The Epic launcher: our AppImage, or one installed some other way. None if missing."""
    for path in sorted(glob.glob(os.path.join(APPS, "EpicGamesLauncher*.AppImage")), reverse=True):
        if os.access(path, os.X_OK):
            return path
    for name in ("epic-games-launcher", "EpicGamesLauncher"):
        found = shutil.which(name)
        if found:
            return found
    return None


def check(name, title, ok, now, fix=""):
    return {"key": name, "title": title, "ok": ok, "now": now, "fix": fix}


def checks(run=sh.run):
    """Every requirement, grouped by when it can be met: the machine, the setup, the Fortnite boot, the game."""
    out = []
    uefi = os.path.isdir(p("/sys/firmware/efi"))
    out.append(check("uefi", "UEFI boot", uefi, "yes" if uefi else "legacy BIOS boot",
                     "Reinstall in UEFI mode (Secure Boot needs it)"))
    tpm = os.path.exists(p("/dev/tpmrm0")) or read("/sys/class/tpm/tpm0/tpm_version_major") == "2"
    out.append(check("tpm", "TPM 2.0 security chip", tpm, "found" if tpm else "not found",
                     "In the BIOS (F10): Security > turn on the TPM / Intel PTT"))
    iommu = bool(glob.glob(p("/sys/class/iommu/*")))
    out.append(check("iommu", "IOMMU (VT-d)", iommu, "on" if iommu else "off",
                     "In the BIOS: turn on Virtualization Technology / VT-d. The Fortnite entry adds intel_iommu=on"))
    secure = efi_flag("SecureBoot")
    setup_mode = efi_flag("SetupMode")
    out.append(check("secureboot", "Secure Boot", bool(secure),
                     "on" if secure else ("off, keys cleared (Setup Mode): ready for keys" if setup_mode else "off"),
                     "lennox-fortnite setup walks you through it"))
    tool = shutil.which("eac-setup") is not None
    out.append(check("eac-setup", "CachyOS EAC tools (eac-setup)", tool, "installed" if tool else "missing",
                     "lennox-fortnite setup adds them"))
    kernel = installed(EAC_KERNEL, run)
    out.append(check("eac-kernel", "Signed Fortnite kernel (linux-cachyos-eac)", kernel,
                     "installed" if kernel else "missing", "lennox-fortnite setup (it runs eac-setup)"))
    if has_nvidia():
        nv = installed(NVIDIA_EAC, run)
        out.append(check("nvidia", "Signed NVIDIA driver for it", nv, "installed" if nv else "missing",
                         "eac-setup installs it with the kernel (DKMS drivers cannot load there)"))
    booted = "cachyos-eac" in kernel_release()
    out.append(check("booted", "Running the Fortnite boot entry", booted, "yes" if booted else "no: normal Lennox boot",
                     "lennox-fortnite play restarts into it"))
    if booted:                                    # these only count inside the Fortnite boot
        line = cmdline()
        lockdown = re.search(r"\[(integrity|confidentiality)\]", read("/sys/kernel/security/lockdown"))
        out.append(check("lockdown", "Kernel lockdown (integrity)", bool(lockdown),
                         read("/sys/kernel/security/lockdown") or "unknown", "Boot the entry through lennox-fortnite play"))
        bpf = "bpf" in read("/sys/kernel/security/lsm").split(",")
        out.append(check("bpf", "BPF security module", bpf, read("/sys/kernel/security/lsm") or "unknown",
                         "The entry's lsm= list must include bpf"))
        kexec = read("/proc/sys/kernel/kexec_load_disabled") == "1"
        out.append(check("kexec", "kexec switched off", kexec, "off" if kexec else "allowed",
                         "The entry adds sysctl.kernel.kexec_load_disabled=1"))
        sig = read("/sys/module/module/parameters/sig_enforce") == "Y" or "module.sig_enforce=1" in line
        out.append(check("signed-modules", "Only signed modules", sig, "enforced" if sig else "not enforced",
                         "The entry adds module.sig_enforce=1"))
        passthrough = re.search(r"\biommu(\.passthrough=1|=pt)\b", line)
        out.append(check("iommu-mode", "IOMMU translation (no passthrough)", not passthrough,
                         "passthrough" if passthrough else "translated", "Remove iommu=pt from the kernel line"))
        if "memmap=" in read("/etc/default/grub") and "memmap=" not in line:     # the bad-RAM block (see lennox-disk)
            out.append(check("memmap", "Bad-RAM block kept", False, "missing in this entry",
                             "Run sudo eac-setup again from the normal boot: it copies your kernel line"))
    launcher = find_launcher()
    out.append(check("launcher", "Epic Games Launcher (Linux)", bool(launcher), launcher or "missing",
                     "lennox-fortnite launcher"))
    return out


def verdict(items):
    """('ready' | 'restart' | 'setup' | 'blocked', one line to show)."""
    by = {c["key"]: c for c in items}
    if not by["uefi"]["ok"]:
        return "blocked", "This laptop boots in legacy mode. Fortnite needs UEFI + Secure Boot."
    if not by["tpm"]["ok"]:
        return "blocked", "No TPM 2.0 found. Turn on Intel PTT in the BIOS (F10 > Security), then check again."
    if all(c["ok"] for c in items):
        return "ready", "Ready to play Fortnite."
    if by["booted"]["ok"]:
        bad = [c["title"] for c in items if not c["ok"]]
        return "setup", "In the Fortnite boot, but not ready yet: " + ", ".join(bad)
    setup_done = by["secureboot"]["ok"] and by["eac-setup"]["ok"] and by["eac-kernel"]["ok"] and \
        by.get("nvidia", {"ok": True})["ok"]
    if setup_done:
        if not by["launcher"]["ok"]:
            return "setup", "Almost: get the launcher (lennox-fortnite launcher), then lennox-fortnite play."
        return "restart", "Set up. Play with lennox-fortnite play (it restarts into the Fortnite boot)."
    return "setup", "Not set up yet: lennox-fortnite setup does it step by step."


# ------------------------------------------------------------------ setup, one step at a time

def next_step(items, repo_added, setup_mode):
    """What `setup` should do now (pure, for tests)."""
    by = {c["key"]: c for c in items}
    if not by["uefi"]["ok"] or not by["tpm"]["ok"]:
        return "blocked"
    if not repo_added:
        return "repo"
    if not by["eac-setup"]["ok"]:
        return "tools"
    if not by["secureboot"]["ok"] and not setup_mode and not by["eac-kernel"]["ok"]:
        return "bios-setup-mode"
    if not by["eac-kernel"]["ok"] or not by.get("nvidia", {"ok": True})["ok"]:
        return "eac-setup"
    if not by["secureboot"]["ok"]:
        return "bios-secure-boot-on"
    if not by["launcher"]["ok"]:
        return "launcher"
    return "done"


def repo_added(conf=None):
    text = sh.read_text(conf or p("/etc/pacman.conf"))
    return bool(re.search(r"^\[cachyos[^\]]*\]", text, re.M))


def term(argv):
    """Run with the terminal attached; True when it worked."""
    return subprocess.run(argv, check=False).returncode == 0


def confirm(question, ask=input):
    try:
        return ask(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


SAFETY = """Before anything changes:
  • A restore point is taken (lennox-safety), so the normal Lennox boot can always be put back.
  • Keep the laptop plugged in.
"""

BIOS_SETUP_MODE = """Next: clear the Secure Boot keys in the BIOS (Setup Mode). Microsoft's keys are put back
automatically in the next step (the laptop's firmware needs them, Windows or not).
  1. Save your work. Run: systemctl reboot --firmware-setup   (or press F10 while the HP logo shows)
  2. Find the keys:
       HP Victus / Omen / Pavilion: System Configuration > Boot Options
       HP EliteBook / ProBook:      Advanced (or Security) > Secure Boot Configuration
  3. Keep "Secure Boot" DISABLED and choose "Clear All Secure Boot Keys" (Yes). Do NOT choose
     "Load HP Factory Default Keys" or "Restore Security Settings to Factory Defaults": they put the keys back.
  4. Save and exit (F10, Yes).
  5. IMPORTANT: on the restart HP shows a 4-digit code ("Operating System Boot Mode Change" or "Secure Boot keys
     change"). Type that code and press Enter. Without the code (or with Esc) HP cancels the change.
  6. Back in Lennox, run: lennox-fortnite setup
"""

SETUP_MODE_STILL_OFF = """The laptop still reports its keys (Setup Mode: off), so the BIOS change did not go through.
That almost always means one of these:
  - the 4-digit code at the restart was skipped (HP cancels the change without it): do steps 1-5 again
  - "Load HP Factory Default Keys" or "Restore ... Factory Defaults" was chosen afterwards: clear the keys again
  - Secure Boot was switched on in the same visit: keep it off until step 5
Check it yourself any time: sudo sbctl status   (it should say "Setup Mode: Enabled")
"""

BIOS_SB_ON = """Last BIOS visit: turn Secure Boot ON.
  1. Run: systemctl reboot --firmware-setup   (or F10 at the HP logo)
  2. HP Victus / Omen / Pavilion: System Configuration > Boot Options > Secure Boot: Enabled
     (EliteBook / ProBook: Advanced or Security > Secure Boot Configuration). Do NOT load the HP factory keys.
  3. Save (F10). On the restart, type HP's 4-digit code and press Enter. Lennox still boots as before.
     Then run: lennox-fortnite setup
"""


def setup(ask=input, say=print):
    items = checks()
    step = next_step(items, repo_added(), efi_flag("SetupMode"))
    if step == "blocked":
        say(verdict(items)[1])
        return 1
    if step == "done":
        say("Everything is set up. Play with: lennox-fortnite play")
        return 0
    if step == "repo":
        say(SAFETY)
        say("Step 1 of 5: add the CachyOS repositories (they hold the signed Fortnite kernel).")
        say("This runs CachyOS's own script. It puts their repositories in front of Arch's, so updates come")
        say("from CachyOS's optimized builds from now on. Undo any time: lennox-fortnite undo.")
        if not confirm("Go on?", ask):
            return 1
        term([sh.bin_path("lennox-safety"), "snap", "Before Fortnite setup"])
        work = tempfile.mkdtemp(prefix="lennox-cachyos-")
        archive = os.path.join(work, "cachyos-repo.tar.xz")
        if not term(["curl", "-fL", "--proto", "=https", "-o", archive, CACHYOS_REPO_URL]):
            say("Download failed. Check the internet (lennox-net check) and try again.")
            return 1
        if not term(["tar", "-xf", archive, "-C", work]):
            return 1
        script_dir = os.path.join(work, "cachyos-repo")
        ok = subprocess.run(["sudo", "./cachyos-repo.sh"], cwd=script_dir, check=False).returncode == 0
        say("Repositories added. Run lennox-fortnite setup again for step 2." if ok else "The CachyOS script failed (see above).")
        return 0 if ok else 1
    if step == "tools":
        say("Step 2 of 5: install CachyOS's EAC tools (cachyos-settings) and update the system.")
        if not confirm("Go on?", ask):
            return 1
        ok = term(["sudo", "pacman", "-Syu", "--needed", "cachyos-settings", "sbctl", "sbsigntools", "tpm2-tools", "efibootmgr"])
        say("Done. Run lennox-fortnite setup again." if ok else "pacman failed (see above).")
        return 0 if ok else 1
    if step == "bios-setup-mode":
        say("Step 3 of 5: Secure Boot keys.")
        mode = efi_flag("SetupMode")
        if mode is None:
            say("(Lennox can't read the firmware's Setup Mode here. Check with: sudo sbctl status)\n")
        else:
            say(f"Right now the laptop says: Secure Boot {'on' if efi_flag('SecureBoot') else 'off'}, "
                f"Setup Mode {'on' if mode else 'off (its keys are still there)'}.\n")
        say(BIOS_SETUP_MODE)
        if mode is False:
            say("Already did this and still see this step?")
            say(SETUP_MODE_STILL_OFF)
        return 0
    if step == "eac-setup":
        say("Step 4 of 5: CachyOS's eac-setup enrolls the keys (yours + Microsoft's + CachyOS EAC), installs the")
        say("signed kernel and NVIDIA driver, signs your normal kernel and makes the Fortnite boot entry.")
        if not confirm("Run sudo eac-setup now?", ask):
            return 1
        ok = term(["sudo", "eac-setup"])
        say("Done. Run lennox-fortnite setup again." if ok else "eac-setup stopped (see above). Fix what it says, then run setup again.")
        return 0 if ok else 1
    if step == "bios-secure-boot-on":
        say("Step 5 of 5:")
        say(BIOS_SB_ON)
        return 0
    if step == "launcher":
        return 0 if get_launcher(say) else 1
    return 1


def get_launcher(say=print):
    os.makedirs(APPS, exist_ok=True)
    target = os.path.join(APPS, "EpicGamesLauncher-x86_64.AppImage")
    say("Downloading Epic's Linux launcher (Launcher Preview)...")
    if not term(["curl", "-fL", "--proto", "=https", "-o", target + ".part", LAUNCHER_URL]):
        say("Download failed. Check the internet (lennox-net check).")
        return False
    os.replace(target + ".part", target)
    os.chmod(target, 0o755)
    desktop = os.path.join(os.path.expanduser("~"), ".local", "share", "applications", "epic-games-launcher.desktop")
    os.makedirs(os.path.dirname(desktop), exist_ok=True)
    with open(desktop, "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Epic Games Launcher\nComment=Fortnite and your Epic games\n"
                f"Exec={sh.bin_path('lennox-fortnite')} play\nIcon=input-gaming\nCategories=Game;\n")
    say(f"Installed: {target}. If it does not start, install fuse2: sudo pacman -S fuse2")
    return True


def play(ask=input, say=print):
    items = checks()
    state, line = verdict(items)
    by = {c["key"]: c for c in items}
    if by["booted"]["ok"]:
        launcher = find_launcher()
        if not launcher:
            return 0 if get_launcher(say) and play(ask, say) == 0 else 1
        if state != "ready":
            say(line)
            say("Fortnite will refuse to start until these pass; sudo eac-status shows the details.")
        sh.run([sh.bin_path("lennox-mode"), "game", "on"], 5)
        subprocess.Popen(["setsid", "-f", launcher], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        say("Launcher started. Pick Fortnite and press Play. Have fun!")
        return 0
    if state not in ("restart",) and not by["eac-kernel"]["ok"]:
        say(line)
        return 1
    say("Fortnite needs the locked-down Fortnite boot. Save your work: the laptop restarts into it now.")
    if not confirm("Restart into the Fortnite boot?", ask):
        return 1
    return 0 if term(["sudo", "eac-setup", "boot"]) else 1


UNDO = """Taking Fortnite support out again:
  1. Remove the Fortnite kernel and its boot entry:  sudo pacman -Rns linux-cachyos-eac linux-cachyos-eac-nvidia-open systemd-boot-cachyos-signed
  2. Remove the CachyOS repositories:  curl -fLO https://mirror.cachyos.org/cachyos-repo.tar.xz && tar xf cachyos-repo.tar.xz
     && cd cachyos-repo && sudo ./cachyos-repo.sh --remove   then  sudo pacman -Syuu
  3. Secure Boot can stay on (your keys and Microsoft's stay enrolled), or switch it off in the BIOS.
  Or roll the whole system back: lennox-safety list, then pick the "Before Fortnite setup" restore point in the boot menu.
"""


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "check":
        items = checks()
        state, line = verdict(items)
        if "--json" in argv:
            print(json.dumps({"state": state, "line": line, "checks": items}))
            return 0
        for c in items:
            print(f"  {'✓' if c['ok'] else '✗'} {c['title']:<44} {c['now']}" + ("" if c["ok"] else f"\n      → {c['fix']}"))
        print("\n" + line)
        return 0 if state == "ready" else 1
    if cmd == "setup":
        return setup()
    if cmd == "play":
        return play()
    if cmd == "launcher":
        return 0 if get_launcher() else 1
    if cmd == "cloud":
        for name, url in CLOUD:
            print(f"  {name}: {url}")
        sh.run(["xdg-open", CLOUD[0][1]], 5)
        print("Cloud play needs no setup and no Secure Boot (Fortnite is free on both).")
        return 0
    if cmd == "undo":
        print(UNDO)
        return 0
    print("usage: lennox-fortnite check | setup | play | launcher | cloud | undo", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
