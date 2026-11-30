"""'Start with Windows': a value under HKCU\\...\\Run that opens the app (without a console) at sign-in."""

from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Gold Signals"


class WinRegistry:
    """The current user's Run key. No admin rights needed."""

    def get(self, name: str) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            return None

    def set(self, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


class FakeRegistry:
    """For tests: a dict instead of the real registry."""

    def __init__(self, store: dict):
        self.store = store

    def get(self, name):
        return self.store.get(name)

    def set(self, name, value):
        self.store[name] = value

    def delete(self, name):
        self.store.pop(name, None)


class Startup:
    def __init__(self, config_path: Path, registry=None):
        self.config_path = Path(config_path).resolve()
        self.registry = registry or WinRegistry()

    def command(self) -> str:
        python = Path(sys.executable)
        pythonw = python.with_name("pythonw.exe")
        exe = pythonw if pythonw.exists() else python
        return f'"{exe}" -m goldsignals --config "{self.config_path}" app'

    def is_enabled(self) -> bool:
        try:
            return self.registry.get(NAME) is not None
        except OSError:
            return False

    def set_enabled(self, on: bool) -> None:
        if on:
            self.registry.set(NAME, self.command())
        else:
            self.registry.delete(NAME)
