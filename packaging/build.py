"""Builds the installable program.

  dist\\SmartRecord\\                     the program (PyInstaller): SmartRecord.exe + SmartRecord-cli.exe
  dist\\SmartRecord-Setup-<version>.exe   the installer to give to other PCs (Inno Setup)

Run it through build.bat. It needs the project's Python environment (setup.bat). The installer needs
Inno Setup 6 (winget install JRSoftware.InnoSetup); without it a zip of the program is made instead.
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


def main() -> int:
    run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", cwd=ROOT)
    run(sys.executable, "-m", "PyInstaller", "packaging/SmartRecord.spec", "--noconfirm", "--clean",
        "--distpath", DIST, "--workpath", BUILD, cwd=ROOT)
    smoke_test()
    inno = find_inno()
    if inno:
        run(inno, f"/DAppVersion={__version__}", "packaging/SmartRecord.iss", cwd=ROOT)
        result = DIST / f"SmartRecord-Setup-{__version__}.exe"
    else:
        print("\nInno Setup was not found (install it: winget install JRSoftware.InnoSetup), "
              "so there is no installer. Making a zip of the program instead.")
        archive = DIST / f"SmartRecord-{__version__}-portable"
        result = Path(shutil.make_archive(str(archive), "zip", DIST, "SmartRecord"))
    print(f"\nDone: {result} ({result.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
