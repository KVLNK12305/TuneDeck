<p align="center">
  <img src="assets/logo.png" alt="TuneDeck Logo" width="220">
</p>


# TuneDeck

A terminal, desktop studio, tray deck, and CLI controller for JBL headphones and earbuds, over the Airoha RACE and Harman Bluetooth LE protocols.

> Independent project. Not affiliated with or endorsed by JBL, Harman, or Samsung. Trademarks belong to their owners.

## Preview

<table>
  <tr>
    <td width="64%" align="center">
      <img src="assets/screenshots/studio_eq.png" alt="TuneDeck Audio Studio &amp; Interactive EQ"><br>
      <sub><b>Audio Studio</b> — live theme sync, draggable 10-band EQ curve, and hardware hero</sub>
    </td>
    <td width="36%" align="center">
      <img src="assets/screenshots/quick_deck.png" alt="TuneDeck Quick Control Deck"><br>
      <sub><b>Quick Tray Deck</b> — customizable pill deck anchored beside your tray</sub>
    </td>
  </tr>
</table>

<details>
<summary>More views: inline EQ Curve drawer &amp; Battery Health telemetry chart</summary>

<table>
  <tr>
    <td width="36%" align="center">
      <img src="assets/screenshots/quick_deck_eq.png" alt="Quick Deck EQ Curves Drawer"><br>
      <sub><b>Inline EQ Curves</b> — switch curves from the deck or jump to 10-band studio</sub>
    </td>
    <td width="64%" align="center">
      <img src="assets/screenshots/battery_health.png" alt="Battery Health Telemetry Chart"><br>
      <sub><b>Battery Health &amp; Telemetry</b> — live discharge timeline, cycle count (EFC), and retention</sub>
    </td>
  </tr>
</table>

</details>

## Highlights

- **Audio Studio (`tunedeck-gui`)**: Desktop studio with a direct-manipulation 10-band EQ spline canvas (drag curve nodes, scroll for `±1 dB`, double-click to zero), live digital headroom trim badge, OS Output Volume slider, animated battery dial, `Ctrl+K` Command Palette, stackable toast notifications, and **Battery Health & Telemetry Chart**. Can be opened directly or in-process from the Quick Control Deck sharing the same live Bluetooth connection.
- **Quick Control Deck (`tunedeck-sidebar`)**: Borderless animated tray deck across **Linux (Wayland/X11)** and **Windows 10/11** with split expandable drawers (`Noise Mode →`, `EQ Curve →`), circular icon sliders (`wpctl` / `pactl` / `amixer` / Windows CoreAudio COM), inline Icon/Order Customizer, and sandboxed Lua scripting (`init.lua`).
- **OS-Agnostic Backends**: Native Win32 SetupAPI + CoreAudio COM on Windows (zero `powershell.exe` popups), BlueZ D-Bus / `bluetoothctl` + PipeWire/PulseAudio on Linux, and `uv` / `pip` / `python3` compatibility everywhere.

## Status

Tested on real hardware: Tune 770NC on Linux (maintainer), and Tune 255NC on Linux and Windows (tester, #2). Everything else is untested or simulated.

| Feature | Status |
|---|---|
| Noise control, Airoha models (e.g. Tune 770NC) | Works on real hardware. Mode changes made on the headset are picked up. |
| Noise control, Bluetooth LE models (e.g. Tune 255NC, Live 770NC, Tune 780NC) | Works on a real Tune 255NC on Linux and Windows. Other models use the same captured commands but are not confirmed yet. |
| Battery level | Works, read from the OS Bluetooth stack (BlueZ D-Bus / UPower / Win32 PnP). Bluetooth LE models also report it themselves. |
| Equalizer | Linux with PipeWire and WirePlumber 0.5+: applied on the computer, for any connected Bluetooth headset, while the deck, Studio or terminal UI is running. Nothing is written to the headset, so it does not affect sound from your phone. Elsewhere, curves can only be edited and saved. |
| Other brands | Linux: battery, volume and equalizer. Windows: battery and volume, not yet confirmed on a real PC. Noise control is specific to each brand: JBL, plus the OnePlus Nord Buds 3. |
| Remote power-off | Experimental. Opcode unverified. Needs `TUNEDECK_EXPERIMENTAL=1`. |
| TWS left/right/case battery, firmware | Read over Google Fast Pair, only when the headset does not answer the control protocol. Not yet confirmed on hardware. |
| JBL Go 4 and Clip 5 speakers | Battery level, firmware version and the speaker's own equalizer (5 bands, ±6 dB, and presets) over Bluetooth LE, on Linux and Windows. The speaker stores the curve, so it also applies to sound from your phone. Battery is confirmed by an owner on the Go 4 (#6). The equalizer uses commands captured from a Go 4, but is not yet confirmed with TuneDeck. Nothing is confirmed on the Clip 5 yet (#7); if its equalizer answers differently, TuneDeck leaves it alone and uses the computer-side one. |
| Other speakers / PartyBox | Not implemented. Demo only. |

| OS | Hardware control |
|---|---|
| Linux | Yes (BlueZ 5.55+, RFCOMM and Bluetooth LE) |
| Windows | Yes (native SetupAPI + CoreAudio COM + Win32 global hotkeys) |
| macOS | Currently untested (simulator supported) |

## Install

### Windows: setup file

Download `TuneDeck-Setup-<version>.exe` from the [latest release](https://github.com/KVLNK12305/TuneDeck/releases/latest) and run it. It needs no Python and no administrator rights, adds shortcuts and (if you want) starts the Quick Deck when you sign in.

The file isn't signed with a paid certificate, so Windows SmartScreen may say "Windows protected your PC". If you downloaded it from the link above, choose **More info**, then **Run anyway**.

The setup file doesn't add the `tunedeck` command to your `PATH`. For the command line, open **TuneDeck Terminal** from the Start menu or use the `uv` install below.

### Arch Linux

```bash
git clone https://github.com/KVLNK12305/TuneDeck.git
cd TuneDeck/packaging/aur
makepkg -si          # builds and installs the package with pacman
tunedeck setup       # as your normal user: starts the Quick Deck now and at login
```

To update, run `git pull` and then `makepkg -si` in that folder. TuneDeck is **not on the AUR yet** (new AUR accounts are paused), so a `tunedeck` package there is not from this project.

### Every other install

Requires Python 3.10+. On Linux you need BlueZ running and your user in the `bluetooth` group (and `libxcb-cursor0` on X11).

#### Single-Command Global Install (No `.venv` Activation Required)

`tunedeck` bundles the **TUI (`tunedeck`)**, **Audio Studio GUI (`tunedeck-gui`)**, **Quick SideDeck (`tunedeck-sidebar`)**, and **CLI (`tunedeck cli` / `jblpc`)** in one package:

```bash
# 1. Install once globally with uv (or pipx / pip)
uv tool install git+https://github.com/KVLNK12305/TuneDeck.git
# (Or from a local clone: uv tool install .)

# 2. Register OS shortcuts/autostart, create init.lua, and activate Quick SideDeck now
tunedeck setup
```

`tunedeck setup` adds Start Menu / Desktop / XDG launchers + Login Startup (`Ctrl+Alt+J` on Windows, tray/systemd on Linux) and immediately starts the Quick Control SideDeck in the background. Use `--no-startup`, `--no-desktop`, `--no-start`, `--sim`, or `--uninstall` as needed.

#### From Source / Development (`.venv`)

```bash
git clone https://github.com/KVLNK12305/TuneDeck.git
cd TuneDeck
uv sync
uv run pytest
```

#### One-Command Desktop, Shortcuts & Tray Autostart Setup

- **Windows 10/11:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1
  ```
  This syncs `.venv` (via `uv` or `pip`), generates `assets\logo.ico`, installs global CLI shims (`tunedeck`, `tunedeck-gui`, `tunedeck-sidebar`) into `%USERPROFILE%\.local\bin` and your User `PATH`, adds Start Menu + Desktop shortcuts, enables Login Startup for the tray daemon, and binds **`Ctrl+Alt+J`** globally.
  Optional flags: `-NoStartup`, `-NoDesktop`, `-NoPath`, `-Uninstall`.
- **Linux (any distro and desktop):** `./scripts/install-launcher.sh`. Needs BlueZ; `bluetoothctl` and systemd are used when present but not required.
- **Optional extras for Hyprland + Caelestia:** `./scripts/setup-hyprland.sh` ([setup guide](docs/HYPRLAND_CAELESTIA_SETUP.md))

Pair your headphones in your system Bluetooth settings first.

### Uninstall

Remove the shortcuts, autostart and background deck first, then the program:

| Installed with | Run |
|---|---|
| Windows setup file | Settings > Apps > Installed apps > TuneDeck > Uninstall (this is the only step) |
| Arch package | `tunedeck setup --uninstall`, then `sudo pacman -R tunedeck` |
| `uv tool install` | `tunedeck setup --uninstall`, then `uv tool uninstall tunedeck` |
| `pipx` / `pip` | `tunedeck setup --uninstall`, then `pipx uninstall tunedeck` / `pip uninstall tunedeck` |
| `install-launcher.sh` (Linux) | `./scripts/install-launcher.sh --uninstall`, then delete the cloned folder |
| `install-windows.ps1` | `powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Uninstall`, then delete the cloned folder |

Your settings and battery history are kept. To remove them too, delete the `tunedeck` and `jblpc` folders in `~/.config`, `~/.local/share` and `~/.local/state` (Linux), or in `%APPDATA%` and `%LOCALAPPDATA%` (Windows).

On Hyprland, also remove the TuneDeck lines from `hyprland.conf` or Caelestia's `hypr-user.lua`, and run `./scripts/setup-caelestia-card.sh --remove` if you added the dashboard card.

## Usage

```bash
tunedeck              # terminal UI
tunedeck-gui          # desktop Audio Studio (Qt Quick / QML, PySide6)
tunedeck-sidebar      # tray icon & Lua quick-control deck (--daemon / --toggle)
tunedeck cli status   # scriptable CLI
tunedeck update       # check & install latest updates (or click Update in Studio / Tray)
```

Add `--sim --model "JBL Tune 770NC"` to any of them to run without hardware. Use `tunedeck update --check` to check without installing; `tunedeck update` auto-detects `git` clones, `uv tool` installs, or `pip` environments and cleanly restarts the Quick Deck daemon. The Arch package and the Windows setup file follow [releases](https://github.com/KVLNK12305/TuneDeck/releases/latest) instead: there `tunedeck update` tells you when a new version is out and how to get it.

> **One UI, two windows:** Studio and Quick Deck are QML views (`tunedeck_gui/qml/`) over one shared Python view model (`tunedeck_gui/qml_backend.py`), so a change in either window shows up in the other immediately. Both layouts are responsive: Studio reflows its header and cards at 1060 px and 760 px (minimum 420 px wide), and the deck sizes itself to its content.

> **Keeping Audio Studio & Quick Deck in sync:**
> - When `tunedeck-sidebar --daemon` is running, launching `tunedeck-gui` (without `--sim`, `--model`, or `--address`) automatically delegates to the running daemon over IPC so both windows share the same Bluetooth RFCOMM connection, live device state, and tray theme preset.
> - **Restarting the background daemon:** On Linux with `systemd --user` (`tunedeck-sidebar.service`, `Restart=on-failure`), restart via `systemctl --user restart tunedeck-sidebar.service` instead of `tunedeck-sidebar --replace --daemon` (`--replace` stops the service's instance and starts a new one outside systemd). Older installs wrote `Restart=always`, which relaunches a duplicate `--daemon` every 2 s; re-run `tunedeck-sidebar --setup` to rewrite the unit. On Windows or standalone runs without systemd, use `tunedeck-sidebar --replace --daemon`.

### Shortcuts & Keyboard Mappings

#### Global Shortcuts
- **Windows:** **`Ctrl+Alt+J`** toggles the Quick Control Deck from any window (requires `tunedeck-sidebar --daemon`, started automatically by `install-windows.ps1`).
- **Linux (any desktop):** bind `tunedeck-sidebar --toggle` to a key in your desktop's keyboard settings (GNOME: Keyboard > Custom Shortcuts; KDE: Shortcuts > Add Command; Sway/i3: `bindsym $mod+j exec tunedeck-sidebar --toggle`).
- **Hyprland / Caelestia:** `scripts/setup-hyprland.sh` can set up **`SUPER + J`** for you.

Customize global Windows hotkeys and extra mappings in `%APPDATA%\tunedeck\init.lua`:

```lua
sidebar = {
    anchor = "bottom-right",
    hotkey = "Ctrl+Alt+J",       -- Global toggle shortcut (set "" to disable)
    hotkeys = {
        ["Ctrl+Alt+N"] = "cycle_noise",
        ["Ctrl+Alt+E"] = "cycle_eq",
        ["Ctrl+Alt+M"] = "toggle_mute",
        ["Ctrl+Alt+F"] = "action:focus_anc",
    },
}
```

Supported hotkey targets: `toggle`, `show`, `hide`, `cycle_noise`, `cycle_eq`, `toggle_mute`, `anc`, `ambient`, `talkthru`, `noise_off`, `studio` / `eq`, `health`, `reload`, and `action:<action_id>`.

#### Quick Control Deck Keys (when focused)
| Key | Action |
|---|---|
| `1` / `2` / `3` / `4` | Set Noise Mode: ANC / Ambient / TalkThru / Off |
| `N` | Cycle Noise Mode |
| `E` | Cycle EQ Curve |
| `M` | Toggle system audio mute |
| `+` / `-` or `↑` / `↓` | Adjust system volume (`±5%`) |
| `Ctrl+K` | Open Command Palette |
| `Ctrl+E` | Open Full 10-Band Audio Studio |
| `Ctrl+R` / `F5` | Reload `init.lua` & theme palette |
| `Esc` | Back from sub-drawer or hide deck |

#### Audio Studio Keys
| Key | Action |
|---|---|
| `Ctrl+K` | Open Command Palette (search presets, noise modes, models, tabs) |
| `Ctrl+S` | Save EQ curve to `config.json` |

### CLI commands

| Command | Description |
|---|---|
| `status [--json]` | Connection state, model, noise mode, battery |
| `anc` / `ambient` / `talkthru` / `off` | Set noise mode |
| `battery` | Battery level |
| `health [--json]` | Estimated battery health, cycles and retention trend |
| `battery-log` | Record a battery reading into the health database |
| `eq [preset or bands...] [--save]` | View or set EQ (setting needs the deck, Studio or terminal UI open with a curve active) |
| `poweroff` | Power off headphones (experimental) |
| `scan` | List paired JBL devices |
| `models` | List model profiles |
| `diagnose` | Dump diagnostics for an uncataloged device |

```bash
tunedeck cli eq bass --save
tunedeck cli eq 5 4 3 2 1 0 -1 -2 -3 -4   # gains in dB, -12 to +12
```

### TUI keys

`q` quit, `c`/`x` connect/disconnect, `n` cycle noise mode, `1`-`4` pick noise mode (Off / ANC / Ambient / TalkThru; note the order differs from the Quick Deck), `r` refresh, `e` cycle EQ preset, arrows or `a`/`d`/`w`/`s` edit EQ bands, `Ctrl+S` save EQ, `b` refresh battery, `h` battery health, `p` power off, `m` toggle sim/hardware.

## Model profiles

The catalog has 64 JBL models. Profiles decide which controls the UI shows and are built from public product specs, **not tested per model**. JBL headsets use several different control protocols; [this page](docs/research/jbl_protocol_families.md) lists which model uses which. TuneDeck starts from that list and then checks what the headset answers. Portable speakers other than the Go 4 and Clip 5, and PartyBox models, are demo only. Run `tunedeck cli models` for the full list.

If you own a JBL headset and try this, please open an issue with your model and what worked. `tunedeck cli diagnose` output helps.

## Configuration

Config lives in `~/.config/tunedeck/config.json` (Linux), `~/Library/Application Support/tunedeck/` (macOS), or `%APPDATA%\tunedeck\` (Windows). Sidebar scripting, hotkeys, and custom actions live in `~/.config/tunedeck/init.lua` (`%APPDATA%\tunedeck\init.lua` on Windows).

- `JBL_BD="AA:BB:CC:DD:EE:FF"` selects a specific device.
- `TUNEDECK_EXPERIMENTAL=1` enables unverified commands (power-off).

## Tests

```bash
# Using uv
uv sync --extra gui --extra test
uv run pytest -q -m "not hardware"

# Or via cross-platform runner scripts (auto-detects uv or pip/python3)
./run_tests.sh        # Linux / macOS
.\run_tests.ps1       # Windows PowerShell
```

## License

MIT
