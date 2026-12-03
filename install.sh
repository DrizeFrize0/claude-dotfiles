#!/usr/bin/env bash
#  _
# | |    ___ _ __  _ __   _____  __
# | |   / _ \ '_ \| '_ \ / _ \ \/ /
# | |__|  __/ | | | | | | (_) >  <
# |_____\___|_| |_|_| |_|\___/_/\_\
#
# Lennox installer: Hyprland for Arch, in the spirit of ML4W.
#
# Run it as your normal user (not root) on Arch with internet:
#   ./install.sh            install everything (asks a few questions)
#   ./install.sh --yes      install everything with the default answers
#   ./install.sh --update   refresh Lennox files after `git pull` (used by `lennox upgrade`)
#   ./install.sh --restore FILE   also put back a Lennox backup (lennox-backup-*.tar.gz)
#
# Safe to run again. Everything it replaces in your home folder is backed
# up to ~/.local/share/lennox/backups/<date>/ first.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOTFILES="$REPO/dotfiles"
SETUP="$REPO/setup"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/lennox"
BACKUP="$HOME/.local/share/lennox/backups/$(date +%Y-%m-%d_%H-%M-%S)"
LOGFILE="$STATE/install.log"

ASSUME_YES=false
MODE="install"
RESTORE_FILE=""
WANT_GAMING=true
WANT_DISCORD=true
WANT_DEV=true
WANT_AUR=true
WARNINGS=()

# Files you own: never overwritten once they exist
KEEP_IF_EXISTS=(
    .config/lennox/settings.json
    .config/hypr/monitors.lua
    .config/hypr/workspaces.lua
    .config/kitty/custom.conf
    .config/zshrc/90-custom
    .claude/CLAUDE.md          # your Claude Code rules: placed once, your edits are kept
    # generated from your settings and wallpaper (regenerated at the end)
    .config/hypr/colors.lua
    .config/hypr/colors.conf
    .config/hypr/lennox/settings.lua
    .config/hypr/hypridle.conf
    .config/hypr/hyprlock.conf
    .config/hypr/hyprsunset.conf
    .config/lennox/colors.json
    .config/waybar/colors.css
    .config/swaync/colors.css
    .config/nwg-dock-hyprland/colors.css
    .config/gtk-3.0/colors.css
    .config/gtk-4.0/colors.css
    .config/gtk-3.0/settings.ini
    .config/gtk-4.0/settings.ini
    .config/rofi/colors.rasi
    .config/kitty/colors-matugen.conf
    .config/kitty/lennox-settings.conf
    .config/btop/themes/lennox.theme
    .config/qt6ct/qt6ct.conf
    .config/qt6ct/colors/lennox.conf
)

# ---------------------------------------------------------------- output

# The look (colors only in a real terminal; boxes, steps, timings): setup/lib/ui.sh
# shellcheck source=setup/lib/ui.sh
. "$SETUP/lib/ui.sh"
ui_init

ask() {
    # ask "Question" Y|N  -> returns 0 for yes
    local question="$1" default="$2" reply hint="[Y/n]"
    [[ "$default" == "N" ]] && hint="[y/N]"
    if $ASSUME_YES; then
        [[ "$default" == "Y" ]]
        return
    fi
    read -rp "    ${bold}?${reset} $question $hint " reply </dev/tty
    reply="${reply:-$default}"
    [[ "$reply" =~ ^[Yy] ]]
}

usage() {
    sed -n '9,18p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
}

# ---------------------------------------------------------------- arguments

while [[ $# -gt 0 ]]; do
    case "$1" in
        -y|--yes) ASSUME_YES=true ;;
        --update) MODE="update"; ASSUME_YES=true ;;
        --no-aur) WANT_AUR=false ;;
        --restore)
            RESTORE_FILE="$(realpath -e "${2:-}" 2>/dev/null)" || { echo "--restore needs a backup file that exists"; exit 1; }
            shift ;;
        -h|--help) usage ;;
        *) echo "Unknown option: $1"; usage ;;
    esac
    shift
done

mkdir -p "$STATE"
exec > >(tee >(ui_strip >> "$LOGFILE")) 2>&1

# ---------------------------------------------------------------- helpers

pkg_list() {
    # pkg_list FILE...: package names without comments
    grep -hv '^\s*#' "$@" | sed 's/#.*//' | awk 'NF { print $1 }' | sort -u
}

pacman_install() {
    # Install official packages. --ask 4 lets pacman replace conflicting
    # packages (e.g. pulseaudio -> pipewire-pulse, nvidia -> nvidia-open-dkms).
    sudo pacman -S --needed --noconfirm --ask 4 "$@"
}

installed() { pacman -Q "$1" >/dev/null 2>&1; }

install_system_file() {
    # install_system_file RELATIVE_PATH MODE
    sudo install -D -m "$2" "$SETUP/system/$1" "/$1"
}

# ---------------------------------------------------------------- steps

preflight() {
    step "Checking your system"
    [[ $EUID -ne 0 ]] || die "Run this as your normal user, not root (it uses sudo when needed)."
    command -v pacman >/dev/null || die "This installer is for Arch Linux."
    [[ -d "$DOTFILES" ]] || die "Run install.sh from inside the Lennox folder."
    curl -fsS --max-time 15 -o /dev/null https://archlinux.org || die "No internet connection. Connect first (nmtui), then run again."
    ok "Arch Linux, online"

    echo "    Lennox needs sudo for system packages, drivers and services."
    sudo -v || die "sudo is needed."
    # Keep sudo alive for the whole install
    ( while kill -0 "$$" 2>/dev/null; do sudo -n true; sleep 50; done ) 2>/dev/null &
    ok "sudo ready"
}

choose() {
    step "A few questions (Enter = yes)"
    ask "Gaming: Steam, Prism Launcher (Minecraft), GameMode, MangoHud?" Y || WANT_GAMING=false
    ask "Discord (Vesktop, with working screen share)?" Y || WANT_DISCORD=false
    ask "Server dev tools: VS Code, IntelliJ, Java 21, Maven, Gradle, SFTP?" Y || WANT_DEV=false
    $WANT_AUR && { ask "Build the AUR extras (Bibata cursor, Oh My Posh prompt)?" Y || WANT_AUR=false; }
}

configure_pacman() {
    step "Configuring pacman"
    if grep -q '^#\[multilib\]' /etc/pacman.conf; then
        sudo sed -i '/^#\[multilib\]/,/^#Include/ s/^#//' /etc/pacman.conf
        ok "Enabled the multilib repository (32-bit drivers for Steam)"
    else
        ok "multilib already enabled"
    fi
    sudo sed -i 's/^#Color$/Color/' /etc/pacman.conf
    sudo sed -i 's/^#ParallelDownloads.*/ParallelDownloads = 5/' /etc/pacman.conf
    note "Updating the system first"
    sudo pacman -Sy --needed --noconfirm archlinux-keyring || die "Could not update the Arch keyring."
    sudo pacman -Su --noconfirm --ask 4 || die "System update failed. Fix the error above and run the installer again."
    ok "System up to date"
}

detect_hardware() {
    step "Detecting hardware"
    HAS_NVIDIA=false; HAS_INTEL_GPU=false; IS_LAPTOP=false
    IGPU_PCI=""; DGPU_PCI=""
    local dev class vendor
    for dev in /sys/bus/pci/devices/*; do
        class="$(cat "$dev/class")"
        [[ "$class" == 0x0300* || "$class" == 0x0302* || "$class" == 0x0380* ]] || continue
        vendor="$(cat "$dev/vendor")"
        case "$vendor" in
            0x10de) HAS_NVIDIA=true; DGPU_PCI="${dev##*/}" ;;
            0x8086) HAS_INTEL_GPU=true; IGPU_PCI="${dev##*/}" ;;
        esac
    done
    ls /sys/class/power_supply/BAT* >/dev/null 2>&1 && IS_LAPTOP=true
    $HAS_INTEL_GPU && ok "Intel graphics ($IGPU_PCI)"
    $HAS_NVIDIA && ok "NVIDIA graphics ($DGPU_PCI): $(lspci -s "$DGPU_PCI" 2>/dev/null | cut -d: -f3- | sed 's/^ //')"
    $IS_LAPTOP && ok "Laptop (battery found)"
    FS_TYPE="$(findmnt -n -o FSTYPE /)"
    BOOTLOADER="other"
    [[ -f /boot/grub/grub.cfg ]] && BOOTLOADER="grub"
    [[ "$BOOTLOADER" == "other" && -d /boot/loader/entries ]] && BOOTLOADER="systemd-boot"
    ok "Root filesystem: $FS_TYPE, bootloader: $BOOTLOADER"
}

install_packages() {
    step "Installing the desktop, drivers and apps (this takes a while)"
    local files=("$SETUP/packages/core.txt" "$SETUP/packages/desktop.txt" "$SETUP/packages/fonts.txt"
                 "$SETUP/packages/hardware.txt" "$SETUP/packages/shell.txt")
    $WANT_GAMING && files+=("$SETUP/packages/gaming.txt")
    $WANT_DEV && files+=("$SETUP/packages/dev.txt")

    mapfile -t pkgs < <(pkg_list "${files[@]}")
    note "About 1.5 GB to download. There is no progress bar here, so \"Retrieving packages...\""
    note "can sit still for 5 to 30 minutes on slower Wi-Fi. That's normal: let it run."
    pacman_install "${pkgs[@]}" || die "Package installation failed. Fix the error above and run the installer again."
    ok "${#pkgs[@]} packages installed"

    if $HAS_NVIDIA; then
        mapfile -t nv < <(pkg_list "$SETUP/packages/nvidia.txt")
        # DKMS builds the driver for every installed kernel, so each needs its headers
        local kernel
        for kernel in linux linux-lts linux-zen linux-hardened; do
            installed "$kernel" && nv+=("$kernel-headers")
        done
        pacman_install "${nv[@]}" || die "NVIDIA driver installation failed."
        ok "NVIDIA driver (nvidia-open-dkms) installed for: $(printf '%s ' "${nv[@]}" | grep -o '[a-z-]*-headers' | sed 's/-headers//g' | tr '\n' ' ')"
    fi
}

install_new_packages() {
    # After `lennox upgrade`: install packages that newer Lennox versions
    # added to the lists (already installed ones are skipped)
    step "Checking for new Lennox packages"
    local files=("$SETUP/packages/core.txt" "$SETUP/packages/desktop.txt" "$SETUP/packages/fonts.txt"
                 "$SETUP/packages/hardware.txt" "$SETUP/packages/shell.txt") missing=() p
    installed steam && files+=("$SETUP/packages/gaming.txt")
    installed maven && files+=("$SETUP/packages/dev.txt")
    while read -r p; do
        installed "$p" || missing+=("$p")
    done < <(pkg_list "${files[@]}")
    if (( ${#missing[@]} == 0 )); then
        ok "Nothing new"
    # No --ask 4 here: never swap out a package you replaced on purpose
    elif ui_spin "Installing ${#missing[@]} new package(s): ${missing[*]}" sudo pacman -S --needed --noconfirm "${missing[@]}"; then
        ok "Installed: ${missing[*]}"
    else
        warn "Could not install: ${missing[*]}. Run 'lennox update', then 'lennox upgrade' again."
    fi
    # New AUR packages too (e.g. mpvpaper for live wallpapers)
    local helper="" aur_missing=()
    command -v yay >/dev/null && helper=yay
    [[ -z "$helper" ]] && command -v paru >/dev/null && helper=paru
    [[ -n "$helper" ]] || return 0
    while read -r p; do
        installed "$p" || aur_missing+=("$p")
    done < <(pkg_list "$SETUP/packages/aur.txt")
    (( ${#aur_missing[@]} == 0 )) && return 0
    if ui_spin "Building ${#aur_missing[@]} AUR package(s): ${aur_missing[*]}" "$helper" -S --needed --noconfirm "${aur_missing[@]}"; then
        ok "Installed from the AUR: ${aur_missing[*]}"
    else
        warn "Could not install from the AUR: ${aur_missing[*]}. Try: $helper -S ${aur_missing[*]}"
    fi
}

install_aur() {
    $WANT_AUR || return 0
    step "AUR extras"
    if ! command -v yay >/dev/null && ! command -v paru >/dev/null; then
        local tmp
        tmp="$(mktemp -d)"
        if git clone --depth 1 https://aur.archlinux.org/yay-bin.git "$tmp/yay-bin" \
            && (cd "$tmp/yay-bin" && makepkg -si --noconfirm); then
            ok "yay (AUR helper) installed"
        else
            warn "Could not build yay. AUR extras skipped (the desktop works without them)."
            rm -rf "$tmp"
            return 0
        fi
        rm -rf "$tmp"
    fi
    local helper=yay
    command -v yay >/dev/null || helper=paru
    mapfile -t aur < <(pkg_list "$SETUP/packages/aur.txt")
    if "$helper" -S --needed --noconfirm --answerdiff None --answerclean None "${aur[@]}"; then
        ok "${aur[*]}"
    else
        warn "Some AUR packages failed: ${aur[*]}. Run 'yay -S ${aur[*]}' later."
    fi
}

install_flatpaks() {
    step "Flatpak apps (updated automatically with the system)"
    sudo flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo \
        || { warn "Could not add Flathub. Zen Browser, OnlyOffice and Vesktop skipped."; return 0; }
    local id pack ids=()
    while read -r id pack; do
        [[ -z "$id" || "$id" == \#* ]] && continue
        case "$pack" in
            base) ids+=("$id") ;;
            discord) $WANT_DISCORD && ids+=("$id") ;;
            dev) $WANT_DEV && ids+=("$id") ;;
        esac
    done < "$SETUP/packages/flatpak.txt"
    if sudo flatpak install --system -y --noninteractive flathub "${ids[@]}"; then
        ok "${ids[*]}"
    else
        warn "Some Flatpaks failed: ${ids[*]}. Run 'flatpak install flathub <id>' later."
    fi
}

setup_nvidia() {
    $HAS_NVIDIA || return 0
    step "NVIDIA: power saving and GPU selection"
    install_system_file etc/modprobe.d/lennox-nvidia.conf 644
    install_system_file etc/udev/rules.d/80-lennox-nvidia-pm.rules 644
    ok "The GTX can power off completely while nothing uses it"

    # Stable names for the GPUs (card0/card1 can swap between boots), used
    # by lennox-session to run the desktop on Intel.
    if [[ -n "$IGPU_PCI" && -n "$DGPU_PCI" ]]; then
        sudo tee /etc/udev/rules.d/61-lennox-gpu-paths.rules >/dev/null <<EOF
# Lennox: stable device names for the integrated and NVIDIA GPUs (made by install.sh)
KERNEL=="card*", KERNELS=="$IGPU_PCI", SUBSYSTEM=="drm", SUBSYSTEMS=="pci", SYMLINK+="dri/lennox-igpu"
KERNEL=="card*", KERNELS=="$DGPU_PCI", SUBSYSTEM=="drm", SUBSYSTEMS=="pci", SYMLINK+="dri/lennox-dgpu"
EOF
        sudo udevadm control --reload
        sudo udevadm trigger --subsystem-match=drm
        ok "Desktop runs on Intel; the GTX 1650 wakes up for games and external screens"
    fi
    # nvidia-persistenced keeps the GTX awake all the time (it blocks the power-down above): off
    if systemctl is-enabled --quiet nvidia-persistenced.service 2>/dev/null; then
        sudo systemctl disable --now nvidia-persistenced.service >/dev/null 2>&1 && ok "nvidia-persistenced off (lets the GPU sleep, much cooler)"
    fi
}

build_fast() {
    # Small Rust program that answers the busiest bar items in about a millisecond
    step "Fast bar items (Rust)"
    command -v cargo >/dev/null 2>&1 || sudo pacman -S --needed --noconfirm rust >/dev/null 2>&1
    if command -v cargo >/dev/null 2>&1 \
        && cargo build --release -q --manifest-path "$REPO/rust/lennox-fast/Cargo.toml" 2>/dev/null; then
        install -Dm755 "$REPO/rust/lennox-fast/target/release/lennox-fast" "$HOME/.local/bin/lennox-fast"
        ok "lennox-fast built"
    else
        warn "Could not build lennox-fast: the bar uses the slower Python versions (nothing breaks)"
    fi
}

build_browser() {
    # Lennox Browser (Rust, WebKitGTK). If the window can't be built, the download manager still is.
    step "Lennox Browser"
    command -v cargo >/dev/null 2>&1 || return 0
    local m="$REPO/rust/lennox-browser/Cargo.toml" bin="$REPO/rust/lennox-browser/target/release/lennox-browser"
    if cargo build --release -q --features gui --manifest-path "$m" 2>/dev/null; then
        ok "Lennox Browser built"
    elif cargo build --release -q --manifest-path "$m" 2>/dev/null; then
        warn "The browser window did not build (needs webkitgtk-6.0); the download manager works"
    else
        warn "Could not build Lennox Browser"; return 0
    fi
    install -Dm755 "$bin" "$HOME/.local/bin/lennox-browser"
}

setup_thermal() {
    # Intel's own heat manager: it holds the temperature down before the fans and the throttle have to
    grep -q GenuineIntel /proc/cpuinfo 2>/dev/null || return 0
    step "Heat control (thermald)"
    pacman -Q thermald >/dev/null 2>&1 || sudo pacman -S --needed --noconfirm thermald >/dev/null 2>&1
    if sudo systemctl enable --now thermald.service >/dev/null 2>&1; then ok "thermald running"; else warn "Could not start thermald"; fi
}

setup_snapshots() {
    [[ "$FS_TYPE" == "btrfs" ]] || { note "Not btrfs: no snapshots (updates still check themselves before running)."; return 0; }
    step "Snapshots: an automatic restore point before every update"
    mapfile -t snap < <(pkg_list "$SETUP/packages/snapshots.txt")
    [[ "$BOOTLOADER" == "grub" ]] && snap+=(grub-btrfs inotify-tools)
    pacman_install "${snap[@]}" || { warn "Could not install snapper. Snapshots skipped."; return 0; }

    if ! sudo snapper list-configs 2>/dev/null | awk '{print $1}' | grep -qx root; then
        if mountpoint -q /.snapshots; then
            # archinstall layout: @.snapshots is its own subvolume mounted at /.snapshots
            sudo umount /.snapshots && sudo rmdir /.snapshots \
                && sudo snapper -c root create-config / \
                && sudo btrfs subvolume delete /.snapshots >/dev/null \
                && sudo mkdir /.snapshots && sudo mount -a && sudo chmod 750 /.snapshots \
                || { warn "Snapper setup failed; check 'sudo snapper list-configs'."; return 0; }
        else
            sudo snapper -c root create-config / || { warn "Snapper setup failed."; return 0; }
        fi
    fi
    sudo snapper -c root set-config TIMELINE_CREATE=no NUMBER_LIMIT=10 NUMBER_LIMIT_IMPORTANT=5 >/dev/null
    ok "snap-pac takes a snapshot before and after every update"

    if [[ "$BOOTLOADER" == "grub" ]]; then
        # Lets the read-only snapshots boot into a working desktop
        if ! grep -q 'grub-btrfs-overlayfs' /etc/mkinitcpio.conf; then
            sudo sed -i '/^HOOKS=/ s/)$/ grub-btrfs-overlayfs)/' /etc/mkinitcpio.conf
            sudo mkinitcpio -P >/dev/null || warn "mkinitcpio reported a problem; check the log."
        fi
        sudo systemctl enable --now grub-btrfsd.service >/dev/null 2>&1
        sudo grub-mkconfig -o /boot/grub/grub.cfg >/dev/null 2>&1
        ok "Snapshots appear in the GRUB boot menu (Arch Linux snapshots)"
    else
        note "Your bootloader is not GRUB: restore snapshots with Btrfs Assistant."
    fi
}

setup_care() {
    # Lennox 2.0: less RAM, less disk, and the disk and memory checked so a failure is caught early
    step "Memory and disk care"
    pacman_install zram-generator earlyoom pacman-contrib memtest86+-efi || warn "Some care packages could not be installed"
    install_system_file etc/sysctl.d/99-lennox-memory.conf 644
    install_system_file etc/systemd/journald.conf.d/lennox.conf 644
    install_system_file etc/systemd/coredump.conf.d/lennox.conf 644
    install_system_file etc/default/earlyoom 644
    if [[ ! -f /etc/systemd/zram-generator.conf ]] || ! grep -q "Lennox" /etc/systemd/zram-generator.conf; then
        install_system_file etc/systemd/zram-generator.conf 644
        note "Compressed RAM swap (zram) is set to half your RAM from the next start"
    fi
    sudo sysctl --system >/dev/null 2>&1
    sudo systemctl restart systemd-journald >/dev/null 2>&1
    local svc
    for svc in earlyoom.service paccache.timer fstrim.timer; do
        sudo systemctl enable --now "$svc" >/dev/null 2>&1 || warn "Could not enable $svc"
    done
    ok "zram tuned, logs capped at 200 MB, old package downloads cleaned weekly, no more freezes when RAM fills up"
    if [[ "$(findmnt -n -o FSTYPE /)" == "btrfs" ]]; then
        sudo systemctl enable --now btrfs-scrub@-.timer >/dev/null 2>&1 \
            && ok "The disk checks every block once a month (btrfs scrub)" || warn "Could not enable the monthly disk check"
    fi
    setup_memtest
}

setup_memtest() {
    # A RAM test in the boot menu: bad memory silently corrupts files (it is what broke Lennox 1.x)
    local efi="${LENNOX_BOOT:-/boot}/memtest86+/memtest86x64.efi"
    [[ -f "$efi" ]] || { note "memtest86+ is not in /boot: no RAM test in the boot menu"; return 0; }
    case "$BOOTLOADER" in
        systemd-boot)
            printf 'title   Memory test (memtest86+)\nefi     /memtest86+/memtest86x64.efi\n' \
                | sudo tee /boot/loader/entries/lennox-memtest.conf >/dev/null && ok "Memory test added to the boot menu" ;;
        grub)
            # The package brings its own GRUB entry; the menu only needs rebuilding
            sudo grub-mkconfig -o /boot/grub/grub.cfg >/dev/null 2>&1 && ok "Memory test added to the GRUB menu" ;;
        *) note "Unknown bootloader: start the memory test from $efi yourself" ;;
    esac
}

install_system_files() {
    step "Lennox system files"
    install_system_file usr/local/bin/lennox-session 755
    install_system_file usr/share/wayland-sessions/lennox.desktop 644
    install_system_file usr/local/bin/lennox-autoupdate 755
    install_system_file etc/systemd/system/lennox-autoupdate.service 644
    install_system_file etc/systemd/system/lennox-autoupdate.timer 644
    install_system_file usr/local/bin/lennox-focus-hosts 755
    install_system_file etc/polkit-1/rules.d/50-lennox-focus.rules 644
    # Lower, steadier ping: BBR and fq, and no Wi-Fi power saving
    install_system_file etc/sysctl.d/99-lennox-network.conf 644
    install_system_file etc/modules-load.d/lennox-network.conf 644
    install_system_file etc/NetworkManager/conf.d/lennox-wifi-powersave.conf 644
    sudo modprobe tcp_bbr 2>/dev/null; sudo sysctl --system >/dev/null 2>&1
    install_system_file usr/local/bin/lennox-cpucap 755
    # Calm start: no turbo while the laptop starts (the 95-degree spike), then your fan profile, even before you log in
    install_system_file etc/systemd/system/lennox-calmstart.service 644
    # Heat guard: trims the top speed above 90 degrees (Turbo used to sit at 100)
    install_system_file etc/systemd/system/lennox-heatguard.service 644
    install_system_file usr/share/plymouth/themes/lennox/lennox.plymouth 644
    install_system_file usr/share/plymouth/themes/lennox/lennox.script 644
    install_system_file etc/polkit-1/rules.d/50-lennox-cpucap.rules 644
    if [[ ! -f /etc/lennox/autoupdate.conf ]]; then
        install_system_file etc/lennox/autoupdate.conf 644
    fi
    sudo sed -i "s/^USER_NAME=.*/USER_NAME=$USER/" /etc/lennox/autoupdate.conf
    sudo systemctl daemon-reload
    sudo systemctl enable lennox-calmstart.service >/dev/null 2>&1 || warn "Could not enable the calm start"
    sudo systemctl enable lennox-heatguard.service >/dev/null 2>&1 && sudo systemctl restart lennox-heatguard.service >/dev/null 2>&1 \
        || warn "Could not start the heat guard"
    ok "Session launcher and automatic updates installed"
}

setup_sddm() {
    step "Login screen (ML4W SDDM theme)"
    local tmp theme=/usr/share/sddm/themes/lennox
    tmp="$(mktemp -d)"
    if git clone --depth 1 https://github.com/mylinuxforwork/ml4w-sddm.git "$tmp/sddm" >/dev/null 2>&1 \
        && [[ -f "$tmp/sddm/configs/ml4w.conf" ]]; then
        sudo rm -rf "$theme"
        sudo mkdir -p "$theme"
        sudo cp -r "$tmp/sddm/." "$theme/"
        sudo rm -rf "$theme/.git"
        sudo sed 's/"ml4w\.jpg"/"lennox.jpg"/g' "$theme/configs/ml4w.conf" | sudo tee "$theme/configs/lennox.conf" >/dev/null
        sudo sed -i 's|^ConfigFile=.*|ConfigFile=configs/lennox.conf|' "$theme/metadata.desktop"
        sudo cp "$theme/backgrounds/ml4w.jpg" "$theme/backgrounds/lennox.jpg"
        # lennox-wallpaper copies your wallpaper here, so give you the folder
        sudo chown -R "$USER:$(id -gn)" "$theme/backgrounds"
        install_system_file etc/sddm.conf.d/10-lennox.conf 644
        ok "Theme installed; it follows your wallpaper"
    else
        warn "Could not download the ML4W login theme; SDDM uses its default look."
    fi
    rm -rf "$tmp"

    # Lennox Expressive (2.2): the Material You login screen, from this repository
    local exp=/usr/share/sddm/themes/lennox-expressive
    sudo rm -rf "$exp"
    sudo mkdir -p "$exp/backgrounds"
    sudo cp -r "$SETUP/system/usr/share/sddm/themes/lennox-expressive/." "$exp/"
    [[ -f /usr/share/sddm/themes/lennox/backgrounds/lennox.jpg ]] \
        && sudo cp /usr/share/sddm/themes/lennox/backgrounds/lennox.jpg "$exp/backgrounds/lennox.jpg"
    [[ -f "$HOME/.config/lennox/colors.json" ]] && sudo cp "$HOME/.config/lennox/colors.json" "$exp/backgrounds/colors.json"
    sudo chown -R "$USER:$(id -gn)" "$exp/backgrounds"
    install_system_file etc/sddm.conf.d/10-lennox.conf 644
    ok "Lennox Expressive login screen: your picture, your wallpaper's colors"
    "$HOME/.local/bin/lennox-profile" ensure >/dev/null 2>&1 || true

    # Remember Lennox as the session to start
    sudo install -d -o sddm -g sddm /var/lib/sddm 2>/dev/null
    if ! sudo grep -qs 'lennox.desktop' /var/lib/sddm/state.conf; then
        printf '[Last]\nSession=/usr/share/wayland-sessions/lennox.desktop\nUser=%s\n' "$USER" \
            | sudo tee /var/lib/sddm/state.conf >/dev/null
        sudo chown sddm:sddm /var/lib/sddm/state.conf 2>/dev/null
    fi
}

setup_grubtheme() {
    # Lennox 3.0: the themed GRUB menu (night sky, glass panel, icons, Windows listed). Only with GRUB.
    [[ "$BOOTLOADER" == "grub" && -f /etc/default/grub ]] || return 0
    step "Boot menu look (GRUB)"
    local tool="$DOTFILES/.local/bin/lennox-grubtheme"
    if grep -q '^GRUB_THEME="/boot/grub/themes/lennox/theme.txt"' /etc/default/grub; then
        bash "$tool" restyle >/dev/null 2>&1 && ok "Boot menu repainted in your colors"
    elif bash "$tool" enable --yes >/dev/null 2>&1; then
        ok "Lennox boot menu on (undo: lennox-grubtheme disable --yes)"
    else
        warn "Could not theme the boot menu; it keeps its old look (try: lennox-grubtheme enable --yes)"
    fi
}

enable_services() {
    step "Services"
    local dm
    for dm in gdm lightdm lxdm ly greetd; do
        if systemctl is-enabled --quiet "$dm" 2>/dev/null; then
            sudo systemctl disable "$dm" >/dev/null 2>&1 && note "Disabled $dm (SDDM replaces it)"
        fi
    done
    local svc
    for svc in NetworkManager bluetooth power-profiles-daemon sddm fstrim.timer lennox-autoupdate.timer; do
        if sudo systemctl enable "$svc" >/dev/null 2>&1; then ok "$svc"; else warn "Could not enable $svc"; fi
    done
    sudo timedatectl set-ntp true >/dev/null 2>&1
    systemctl --user enable pipewire.socket pipewire-pulse.socket wireplumber.service >/dev/null 2>&1
    ok "PipeWire sound for your user"
    # GameMode needs this group to raise game priority
    $WANT_GAMING && sudo usermod -aG gamemode "$USER" 2>/dev/null
}

install_dotfiles() {
    step "Installing Lennox into your home folder"
    mkdir -p "$BACKUP"
    local keep_file
    keep_file="$(mktemp)"
    printf '/%s\n' "${KEEP_IF_EXISTS[@]}" | grep -v '^/#' > "$keep_file"

    # Everything except the keep-list; replaced files go to the backup folder
    rsync -a --backup --backup-dir="$BACKUP" --exclude="__pycache__/" --exclude-from="$keep_file" "$DOTFILES/" "$HOME/" \
        || die "Copying the Lennox files failed."
    # The keep-list only where nothing exists yet
    rsync -a --ignore-existing --exclude='__pycache__/' --include='*/' --include-from="$keep_file" --exclude='*' "$DOTFILES/" "$HOME/"
    rm -f "$keep_file"

    if [[ -n "$(find "$BACKUP" -type f 2>/dev/null | head -n1)" ]]; then
        ok "Your previous configs are backed up in $BACKUP"
    else
        rmdir "$BACKUP" 2>/dev/null
    fi
    chmod +x "$HOME"/.local/bin/lennox* 2>/dev/null
    # The sound packs are synthesized locally (pure Python, about a second)
    "$HOME/.local/bin/lennox-sound-fx" make >/dev/null 2>&1 || true
    # Your profile picture (painted initials until you pick one), for the login and lock screens
    "$HOME/.local/bin/lennox-profile" ensure >/dev/null 2>&1 || true
    echo "$REPO" > "$HOME/.config/lennox/repo"
    lennox_version > "$HOME/.config/lennox/version"
    ok "Configs and lennox-* commands installed"
}

download_wallpapers() {
    step "Wallpapers (the ML4W collection)"
    local dir="$HOME/.config/lennox/wallpapers" tmp
    mkdir -p "$dir"
    if [[ -f "$dir/default.jpg" ]]; then
        ok "Already there"
        [[ -d "$dir/lennox" ]] || paint_wallpapers
        return 0
    fi
    tmp="$(mktemp -d)"
    if git clone --depth 1 --filter=blob:none --sparse https://github.com/mylinuxforwork/dotfiles.git "$tmp/ml4w" >/dev/null 2>&1 \
        && git -C "$tmp/ml4w" sparse-checkout set dotfiles/.config/ml4w/wallpapers >/dev/null 2>&1 \
        && compgen -G "$tmp/ml4w/dotfiles/.config/ml4w/wallpapers/*" >/dev/null; then
        cp -n "$tmp/ml4w/dotfiles/.config/ml4w/wallpapers/"* "$dir/"
        ok "$(find "$dir" -type f | wc -l) wallpapers in $dir"
    elif git clone --depth 1 https://github.com/mylinuxforwork/wallpaper.git "$tmp/wallpaper" >/dev/null 2>&1; then
        find "$tmp/wallpaper" -maxdepth 2 -type f \( -iname '*.jpg' -o -iname '*.png' \) -exec cp -n {} "$dir/" \;
        ok "$(find "$dir" -type f | wc -l) wallpapers in $dir"
    else
        warn "Could not download the ML4W wallpapers. Using a plain gradient; add your own to $dir."
    fi
    rm -rf "$tmp"
    paint_wallpapers
}

paint_wallpapers() {
    # The Lennox pack: painted locally, so it works offline too
    if "$HOME/.local/bin/lennox-wallpapers" make >/dev/null 2>&1; then
        ok "Lennox wallpaper pack painted ($dir/lennox)"
    else
        warn "Could not paint the Lennox wallpapers (Lennox Settings > Wallpaper > Paint to retry)"
    fi
}

setup_shell() {
    step "Terminal: zsh + Oh My Posh"
    if [[ "$(getent passwd "$USER" | cut -d: -f7)" != "/usr/bin/zsh" ]]; then
        sudo chsh -s /usr/bin/zsh "$USER" >/dev/null && ok "zsh is now your shell" || warn "Could not switch to zsh (run: chsh -s /usr/bin/zsh)"
    else
        ok "zsh already your shell"
    fi
}

personalize() {
    step "Personal settings"
    export PATH="$HOME/.local/bin:$PATH"

    # Keyboard layout from the Arch install
    local layout variant vc
    layout="$(localectl status 2>/dev/null | awk -F': *' '/X11 Layout/ {print $2}')"
    variant="$(localectl status 2>/dev/null | awk -F': *' '/X11 Variant/ {print $2}')"
    if [[ -z "$layout" ]]; then
        vc="$(localectl status 2>/dev/null | awk -F': *' '/VC Keymap/ {print $2}')"
        layout="${vc%%-*}"
        [[ "$layout" == "uk" ]] && layout="gb"
        [[ "$layout" == "n/a" || -z "$layout" ]] && layout="us"
    fi
    if [[ "$MODE" == "install" ]]; then
        lennox-set input.kb_layout "$layout" --no-apply >/dev/null
        lennox-set input.kb_variant "$variant" --no-apply >/dev/null
        lennox-set touchpad.gestures "$IS_LAPTOP" --no-apply >/dev/null
        ok "Keyboard layout: $layout${variant:+ ($variant)}"
    fi

    # Zen Browser is the default browser (first install only, so a browser
    # you picked later in Lennox Settings stays picked)
    if [[ "$MODE" == "install" ]] && flatpak info app.zen_browser.zen >/dev/null 2>&1; then
        xdg-settings set default-web-browser app.zen_browser.zen.desktop 2>/dev/null
        lennox-set apps.browser "flatpak run app.zen_browser.zen" --no-apply >/dev/null
        ok "Zen Browser is your default browser"
    fi
    # Once: installs from before the Lennox bar existed move to it (picking
    # an ML4W bar again later in Lennox Settings sticks)
    local marker="$HOME/.config/lennox/.new-bar-done"
    if [[ ! -f "$marker" ]]; then
        [[ "$(lennox-get bar.style)" == "modern" ]] && lennox-set bar.style lennox --no-apply >/dev/null \
            && ok "Switched to the new Lennox bar (the ML4W bars are still in Lennox Settings > Bar)"
        touch "$marker"
    fi
    # Once: the speed pass (lighter blur, solid unfocused windows). Undo
    # any time with `lennox-speed undo`.
    marker="$HOME/.config/lennox/.speed-v1-done"
    if [[ ! -f "$marker" ]]; then
        lennox-speed apply >/dev/null 2>&1 && ok "Snappier desktop: lighter blur (undo: lennox-speed undo)"
        touch "$marker"
    fi
    # Once: the clean microphone (noise suppression, echo cancelling, steady
    # volume). Turning it off later in Lennox Settings > Sound sticks.
    marker="$HOME/.config/lennox/.clean-mic-done"
    if [[ ! -f "$marker" ]]; then
        "$HOME/.local/bin/lennox-sound" clean-mic setup && ok "Clean microphone on (noise suppression and echo cancelling)"
        # A mic left above 100% (older Lennox allowed 150%) only adds hiss
        "$HOME/.local/bin/lennox-sound" fix >/dev/null 2>&1
        touch "$marker"
    fi
    # Once: Bluetooth headphones stay in full quality (the laptop mic is used
    # for calls), and HDMI never takes over the sound by itself
    # Once: the new sleep wind-down starts at 23:00 (was 23:30)
    marker="$HOME/.config/lennox/.winddown-v2-done"
    if [[ ! -f "$marker" ]]; then
        [[ "$(lennox-get night.winddown_time)" == "23:30" ]] && lennox-set night.winddown_time 23:00 --no-apply >/dev/null
        touch "$marker"
    fi
    # Once: a fast DNS for the whole laptop (Lennox tests Cloudflare, Google and Quad9 from this network and picks the quickest)
    marker="$HOME/.config/lennox/.fast-dns-v2-done"
    if [[ ! -f "$marker" ]]; then
        if ui_spin "Finding the fastest DNS" "$HOME/.local/bin/lennox-net" dns set fastest; then
            ok "Fast DNS on every wired and Wi-Fi connection (undo: Settings > Wi-Fi & Bluetooth > DNS > Automatic)"
        else
            note "No fast DNS set (no connection to test with): lennox-net dns set fastest, later"
        fi
        touch "$marker"
    fi
    # Once: simple sound (only the laptop and Bluetooth headphones) and no extra processed microphone:
    # Discord cleans the voice itself, and two cleaners together make calls sound bad
    marker="$HOME/.config/lennox/.simple-sound-done"
    if [[ ! -f "$marker" ]]; then
        "$HOME/.local/bin/lennox-sound" simplify on >/dev/null 2>&1
        ok "Simple sound: only the laptop and Bluetooth headphones; calls sound natural (undo: lennox-sound simplify off)"
        touch "$marker"
    fi
    # Once: a processor limit of 95 (short boosts are normal), and the Cool profile that trims the spikes
    marker="$HOME/.config/lennox/.heat-v2-done"
    if [[ ! -f "$marker" ]]; then
        [[ "$(lennox-get care.heat_cpu)" == 92 ]] && lennox-set care.heat_cpu 95 --no-apply >/dev/null
        [[ "$(lennox-get fan.profile)" == normal ]] && lennox-set fan.profile cool >/dev/null 2>&1
        ok "Heat alerts wait for 2 minutes of real heat; the Cool profile trims the short spikes"
        touch "$marker"
    fi
    # Once: the Lennox Files app becomes the file manager (Nautilus stays installed: "Open in GNOME Files")
    marker="$HOME/.config/lennox/.lennox-apps-v1-done"
    if [[ ! -f "$marker" ]]; then
        [[ "$(lennox-get apps.filemanager)" == nautilus ]] && lennox-set apps.filemanager lennox-files --no-apply >/dev/null
        ok "New Lennox apps: Files (SUPER + E), Wi-Fi and Bluetooth (click their icons in the bar)"
        touch "$marker"
    fi
    # Once: headphones never start in call mode, microphones never sleep (needs the sound system restarted)
    marker="$HOME/.config/lennox/.audio-v2-done"
    if [[ ! -f "$marker" ]]; then
        "$HOME/.local/bin/lennox-sound" defaults >/dev/null 2>&1
        systemctl --user restart wireplumber >/dev/null 2>&1
        ok "Bluetooth headphones start in full quality; microphones stay awake"
        touch "$marker"
    fi
    marker="$HOME/.config/lennox/.sound-defaults-done"
    if [[ ! -f "$marker" ]]; then
        "$HOME/.local/bin/lennox-sound" defaults && ok "Bluetooth headphones stay in full quality during calls"
        touch "$marker"
    fi
    xdg-mime default lennox-files.desktop inode/directory 2>/dev/null
    xdg-mime default lennox-cad.desktop image/vnd.dxf application/dxf 2>/dev/null
    xdg-mime default org.gnome.Loupe.desktop image/png image/jpeg image/webp image/gif 2>/dev/null
    xdg-mime default mpv.desktop video/mp4 video/x-matroska video/webm 2>/dev/null
    xdg-mime default org.gnome.TextEditor.desktop text/plain 2>/dev/null
    xdg-mime default org.gnome.Papers.desktop application/pdf 2>/dev/null
    xdg-mime default org.gnome.FileRoller.desktop application/zip application/x-7z-compressed application/vnd.rar \
        application/x-tar application/x-compressed-tar 2>/dev/null
    xdg-mime default io.bassi.Amberol.desktop audio/mpeg audio/flac audio/ogg audio/x-wav audio/mp4 2>/dev/null
    xdg-mime default org.onlyoffice.desktopeditors.desktop application/vnd.openxmlformats-officedocument.wordprocessingml.document \
        application/vnd.openxmlformats-officedocument.presentationml.presentation \
        application/vnd.openxmlformats-officedocument.spreadsheetml.sheet 2>/dev/null
    xdg-user-dirs-update 2>/dev/null

    # Minecraft (Prism Launcher) on the GTX 1650
    if $HAS_NVIDIA && $WANT_GAMING; then
        local cfg="$HOME/.local/share/PrismLauncher/prismlauncher.cfg"
        mkdir -p "$(dirname "$cfg")"
        if ! grep -qs '^UseDiscreteGpu=' "$cfg"; then
            echo "UseDiscreteGpu=true" >> "$cfg"
            ok "Minecraft runs on the NVIDIA GPU (Prism Launcher)"
        fi
    fi
    $HAS_NVIDIA && note "Steam games: Proton games pick the NVIDIA GPU by themselves; for native games add 'prime-run %command%' to launch options."
}

first_theme() {
    step "Building your theme from the wallpaper"
    export PATH="$HOME/.local/bin:$PATH"
    lennox-apply --no-reload all >/dev/null 2>&1 || warn "lennox-apply reported a problem"
    # A fresh install starts on the Lennox 2.0 wallpaper (an existing choice is kept)
    local cache="${XDG_CACHE_HOME:-$HOME/.cache}/lennox/wallpaper" orbit="$HOME/.config/lennox/wallpapers/lennox/lennox-orbit.jpg"
    if [[ ! -s "$cache/current" && -f "$orbit" ]]; then
        mkdir -p "$cache" && echo "$orbit" > "$cache/current"
    fi
    if lennox-wallpaper --restore --quiet --no-reload >/dev/null 2>&1; then
        ok "Colors, lock screen and login screen match the wallpaper"
    else
        warn "Theming will finish on first login"
    fi
}

summary() {
    if [[ "$MODE" == "install" ]]; then ui_done "Lennox is installed"; else ui_done "Lennox is up to date ($(lennox_version))"; fi
    if [[ "$MODE" == "install" ]]; then
        cat <<EOF

  After the restart, pick ${bold}Lennox (Hyprland)${reset} on the login screen.
  ${bold}SUPER + I${reset}        Lennox Settings (control everything from here)
  ${bold}SUPER + N${reset}        quick panel      ${bold}SUPER + SPACE${reset}  apps
  ${bold}SUPER + CTRL + K${reset} all shortcuts    ${bold}lennox doctor${reset}  health check

  Log: $LOGFILE
EOF
        ask "Restart now?" Y && sudo systemctl reboot
    else
        echo
        echo "  ${bold}Log out and back in${reset} to load everything (or press ${bold}SUPER + SHIFT + R${reset})."
        echo "  ${dim}Log: $LOGFILE${reset}"
    fi
}

# ---------------------------------------------------------------- main

if [[ -z "${LENNOX_BANNER_DONE:-}" ]]; then
    if [[ "$MODE" == "update" ]]; then
        ui_banner "upgrade" "$(cat "$HOME/.config/lennox/version" 2>/dev/null || echo '?') -> $(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$DOTFILES/.local/share/lennox/python/lennox/__init__.py")"
    else
        ui_banner "installer" "Hyprland for Arch, in the spirit of ML4W"
    fi
fi
note "log: $LOGFILE"

preflight
detect_hardware

# Your settings, tweaks and wallpaper from a Lennox backup (--restore FILE)
restore_backup() {
    [[ -n "$RESTORE_FILE" ]] || return 0
    step "Restoring your backup"
    if "$HOME/.local/bin/lennox-backup" restore "$RESTORE_FILE" --no-apply; then
        ok "Restored from ${RESTORE_FILE##*/}"
    else
        warn "Couldn't restore ${RESTORE_FILE##*/}: Lennox Settings > Backup can try again"
    fi
}

# The version in the files being installed (lennox/__init__.py)
lennox_version() {
    sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$DOTFILES/.local/share/lennox/python/lennox/__init__.py"
}

if [[ "$MODE" == "update" ]]; then
    old_version="$(cat "$HOME/.config/lennox/version" 2>/dev/null)"
    install_new_packages
    install_system_files
    setup_sddm
    $HAS_NVIDIA && setup_nvidia
    setup_thermal
    setup_care
    install_dotfiles
    setup_grubtheme
    build_fast
    build_browser
    restore_backup
    dir="$HOME/.config/lennox/wallpapers"
    step "Lennox wallpaper pack (new designs only)"; paint_wallpapers
    personalize
    first_theme
    if [[ "$old_version" != "$(lennox_version)" ]]; then
        step "What's new (Lennox ${old_version:-?} → $(lennox_version))"
        "$HOME/.local/bin/lennox-whatsnew" show --since "$old_version"
        # In a desktop session the notification comes now, otherwise at the next login
        [[ -n "${WAYLAND_DISPLAY:-}" ]] && (setsid -f "$HOME/.local/bin/lennox-whatsnew" check >/dev/null 2>&1 &)
    fi
    summary
    exit 0
fi

choose
configure_pacman
install_packages
install_aur
install_flatpaks
setup_nvidia
setup_thermal
install_system_files
setup_care
setup_snapshots
setup_sddm
enable_services
install_dotfiles
build_fast
build_browser
restore_backup
download_wallpapers
setup_shell
personalize
first_theme
setup_grubtheme
"$HOME/.local/bin/lennox-whatsnew" seen       # a fresh install has nothing "new" to announce
summary
