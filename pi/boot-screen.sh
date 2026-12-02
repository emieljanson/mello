#!/bin/bash
# The Mello logo from ~3 s after power-on until the app has drawn, and the app
# on screen without waiting for WiFi. Run by pi/setup.sh (new speakers) and
# pi/migrate.sh 025 (existing ones); safe to run again.
#
#   pi/boot-screen.sh <user> <code dir>
#
# The MELLO_* variables below only exist for tests.
set -euo pipefail

MELLO_USER="$1"
CODE_DIR="$2"
ETC="${MELLO_ETC:-/etc}"
VENDOR_UNITS="${MELLO_VENDOR_UNIT_DIR:-/usr/lib/systemd/system}"
BOOT_CONFIG="${MELLO_BOOT_CONFIG:-/boot/firmware/config.txt}"
[ -f "$BOOT_CONFIG" ] || BOOT_CONFIG=/boot/config.txt
THEME_DIR="${MELLO_THEME_DIR:-/usr/share/plymouth/themes/mello}"
# Set while the initramfs still has to be rebuilt, so a failed rebuild is
# retried on the next run even though the files above are already in place.
PENDING="${MELLO_INITRAMFS_PENDING:-$HOME/.mello-initramfs-pending}"
say() { echo "[boot-screen] $*"; }

# 1. Display drivers in the initramfs. The Touch Display 2 needs its panel,
#    the panel's power regulator (on the display's own I2C bus) and vc4; from
#    the root file system udev loads them only ~27 s after power-on, and the
#    screen stays dark until then. From the initramfs: ~3 s.
NEW_INITRAMFS=false
if grep -q "^dtoverlay=vc4-kms-dsi-ili9881" "$BOOT_CONFIG" 2>/dev/null; then
  for m in i2c_bcm2835 i2c_mux_pinctrl rpi_panel_v2_regulator panel_ilitek_ili9881c vc4; do
    if ! grep -qx "$m" "$ETC/initramfs-tools/modules" 2>/dev/null; then
      echo "$m" | sudo tee -a "$ETC/initramfs-tools/modules" > /dev/null
      NEW_INITRAMFS=true
    fi
  done
fi

# 2. The boot logo is the app's start screen (pi/plymouth/make-splash.py).
if [ -d "$THEME_DIR" ]; then
  for f in mello-splash.png bar-track.png bar-fill.png mello.script mello.plymouth; do
    if ! cmp -s "$CODE_DIR/pi/plymouth/$f" "$THEME_DIR/$f"; then
      sudo cp "$CODE_DIR/pi/plymouth/$f" "$THEME_DIR/$f"
      NEW_INITRAMFS=true
    fi
  done
  sudo rm -f "$THEME_DIR/mello-logo-boot.png"
fi

# 3. The app quits Plymouth once it has drawn (mello/ui/boot_logo.py), so the
#    boot does not: quitting it earlier puts the empty kernel console up.
for unit in plymouth-quit plymouth-quit-wait; do
  sudo mkdir -p "$ETC/systemd/system/$unit.service.d"
  printf '%s\n' '[Service]' \
    '# Mello quits Plymouth itself once its screen is up (mello/ui/boot_logo.py)' \
    'ExecStart=' 'ExecStart=/bin/true' \
    | sudo tee "$ETC/systemd/system/$unit.service.d/mello.conf" > /dev/null
done
sudo rm -f "$ETC/systemd/system/plymouth-quit.service.d/retain-splash.conf"
SUDOERS_TMP="$(mktemp)"
printf '%s ALL=(root) NOPASSWD: /usr/bin/plymouth deactivate, /usr/bin/plymouth quit, /usr/bin/plymouth quit --retain-splash\n' \
  "$MELLO_USER" > "$SUDOERS_TMP"
sudo visudo -cf "$SUDOERS_TMP" > /dev/null
sudo install -m 440 "$SUDOERS_TMP" "$ETC/sudoers.d/mello-plymouth"
rm -f "$SUDOERS_TMP"

# 4. mello-native opens a login session, and Debian starts login sessions only
#    after network.target: once NetworkManager is up, ~25 s after the rest. A
#    drop-in cannot remove an After=, so this is a copy without it.
USER_SESSIONS="$VENDOR_UNITS/systemd-user-sessions.service"
[ -f "$USER_SESSIONS" ] || USER_SESSIONS=/lib/systemd/system/systemd-user-sessions.service
if [ -f "$USER_SESSIONS" ] && grep -qE '^After=(.* )?network\.target( |$)' "$USER_SESSIONS"; then
  sed -E '/^After=/{s/(=| )network\.target( |$)/\1\2/;s/  +/ /g;s/ +$//;}' "$USER_SESSIONS" \
    | sudo tee "$ETC/systemd/system/systemd-user-sessions.service" > /dev/null
fi

# 5. No modem in a speaker, but ModemManager reads ~8 MB from the SD card at
#    every boot, while the app waits for the same card.
sudo systemctl disable ModemManager 2>/dev/null || true

sudo systemctl daemon-reload
[ "$NEW_INITRAMFS" = true ] && touch "$PENDING"
if [ -e "$PENDING" ]; then
  say "Rebuilding the initramfs (takes a minute on a Pi 3)"
  sudo update-initramfs -u
  rm -f "$PENDING"
  say "Done: the new boot screen shows from the next reboot"
else
  say "Done"
fi
