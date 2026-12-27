# TuneDeck Sidebar Setup for Arch + Hyprland + Caelestia Dots

TuneDeck provides a **Lua-customizable, hardware-safe desktop sidebar** (`tunedeck-sidebar`) that automatically detects your JBL headset over Bluetooth, syncs with your **Caelestia** color scheme, and lets you customize controls, presets, and reactive hooks in Lua.

---

## 1. Quick One-Command Setup

From the TuneDeck repository root:

```bash
chmod +x scripts/setup-hyprland.sh
./scripts/setup-hyprland.sh
```

What this does:
1. Ensures TuneDeck + PySide6 GUI dependencies are installed in `.venv` (and `luajit` / `lua` is available).
2. Symlinks `tunedeck`, `tunedeck-gui`, and `tunedeck-sidebar` into `~/.local/bin/`.
3. Creates a starter `~/.config/tunedeck/init.lua` (without overwriting if you already have one).
4. Installs and enables a persistent `systemd --user` service (`~/.config/systemd/user/tunedeck-sidebar.service`) so the tray daemon stays alive until PC shutdown and automatically reconnects whenever your JBL headset powers on.
5. Offers to add startup, `SUPER + J` toggle bind, and `popin` window rule to `~/.config/caelestia/hypr-user.lua` (with a `.bak` backup).

> Ensure `~/.local/bin` is in your `PATH`, and `luajit` + `libnotify` (`notify-send`) + `wireplumber` (`wpctl`) are installed:
> ```bash
> sudo pacman -S --needed luajit libnotify wireplumber
> ```

---

## 2. Manual Hyprland / Caelestia Configuration

### For Caelestia Lua Config (`~/.config/caelestia/hypr-user.lua`)

```lua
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
```

### For Standard `hyprland.conf`

```ini
exec-once = systemctl --user import-environment WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR && systemctl --user start tunedeck-sidebar.service
bind = SUPER, J, exec, $HOME/.local/bin/tunedeck-sidebar --toggle
windowrulev2 = float, class:^(io\.github\.tunedeck\.tunedeck-sidebar)$
windowrulev2 = pin, class:^(io\.github\.tunedeck\.tunedeck-sidebar)$
windowrulev2 = noborder, class:^(io\.github\.tunedeck\.tunedeck-sidebar)$
windowrulev2 = move 72 100%-w-14, class:^(io\.github\.tunedeck\.tunedeck-sidebar)$
windowrulev2 = animation popin 85%, class:^(io\.github\.tunedeck\.tunedeck-sidebar)$
```

---

## 3. Hardware Safety Guarantees

TuneDeck is engineered so **no Lua script can damage your headset internally or fundamentally**:

- **Sandboxed Lua VM**: `os.execute`, `io.popen`, `package.loadlib`, and `debug` are stripped from the Lua environment.
- **No Raw RFCOMM / Opcodes**: Lua scripts cannot send raw hex frames or unverified opcodes (e.g. remote power-off `0x0104`).
- **No Hardware EQ Writes**: TuneDeck never writes EQ to the headset. PipeWire applies the curve on the computer, lowered by the peak of the whole curve so boosts cannot clip.
- **Command Rate-Limiting**: Hardware noise-mode changes from Lua are debounced (`250ms` minimum cooldown) to protect the headset's Bluetooth controller.
- **Infinite-Loop Timeout**: Any Lua hook taking longer than `1.5s` is terminated automatically without freezing your desktop.

---

## 4. Customizing with Lua (`~/.config/tunedeck/init.lua`)

Edit `~/.config/tunedeck/init.lua` and click **`↻`** in the sidebar (or run `tunedeck-sidebar --reload-lua`) to apply changes live!

### Example: Dynamic Caelestia Sync + Custom Actions + Hooks

```lua
return {
    sidebar = {
        side = "right",        -- "right" or "left"
        width = 400,
        margin = 14,
        opacity = 0.94,
        auto_show = true,      -- Auto-open when JBL headset connects
        auto_hide = true,      -- Auto-hide when disconnected
        caelestia_sync = true, -- Reads ~/.local/state/caelestia/scheme.json
    },

    presets = {
        { id = "warm_tilt", name = "Warm Tilt", bands = { 3, 2, 1, 0, 0, 0, 1, 2, 1, 0 } },
        { id = "deep_focus",  name = "Deep Focus",  bands = { 1, 1, 0, 0, 2, 3, 2, 0, -1, -1 } },
    },

    actions = {
        {
            id = "focus_anc",
            label = "Focus Mode",
            description = "Turn on ANC + set PipeWire volume to 60%",
            on_click = function(device, api)
                if device.has_anc then
                    api.set_noise_mode("anc")
                end
                api.set_system_volume(60)
                api.notify("Focus Mode", "ANC enabled • Volume 60%")
            end,
        },
    },

    hooks = {
        on_connect = function(event, api)
            local dev = event.device or {}
            api.notify("Headset Connected", (dev.name or "Headset") .. " • " .. (dev.battery or "?") .. "%")
        end,
        on_battery = function(event, api)
            if (event.battery or 100) <= 15 then
                api.notify("Low Battery", "Charge your JBL headset soon!")
            end
        end,
    },
}
```

---

## 5. Headset Status on the Caelestia Dashboard (optional)

```bash
bash ./scripts/setup-caelestia-card.sh            # add or update the card
bash ./scripts/setup-caelestia-card.sh --remove   # take it out again
caelestia shell -r -d                             # restart the shell to apply
```

While a Bluetooth headset of any brand is connected, the bottom of the dashboard's Media tab shows its name, a picture and charge ring per part (left, right and case when the headset reports them) whether each bud is worn, and buttons for the noise mode; click the name to toggle the Quick Deck. Earbuds are drawn in a shape picked from the name. Change the shape or colour, or use your own pictures, under `headsets` in `init.lua`, then run `tunedeck-sidebar --reload-lua`:

```lua
headsets = {
    { match = "Nord Buds 3", style = "nord", color = "#eeece6" },  -- styles: nord, stem, bean
    { match = "Tune Buds", left = "~/Pictures/left.png", right = "~/Pictures/right.png", case = "~/Pictures/case.png" },
}
```

Everything beyond a single battery level needs a running TuneDeck. Noise control works on supported JBL headsets and the OnePlus Nord Buds 3.

The script edits `modules/dashboard/Media.qml` in your own shell copy (`~/.config/quickshell/caelestia`) and keeps the original as `Media.qml.before-tunedeck`. Run it again if a Caelestia update replaces that file.

Other widgets can read the same data from `$XDG_RUNTIME_DIR/tunedeck-status.json`, which exists only while TuneDeck is connected to a real headset.

---

## 6. Useful Commands

| Command | Purpose |
|---|---|
| `tunedeck-sidebar --sim` | Preview the sidebar immediately without physical hardware |
| `tunedeck-sidebar --daemon` | Run in background; auto-opens on JBL Bluetooth connect |
| `tunedeck-sidebar --toggle` | Toggle visibility (bind to `SUPER + J`) |
| `tunedeck-sidebar --reload-lua` | Hot-reload `init.lua` and Caelestia colors |
| `tunedeck-gui` | Open Audio Studio (delegates to the running daemon over IPC so RFCOMM, state, and theme stay in sync) |
| `systemctl --user restart tunedeck-sidebar.service` | Cleanly restart the systemd-managed daemon (prefer this over `--replace`, which stops the service's instance and starts one outside systemd) |
