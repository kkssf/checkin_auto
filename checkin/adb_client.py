from __future__ import annotations

import pathlib
import subprocess
import time
import os
from typing import List, Optional

# Windows specific: prevent console window from popping up
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class AdbError(Exception):
    pass


def _adb_prefix(serial: str) -> List[str]:
    return ["adb", "-s", serial] if serial else ["adb"]


def adb_check_available() -> None:
    try:
        subprocess.run(
            ["adb", "version"],
            check=True,
            capture_output=True,
            text=True,
            creationflags=_CREATE_NO_WINDOW,
        )
    except Exception as exc:  # pragma: no cover - environment dependent
        raise AdbError("adb not found in PATH or not working") from exc


def adb_wait_for_device(serial: str, timeout: int = 10) -> None:
    prefix = _adb_prefix(serial)
    start = time.time()
    while True:
        proc = subprocess.run(
            prefix + ["devices"],
            capture_output=True,
            text=True,
            creationflags=_CREATE_NO_WINDOW,
        )
        lines = proc.stdout.splitlines()
        online = [ln for ln in lines if "\tdevice" in ln]
        if online:
            return
        if time.time() - start > timeout:
            raise AdbError("No device online; check USB/wireless debugging")
        time.sleep(1)


def adb_start_app(serial: str, package: str) -> None:
    prefix = _adb_prefix(serial)
    cmd = prefix + ["shell", "monkey", "-p", package, "1"]
    subprocess.run(cmd, check=True, creationflags=_CREATE_NO_WINDOW)


def adb_restart_app(serial: str, package: str) -> None:
    prefix = _adb_prefix(serial)
    # Force stop the app first
    stop_cmd = prefix + ["shell", "am", "force-stop", package]
    subprocess.run(stop_cmd, check=True, creationflags=_CREATE_NO_WINDOW)
    time.sleep(1)  # Small pause to ensure it's stopped
    # Start the app
    adb_start_app(serial, package)


def adb_tap(serial: str, x: int, y: int) -> None:
    prefix = _adb_prefix(serial)
    cmd = prefix + ["shell", "input", "tap", str(x), str(y)]
    subprocess.run(cmd, check=True, creationflags=_CREATE_NO_WINDOW)


def adb_screenshot(serial: str, output_path: pathlib.Path) -> pathlib.Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _adb_prefix(serial)
    cmd = prefix + ["exec-out", "screencap", "-p"]
    raw = subprocess.check_output(cmd, creationflags=_CREATE_NO_WINDOW)

    # Some devices prepend a diagnostic text line before PNG bytes; strip until PNG magic if present.
    magic = b"\x89PNG\r\n\x1a\n"
    idx = raw.find(magic)
    png = raw[idx:] if idx != -1 else raw

    output_path.write_bytes(png)
    return output_path


def adb_screencap_bytes(serial: str) -> bytes:
    """Return raw PNG bytes from adb screencap, stripping any diagnostic prefix."""
    prefix = _adb_prefix(serial)
    cmd = prefix + ["exec-out", "screencap", "-p"]
    raw = subprocess.check_output(cmd, creationflags=_CREATE_NO_WINDOW)
    magic = b"\x89PNG\r\n\x1a\n"
    idx = raw.find(magic)
    png = raw[idx:] if idx != -1 else raw
    return png


def adb_get_current_package(serial: str) -> str:
    """Get the package name of the currently focused application."""
    prefix = _adb_prefix(serial)
    # Try to get focused window/activity
    cmd = prefix + ["shell", "dumpsys", "window", "windows"]
    try:
        output = subprocess.check_output(cmd, creationflags=_CREATE_NO_WINDOW, text=True)
        # Look for mCurrentFocus or mFocusedApp
        for line in output.splitlines():
            if "mCurrentFocus" in line or "mFocusedApp" in line:
                # Example: mCurrentFocus=Window{... u0 com.android.settings/com.android.settings.Settings}
                if "/" in line:
                    parts = line.split("/")
                    # Get the part before the slash, then the last word
                    pkg_part = parts[0].split()[-1]
                    # Sometimes it's like Window{... u0 pkg.name}
                    if "{" in pkg_part:
                        pkg_part = pkg_part.split("{")[-1]
                    return pkg_part
    except Exception:
        pass
    return "Unknown"
