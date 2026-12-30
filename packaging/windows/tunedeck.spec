# PyInstaller build of the Windows app: one folder, three programs that share it.
# Run from the repo root: pyinstaller packaging/windows/tunedeck.spec
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.join(SPECPATH, "..", "..")
datas = collect_data_files("tunedeck_gui") + collect_data_files("jblpc", includes=["**/*.lua"])
hidden = collect_submodules("jblpc") + collect_submodules("tunedeck_gui") + collect_submodules("textual.widgets")

programs = []
for name, module, console in (
    ("tunedeck", "jblpc.__main__", True),
    ("tunedeck-gui", "tunedeck_gui.__main__", False),
    ("tunedeck-sidebar", "tunedeck_gui.sidebar_main", False),
):
    launcher = os.path.join(workpath, f"{name}.py")
    with open(launcher, "w", encoding="utf-8") as f:
        # The modules use relative imports, so they cannot be the start script themselves.
        f.write(f"import sys\nfrom {module} import main\nsys.exit(main())\n")
    a = Analysis([launcher], pathex=[ROOT], datas=datas, hiddenimports=hidden)
    exe = EXE(
        PYZ(a.pure),
        a.scripts,
        exclude_binaries=True,
        name=name,
        console=console,
        icon=os.path.join(ROOT, "assets", "logo.png"),
    )
    programs += [exe, a.binaries, a.datas]

COLLECT(*programs, name="tunedeck")
