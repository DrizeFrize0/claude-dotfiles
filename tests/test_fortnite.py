"""Fortnite readiness and setup steps on a fake laptop. Run: python3 tests/test_fortnite.py"""
import os
import sys
import tempfile

T = tempfile.mkdtemp()
R = os.path.join(T, "root")
os.environ.update(HOME=os.path.join(T, "home"), LENNOX_FN_ROOT=R, XDG_STATE_HOME=os.path.join(T, "state"),
                  XDG_CONFIG_HOME=os.path.join(T, "cfg"))
BIN = os.path.join(T, "bin")
os.makedirs(BIN)
os.environ["PATH"] = BIN + os.pathsep + "/usr/bin:/bin"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dotfiles", ".local", "share",
                                "lennox", "python"))
from lennox import fortnite as F  # noqa: E402

fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what)
    c or fails.append(what)


def w(path, data, mode="w"):
    full = R + path
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, mode) as f:
        f.write(data)


def rm(path):
    if os.path.exists(R + path):
        os.remove(R + path)


def efi(name, value):
    w(f"/sys/firmware/efi/efivars/{name}-{F.EFI_GUID}", bytes([7, 0, 0, 0, value]), "wb")


packages = set()


def pacman(argv, timeout=5):
    return (0 if argv[-1] in packages else 1), "", ""


def by(items):
    return {c["key"]: c for c in items}


# a stock Lennox laptop: UEFI, TPM, IOMMU, NVIDIA, Secure Boot off, nothing installed
os.makedirs(R + "/sys/firmware/efi")
w("/dev/tpmrm0", "")
os.makedirs(R + "/sys/class/iommu/dmar0")
efi("SecureBoot", 0)
efi("SetupMode", 0)
w("/proc/sys/kernel/osrelease", "6.18.4-arch1-1")
w("/proc/cmdline", "BOOT_IMAGE=/vmlinuz-linux root=UUID=x rw memmap=1M$0x20d900000")
w("/etc/default/grub", 'GRUB_CMDLINE_LINUX_DEFAULT="loglevel=3 memmap=1M\\$0x20d900000"\n')
w("/sys/bus/pci/devices/0000:01:00.0/vendor", "0x10de\n")
w("/sys/bus/pci/devices/0000:01:00.0/class", "0x030200\n")
w("/etc/pacman.conf", "[core]\nInclude = /etc/pacman.d/mirrorlist\n")

items = F.checks(pacman)
b = by(items)
check(b["uefi"]["ok"] and b["tpm"]["ok"] and b["iommu"]["ok"], "the machine itself qualifies")
check(not b["secureboot"]["ok"] and not b["eac-kernel"]["ok"] and "nvidia" in b, "Secure Boot off, no kernel, NVIDIA noticed")
check("lockdown" not in b, "boot-time checks are skipped outside the Fortnite boot")
state, line = F.verdict(items)
check(state == "setup" and "lennox-fortnite setup" in line, "verdict: set it up")
check(F.next_step(items, F.repo_added(), F.efi_flag("SetupMode")) == "repo", "step 1: the CachyOS repositories")

w("/etc/pacman.conf", "[cachyos-v3]\nInclude = /etc/pacman.d/cachyos-v3-mirrorlist\n[core]\n")
check(F.repo_added(), "the repository is noticed in pacman.conf")
check(F.next_step(F.checks(pacman), True, False) == "tools", "step 2: the EAC tools")

with open(os.path.join(BIN, "eac-setup"), "w") as f:
    f.write("#!/bin/sh\nexit 0\n")
os.chmod(os.path.join(BIN, "eac-setup"), 0o755)
check(F.next_step(F.checks(pacman), True, False) == "bios-setup-mode", "step 3: clear keys in the BIOS")
efi("SetupMode", 1)
items = F.checks(pacman)
check("Setup Mode" in by(items)["secureboot"]["now"], "Setup Mode is reported")
check(F.next_step(items, True, F.efi_flag("SetupMode")) == "eac-setup", "step 4: eac-setup")

packages.update({F.EAC_KERNEL})
check(F.next_step(F.checks(pacman), True, True) == "eac-setup", "the NVIDIA module is still needed")
packages.add(F.NVIDIA_EAC)
efi("SetupMode", 0)
check(F.next_step(F.checks(pacman), True, False) == "bios-secure-boot-on", "step 5: Secure Boot on")
efi("SecureBoot", 1)
check(F.next_step(F.checks(pacman), True, False) == "launcher", "then the launcher")
os.makedirs(F.APPS, exist_ok=True)
app = os.path.join(F.APPS, "EpicGamesLauncher-x86_64.AppImage")
open(app, "w").close()
os.chmod(app, 0o755)
items = F.checks(pacman)
check(F.next_step(items, True, False) == "done", "all steps done")
state, line = F.verdict(items)
check(state == "restart" and "lennox-fortnite play" in line, "normal boot after setup: restart into Fortnite")

# inside the Fortnite boot
w("/proc/sys/kernel/osrelease", "6.18.4-2-cachyos-eac")
w("/proc/cmdline", "root=UUID=x rw memmap=1M$0x20d900000 lockdown=integrity lsm=landlock,lockdown,yama,integrity,bpf "
  "iommu.passthrough=0 intel_iommu=on module.sig_enforce=1 sysctl.kernel.kexec_load_disabled=1")
w("/sys/kernel/security/lockdown", "none [integrity] confidentiality")
w("/sys/kernel/security/lsm", "capability,landlock,lockdown,yama,integrity,bpf")
w("/proc/sys/kernel/kexec_load_disabled", "1")
w("/sys/module/module/parameters/sig_enforce", "Y")
items = F.checks(pacman)
check(all(c["ok"] for c in items), "every check passes in a proper Fortnite boot: " +
      ", ".join(c["key"] for c in items if not c["ok"]))
check(F.verdict(items)[0] == "ready", "verdict: ready")
w("/sys/kernel/security/lsm", "capability,landlock,lockdown,yama,integrity")
w("/proc/sys/kernel/kexec_load_disabled", "0")
items = F.checks(pacman)
state, line = F.verdict(items)
check(state == "setup" and "BPF" in line and "kexec" in line, "missing pieces are named: " + line)
w("/proc/cmdline", "root=UUID=x rw lockdown=integrity")
check(not by(F.checks(pacman))["memmap"]["ok"], "the bad-RAM block missing from the Fortnite entry is caught")

# no TPM / legacy BIOS
rm("/dev/tpmrm0")
check(F.verdict(F.checks(pacman))[0] == "blocked", "no TPM: blocked, with the BIOS hint")
check(F.next_step(F.checks(pacman), True, False) == "blocked", "and setup refuses")

# efibootmgr parsing (Windows entry for 'restart into Windows')
text = ("BootCurrent: 0003\nBootOrder: 0003,0000,0001\nBoot0000* Windows Boot Manager\tHD(1,GPT,abc)/File(\\EFI\\Microsoft)\n"
        "Boot0001  rEFInd\tHD(1,GPT,abc)\nBoot0003* arch\tHD(1,GPT,abc)/File(\\EFI\\arch\\grubx64.efi)\nBoot001A* CachyOS EAC\tHD(1)\n")
entries = F.boot_entries(text)
check(F.find_entry(entries, "Windows Boot Manager") == "0000", "Windows entry found")
check(F.find_entry(entries, "CachyOS EAC") == "001A" and F.find_entry(entries, "nothing") is None, "EAC entry found, unknown is None")
check(len(entries) == 4, "every entry is parsed")
print("OK fortnite" if not fails else "FAILED fortnite: %d" % len(fails))
sys.exit(1 if fails else 0)
