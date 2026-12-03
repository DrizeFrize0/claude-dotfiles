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
rm -rf "$T" "$H"; exit $fail
