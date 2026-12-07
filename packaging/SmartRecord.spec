# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for SmartRecord.

Produces dist\\SmartRecord\\ with two programs that share one set of libraries:
  SmartRecord.exe      the window, no console. Shortcuts and Task Scheduler start this one.
  SmartRecord-cli.exe  the same program with a console, for typing commands in a terminal.

Build with build.bat (or: python -m PyInstaller packaging/SmartRecord.spec --noconfirm).
"""
import sys
from pathlib import Path

import imageio_ffmpeg
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))
from smartrecord import __version__  # noqa: E402

ICON = ROOT / "smartrecord" / "smartrecord.ico"


def version_info(original_name):
    """The "Details" tab of the exe's properties."""
    numbers = tuple(([int(part) for part in __version__.split(".")] + [0, 0, 0, 0])[:4])
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004,
                          fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable("040904B0", [
                StringStruct("FileDescription", "SmartRecord - joins online meetings and records them"),
                StringStruct("FileVersion", __version__),
                StringStruct("InternalName", "SmartRecord"),
                StringStruct("OriginalFilename", original_name),
                StringStruct("ProductName", "SmartRecord"),
                StringStruct("ProductVersion", __version__),
            ])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (imageio_ffmpeg.get_ffmpeg_exe(), "ffmpeg"),  # found by recorder.find_ffmpeg()
        (str(ICON), "smartrecord"),  # window icon, found by gui.ICON
    ],
    hiddenimports=[],
    hookspath=[],
    # ffmpeg is added above; without this the imageio_ffmpeg hook would bundle a second copy (100 MB).
    excludes=["imageio_ffmpeg"],
    noarchive=False,
)
pyz = PYZ(a.pure)


def program(name, console):
    return EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=name,
        icon=str(ICON),
        console=console,
        version=version_info(name + ".exe"),
        upx=False,  # UPX-packed programs are flagged by antivirus far more often
    )


coll = COLLECT(
    program("SmartRecord", console=False),
    program("SmartRecord-cli", console=True),
    a.binaries,
    a.datas,
    upx=False,
    name="SmartRecord",
)
