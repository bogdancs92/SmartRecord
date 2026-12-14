"""Builds the installable program.

  dist\\SmartRecord\\                      the program (PyInstaller): SmartRecord.exe + SmartRecord-cli.exe
  dist\\SmartRecord-Setup-<version>.exe    the installer to give to other PCs (Inno Setup)
  dist\\SmartRecord-Update-<version>.exe   with --update, instead of the line above: a small installer that
                                          only replaces the exe files of a PC that already has SmartRecord

Run it through build.bat (or build_simple.bat for --update). It needs the project's Python environment
(setup.bat). The installers need Inno Setup 6 (winget install JRSoftware.InnoSetup); without it the full
build makes a zip of the program instead.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from smartrecord import __version__  # noqa: E402

DIST, BUILD = ROOT / "dist", ROOT / "build"
PROGRAM = DIST / "SmartRecord"


def run(*command: object, **kwargs) -> None:
    print("\n>", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def find_inno() -> Path | None:
    candidates = [shutil.which("ISCC")]
    for variable, subfolder in (("LOCALAPPDATA", "Programs"), ("ProgramFiles(x86)", ""), ("ProgramFiles", "")):
        base = os.environ.get(variable)
        if base:
            candidates.append(str(Path(base, subfolder, "Inno Setup 6", "ISCC.exe")))
    return next((Path(c) for c in candidates if c and Path(c).is_file()), None)


def python_version_digits() -> str:
    """The Python version as digits: 314 for Python 3.14. PyInstaller puts the runtime next to the libraries as
    python314.dll, and the update setup looks for that file in the installed folder, to refuse a PC whose
    program was packed with another Python."""
    digits = f"{sys.version_info.major}{sys.version_info.minor}"
    dll = PROGRAM / "_internal" / f"python{digits}.dll"
    if not dll.is_file():
        raise SystemExit(f"{dll} does not exist: PyInstaller packed the program differently "
                         "than packaging/SmartRecord-update.iss expects.")
    return digits


def smoke_test() -> None:
    """Starts the freshly built program, with a throw-away data folder, to catch a broken package."""
    exe = PROGRAM / "SmartRecord-cli.exe"
    with tempfile.TemporaryDirectory() as data:
        env = {**os.environ, "LOCALAPPDATA": data}
        reply = subprocess.run([str(exe), "--version"], capture_output=True, text=True, env=env, check=True)
        if reply.stdout.strip() != __version__:
            raise SystemExit(f"Smoke test failed: {exe.name} says {reply.stdout.strip()!r}, expected {__version__!r}")
        print(f"\nSmoke test: {exe.name} starts and reports version {__version__}")
        report = subprocess.run([str(exe), "doctor"], capture_output=True, encoding="oem", errors="replace", env=env)
    for line in report.stdout.splitlines():
        if line.startswith("[FAIL"):  # a PC without a screen or sound device fails here; not a packaging problem
            print("  Warning:", line[:200])


def main(arguments: list[str]) -> int:
    if arguments not in ([], ["--update"]):
        raise SystemExit("Usage: build.py [--update]   (--update: the small update setup, see build_simple.bat)")
    update_only = bool(arguments)
    inno = find_inno()
    if update_only and not inno:  # say so now, not after the minutes the tests and PyInstaller take
        raise SystemExit("Inno Setup was not found (install it: winget install JRSoftware.InnoSetup), "
                         "so the update setup cannot be made.")
    run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", cwd=ROOT)
    run(sys.executable, "-m", "PyInstaller", "packaging/SmartRecord.spec", "--noconfirm", "--clean",
        "--distpath", DIST, "--workpath", BUILD, cwd=ROOT)
    smoke_test()
    if update_only:
        run(inno, f"/DAppVersion={__version__}", f"/DPythonVersion={python_version_digits()}",
            "packaging/SmartRecord-update.iss", cwd=ROOT)
        result = DIST / f"SmartRecord-Update-{__version__}.exe"
    elif inno:
        run(inno, f"/DAppVersion={__version__}", "packaging/SmartRecord.iss", cwd=ROOT)
        result = DIST / f"SmartRecord-Setup-{__version__}.exe"
    else:
        print("\nInno Setup was not found (install it: winget install JRSoftware.InnoSetup), "
              "so there is no installer. Making a zip of the program instead.")
        archive = DIST / f"SmartRecord-{__version__}-portable"
        result = Path(shutil.make_archive(str(archive), "zip", DIST, "SmartRecord"))
    print(f"\nDone: {result} ({result.stat().st_size / 1e6:.1f} MB)")
    if update_only:
        print("It only replaces SmartRecord.exe and SmartRecord-cli.exe on a PC that already has SmartRecord, "
              "installed with a full setup. That is enough while nothing else changed since that setup:\n"
              "no new library with DLLs, no other Python or PyInstaller version, no new ffmpeg. "
              "If something did, build the full setup with build.bat.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
