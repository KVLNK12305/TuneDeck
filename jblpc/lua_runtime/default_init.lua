-- TuneDeck User Configuration (~/.config/tunedeck/init.lua)
-- Compact Lua-customizable Quick Control Deck. Works on any desktop.
--
-- SAFETY GUARANTEE:
--   Scripts run in a sandbox. Raw Bluetooth opcodes and destructive commands
--   cannot be called from Lua. All EQ gains are clamped to [-12, +12] dB
--   with automatic digital headroom protection, and hardware commands are
--   rate-limited to protect your headset's controller.

return {
    -- ─── Quick Control Deck Geometry & Behavior ──────────────────────────
    sidebar = {
        anchor = "auto",         -- "auto", "bottom-left", "bottom-right", "top-right", "left", "right"
        width = 350,             -- Compact deck width
        height = 340,            -- Auto-fits content height cleanly
        margin_left = 72,        -- Left gap when a left panel is present (Caelestia)
        margin_bottom = 14,      -- Gap from bottom edge
        opacity = 0.96,          -- Deck translucency (0.5 - 1.0)
        auto_show = false,         -- Click the tray icon or your shortcut to open the deck
        auto_hide = true,          -- Automatically hide when the headset disconnects
        auto_hide_on_blur = true,  -- Dismiss deck when clicking outside it
        caelestia_sync = true,     -- Follow Caelestia's palette when it is installed; ignored otherwise
        hotkey = "Ctrl+Alt+J",     -- Global Windows toggle shortcut (set "" to disable)
        hotkeys = {                -- Optional global Windows hotkey mappings:
            -- ["Ctrl+Alt+N"] = "cycle_noise",
            -- ["Ctrl+Alt+E"] = "cycle_eq",
            -- ["Ctrl+Alt+M"] = "toggle_mute",
            -- ["Ctrl+Alt+F"] = "action:focus_anc",
        },
    },

    -- ─── Theme Overrides (optional; overrides system colors if set) ───────
    theme = {
        -- accent = "#FF6600",   -- Uncomment to force classic JBL Electric Orange
    },

    -- ─── Headset Pictures (Caelestia dashboard; first `match` in the name wins) ─
    -- style: "nord" (OnePlus Nord Buds), "stem", or "bean" (no stem).
    -- left / right / case: your own pictures instead, e.g. "~/Pictures/left.png".
    headsets = {
        -- { match = "Nord Buds 3", style = "nord", color = "#4a4d55" },
    },

    -- ─── Custom Safe EQ Presets (mini curve selector + full EQ deep-link) ─
    presets = {
        {
            id = "warm_tilt",
            name = "Warm Tilt",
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

    -- ─── Custom Quick Controls in the Deck (toggle / button / slider) ──────
    -- Built-in crisp icons: "bolt", "chat", "volume", "anc", "ambient", "talkthru",
    -- "headphones", "music", "moon", "flame", "sparkles", "sliders", "shield", "lua"
    actions = {
        {
            id = "focus_anc",
            type = "toggle",
            icon = "bolt",
            default = false,
            label = "Focus Mode",
            subtitle = "ANC · 60%",
            description = "ANC active + comfortable 60% OS volume",
            on_toggle = function(enabled, device, api)
                api.set_state("focus_enabled", enabled)
                if enabled then
                    if device.has_anc then api.set_noise_mode("anc") end
                    api.set_system_volume(60)
                    api.set_badge("FOCUS")
                    api.toast("Focus Mode", "ANC · 60%")
                else
                    if device.has_ambient_aware then api.set_noise_mode("ambient") end
                    api.set_badge("")
                    api.toast("Focus Off", "Ambient")
                end
            end,
        },
        {
            id = "quick_chat",
            type = "button",
            icon = "chat",
            label = "Quick Chat",
            subtitle = "TalkThru · 25%",
            description = "Boost nearby voices (TalkThru) + 25% volume",
            on_click = function(device, api)
                if device.has_talkthru then
                    api.set_noise_mode("talkthru")
                elseif device.has_ambient_aware then
                    api.set_noise_mode("ambient")
                end
                api.set_system_volume(25)
                api.set_badge("CHAT")
                api.toast("Quick Chat", "TalkThru · 25%")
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
            description = "Upper limit for the OS volume; only lowers it when above",
            on_change = function(val, device, api)
                -- A cap is a ceiling, not a volume knob: remember the limit and
                -- only pull the volume down if it is currently louder.
                api.set_state("volume_cap", val)
                local vol = tonumber(device.system_volume)
                if vol and vol > val then
                    api.set_system_volume(val)
                end
            end,
        },
    },

    -- ─── Reactive Lifecycle Hooks ────────────────────────────────────────
    hooks = {
        on_connect = function(event, api)
            local dev = event.device or {}
            local batt = dev.battery and dev.battery >= 0 and (dev.battery .. "%") or "unknown"
            api.log("Lua on_connect: " .. (dev.name or "Headset") .. " (battery: " .. batt .. ")")
            local mode = dev.has_anc and dev.noise_mode and (" · " .. dev.noise_mode) or ""
            api.notify("Headset Connected", (dev.name or "Headset") .. " · Battery: " .. batt .. mode)
        end,

        on_battery = function(event, api)
            local level = event.battery or -1
            if level > 0 and level <= 15 then
                api.notify("Headset Battery Low", "Battery at " .. level .. "%. Consider charging soon.")
            end
        end,

        on_volume_change = function(event, api)
            -- Enforce the Safe Volume Cap when the deck volume slider goes above it.
            local cap = tonumber(api.get_state("volume_cap", nil))
            local vol = tonumber(event.volume)
            if cap and vol and vol > cap then
                api.set_system_volume(cap)
                api.toast("Volume capped", "Limited to " .. cap .. "%")
            end
        end,

        on_noise_mode = function(event, api)
            api.log("Noise mode -> " .. tostring(event.mode))
        end,

        on_disconnect = function(event, api)
            local dev = event.device or {}
            api.log("Headset disconnected")
            api.notify("Headset Disconnected", dev.name or "Headset")
        end,
    },
}
