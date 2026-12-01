#!/bin/bash
# Mello First-Time Setup Script
# Run this ONCE on a new Raspberry Pi (Lite or Desktop)

set -euo pipefail

# Parse flags
NO_ANALYTICS=false
for arg in "$@"; do
  case "$arg" in
    --no-analytics) NO_ANALYTICS=true ;;
  esac
done

# Detect installing user (used for systemd services, permissions, sudoers)
MELLO_USER="$USER"
MELLO_HOME="$HOME"
MELLO_UID="$(id -u)"

# Render a .service.template file and install it to systemd
install_service() {
  local template="$1"
  local name
  name=$(basename "$template" .template)
  sed -e "s|__USER__|$MELLO_USER|g" \
      -e "s|__HOME__|$MELLO_HOME|g" \
      -e "s|__UID__|$MELLO_UID|g" \
      "$template" | sudo tee "/etc/systemd/system/$name" > /dev/null
}

echo "Mello Setup Starting..."
echo ""

# Mello's screen (Slint) needs Raspberry Pi OS Trixie or newer: Python 3.12+.
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
  echo "Mello needs Raspberry Pi OS Trixie or newer (this system has Python $(python3 -V 2>&1 | cut -d" " -f2))."
  echo "Write the current Raspberry Pi OS Lite to the SD card with Raspberry Pi Imager and run this again."
  exit 1
fi

# Spotify's player for speakers (Soloist) is only built for 64-bit ARM. (A
# 32-bit system on a 64-bit kernel says aarch64 too: LONG_BIT tells them apart.)
case "$(uname -m)-$(getconf LONG_BIT)" in
  aarch64-64|arm64-64) ;;
  *)
    echo "Mello needs the 64-bit Raspberry Pi OS (this system is $(uname -m), $(getconf LONG_BIT)-bit)."
    echo "Write Raspberry Pi OS Lite (64-bit) to the SD card with Raspberry Pi Imager and run this again."
    exit 1 ;;
esac

# ============================================
# 1. Install system packages (needed by later steps)
# ============================================
echo "Installing system packages..."
# What Slint needs to draw the screen (graphics chip, fonts, input)
SLINT_LIBS="libinput10 libgbm1 libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libxkbcommon0 libudev1 libfontconfig1 libfreetype6"
sudo apt-get update
sudo apt-get install -y \
  curl git \
  python3-venv python3-pip python3-dev \
  network-manager \
  pipewire pipewire-pulse wireplumber pipewire-alsa libspa-0.2-bluetooth \
  $SLINT_LIBS

# ============================================
# 2. Configure boot settings (display + audio + quiet boot)
# ============================================
echo "Configuring boot settings..."

# Detect boot config location (Bookworm+ uses /boot/firmware/)
if [ -f /boot/firmware/config.txt ]; then
  BOOT_CONFIG="/boot/firmware/config.txt"
  BOOT_CMDLINE="/boot/firmware/cmdline.txt"
elif [ -f /boot/config.txt ]; then
  BOOT_CONFIG="/boot/config.txt"
  BOOT_CMDLINE="/boot/cmdline.txt"
else
  echo "Could not find boot config"
  BOOT_CONFIG=""
fi

BOOT_CHANGED=false

if [ -n "$BOOT_CONFIG" ]; then
  # Disable display_auto_detect (conflicts with specific display overlay)
  if grep -q "^display_auto_detect=1" "$BOOT_CONFIG" 2>/dev/null; then
    sudo sed -i 's/^display_auto_detect=1/#display_auto_detect=1/' "$BOOT_CONFIG"
    BOOT_CHANGED=true
  fi

  # Add display overlay for Raspberry Pi Touch Display 2 (5")
  if ! grep -q "vc4-kms-dsi-ili9881-5inch" "$BOOT_CONFIG" 2>/dev/null; then
    {
      echo ""
      echo "# Mello: Raspberry Pi Touch Display 2 (5\", landscape)"
      echo "disable_splash=1"
      echo "dtoverlay=vc4-kms-dsi-ili9881-5inch,rotation=90"
    } | sudo tee -a "$BOOT_CONFIG" > /dev/null
    echo "  Display overlay added"
    BOOT_CHANGED=true
  else
    echo "  Display overlay already configured"
  fi

  # Quiet boot (hide kernel text during startup)
  if [ -f "$BOOT_CMDLINE" ] && ! grep -q "quiet" "$BOOT_CMDLINE" 2>/dev/null; then
    sudo sed -i 's/$/ logo.nologo quiet splash loglevel=0 vt.global_cursor_default=0/' "$BOOT_CMDLINE"
    echo "  Quiet boot configured"
    BOOT_CHANGED=true
  fi

  # Plymouth boot splash (the app's own start screen, see pi/plymouth/make-splash.py)
  echo "Installing Plymouth boot splash..."
  sudo apt-get install -y -qq plymouth plymouth-themes
  sudo mkdir -p /usr/share/plymouth/themes/mello
  sudo cp ~/mello/pi/plymouth/* /usr/share/plymouth/themes/mello/
  sudo plymouth-set-default-theme mello
  if [ -f "$BOOT_CMDLINE" ] && ! grep -q "plymouth.ignore-serial-consoles" "$BOOT_CMDLINE"; then
    sudo sed -i 's/$/ plymouth.ignore-serial-consoles/' "$BOOT_CMDLINE"
  fi
  if ls /boot/initrd* &>/dev/null || ls /boot/firmware/initramfs* &>/dev/null; then
    sudo update-initramfs -u
  else
    sudo update-initramfs -c -k "$(uname -r)"
  fi
  # Move kernel console off tty1 so the display stays clean
  if [ -f "$BOOT_CMDLINE" ] && grep -q "console=tty1" "$BOOT_CMDLINE"; then
    sudo sed -i 's/console=tty1/console=tty3/' "$BOOT_CMDLINE"
  fi
  # Keep Plymouth splash on framebuffer until the app renders over it
  sudo mkdir -p /etc/systemd/system/plymouth-quit.service.d
  cat <<'DROPEOF' | sudo tee /etc/systemd/system/plymouth-quit.service.d/retain-splash.conf > /dev/null
[Service]
ExecStart=
ExecStart=-/usr/bin/plymouth quit --retain-splash
DROPEOF
  echo "  Plymouth boot splash configured"
  BOOT_CHANGED=true
fi

# ============================================
# 3. Install WM8960 Audio HAT driver
# ============================================
if ! aplay -l 2>/dev/null | grep -q "wm8960"; then
  echo "Installing WM8960 Audio HAT driver..."
  if git clone https://github.com/waveshare/WM8960-Audio-HAT.git /tmp/wm8960 2>/dev/null; then
    cd /tmp/wm8960
    sudo ./install.sh && echo "  WM8960 driver installed" || echo "  WM8960 install script failed"
    cd ~/mello
    rm -rf /tmp/wm8960
    BOOT_CHANGED=true
  else
    echo "  Could not download WM8960 driver - skipping"
  fi
else
  echo "WM8960 Audio HAT driver already installed"
fi

# ============================================
# 4-5. Spotify: Soloist, Spotify's own player for speakers
# ============================================
# Soloist needs an API key from the owner's own Spotify developer account, so
# it is downloaded and started only once that key is entered on the speaker's
# home screen (pi/soloist/soloist-setup.sh). Until then Mello asks for it.
# The update gate (pi/update-target.sh) reads this setting.
ENV_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.env"
touch "$ENV_FILE"
if grep -qE '^MELLO_SPOTIFY_ENGINE=' "$ENV_FILE"; then
  sed -i 's|^MELLO_SPOTIFY_ENGINE=.*|MELLO_SPOTIFY_ENGINE=soloist|' "$ENV_FILE"
else
  echo "MELLO_SPOTIFY_ENGINE=soloist" >> "$ENV_FILE"
fi

# ============================================
# 6. Install WiFi Connect (captive portal for WiFi setup)
# ============================================
if [ ! -f /usr/local/bin/wifi-connect ]; then
  echo "Installing WiFi Connect..."
  ARCH=$(dpkg --print-architecture)

  case $ARCH in
    arm64|aarch64) WC_TRIPLE="aarch64-unknown-linux-gnu" ;;
    armhf) WC_TRIPLE="armv7-unknown-linux-gnueabihf" ;;
    *) WC_TRIPLE="aarch64-unknown-linux-gnu" ;;
  esac

  WC_URL=$(curl -sL https://api.github.com/repos/balena-os/wifi-connect/releases/latest \
    | grep "browser_download_url.*${WC_TRIPLE}\.tar\.gz" | head -1 | cut -d '"' -f 4)

  if [ -z "$WC_URL" ]; then
    echo "  Could not find WiFi Connect release - skipping"
  else
    if curl -fL "$WC_URL" -o /tmp/wifi-connect.tar.gz 2>/dev/null \
        && file /tmp/wifi-connect.tar.gz | grep -q "gzip\|tar"; then
      sudo tar -xzf /tmp/wifi-connect.tar.gz -C /usr/local/bin
      echo "  WiFi Connect binary installed"
    else
      echo "  WiFi Connect download failed - skipping (not required for basic operation)"
    fi
    rm -f /tmp/wifi-connect.tar.gz

    # Download UI assets (separate package)
    WC_UI_URL=$(curl -sL https://api.github.com/repos/balena-os/wifi-connect/releases/latest \
      | grep "browser_download_url.*wifi-connect-ui\.tar\.gz" | head -1 | cut -d '"' -f 4)
    # Install Mello custom portal UI (overrides default wifi-connect UI)
    sudo mkdir -p /usr/local/share/wifi-connect/ui
    sudo cp ~/mello/portal/index.html /usr/local/share/wifi-connect/ui/index.html
    echo "  Mello portal UI installed"
  fi
else
  echo "WiFi Connect already installed"
  # Always update Mello portal UI (may have changed)
  sudo mkdir -p /usr/local/share/wifi-connect/ui
  sudo cp ~/mello/portal/index.html /usr/local/share/wifi-connect/ui/index.html
  echo "Mello portal UI updated"
fi

# ============================================
# 7. Setup Python virtual environment
# ============================================
echo "Setting up Python environment..."
cd ~/mello

if [ ! -d "venv" ]; then
  python3 -m venv --system-site-packages venv
fi

source venv/bin/activate

pip install -q -r requirements.txt

mkdir -p data/images

# ============================================
# 8. Anonymous usage data
# ============================================
if [ "$NO_ANALYTICS" = true ]; then
  SHARE_USAGE=false
  echo "Usage data sharing disabled (--no-analytics)"
else
  SHARE_USAGE=true
fi

# Write to settings.json (merge with existing if present)
SETTINGS_FILE=~/mello/data/settings.json
mkdir -p ~/mello/data
if [ -f "$SETTINGS_FILE" ]; then
  # Update existing settings file
  python3 -c "
import json, sys
with open('$SETTINGS_FILE') as f:
    data = json.load(f)
data['share_usage_data'] = $SHARE_USAGE
with open('$SETTINGS_FILE', 'w') as f:
    json.dump(data, f, indent=2)
" 2>/dev/null || echo "{\"share_usage_data\": $SHARE_USAGE}" > "$SETTINGS_FILE"
else
  echo "{\"share_usage_data\": $SHARE_USAGE}" > "$SETTINGS_FILE"
fi

# Save install environment (used by auto-update and migrations)
cat > ~/mello/.mello-env << EOF
MELLO_USER=$MELLO_USER
MELLO_HOME=$MELLO_HOME
MELLO_UID=$MELLO_UID
EOF

# ============================================
# 9. Setup systemd services
# ============================================
echo "Setting up systemd services..."
for tmpl in ~/mello/pi/systemd/*.service.template; do
  install_service "$tmpl"
done
sudo ln -sf ~/mello/pi/systemd/mello-touch-fix.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl disable mello-wifi 2>/dev/null || true
sudo rm -f /etc/systemd/system/mello-wifi.service
sudo systemctl enable mello-native mello-touch-fix

# Enable PipeWire user services (Bluetooth audio routing)
sudo -u "$MELLO_USER" XDG_RUNTIME_DIR=/run/user/$MELLO_UID systemctl --user enable pipewire pipewire-pulse wireplumber 2>/dev/null || true
# The speaker, not the Pi's headphone jack, is the default output (see the file)
mkdir -p ~/.config/wireplumber/wireplumber.conf.d
ln -sf ~/mello/pi/wireplumber/50-mello-speaker.conf ~/.config/wireplumber/wireplumber.conf.d/50-mello-speaker.conf

# ============================================
# 10. Setup permissions (display, audio, touch, backlight)
# ============================================
echo "Setting up permissions..."

# Ensure dedicated runtime group exists for Mello-controlled hardware nodes.
if ! getent group mello >/dev/null; then
  sudo groupadd --system mello
fi

# Add installing user to required groups.
sudo usermod -aG video,audio,input,bluetooth,mello "$MELLO_USER" 2>/dev/null || true

# Backlight control (for sleep mode) — udev rule + apply immediately
echo 'SUBSYSTEM=="backlight", RUN+="/bin/chgrp mello /sys/class/backlight/%k/brightness /sys/class/backlight/%k/bl_power", RUN+="/bin/chmod 660 /sys/class/backlight/%k/brightness /sys/class/backlight/%k/bl_power"' \
  | sudo tee /etc/udev/rules.d/99-backlight.rules > /dev/null
sudo chgrp mello /sys/class/backlight/*/bl_power /sys/class/backlight/*/brightness 2>/dev/null || true
sudo chmod 660 /sys/class/backlight/*/bl_power /sys/class/backlight/*/brightness 2>/dev/null || true

# DRM/KMS access for the screen (Slint: card + render nodes)
cat << 'UDEV' | sudo tee /etc/udev/rules.d/99-mello-drm.rules > /dev/null
SUBSYSTEM=="drm", GROUP="video", MODE="0660"
SUBSYSTEM=="video4linux", GROUP="video", MODE="0660"
UDEV
sudo chmod 660 /dev/dri/card* /dev/dri/render* 2>/dev/null || true

# CPU governor + LED control (for sleep mode energy saving)
cat << 'UDEV' | sudo tee /etc/udev/rules.d/99-mello-power.rules > /dev/null
SUBSYSTEM=="cpu", KERNEL=="cpu0", RUN+="/bin/chgrp mello /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", RUN+="/bin/chmod 660 /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
SUBSYSTEM=="leds", KERNEL=="ACT", RUN+="/bin/chgrp mello /sys/class/leds/ACT/trigger /sys/class/leds/ACT/brightness", RUN+="/bin/chmod 660 /sys/class/leds/ACT/trigger /sys/class/leds/ACT/brightness"
UDEV
sudo udevadm control --reload-rules 2>/dev/null || true
sudo udevadm trigger 2>/dev/null || true

# Keep the WiFi chip awake: with power save on the router drops the Pi
# several times a day (see pi/networkmanager/99-mello-wifi-powersave.conf)
sudo mkdir -p /etc/NetworkManager/conf.d
sudo install -m 644 ~/mello/pi/networkmanager/99-mello-wifi-powersave.conf /etc/NetworkManager/conf.d/99-mello-wifi-powersave.conf

# Disable getty on tty1 so Mello can own the display (kmsdrm requires a free VT)
sudo systemctl mask getty@tty1.service 2>/dev/null || true
sudo systemctl stop getty@tty1.service 2>/dev/null || true

# Allow Mello app to run wifi-connect, nmcli, and Soloist service management
# without a password prompt (needed for the setup menu)
TMP_SUDOERS="/tmp/mello-wifi.$$"
cat > "$TMP_SUDOERS" << EOF
$MELLO_USER ALL=(ALL) NOPASSWD: /usr/local/bin/wifi-connect, /usr/bin/nmcli, /bin/systemctl restart mello-native, /bin/systemctl stop mello-soloist, /bin/systemctl start mello-soloist, /bin/systemctl restart mello-soloist, /bin/systemctl enable mello-soloist, /bin/systemctl disable mello-soloist, /bin/systemctl restart bluetooth, /usr/bin/hciconfig hci0 up, /usr/sbin/hciconfig hci0 up, /usr/bin/hciconfig hci0 down, /usr/sbin/hciconfig hci0 down, /usr/sbin/rfkill unblock bluetooth
EOF
sudo visudo -cf "$TMP_SUDOERS"
sudo install -m 440 "$TMP_SUDOERS" /etc/sudoers.d/mello-wifi
rm -f "$TMP_SUDOERS"

# ============================================
# 11. Nightly auto-update (03:00, caught up at boot after a night switched off)
# ============================================
echo "Setting up auto-updates..."
chmod +x ~/mello/pi/auto-update.sh
sudo ln -sf ~/mello/pi/systemd/mello-update.timer /etc/systemd/system/mello-update.timer
sudo systemctl daemon-reload
sudo systemctl enable --now mello-update.timer

# WiFi watchdog: stops a setup hotspot nobody finishes and rejoins the known
# network, also when the app is not running (see pi/wifi-watchdog.sh)
sudo ln -sf ~/mello/pi/systemd/mello-wifi-watchdog.timer /etc/systemd/system/mello-wifi-watchdog.timer
sudo systemctl daemon-reload
sudo systemctl enable --now mello-wifi-watchdog.timer
# Installs from before the timer used cron (crontab -l exits 1 when empty;
# with pipefail that would abort the whole script)
( (crontab -l 2>/dev/null || true) | grep -v "pi/auto-update.sh" || true ) | crontab -

# ============================================
# 12. CPU power management (energy saving)
# ============================================
if [ -f /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor ]; then
  echo "ondemand" | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor > /dev/null 2>&1 || true
  echo "CPU governor set to 'ondemand'"
fi

# ============================================
# 13. Faster boot: skip cloud-init after the first boot
# ============================================
# Raspberry Pi Imager's settings (user, WiFi, SSH) are applied by cloud-init
# on the very first boot. After that it still runs on every boot, in front
# of Mello (~8 s on a Pi 3), with nothing left to do.
CLOUD_STATUS="$(cloud-init status 2>/dev/null || true)"   # exits 2 on "degraded done"
if [ -d /etc/cloud ] && grep -qE 'status: (done|error)' <<<"$CLOUD_STATUS"; then
  sudo touch /etc/cloud/cloud-init.disabled
  echo "cloud-init disabled for later boots"
fi

# ============================================
# 14. Faster screen at power-on (same as pi/migrate.sh 025)
# ============================================
# Login sessions (mello-native has one) wait for network.target by default;
# the screen does not need the network. ModemManager has nothing to do here.
USER_SESSIONS=/usr/lib/systemd/system/systemd-user-sessions.service
[ -f "$USER_SESSIONS" ] || USER_SESSIONS=/lib/systemd/system/systemd-user-sessions.service
if [ -f "$USER_SESSIONS" ] && grep -qE '^After=(.* )?network\.target( |$)' "$USER_SESSIONS"; then
  sed -E '/^After=/{s/(=| )network\.target( |$)/\1\2/;s/  +/ /g;s/ +$//;}' "$USER_SESSIONS" \
    | sudo tee /etc/systemd/system/systemd-user-sessions.service > /dev/null
fi
sudo systemctl disable ModemManager 2>/dev/null || true
sudo systemctl daemon-reload

# ============================================
# Done!
# ============================================
echo ""
echo "============================================"
echo "Mello setup complete!"
echo "============================================"
echo ""

if [ "$BOOT_CHANGED" = true ]; then
  echo "Boot config was changed — reboot required!"
  echo ""
  echo "  sudo reboot"
  echo ""
  echo "After reboot, Mello starts automatically."
else
  echo "Starting services..."
  sudo systemctl start mello-native
  echo ""
  echo "Mello is running!"
fi

echo ""
echo "Next steps:"
echo "  1. Scan the code on Mello's screen with a phone on the same WiFi"
echo "  2. Paste your Soloist API key from Spotify"
echo "  3. In Spotify, tap the speaker icon and pick 'Mello'"
echo ""
echo "If WiFi disconnects, Mello creates a"
echo "'Mello-Setup' hotspot to reconfigure."
echo ""
