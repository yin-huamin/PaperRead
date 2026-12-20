#!/usr/bin/env python3
"""Create the PaperRead desktop shortcut on Windows.

The shortcut points at the pythonw.exe next to the Python interpreter that
runs this script, so it works from any folder and on any Windows machine.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _ps_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> int:
    if os.name != "nt":
        print("This shortcut installer only supports Windows.")
        print("On Linux / macOS just run: python3 app.py")
        return 1

    root = Path(__file__).resolve().parent.parent
    app_py = root / "app.py"
    icon = root / "assets" / "paperread-logo.ico"
    if not icon.is_file():
        icon = root / "assets" / "paperread.ico"
    if not app_py.is_file():
        print(f"app.py was not found: {app_py}")
        return 1

    interpreter = Path(sys.executable).resolve()
    pythonw = interpreter.with_name("pythonw.exe")
    target = pythonw if pythonw.is_file() else interpreter

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        print("PowerShell was not found; cannot create the shortcut.")
        return 1

    icon_location = (str(icon) + ",0") if icon.is_file() else ""
    script = f"""
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$linkPath = Join-Path $desktop 'PaperRead.lnk'
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($linkPath)
$lnk.TargetPath = {_ps_string(str(target))}
$lnk.Arguments = {_ps_string('"' + str(app_py) + '"')}
$lnk.WorkingDirectory = {_ps_string(str(root))}
$lnk.IconLocation = {_ps_string(icon_location)}
$lnk.Description = 'PaperRead - paper to WeChat article'
$lnk.WindowStyle = 1
$lnk.Save()
if (-not (Test-Path -LiteralPath $linkPath)) {{ throw 'shortcut file was not written' }}
"""
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Could not create the shortcut: {exc}")
        return 1

    if result.returncode != 0:
        print("Could not create the shortcut.")
        detail = (result.stderr or result.stdout or "").strip()
        if detail:
            print(detail[:800])
        return 1

    print("Desktop shortcut created: PaperRead.lnk")
    if target == interpreter:
        print("Note: pythonw.exe was not found; the shortcut may open a console window.")
    if not icon.is_file():
        print("Note: PaperRead icon files were not found; the default Python icon was used.")
    print("Double-click PaperRead on the Desktop to start.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
