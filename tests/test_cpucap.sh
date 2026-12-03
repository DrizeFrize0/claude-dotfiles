#!/usr/bin/env bash
# The root helper behind the fan profiles writes only the two power limits. Run: bash tests/test_cpucap.sh
SP="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$SP/../setup/system/usr/local/bin/lennox-cpucap"
fail=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }
T="$(mktemp -d)"; echo 0 > "$T/no_turbo"; echo 100 > "$T/max_perf_pct"
export LENNOX_CPUCAP_STATE="$T/state" LENNOX_CALM_FLAG="$T/run/calm" LENNOX_CALM_STEP=0.2
run() { LENNOX_PSTATE_DIR="$T" bash "$TOOL" "$@"; }
run silent; check "silent: turbo off, 60%" "[ \"\$(cat $T/no_turbo)\" = 1 ] && [ \"\$(cat $T/max_perf_pct)\" = 60 ]"
run cool;   check "cool: turbo on, 80%" "[ \"\$(cat $T/no_turbo)\" = 0 ] && [ \"\$(cat $T/max_perf_pct)\" = 80 ]"
run turbo;  check "turbo: turbo on, 100%" "[ \"\$(cat $T/no_turbo)\" = 0 ] && [ \"\$(cat $T/max_perf_pct)\" = 100 ]"
run normal; check "normal: 90%" "[ \"\$(cat $T/max_perf_pct)\" = 90 ]"
check "anything else is refused and changes nothing" "! LENNOX_PSTATE_DIR=$T bash $TOOL rm-rf 2>/dev/null && [ \"\$(cat $T/max_perf_pct)\" = 90 ]"
mkdir -p "$T/cpu/cpu0/cpufreq"; echo performance > "$T/cpu/cpu0/cpufreq/energy_performance_preference"
LENNOX_CPU_DIR="$T/cpu" run cool; check "cool: boost preference follows" "[ \"\$(cat $T/cpu/cpu0/cpufreq/energy_performance_preference)\" = balance_power ]"
PL="$(mktemp -d)"; echo quiet > "$PL/platform_profile"; echo "cool quiet balanced performance" > "$PL/platform_profile_choices"
LENNOX_PLATFORM_DIR="$PL" run cool; check "cool: the laptop's firmware cool fan curve" "[ \"\$(cat $PL/platform_profile)\" = cool ]"
LENNOX_PLATFORM_DIR="$PL" run turbo; check "turbo: firmware performance" "[ \"\$(cat $PL/platform_profile)\" = performance ]"
H="$(mktemp -d)"; mkdir -p "$H/hwmon3" "$H/hwmon4"; echo hp > "$H/hwmon3/name"; echo 2 > "$H/hwmon3/pwm1_enable"; echo coretemp > "$H/hwmon4/name"; echo 2 > "$H/hwmon4/pwm1_enable"
LENNOX_HWMON_DIR="$H" bash "$TOOL" fan-max; check "fan-max: HP fan to full speed, others untouched" "[ \"\$(cat $H/hwmon3/pwm1_enable)\" = 0 ] && [ \"\$(cat $H/hwmon4/pwm1_enable)\" = 2 ]"
LENNOX_HWMON_DIR="$H" bash "$TOOL" fan-auto; check "fan-auto: back to the laptop's own curve" "[ \"\$(cat $H/hwmon3/pwm1_enable)\" = 2 ]"
# Calm start: no turbo while everything starts, then the saved profile
run cool; check "the chosen profile is saved (it survives restarts)" "[ \"\$(cat $T/state/cpu-profile)\" = cool ]"
run calm 2 & sleep 0.6
check "calm start: turbo off, 60%" "[ \"\$(cat $T/no_turbo)\" = 1 ] && [ \"\$(cat $T/max_perf_pct)\" = 60 ]"
run turbo; check "a profile chosen during calm start is saved, not applied yet" "[ \"\$(cat $T/state/cpu-profile)\" = turbo ] && [ \"\$(cat $T/max_perf_pct)\" = 60 ]"
run calm 1; check "a second calm start doesn't start another" "[ \"\$(pgrep -fc 'lennox-cpucap calm')\" -le 1 ]"
wait
check "after calm start: the saved profile (turbo)" "[ \"\$(cat $T/no_turbo)\" = 0 ] && [ \"\$(cat $T/max_perf_pct)\" = 100 ] && [ ! -e $T/run/calm ]"
echo 70 > "$T/max_perf_pct"; run restore; check "restore puts the saved profile back" "[ \"\$(cat $T/max_perf_pct)\" = 100 ]"
echo "999999 0" > "$T/run/calm"; run normal; check "a calm start that died doesn't block profiles" "[ \"\$(cat $T/max_perf_pct)\" = 90 ]"
# Heat guard: trims the top speed when hot, gives it back when cool, never past the profile
echo 100 > "$T/max_perf_pct"; echo turbo > "$T/state/cpu-profile"; rm -f "$T/run/calm"
g() { LENNOX_TEMP_FILE="$T/temp" LENNOX_GUARD_ROUNDS="$1" LENNOX_GUARD_STEP=0 run guard; }
echo 99000 > "$T/temp"; g 1; check "guard: 99 degrees in Turbo -> trimmed hard (100 -> 90)" "[ \"\$(cat $T/max_perf_pct)\" = 90 ]"
echo 92000 > "$T/temp"; g 2; check "guard: 92 degrees -> a little more (90 -> 82)" "[ \"\$(cat $T/max_perf_pct)\" = 82 ]"
echo 85000 > "$T/temp"; g 3; check "guard: between 80 and 90 it holds" "[ \"\$(cat $T/max_perf_pct)\" = 82 ]"
echo 70000 > "$T/temp"; g 20; check "guard: cool again -> back to full Turbo, not past it" "[ \"\$(cat $T/max_perf_pct)\" = 100 ]"
echo cool > "$T/state/cpu-profile"; g 1; check "guard: never above the profile (Cool = 80%)" "[ \"\$(cat $T/max_perf_pct)\" = 80 ]"
echo 100000 > "$T/temp"; echo turbo > "$T/state/cpu-profile"; echo 55 > "$T/max_perf_pct"; g 5
check "guard: never below 50%" "[ \"\$(cat $T/max_perf_pct)\" = 50 ]"
echo "$$ $(( $(date +%s) + 60 ))" > "$T/run/calm"; echo "1 $(( $(date +%s) + 60 ))" > /dev/null
echo 60 > "$T/max_perf_pct"; echo 70000 > "$T/temp"
(exec -a lennox-cpucap sleep 3) & cp_pid=$!; echo "$cp_pid $(( $(date +%s) + 60 ))" > "$T/run/calm"
g 3; check "guard: leaves a calm start alone" "[ \"\$(cat $T/max_perf_pct)\" = 60 ]"
kill "$cp_pid" 2>/dev/null; rm -f "$T/run/calm"
# Game mode: the guard acts earlier (hot = 86) and may go lower (floor 40); a heat log is written
mkdir -p "$T/modes"; : > "$T/modes/game"; export LENNOX_MODES_GLOB="$T/modes/game"
echo 100 > "$T/max_perf_pct"; echo turbo > "$T/state/cpu-profile"; echo 88000 > "$T/temp"; g 1
check "guard in game mode: 88 degrees is already hot (100 -> 96)" "[ \"\$(cat $T/max_perf_pct)\" = 96 ]"
echo 92000 > "$T/temp"; echo 45 > "$T/max_perf_pct"; g 6
check "guard in game mode: may go down to 40%" "[ \"\$(cat $T/max_perf_pct)\" = 40 ]"
echo 78000 > "$T/temp"; echo 50 > "$T/max_perf_pct"; g 1
check "guard in game mode: 78 degrees is not cool yet (holds)" "[ \"\$(cat $T/max_perf_pct)\" = 50 ]"
rm -f "$T/modes/game"; echo 88000 > "$T/temp"; echo 100 > "$T/max_perf_pct"; g 1
check "guard outside game mode: 88 degrees is fine" "[ \"\$(cat $T/max_perf_pct)\" = 100 ]"
mkdir -p "$T/bin"; printf '#!/bin/sh\necho "71, 1500, 38.5, 99, 0x0000000000000000"\n' > "$T/bin/nvidia-smi"; chmod +x "$T/bin/nvidia-smi"
rm -f "$T/heat.log"; echo 91000 > "$T/temp"; echo 100 > "$T/max_perf_pct"
PATH="$T/bin:$PATH" LENNOX_HEAT_LOG="$T/heat.log" g 1; sleep 0.6; PATH="$T/bin:$PATH" LENNOX_HEAT_LOG="$T/heat.log" g 1
check "heat log: time, processor temperature, speed limit and graphics card on one line" "grep -Eq '^[0-9:]{8} cpu=91 cap=[0-9]+ game=0 gpu=71,1500,38.5,99,0x0000000000000000$' $T/heat.log"
printf '#!/bin/sh\nsleep 30\n' > "$T/bin/nvidia-smi"; rm -f "$T/heat.log" "$T/heat.log.gpu"
start=$(date +%s); PATH="$T/bin:$PATH" LENNOX_LOG_EVERY=1 LENNOX_HEAT_LOG="$T/heat.log" g 2; took=$(( $(date +%s) - start ))
check "heat log: a hung graphics driver doesn't stall the guard (nvidia-smi stuck for 30 s)" "[ $took -le 2 ] && [ \"\$(wc -l < $T/heat.log)\" = 2 ]"
pkill -f "$T/bin/nvidia-smi" 2>/dev/null; yes "00:00:00 cpu=50 cap=100 game=0 gpu=none" | head -650 > "$T/heat.log"
LENNOX_HEAT_LOG="$T/heat.log" g 1
check "heat log: kept short (trimmed to the last 300 lines)" "[ \"\$(wc -l < $T/heat.log)\" -le 310 ]"
unset LENNOX_MODES_GLOB
echo 70000 > "$T/temp"; echo performance > "$T/cpu/cpu0/cpufreq/energy_performance_preference"
LENNOX_CPU_DIR="$T/cpu" run turbo; check "turbo: boosts when there's work, not all the time (balance_performance)" "[ \"\$(cat $T/cpu/cpu0/cpufreq/energy_performance_preference)\" = balance_performance ]"
rm -rf "$T" "$H"; exit $fail
