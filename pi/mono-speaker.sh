#!/bin/bash
# Left and right together on the built-in speaker. Run by pi/setup.sh (new
# speakers) and pi/migrate.sh 026 (existing ones); safe to run again.
#
# A Mello often has one speaker, on one side of the WM8960 audio HAT, and then
# misses half of every stereo song. The HAT cannot tell how many speakers are
# connected, so it always mixes to mono: two speakers this close together lose
# next to nothing. Bluetooth does not go through the HAT and stays stereo.
#
# MELLO_WM8960_STATE only exists for tests.
set -euo pipefail

# The HAT's own boot service loads its mixer settings from this file at every
# start, so a change made only in the running mixer is gone after a restart.
STATE="${MELLO_WM8960_STATE:-/etc/wm8960-soundcard/wm8960_asound.state}"

if grep -q "name 'DAC Mono Mix'" "$STATE" 2>/dev/null; then
  sudo sed -i "/name 'DAC Mono Mix'/,/value /s/value Stereo/value Mono/" "$STATE"
  if ! grep -A1 "name 'DAC Mono Mix'" "$STATE" | grep -q "value Mono"; then
    echo "[mono-speaker] could not set mono in $STATE" >&2
    exit 1
  fi
else
  echo "[mono-speaker] no mono setting of the audio HAT in $STATE, nothing to change"
fi

# Now too, without a restart. The card is not there yet during a first setup;
# the file above then does it at the next start. A card that has the setting
# but refuses it is an error, so that migration 026 tries again next night.
if amixer -c wm8960soundcard cget name='DAC Mono Mix' >/dev/null 2>&1; then
  if ! amixer -q -c wm8960soundcard cset name='DAC Mono Mix' Mono; then
    echo "[mono-speaker] could not set mono on the running audio HAT" >&2
    exit 1
  fi
fi
