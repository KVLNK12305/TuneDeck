#!/usr/bin/env bash
# Easy setup script for TuneDeck Hyprland + Caelestia Sidebar on Arch Linux.
# Safely symlinks binaries to ~/.local/bin, installs starter ~/.config/tunedeck/init.lua,
# and optionally adds Hyprland window rules + keybind (SUPER+J) to Caelestia hypr-user.lua.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_BIN="${REPO_DIR}/.venv/bin"
LOCAL_BIN="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/tunedeck"
LUA_CFG="${CONFIG_DIR}/init.lua"
CAELESTIA_HYPR_LUA="${XDG_CONFIG_HOME:-${HOME}/.config}/caelestia/hypr-user.lua"
HYPR_CONF="${XDG_CONFIG_HOME:-${HOME}/.config}/hypr/hyprland.conf"

AUTO_YES=0
if [[ "${1:-}" == "--yes" || "${1:-}" == "-y" ]]; then
    AUTO_YES=1
fi

echo "=== TuneDeck Hyprland + Caelestia Setup ==="

# 1. Verify virtualenv & package install
if [[ ! -x "${VENV_BIN}/tunedeck-sidebar" ]]; then
    echo "Installing TuneDeck editable package into .venv..."
    if [[ ! -d "${REPO_DIR}/.venv" ]]; then
        python3 -m venv "${REPO_DIR}/.venv"
    fi
    "${VENV_BIN}/pip" install -e "${REPO_DIR}[gui]"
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

# 5. Hyprland + Caelestia integration snippet
read -r -d '' LUA_SNIPPET <<'EOF' || true

-- ── TuneDeck JBL Sidebar (auto-added by setup-hyprland.sh) ──────────────
hl.on("hyprland.start", function()
    hl.dsp.exec_cmd("tunedeck-sidebar --daemon")
end)
hl.bind("SUPER + J", hl.dsp.exec_cmd("tunedeck-sidebar --toggle"))
hl.window_rule({
    match     = { title = "^TuneDeck Sidebar$" },
    float     = true,
    pin       = true,
    center    = false,
    animation = "popin",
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
            read -r -p "Append TuneDeck daemon, SUPER+J toggle & slide-in rule to ${CAELESTIA_HYPR_LUA}? [y/N] " ans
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
    echo "  exec-once = tunedeck-sidebar --daemon"
    echo "  bind = SUPER, J, exec, tunedeck-sidebar --toggle"
    echo "  windowrulev2 = float, title:^(TuneDeck Sidebar)$"
    echo "  windowrulev2 = pin, title:^(TuneDeck Sidebar)$"
    echo "  windowrulev2 = animation slide right, title:^(TuneDeck Sidebar)$"
fi

echo ""
echo "Setup complete! Test the sidebar right now in simulation mode:"
echo "  tunedeck-sidebar --sim"
echo "Or start the background auto-show daemon:"
echo "  tunedeck-sidebar --daemon &"
