#!/usr/bin/env bash
# lennox-grubtheme on a fake system: enable edits /etc/default/grub safely, disable puts it back.
# Run: bash tests/test_grubtheme.sh
S="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../dotfiles/.local/bin/lennox-grubtheme"
T="$(mktemp -d)"; fail=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }
mkdir -p "$T/root/etc/default" "$T/root/boot/grub" "$T/bin"
cat > "$T/root/etc/default/grub" <<'G'
# GRUB boot loader configuration
GRUB_DEFAULT=0
GRUB_TIMEOUT=0
GRUB_DISTRIBUTOR="Arch"
GRUB_CMDLINE_LINUX_DEFAULT="loglevel=3 quiet memmap=1M\$0x20d900000"
GRUB_CMDLINE_LINUX=""
GRUB_TIMEOUT_STYLE=hidden
GRUB_TERMINAL_OUTPUT=console
#GRUB_THEME="/path/to/gfxtheme"
#GRUB_DISABLE_OS_PROBER=false
G
cp "$T/root/etc/default/grub" "$T/original"
printf '#!/bin/sh\necho "mkconfig $*" >> %s/log\n' "$T" > "$T/bin/grub-mkconfig"; chmod +x "$T/bin/grub-mkconfig"
export PATH="$T/bin:$PATH" LENNOX_ROOT="$T/root" LENNOX_SUDO="" LENNOX_LOGO_DIR=/nonexistent LENNOX_COLORS="$T/colors.json"
echo '{"primary": "#ff7a59"}' > "$T/colors.json"
G="$T/root/etc/default/grub"

out="$(bash "$S" enable)"
check "enable without --yes only shows the plan" "grep -q 'Run again with --yes' <<<\"\$out\" && cmp -s $G $T/original"
out="$(bash "$S" enable --yes)"
check "a backup of the original is kept" "cmp -s $G.lennox-theme-backup $T/original"
check "the theme is set (the commented example line is replaced, not duplicated)" \
    "[ \$(grep -c 'GRUB_THEME' $G) = 1 ] && grep -qx 'GRUB_THEME=\"/boot/grub/themes/lennox/theme.txt\"' $G"
check "entries are called Lennox" "grep -qx 'GRUB_DISTRIBUTOR=\"Lennox\"' $G"
check "a hidden 0 s menu now shows for 5 s" "grep -qx 'GRUB_TIMEOUT=\"5\"' $G && grep -qx 'GRUB_TIMEOUT_STYLE=\"menu\"' $G"
check "Lennox only: no other OS is looked for (os-prober stays off)" "grep -qx '#GRUB_DISABLE_OS_PROBER=false' $G && ! grep -q '^GRUB_DISABLE_OS_PROBER' $G"
check "the text-only output is switched off" "grep -qx '#GRUB_TERMINAL_OUTPUT=console' $G"
check "the kernel line (with the bad-RAM block) is untouched" "grep -qF 'memmap=1M\\\$0x20d900000' $G"
check "the menu is rebuilt" "grep -q 'mkconfig -o $T/root/boot/grub/grub.cfg' $T/log"
D="$T/root/boot/grub/themes/lennox"
check "theme files are there" "[ -s $D/theme.txt ] && [ -s $D/background.png ] && [ -s $D/select_c.png ] && [ -s $D/icons/lennox.png ] && [ -s $D/icons/memtest86.png ] && [ ! -e $D/icons/windows.png ]"
check "the accent color comes from the desktop colors" "grep -q '#ff7a59' $D/theme.txt"
if command -v grub-mkfont >/dev/null; then
    check "fonts are built and named in theme.txt" "[ -s $D/lennox-24.pf2 ] && grep -q 'item_font = \"Lennox Regular 24\"' $D/theme.txt"
fi
out="$(bash "$S" status)"
check "status says it is on" "grep -q 'Lennox theme:    on' <<<\"\$out\""
bash "$S" enable --yes >/dev/null
check "enabling twice keeps the first backup and one theme line" "cmp -s $G.lennox-theme-backup $T/original && [ \$(grep -c '^GRUB_THEME=' $G) = 1 ]"
echo '{"primary": "#33cc99"}' > "$T/colors.json"
bash "$S" restyle >/dev/null
check "restyle repaints in the new accent" "grep -q '#33cc99' $D/theme.txt"
out="$(bash "$S" disable)"
check "disable needs --yes" "[ -d $D ]"
bash "$S" disable --yes >/dev/null
check "disable restores the original exactly and removes the theme" "cmp -s $G $T/original && [ ! -e $D ] && [ ! -e $G.lennox-theme-backup ]"
out="$(LENNOX_ROOT=$T/none bash "$S" status)"
check "no GRUB: says so" "grep -q 'does not boot with GRUB' <<<\"\$out\""
[ "$fail" = 0 ] && echo "OK grubtheme" || echo "FAILED grubtheme"
exit "$fail"
