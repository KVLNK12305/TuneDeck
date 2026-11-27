-- TuneDeck User Configuration (~/.config/tunedeck/init.lua)
-- Versatile Lua customization for the Hyprland / Caelestia Sidebar.
--
-- SAFETY GUARANTEE:
--   Scripts run in a sandbox. Raw Bluetooth opcodes and destructive commands
--   cannot be called from Lua. All EQ gains are clamped to [-12, +12] dB
--   with automatic digital headroom protection, and hardware commands are
--   rate-limited to protect your headset's controller.
--
-- CUSTOMIZING:
--   Click the edit (pencil) icon in the sidebar to drag-reorder actions or pick icons,
--   or add custom Lua presets/actions/hooks right here (hot-reloads automatically!).

return {
    -- ─── Tray Popover Geometry & Hyprland Behavior ───────────────────────
    sidebar = {
        anchor = "bottom-left",  -- "bottom-left" (Caelestia tray), "bottom-right", "left", "right"
        width = 356,             -- Compact popover width
        height = 470,            -- Compact popover height
        margin_left = 68,        -- Clears Caelestia's vertical left bar
        margin_bottom = 14,      -- Gap from bottom edge
        opacity = 0.95,          -- Window translucency (0.5 - 1.0)
        auto_show = false,         -- Sits quietly in bottom-left tray; click icon or SUPER+J to open
        auto_hide = true,          -- Automatically hide when the headset disconnects
        auto_hide_on_blur = true,  -- Close popover when clicking outside it
        caelestia_sync = true,     -- Pull live Material/Catppuccin palette from ~/.local/state/caelestia/scheme.json
    },

    -- ─── Theme Overrides (optional; overrides Caelestia colors if set) ────
    theme = {
        -- accent = "#FF6600",   -- Uncomment to force classic JBL Electric Orange
    },

    -- ─── Custom Safe EQ Presets (rendered with live mini curves) ────────
    -- Note: Hardware EQ writes stay gated behind TUNEDECK_EXPERIMENTAL=1;
    -- presets safely preview & apply digital headroom scaling.
    presets = {
        {
            id = "harman_warm",
            name = "Harman Warm",
            bands = { 3, 2, 1, 0, 0, 0, 1, 2, 1, 0 },
        },
        {
            id = "late_night",
            name = "Late Night",
            bands = { -2, -1, 0, 1, 2, 2, 1, 0, -1, -2 },
        },
        {
            id = "deep_focus",
            name = "Deep Focus",
            bands = { 1, 1, 0, 0, 2, 3, 2, 0, -1, -1 },
        },
    },

    -- ─── Custom Quick Controls in the Tray Popover (button / toggle / slider) ──
    -- Built-in crisp icons: "bolt", "chat", "volume", "anc", "ambient", "talkthru",
    -- "headphones", "music", "moon", "flame", "sparkles", "sliders", "shield", "lua"
    actions = {
        {
            id = "focus_anc",
            type = "toggle",
            icon = "bolt",
            default = false,
            label = "Focus",
            description = "ANC active + comfortable 60% OS volume",
            on_toggle = function(enabled, device, api)
                api.set_state("focus_enabled", enabled)
                if enabled then
                    if device.has_anc then api.set_noise_mode("anc") end
                    api.set_system_volume(60)
                    api.set_badge("FOCUS")
                    api.toast("Focus Mode", "ANC enabled · Volume 60%")
                else
                    if device.has_ambient_aware then api.set_noise_mode("ambient") end
                    api.set_badge("")
                    api.toast("Focus Off", "Returned to Ambient")
                end
            end,
        },
        {
            id = "quick_chat",
            type = "button",
            icon = "chat",
            label = "Quick Chat",
            description = "Boost nearby voices (TalkThru) + 25% volume",
            on_click = function(device, api)
                if device.has_talkthru then
                    api.set_noise_mode("talkthru")
                elseif device.has_ambient_aware then
                    api.set_noise_mode("ambient")
                end
                api.set_system_volume(25)
                api.set_badge("CHAT")
                api.toast("Quick Chat", "Voices amplified · Vol 25%")
            end,
        },
        {
            id = "safe_cap",
            type = "slider",
            icon = "shield",
            min = 20,
            max = 85,
            default = 65,
            unit = "%",
            label = "Safe Volume Cap",
            description = "Drag or scroll to cap PipeWire listening level",
            on_change = function(val, device, api)
                api.set_system_volume(val)
                api.set_state("volume_cap", val)
            end,
        },
    },

    -- ─── Reactive Lifecycle Hooks ────────────────────────────────────────
    hooks = {
        on_connect = function(event, api)
            local dev = event.device or {}
            local batt = dev.battery and dev.battery >= 0 and (dev.battery .. "%") or "unknown"
            api.log("Lua on_connect: " .. (dev.name or "JBL Device") .. " (battery: " .. batt .. ")")
            api.notify("JBL Connected", (dev.name or "Headset") .. " · Battery: " .. batt)
        end,

        on_battery = function(event, api)
            local level = event.battery or -1
            if level > 0 and level <= 15 then
                api.notify("JBL Low Battery", "Battery at " .. level .. "%. Consider charging soon.")
            end
        end,

        on_noise_mode = function(event, api)
            api.log("Noise mode -> " .. tostring(event.mode))
        end,

        on_disconnect = function(event, api)
            api.log("Headset disconnected")
        end,
    },
}
