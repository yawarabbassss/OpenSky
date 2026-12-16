"""What OpenSky may do in each app, decided by the user and enforced in code.

Three levels, kept in `~/.opensky/policy.json`:

- `normal`  the safety gate decides (the default for every app)
- `ask`     every click, key and typed line in the app asks first
- `block`   OpenSky does nothing in the app, and while the app is in front no
            screen frame is planned on or sent to a model

Rules only tighten. No level skips a confirmation or a deny rule, "ask" still
asks with confirmations off, and a file that cannot be read blocks acting
rather than falling back to no rules.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from .app_notes import app_key

FILE_NAME = "policy.json"
LEVELS = ("normal", "ask", "block")
MAX_APPS = 200
# Offered, never applied silently: apps whose whole window is a secret.
SUGGESTED_BLOCKS = ("1Password", "Bitwarden", "KeePassXC", "LastPass", "Dashlane", "Keychain Access")


class PolicyError(ValueError):
    """A rule or a policy file that cannot be used, in plain words."""


class Policy:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self._stamp: tuple[int, int] | None = None
        self._apps: dict[str, str] = {}

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> Policy:
        return cls(Path(data_dir).expanduser() / FILE_NAME)

    def apps(self) -> dict[str, str]:
        """App name to level. Reread when the file changes."""
        try:
            info = self.path.stat()
        except FileNotFoundError:
            self._stamp, self._apps = None, {}
            return {}
        except OSError as exc:
            raise PolicyError(f"cannot read {self.path}: {exc.strerror}") from exc
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != self._stamp:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                apps = data["apps"]
                if data["version"] != 1 or not isinstance(apps, dict):
                    raise ValueError("unknown format")
                for name, level in apps.items():
                    if not app_key(name) or level not in LEVELS:
                        raise ValueError(f"bad rule for {name!r}")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise PolicyError(f"cannot read {self.path}: {exc}") from exc
            self._stamp, self._apps = stamp, dict(apps)
        return dict(self._apps)

    def level(self, names: Iterable[str | None]) -> tuple[str, str]:
        """(level, app) for the apps an action may land in: the strictest rule
        of any of them. With rules set and no app known, "ask": the brain
        cannot tell whether the action lands in a restricted app."""
        apps = {app_key(name): (level, name) for name, level in self.apps().items() if level != "normal"}
        if not apps:
            return "normal", ""
        known = [n for n in names if n and app_key(n)]
        if not known:
            return "ask", ""
        found = [apps[app_key(n)] for n in known if app_key(n) in apps]
        return max(found, key=lambda f: LEVELS.index(f[0])) if found else ("normal", known[0])

    def set(self, app: str, level: str) -> None:
        app = app.strip() if isinstance(app, str) else ""
        if not app_key(app) or len(app) > 256 or not app.isprintable():
            raise PolicyError("Enter the app's name.")
        if level not in LEVELS:
            raise PolicyError(f"Choose {', '.join(LEVELS)}.")
        apps = {n: lv for n, lv in self.apps().items() if app_key(n) != app_key(app)}
        if level != "normal":
            if len(apps) >= MAX_APPS:
                raise PolicyError(f"Rules are kept for at most {MAX_APPS} apps.")
            apps[app] = level
        self._write(apps)

    def _write(self, apps: dict[str, str]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "apps": dict(sorted(apps.items()))}, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._stamp = None


def foreground_app() -> str | None:
    """The program name of the window in front, read by the brain itself:
    Windows only (the Windows client does not report it for full-screen
    runs). None elsewhere, or when Windows does not say."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    pid = wintypes.DWORD()
    hwnd = user32.GetForegroundWindow()
    if not hwnd or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        return None
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return Path(buf.value).stem or None
    finally:
        kernel32.CloseHandle(handle)
