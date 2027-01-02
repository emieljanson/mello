#!/bin/bash
# Waits until nobody uses the speaker, so an update does not stop the music.
# Runs before pi/auto-update.sh in mello-update.service, not for "Check for
# updates" in the menu: there somebody asked for it.
#
# The app rewrites IN_USE_FILE while music plays or the screen is touched
# (mello/in_use.py). Quiet = no change for QUIET_FOR seconds. Nothing here
# goes by the clock, which still jumps on a speaker that was just switched on.
#
# Always exits 0: whatever goes wrong here, the update must go on.

RUNTIME="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
IN_USE_FILE="$RUNTIME/mello-in-use"
# Runs in a row that were switched off before it got quiet.
CUT_SHORT_FILE="$HOME/.mello-update-cut-short"
QUIET_FOR="${MELLO_QUIET_FOR:-180}"
MAX_WAIT="${MELLO_QUIET_MAX_WAIT:-10800}"   # longest auto-pause is 2 hours
CHECK_EVERY="${MELLO_QUIET_CHECK_EVERY:-15}"
MAX_CUT_SHORT=3

log() {
  echo "$(date '+%Y-%m-%d %H:%M:%S') [auto-update] $*"
}

cut_short=$(cat "$CUT_SHORT_FILE" 2>/dev/null)
case "$cut_short" in
  ''|*[!0-9]*) cut_short=0 ;;
esac
if [ "$cut_short" -ge "$MAX_CUT_SHORT" ]; then
  # Somebody always pulls the plug right after the music. Without this such a
  # speaker would never get an update again.
  log "Not waiting for a quiet moment: switched off before it came $cut_short times in a row"
  rm -f "$CUT_SHORT_FILE"
  exit 0
fi
{ echo $((cut_short + 1)) > "$CUT_SHORT_FILE"; sync "$CUT_SHORT_FILE"; } 2>/dev/null

SECONDS=0
quiet_since=0
seen=$(cat "$IN_USE_FILE" 2>/dev/null)
waited_for_use=false
while [ $((SECONDS - quiet_since)) -lt "$QUIET_FOR" ]; do
  if [ "$SECONDS" -ge "$MAX_WAIT" ]; then
    log "Still in use after $((SECONDS / 60)) minutes, updating anyway"
    break
  fi
  sleep "$CHECK_EVERY"
  now=$(cat "$IN_USE_FILE" 2>/dev/null)
  if [ "$now" != "$seen" ]; then
    seen=$now
    quiet_since=$SECONDS
    if [ "$waited_for_use" = false ]; then
      waited_for_use=true
      log "The speaker is in use, the update waits until it is quiet"
    fi
  fi
done
rm -f "$CUT_SHORT_FILE"
exit 0
