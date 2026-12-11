"""Which Chromium to drive, and how to launch it with a profile and a CDP port.

Preference order (the product decision, 2026-12-10):

1. the Chromium bundled with the app (Playwright's own build — fixed version, fixed
   behaviour; the download lives with the app, not in the system);
2. a Chromium already installed (Chrome, Edge, Chromium, Brave — Edge is what most
   macOS machines have; Chrome is common on Windows);
3. an explicit path in ``ECOMCLAW_BROWSER_ENGINE`` (a developer override).

Launching is deliberately detached on macOS (``open -n -a``): a browser started as a
child of the agent process inherits its sandbox and can fail to navigate, while an
instance launched at the system level behaves like the browser the user knows.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence


@dataclass(frozen=True)
class Engine:
    name: str
    executable: Path
    bundled: bool = False

    @property
    def bundle(self) -> Optional[Path]:
        """The macOS .app enclosing the executable, when there is one."""
        for parent in self.executable.parents:
            if parent.suffix == ".app":
                return parent
        return None


_SYSTEM_MACOS: tuple[tuple[str, str], ...] = (
    ("Google Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ("Chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ("Brave", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
)

_SYSTEM_WINDOWS: tuple[tuple[str, str], ...] = (
    ("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ("Google Chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ("Microsoft Edge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ("Microsoft Edge", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)

_LINUX_NAMES: tuple[str, ...] = (
    "google-chrome",
    "google-chrome-stable",
    "microsoft-edge",
    "chromium",
    "chromium-browser",
    "brave-browser",
)


def candidates() -> Iterable[Engine]:
    """Installed Chromium-class browsers, in the order we prefer them."""
    if sys.platform == "darwin":
        table = _SYSTEM_MACOS
    elif sys.platform == "win32":
        table = _SYSTEM_WINDOWS
    else:
        table = ()
    for name, raw in table:
        path = Path(raw)
        if path.is_file():
            yield Engine(name, path)
    if sys.platform.startswith("linux"):
        for binary in _LINUX_NAMES:
            found = shutil.which(binary)
            if found:
                yield Engine(binary, Path(found))


def bundled(playwright: object = None) -> Optional[Engine]:
    """Playwright's own Chromium, when its build is actually on disk."""
    try:
        if playwright is None:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as started:
                raw = started.chromium.executable_path
        else:
            raw = playwright.chromium.executable_path  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - not installed, or no build downloaded
        return None
    path = Path(raw) if raw else None
    if path and path.is_file():
        return Engine("bundled Chromium", path, bundled=True)
    return None


def resolve(playwright: object = None, prefer: Optional[str] = None) -> Engine:
    """The engine to use. `prefer="system"` skips the bundled build."""
    override = os.environ.get("ECOMCLAW_BROWSER_ENGINE", "").strip()
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return Engine(path.name, path)
        raise RuntimeError(f"ECOMCLAW_BROWSER_ENGINE does not exist: {path}")
    if prefer != "system":
        found = bundled(playwright)
        if found is not None:
            return found
    for engine in candidates():
        return engine
    raise RuntimeError(
        "No Chromium found. Install Google Chrome or Microsoft Edge, or run "
        "`python -m playwright install chromium` to use the bundled build."
    )


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def launch_argv(
    engine: Engine,
    profile: Path,
    port: int,
    *,
    headless: bool = False,
    extra: Sequence[str] = (),
) -> list[str]:
    args = [
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--restore-last-session=false",
        *extra,
    ]
    if headless:
        args.insert(0, "--headless=new")
    args.append("about:blank")
    if sys.platform == "darwin" and engine.bundle is not None:
        return ["open", "-n", "-a", str(engine.bundle), "--args", *args]
    return [str(engine.executable), *args]


def spawn(engine: Engine, profile: Path, port: int, *, headless: bool = False) -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        launch_argv(engine, profile, port, headless=headless),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def wait_ready(port: int, timeout: float = 25.0) -> dict:
    """Block until the CDP endpoint answers; returns its /json/version payload."""
    deadline = time.monotonic() + timeout
    last: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as reply:
                import json

                return json.load(reply)
        except Exception as exc:  # noqa: BLE001 - retry until the deadline
            last = exc
            time.sleep(0.25)
    raise RuntimeError(f"the browser never opened its debugging port on {port}: {last}")


def profile_dir(role: str, root: Optional[Path] = None) -> Path:
    """One persistent profile per role — supplier and store logins never share cookies."""
    if root is None:
        from ...secrets import state_dir

        root = state_dir() / "ecomclaw" / "profiles"
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in role) or "default"
    return Path(root).expanduser() / safe
