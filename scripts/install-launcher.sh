#!/usr/bin/env bash
#
# Universal Linux Desktop Installer for TuneDeck (GNOME, KDE, XFCE, Sway, Cosmic, SteamOS).
# Links `tunedeck`, `tunedeck-gui`, and `tunedeck-sidebar` into ~/.local/bin, adds
# application menu entries, sets up starter Lua config, and enables login autostart.
#
# Usage:
#   scripts/install-launcher.sh              # install launchers + tray autostart
#   scripts/install-launcher.sh --no-tray    # launchers only (no tray autostart)
#   scripts/install-launcher.sh --uninstall  # remove launchers, autostart & systemd unit
#
# Requires the project to be installed in .venv first:
#   uv sync --extra gui   (or: python3 -m venv .venv && .venv/bin/python3 -m pip install -e ".[gui]")

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_BIN="$REPO_DIR/.venv/bin"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/tunedeck"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

DESKTOP_APP="$APPS_DIR/tunedeck.desktop"
DESKTOP_DECK="$APPS_DIR/tunedeck-deck.desktop"
AUTOSTART_DECK="$AUTOSTART_DIR/tunedeck-sidebar.desktop"
SERVICE_FILE="$SYSTEMD_USER_DIR/tunedeck-sidebar.service"

INSTALL_TRAY=1
if [ "${1:-}" = "--no-tray" ]; then
    INSTALL_TRAY=0
elif [ "${1:-}" = "--uninstall" ]; then
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now tunedeck-sidebar.service >/dev/null 2>&1 || true
    fi
    rm -f "$BIN_DIR/tunedeck" "$BIN_DIR/tunedeck-gui" "$BIN_DIR/tunedeck-sidebar" \
          "$DESKTOP_APP" "$DESKTOP_DECK" "$AUTOSTART_DECK" "$SERVICE_FILE"
    echo "Removed TuneDeck launchers, tray autostart, and service."
    exit 0
fi

for cmd in tunedeck tunedeck-gui tunedeck-sidebar; do
    if [ ! -x "$VENV_BIN/$cmd" ]; then
        echo "error: $VENV_BIN/$cmd not found. Install first:" >&2
        echo "  python3 -m venv .venv && .venv/bin/pip install -e \".[gui]\"" >&2
        exit 1
    fi
done

mkdir -p "$BIN_DIR" "$APPS_DIR" "$CONFIG_DIR"

ln -sf "$VENV_BIN/tunedeck" "$BIN_DIR/tunedeck"
ln -sf "$VENV_BIN/tunedeck-gui" "$BIN_DIR/tunedeck-gui"
ln -sf "$VENV_BIN/tunedeck-sidebar" "$BIN_DIR/tunedeck-sidebar"

# Starter Lua config (never overwrites existing user file; uses anchor="auto" on non-Hyprland)
if [ ! -f "$CONFIG_DIR/init.lua" ]; then
    cp "$REPO_DIR/jblpc/lua_runtime/default_init.lua" "$CONFIG_DIR/init.lua"
    if [ -z "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
        sed -i 's/anchor = "bottom-left"/anchor = "auto"/' "$CONFIG_DIR/init.lua"
    fi
    echo "Created starter config: $CONFIG_DIR/init.lua"
fi

cat > "$DESKTOP_APP" <<EOF
[Desktop Entry]
Type=Application
Name=TuneDeck
GenericName=Headphone Controller
Comment=Control JBL headphones, earbuds and speakers
Exec=$BIN_DIR/tunedeck-gui
Icon=$REPO_DIR/tunedeck_gui/assets/logo.png
Terminal=false
Categories=AudioVideo;Audio;
Keywords=JBL;headphones;bluetooth;ANC;equalizer;
Actions=Simulator;Deck;

[Desktop Action Simulator]
Name=Open in Simulation Mode
Exec=$BIN_DIR/tunedeck-gui --sim

[Desktop Action Deck]
Name=Toggle Quick Control Deck
Exec=$BIN_DIR/tunedeck-sidebar --toggle
EOF

cat > "$DESKTOP_DECK" <<EOF
[Desktop Entry]
Type=Application
Name=TuneDeck Quick Deck
GenericName=Headphone Quick Controls
Comment=Compact tray icon and customizable audio control deck
Exec=$BIN_DIR/tunedeck-sidebar --toggle
Icon=$REPO_DIR/tunedeck_gui/assets/logo.png
Terminal=false
Categories=AudioVideo;Audio;
Keywords=JBL;ANC;volume;tray;deck;
EOF

if [ "$INSTALL_TRAY" -eq 1 ]; then
    mkdir -p "$AUTOSTART_DIR"
    cat > "$AUTOSTART_DECK" <<EOF
[Desktop Entry]
Type=Application
Name=TuneDeck Tray Daemon
Comment=Keep TuneDeck Quick Deck running in system tray
Exec=$BIN_DIR/tunedeck-sidebar --daemon
Icon=$REPO_DIR/tunedeck_gui/assets/logo.png
Terminal=false
Hidden=false
X-GNOME-Autostart-enabled=true
EOF
    echo "Enabled XDG tray autostart: $AUTOSTART_DECK"

    # Also register systemd --user service where available for crash resilience
    if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
        mkdir -p "$SYSTEMD_USER_DIR"
        cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=TuneDeck JBL Quick Deck & Tray Daemon
After=graphical-session.target bluetooth.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=$BIN_DIR/tunedeck-sidebar --daemon
Restart=on-failure
RestartSec=2
KillMode=process

[Install]
WantedBy=graphical-session.target
EOF
        systemctl --user import-environment WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS 2>/dev/null || true
        systemctl --user daemon-reload
        systemctl --user enable --now tunedeck-sidebar.service
        echo "Enabled & started systemd user unit: tunedeck-sidebar.service"
    fi
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

if ! command -v luajit >/dev/null 2>&1 && ! command -v lua >/dev/null 2>&1; then
    echo "note: LuaJIT/Lua not found (built-in deck controls still work!)."
    echo "      Install luajit/lua for full ~/.config/tunedeck/init.lua scripting:"
    echo "      Ubuntu/Debian: sudo apt install luajit | Fedora: sudo dnf install luajit | Arch: sudo pacman -S luajit"
fi

echo "Installed:"
echo "  $BIN_DIR/tunedeck, $BIN_DIR/tunedeck-gui, $BIN_DIR/tunedeck-sidebar"
echo "  $DESKTOP_APP, $DESKTOP_DECK"
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "note: $BIN_DIR is not on your PATH; add it to use the commands from any terminal." ;;
esac
