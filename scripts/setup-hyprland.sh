#!/usr/bin/env bash
# Easy setup script for TuneDeck Hyprland + Caelestia Sidebar on Arch Linux.
# - Links binaries into ~/.local/bin
# - Installs starter ~/.config/tunedeck/init.lua (if missing)
# - Installs & enables persistent systemd --user service (auto-restart, survives until PC shutdown)
# - Configures Hyprland / Caelestia hypr-user.lua keybind (SUPER+J) and window rules

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_BIN="${REPO_DIR}/.venv/bin"
LOCAL_BIN="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/tunedeck"
LUA_CFG="${CONFIG_DIR}/init.lua"
CAELESTIA_HYPR_LUA="${XDG_CONFIG_HOME:-${HOME}/.config}/caelestia/hypr-user.lua"
HYPR_CONF="${XDG_CONFIG_HOME:-${HOME}/.config}/hypr/hyprland.conf"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
SERVICE_FILE="${SYSTEMD_USER_DIR}/tunedeck-sidebar.service"

AUTO_YES=0
if [[ "${1:-}" == "--yes" || "${1:-}" == "-y" ]]; then
    AUTO_YES=1
fi

echo "=== TuneDeck Hyprland + Caelestia Setup ==="

# 1. Verify virtualenv & package install (supports uv, pip, python3)
if [[ ! -x "${VENV_BIN}/tunedeck-sidebar" ]]; then
    if command -v uv >/dev/null 2>&1; then
        echo "Syncing TuneDeck [gui] environment via uv..."
        (cd "${REPO_DIR}" && (uv sync --extra gui || uv sync --offline --extra gui))
    else
        echo "Installing TuneDeck editable package into .venv..."
        if [[ ! -d "${REPO_DIR}/.venv" ]]; then
            python3 -m venv "${REPO_DIR}/.venv"
        fi
        "${VENV_BIN}/python3" -m pip install -e "${REPO_DIR}[gui]"
    fi
fi

# 2. Symlink CLI, GUI, and Sidebar into ~/.local/bin
mkdir -p "${LOCAL_BIN}"
for bin_name in tunedeck tunedeck-gui tunedeck-sidebar; do
    if [[ -x "${VENV_BIN}/${bin_name}" ]]; then
        ln -sf "${VENV_BIN}/${bin_name}" "${LOCAL_BIN}/${bin_name}"
        echo "✓ Linked ${LOCAL_BIN}/${bin_name}"
    fi
done

# 3. Install starter Lua config if missing (never overwrites existing config)
mkdir -p "${CONFIG_DIR}"
if [[ ! -f "${LUA_CFG}" ]]; then
    cp "${REPO_DIR}/jblpc/lua_runtime/default_init.lua" "${LUA_CFG}"
    sed -i 's/anchor = "auto", /anchor = "bottom-left", /' "${LUA_CFG}"
    echo "✓ Created starter Lua config at ${LUA_CFG}"
else
    echo "• Keeping existing Lua config at ${LUA_CFG}"
fi

# 4. Check Lua / LuaJIT
if command -v luajit >/dev/null 2>&1; then
    echo "✓ LuaJIT detected: $(command -v luajit)"
elif command -v lua >/dev/null 2>&1; then
    echo "✓ Lua detected: $(command -v lua)"
else
    echo "⚠ Neither luajit nor lua found. Install with: sudo pacman -S luajit"
fi

# 5. Persistent systemd --user service (stays alive until logout/shutdown, auto-restarts on failure)
mkdir -p "${SYSTEMD_USER_DIR}"
cat >"${SERVICE_FILE}" <<EOF
[Unit]
Description=TuneDeck JBL Sidebar & Tray Daemon
After=graphical-session.target bluetooth.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=${LOCAL_BIN}/tunedeck-sidebar --daemon
Restart=on-failure
RestartSec=2
KillMode=process

[Install]
WantedBy=graphical-session.target
EOF
echo "✓ Wrote systemd user unit: ${SERVICE_FILE}"

if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
    systemctl --user import-environment WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS 2>/dev/null || true
    systemctl --user daemon-reload
    systemctl --user enable --now tunedeck-sidebar.service
    echo "✓ Enabled & started tunedeck-sidebar.service (persistent until PC shutdown)"
else
    echo "⚠ systemd --user session not active here; starting detached fallback..."
    nohup "${LOCAL_BIN}/tunedeck-sidebar" --daemon >/dev/null 2>&1 &
fi

# 6. Hyprland + Caelestia integration snippet
read -r -d '' LUA_SNIPPET <<'EOF' || true

-- ── TuneDeck JBL Sidebar (auto-added by setup-hyprland.sh) ──────────────
local tunedeck_bin = os.getenv("HOME") .. "/.local/bin/tunedeck-sidebar"
hl.on("hyprland.start", function()
    hl.dsp.exec_cmd("systemctl --user import-environment WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR && systemctl --user restart tunedeck-sidebar.service || setsid -f " .. tunedeck_bin .. " --daemon")
end)
hl.bind("SUPER + J", hl.dsp.exec_cmd(tunedeck_bin .. " --toggle"))
hl.window_rule({
    match       = { class = "io.github.tunedeck.tunedeck-sidebar" },
    float       = true,
    pin         = true,
    border_size = 0,
    rounding    = 22,
    no_dim      = true,
    move        = "72 (monitor_h-window_h-14)",
    animation   = "popin 85%",
})
EOF

if [[ -f "${CAELESTIA_HYPR_LUA}" ]]; then
    if grep -q "tunedeck-sidebar" "${CAELESTIA_HYPR_LUA}"; then
        echo "• Caelestia ${CAELESTIA_HYPR_LUA} already contains tunedeck-sidebar rules."
    else
        apply_cfg=0
        if [[ "${AUTO_YES}" -eq 1 ]]; then
            apply_cfg=1
        else
            read -r -p "Append TuneDeck startup, SUPER+J toggle & window rule to ${CAELESTIA_HYPR_LUA}? [y/N] " ans
            [[ "${ans}" =~ ^[Yy]$ ]] && apply_cfg=1
        fi
        if [[ "${apply_cfg}" -eq 1 ]]; then
            cp "${CAELESTIA_HYPR_LUA}" "${CAELESTIA_HYPR_LUA}.bak"
            printf "\n%s\n" "${LUA_SNIPPET}" >> "${CAELESTIA_HYPR_LUA}"
            echo "✓ Updated ${CAELESTIA_HYPR_LUA} (backup saved as .bak)"
        else
            echo "Skipped editing ${CAELESTIA_HYPR_LUA}. You can add this snippet manually:"
            echo "${LUA_SNIPPET}"
        fi
    fi
elif [[ -f "${HYPR_CONF}" ]]; then
    echo "• Standard hyprland.conf detected. Add these lines to ${HYPR_CONF}:"
    echo "  exec-once = systemctl --user import-environment WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR && systemctl --user start tunedeck-sidebar.service"
    echo "  bind = SUPER, J, exec, \$HOME/.local/bin/tunedeck-sidebar --toggle"
    echo "  windowrulev2 = float, class:^(io\\.github\\.tunedeck\\.tunedeck-sidebar)$"
    echo "  windowrulev2 = pin, class:^(io\\.github\\.tunedeck\\.tunedeck-sidebar)$"
    echo "  windowrulev2 = noborder, class:^(io\\.github\\.tunedeck\\.tunedeck-sidebar)$"
    echo "  windowrulev2 = move 72 100%-w-14, class:^(io\\.github\\.tunedeck\\.tunedeck-sidebar)$"
    echo "  windowrulev2 = animation popin 85%, class:^(io\\.github\\.tunedeck\\.tunedeck-sidebar)$"
fi

echo ""
echo "Setup complete! TuneDeck sidebar daemon is running in your bottom-left tray."
echo "Press SUPER+J (or left-click the tray icon) to toggle, or test offline with:"
echo "  tunedeck-sidebar --sim"
