#!/usr/bin/env bash
# lennox-sound: Bluetooth config, mic-awake config and the guard, against a fake pactl.
# Run: bash tests/test_sound_guard.sh
SP="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$SP/../dotfiles/.local/bin/lennox-sound"
fail=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }

T="$(mktemp -d)"; mkdir -p "$T/bin" "$T/cfg" "$T/run"
# A fake sound server: state in files, every call logged
cat > "$T/bin/pactl" <<'PACTL'
#!/bin/bash
echo "pactl $*" >> "$FAKE/calls"
case "$*" in
    "-f json list cards") cat "$FAKE/cards.json" ;;
    "get-default-source") cat "$FAKE/default-source" 2>/dev/null ;;
    "list short sources") cat "$FAKE/sources" ;;
    "-f json list sinks") cat "$FAKE/sinks.json" 2>/dev/null || echo '[]' ;;
    "-f json list sources") cat "$FAKE/sources.json" 2>/dev/null || echo '[]' ;;
    "info") exit 0 ;;
    *) exit 0 ;;
esac
PACTL
chmod +x "$T/bin/pactl"
export FAKE="$T" PATH="$T/bin:$PATH" XDG_CONFIG_HOME="$T/cfg" XDG_RUNTIME_DIR="$T/run" HOME="$T"
run() { bash "$TOOL" "$@" 2>&1; }

# 1. configs
run bluetooth hifi >/dev/null
BT="$T/cfg/wireplumber/wireplumber.conf.d/61-lennox-bluetooth.conf"
check "hifi: no call-mode roles (a2dp only)" "grep -q 'bluez5.roles = \[ a2dp_sink a2dp_source \]' $BT"
check "hifi: no autoswitch" "grep -q 'autoswitch-to-headset-profile = false' $BT"
check "hifi: SBC-XQ on" "grep -q 'bluez5.enable-sbc-xq = true' $BT"
check "mic never sleeps" "grep -q 'session.suspend-timeout-seconds = 0' $T/cfg/wireplumber/wireplumber.conf.d/64-lennox-mic-awake.conf"
run bluetooth headset-mic >/dev/null
check "headset-mic mode removes the roles file" "[ ! -f $BT ]"
run bluetooth hifi >/dev/null

# 2. headphones in call mode -> music mode
cat > "$T/cards.json" <<'JSON'
[{"name":"bluez_card.AA_BB","active_profile":"headset-head-unit-msbc","profiles":{
  "a2dp-sink-sbc":{"priority":16,"available":true},"a2dp-sink-sbc_xq":{"priority":18,"available":true},
  "headset-head-unit":{"priority":30,"available":true}}}]
JSON
echo "alsa_input.pci.analog-stereo" > "$T/default-source"
printf '1\talsa_input.pci.analog-stereo\tm\ts16\n' > "$T/sources"
: > "$T/calls"
run guard once >/dev/null
check "call mode -> best A2DP (sbc_xq)" "grep -q 'set-card-profile bluez_card.AA_BB a2dp-sink-sbc_xq' $T/calls"
check "no mute change when not logging in" "! grep -q set-source-mute $T/calls"

# 3. login unmutes the mic
: > "$T/calls"; run guard once login >/dev/null
check "login: mic unmuted" "grep -q 'set-source-mute @DEFAULT_SOURCE@ 0' $T/calls"

# 4. default mic is a speaker's loopback -> a real mic
echo "alsa_output.pci.analog-stereo.monitor" > "$T/default-source"
printf '0\talsa_output.pci.analog-stereo.monitor\tm\n1\talsa_input.pci.analog-stereo\tm\n' > "$T/sources"
: > "$T/calls"; run guard once >/dev/null
check "monitor as default mic -> real mic" "grep -q 'set-default-source alsa_input.pci.analog-stereo' $T/calls"

# 5. clean mic on: it becomes the default mic instead
touch "$T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf" 2>/dev/null || { mkdir -p "$T/cfg/pipewire/pipewire.conf.d"; touch "$T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf"; }
printf '0\talsa_output.pci.analog-stereo.monitor\tm\n1\tlennox_clean_mic\tm\n' > "$T/sources"
: > "$T/calls"; run guard once >/dev/null
check "clean mic exists: it becomes the default" "grep -q 'set-default-source lennox_clean_mic' $T/calls"

# 6. a healthy setup is left alone (headphones already in music mode)
sed -i 's/"active_profile":"headset-head-unit-msbc"/"active_profile":"a2dp-sink-sbc_xq"/' "$T/cards.json"
echo "lennox_clean_mic" > "$T/default-source"
: > "$T/calls"; run guard once >/dev/null
check "healthy: nothing changed" "! grep -q 'set-default-source\|set-card-profile' $T/calls"

# 7. simple sound: only the laptop and Bluetooth
cat > "$T/sinks.json" <<'JSON'
[{"name":"alsa_output.speaker","description":"Speaker"},{"name":"bluez_output.AA","description":"WH-1000XM4"}]
JSON
cat > "$T/sources.json" <<'JSON'
[{"name":"alsa_input.dmic","description":"Digital Microphone"},{"name":"alsa_output.speaker.monitor","description":"Monitor of Speaker"}]
JSON
mkdir -p "$T/cfg/pipewire/pipewire.conf.d"; touch "$T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf"
SIMPLE="$T/cfg/wireplumber/wireplumber.conf.d/65-lennox-simple.conf"
OUT="$(run simplify on)"
check "simplify on: writes the rules" "[ -f $SIMPLE ]"
check "hides the graphics chip's HDMI audio (both spellings of the switch)" "grep -q 'device.vendor.id = \"10de\"' $SIMPLE && grep -q 'device.disabled = true' $SIMPLE && grep -q 'device.disable = true' $SIMPLE"
check "hides HDMI/DisplayPort outputs and the jack microphone" "grep -q 'HDMI|DisplayPort' $SIMPLE && grep -q 'Headset|Headphones' $SIMPLE && grep -q 'node.disabled = true' $SIMPLE"
check "turns off the extra processed (clean) microphone" "[ ! -f $T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf ]"
check "lists the outputs and microphones you can pick (no monitors)" "grep -q 'Speaker' <<<\"\$OUT\" && grep -q 'WH-1000XM4' <<<\"\$OUT\" && grep -q 'Digital Microphone' <<<\"\$OUT\" && ! grep -q 'Monitor of' <<<\"\$OUT\""
check "status says on" "run simplify status | head -1 | grep -q 'Simple sound: on'"
run simplify off >/dev/null
check "simplify off: the rules are gone" "[ ! -f $SIMPLE ] && run simplify status | head -1 | grep -q 'off'"
check "the Bluetooth configuration from before is still there" "[ -f $BT ]"

# 6. mic test: a fake recorder writes a voice at a set loudness; the test judges it and sets the level
cat > "$T/bin/pw-record" <<'REC'
#!/bin/bash
echo "pw-record $*" >> "$FAKE/calls"
python3 - "${@: -1}" "$FAKE_LEVEL" <<'PY'
import math, struct, sys, wave
out, level = sys.argv[1], sys.argv[2]
amp = 40000 if level == "clip" else 32767 * 10 ** (float(level) / 20) * 1.414
w = wave.open(out, "wb")
w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
frames = []
for i in range(48000):
    talking = (i // 4800) % 2 == 0                     # talk, pause, talk...
    v = amp * math.sin(i * 2 * math.pi * 220 / 48000) if talking else float(sys.argv[3] if len(sys.argv) > 3 else 20) * math.sin(i)
    frames.append(max(-32768, min(32767, int(v))))
w.writeframes(struct.pack("<%dh" % len(frames), *frames))
w.close()
PY
exec sleep 30
REC
chmod +x "$T/bin/pw-record"
echo "alsa_input.pci.analog-stereo" > "$T/default-source"
printf '1\talsa_input.pci.analog-stereo\tm\n' > "$T/sources"
echo '[{"name":"alsa_input.pci.analog-stereo","volume":{"mono":{"value_percent":"100%"}}}]' > "$T/sources.json"
export LENNOX_MIC_TEST_PLAY=0
: > "$T/calls"; OUT="$(FAKE_LEVEL=clip run mic-test 1)"
check "mic test: records the real mic and what apps hear" "grep -q 'pw-record --target alsa_input.pci.analog-stereo' $T/calls && [ \$(grep -c pw-record $T/calls) = 2 ]"
check "a distorting mic is turned down (100% -> 65%)" "grep -q 'Too loud' <<<\"\$OUT\" && grep -q 'set-source-volume alsa_input.pci.analog-stereo 65%' $T/calls"
echo '[{"name":"alsa_input.pci.analog-stereo","volume":{"mono":{"value_percent":"50%"}}}]' > "$T/sources.json"
: > "$T/calls"; OUT="$(FAKE_LEVEL=-40 run mic-test 1)"
check "a quiet mic is turned up (50% -> 80%)" "grep -q 'Too quiet' <<<\"\$OUT\" && grep -q 'set-source-volume alsa_input.pci.analog-stereo 80%' $T/calls"
: > "$T/calls"; OUT="$(FAKE_LEVEL=-18 run mic-test 1)"
check "a good mic is left alone" "grep -q 'sounds good' <<<\"\$OUT\" && ! grep -q set-source-volume $T/calls"
echo '[{"name":"alsa_input.pci.analog-stereo","volume":{"mono":{"value_percent":"100%"}}}]' > "$T/sources.json"
: > "$T/calls"; OUT="$(FAKE_LEVEL=-40 run mic-test 1)"
check "quiet at 100%: says so, never goes past 100%" "grep -q 'already at 100%' <<<\"\$OUT\" && ! grep -q set-source-volume $T/calls"
: > "$T/calls"; OUT="$(FAKE_LEVEL=-90 run mic-test 1)"
check "silence: says the mic is muted or the wrong one" "grep -q 'records silence' <<<\"\$OUT\""
echo "lennox_clean_mic" > "$T/default-source"
printf '1\talsa_input.pci.analog-stereo\tm\n2\tlennox_clean_mic\tm\n' > "$T/sources"
mkdir -p "$T/cfg/pipewire/pipewire.conf.d"; echo old > "$T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf"
: > "$T/calls"; OUT="$(FAKE_LEVEL=-18 run mic-test 1)"
check "with the clean mic: tests the real mic under it, and gives the Discord tip" "grep -q 'pw-record --target alsa_input.pci.analog-stereo' $T/calls && grep -q 'Discord' <<<\"\$OUT\""

# 7. clean mic v2: no automatic gain; an older config is replaced at login
cat > "$T/bin/systemctl" <<'SC'
#!/bin/bash
echo "systemctl $*" >> "$FAKE/calls"
SC
chmod +x "$T/bin/systemctl"
: > "$T/calls"; run clean-mic login >/dev/null
CLEAN="$T/cfg/pipewire/pipewire.conf.d/60-lennox-clean-mic.conf"
check "login: an old clean mic config is updated and sound restarted" "grep -q 'clean microphone v2' $CLEAN && grep -q 'restart pipewire' $T/calls"
check "clean mic v2: no automatic gain (it pumped the noise up)" "grep -q 'webrtc.gain_control = false' $CLEAN && grep -q 'webrtc.noise_suppression = true' $CLEAN"
: > "$T/calls"; run clean-mic login >/dev/null
check "login again: nothing to do" "! grep -q restart $T/calls"
rm -rf "$T"
exit $fail
