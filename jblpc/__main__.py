"""
TuneDeck entry point.

Usage:
    python -m jblpc              # Launch TUI (default)
    tunedeck                     # Launch TUI
    tunedeck --sim               # Launch TUI in simulation mode
    tunedeck cli <cmd>           # CLI mode
    tunedeck cli --sim <cmd>     # CLI simulation mode
    tunedeck gui                 # Audio Studio GUI
    tunedeck sidebar             # Quick Control SideDeck
    tunedeck setup               # Configure shortcuts, autostart & activate SideDeck
    tunedeck update              # Check for and install TuneDeck updates
"""

import sys
from .protocol import load_config
from .controller import HeadsetController


def main():
    args = sys.argv[1:]

    # Package setup & SideDeck activation (`tunedeck setup`, `install`, `activate`, `--setup`)
    if "--setup" in args or (args and args[0] in ("setup", "install", "activate")):
        from .setup_cmd import run_setup
        setup_args = [a for a in args if a not in ("setup", "install", "activate", "--setup")]
        sys.exit(run_setup(setup_args))

    # Self-update (`tunedeck update [--check]`, `tunedeck --update`)
    if "--update" in args or (args and args[0] == "update"):
        from .updater import run_update_cli
        upd_args = [a for a in args if a not in ("update", "--update")]
        sys.exit(run_update_cli(upd_args))

    # Check for simulation flag
    simulate = "--sim" in args
    args = [a for a in args if a != "--sim"]

    # Check for model flag
    model_name = None
    if "--model" in args:
        idx = args.index("--model")
        if idx + 1 < len(args):
            model_name = args[idx + 1]
            args = args[:idx] + args[idx + 2:]

    # Sidebar mode (e.g. `tunedeck sidebar` or `tunedeck --sidebar`)
    if "--sidebar" in args or (args and args[0] == "sidebar"):
        from tunedeck_gui.sidebar_main import main as sidebar_main
        sb_args = [a for a in args if a not in ("--sidebar", "sidebar")]
        if simulate:
            sb_args.append("--sim")
        if model_name:
            sb_args.extend(["--model", model_name])
        sys.exit(sidebar_main(sb_args))

    # GUI mode (e.g. `tunedeck gui` or `tunedeck --gui`)
    if "--gui" in args or (args and args[0] == "gui"):
        from tunedeck_gui.__main__ import main as gui_main
        gui_args = [a for a in args if a not in ("--gui", "gui")]
        if simulate:
            gui_args.append("--sim")
        if model_name:
            gui_args.extend(["--model", model_name])
        sys.exit(gui_main(gui_args))

    # CLI mode
    if args and args[0] == "cli":
        from .cli import run_cli
        cli_args = list(args[1:])
        if simulate:
            cli_args.append("--sim")
        if model_name:
            cli_args.extend(["--model", model_name])
        code = run_cli(cli_args)
        sys.exit(code)

    # TUI mode (default)
    try:
        config = load_config()
        bt_address = None

        # Dynamically discover active JBL device at runtime (no hardcoded MACs)
        if not simulate:
            try:
                from .protocol import get_active_jbl_device, save_config
                from .models import match_device_profile
                active_dev = get_active_jbl_device()
                if active_dev and active_dev.get("address"):
                    bt_address = active_dev["address"]
                    if active_dev.get("connected"):
                        config["bluetooth_address"] = bt_address
                        save_config(config)
                    if not model_name and active_dev.get("name"):
                        matched = match_device_profile(active_dev["name"])
                        if matched:
                            model_name = matched.model_id
            except Exception:
                pass

        if not bt_address:
            bt_address = config.get("bluetooth_address", "")

        controller = HeadsetController(bt_address=bt_address, simulate=simulate, model=model_name)

        from .tui.app import run_tui
        run_tui(controller)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:
        from rich.console import Console
        Console(stderr=True).print(f"[red]✗ Error:[/] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
