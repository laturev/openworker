"""A browser session the agent can drive, modelled on what makes ego lite work.

One host per role (supplier, store, …):

- a dedicated Chromium instance with its own persistent profile and a CDP port;
- stable page labels (`p1`, `p2`, …) instead of anonymous tabs;
- a ref-tagged snapshot as the observation surface;
- an explicit hand-off: the user takes the window, then the agent takes it back.

The upstream browser tools stay untouched and remain the fallback: this module is the
stronger path, not a replacement for the safety checks (every navigation still goes
through `web/guard.check_url`).
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable, Optional

from .engine import Engine, free_port, profile_dir, resolve, spawn, wait_ready
from .snapshot import SNAPSHOT_JS, format_snapshot, selector_for


class BrowserError(RuntimeError):
    """The browser could not do what was asked (not a page-level error)."""


class BlockedURL(BrowserError):
    """The address guard refused the navigation."""


class HandedOff(BrowserError):
    """The user owns the window right now; the agent must not act."""


class _Worker:
    """Runs every Playwright call on one thread: sync objects are thread-affine."""

    def __init__(self) -> None:
        self._queue: "queue.Queue[Optional[tuple[Future, Callable, tuple, dict]]]" = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="ecom-browser", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, fn, args, kwargs = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn(*args, **kwargs))
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                future.set_exception(exc)

    def run(self, fn: Callable[..., Any], *args: Any, timeout: Optional[float] = None, **kwargs: Any) -> Any:
        future: Future = Future()
        self._queue.put((future, fn, args, kwargs))
        return future.result(timeout=timeout)

    def close(self) -> None:
        self._queue.put(None)


class BrowserHost:
    """One role's browser, alive across a whole task."""

    def __init__(
        self,
        role: str = "default",
        *,
        root: Optional[Path] = None,
        prefer: Optional[str] = None,
        headless: bool = False,
    ) -> None:
        self.role = role
        self.profile = profile_dir(role, root)
        self.prefer = prefer
        self.headless = headless
        self._worker = _Worker()
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: dict[str, Any] = {}
        self._active: Optional[str] = None
        self._next = 1
        self._port: Optional[int] = None
        self._process: Any = None
        self._handed_off = False
        self.engine: Optional[Engine] = None

    # -- lifecycle ------------------------------------------------------------------

    def start(self, timeout: float = 90.0) -> dict[str, Any]:
        return self._worker.run(self._start, timeout=timeout)

    def _start(self) -> dict[str, Any]:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            self.engine = resolve(self._pw, prefer=self.prefer)
            self._port = free_port()
            self._process = spawn(self.engine, self.profile, self._port, headless=self.headless)
            info = wait_ready(self._port)
            self._browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self._port}")
            if not self._browser.contexts:
                raise BrowserError("the browser opened without a context")
        except Exception:
            self._stop_quietly()
            raise
        self._context = self._browser.contexts[0]
        for page in self._context.pages:
            self._add(page)
        if not self._pages:
            self._add(self._context.new_page())
        return {
            "role": self.role,
            "engine": self.engine.name,
            "browser": info.get("Browser"),
            "profile": str(self.profile),
            "port": self._port,
            "tabs": self._tabs(),  # already on the worker thread: no second hop
        }

    def _stop_quietly(self) -> None:
        try:
            if self._process is not None:
                self._process.terminate()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass

    def stop(self, quit_browser: bool = False) -> None:
        def _stop() -> None:
            try:
                # A CDP-connected browser is not ours to close with browser.close() (that
                # only detaches). Ask the browser itself to quit, so its profile is
                # flushed and no headless instance is left behind.
                if quit_browser and self._browser is not None:
                    session = self._browser.new_browser_cdp_session()
                    session.send("Browser.close")
            except Exception:  # noqa: BLE001 - closing a dead browser is fine
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._browser = self._context = self._pw = None
            self._pages.clear()

        try:
            self._worker.run(_stop, timeout=30)
        finally:
            self._worker.close()

    # -- tabs -----------------------------------------------------------------------

    def _add(self, page: Any) -> str:
        label = f"p{self._next}"
        self._next += 1
        self._pages[label] = page
        self._active = label
        return label

    def _page(self, label: Optional[str] = None) -> tuple[str, Any]:
        if self._handed_off:
            raise HandedOff("the user has the browser; call take_back() first")
        chosen = label or self._active
        page = self._pages.get(chosen or "")
        if page is None:
            raise BrowserError(f"no such tab: {label!r}")
        return chosen, page

    def tabs(self) -> list[dict[str, Any]]:
        return self._worker.run(self._tabs)

    def _tabs(self) -> list[dict[str, Any]]:
        rows = []
        for label, page in list(self._pages.items()):
            try:
                rows.append(
                    {
                        "label": label,
                        "url": page.url,
                        "title": page.title(),
                        "active": label == self._active,
                    }
                )
            except Exception:  # noqa: BLE001 - a closing page stops counting
                self._pages.pop(label, None)
        return rows

    def new_tab(self, url: Optional[str] = None) -> str:
        return self._worker.run(self._new_tab, url, timeout=60)

    def _new_tab(self, url: Optional[str]) -> str:
        if self._handed_off:
            raise HandedOff("the user has the browser; call take_back() first")
        page = self._context.new_page()
        label = self._add(page)
        if url:
            self._navigate(page, url)
        return label

    def close_tab(self, label: str) -> None:
        self._worker.run(self._close_tab, label, timeout=30)

    def _close_tab(self, label: str) -> None:
        page = self._pages.pop(label, None)
        if page is not None:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass
        if self._active == label:
            self._active = next(iter(self._pages), None)

    def switch_tab(self, label: str) -> None:
        if label not in self._pages:
            raise BrowserError(f"no such tab: {label!r}")
        self._active = label

    # -- page actions ---------------------------------------------------------------

    def goto(self, url: str, label: Optional[str] = None, timeout: float = 30_000) -> dict[str, Any]:
        return self._worker.run(self._goto, url, label, timeout, timeout=timeout / 1000 + 10)

    def _goto(self, url: str, label: Optional[str], timeout: float) -> dict[str, Any]:
        _, page = self._page(label)
        self._navigate(page, url, timeout)
        return {"url": page.url, "title": page.title()}

    def _navigate(self, page: Any, url: str, timeout: float = 30_000) -> None:
        from ...web.guard import check_url

        refused = check_url(url)
        if refused:
            raise BlockedURL(refused)
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)

    def snapshot(self, label: Optional[str] = None) -> str:
        return self._worker.run(self._snapshot, label, timeout=45)

    def _snapshot(self, label: Optional[str]) -> str:
        _, page = self._page(label)
        payload = page.evaluate(SNAPSHOT_JS)
        return format_snapshot(payload)

    def screenshot(self, path: str, label: Optional[str] = None, full_page: bool = False) -> str:
        return self._worker.run(self._screenshot, path, label, full_page, timeout=60)

    def _screenshot(self, path: str, label: Optional[str], full_page: bool) -> str:
        _, page = self._page(label)
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target), full_page=full_page)
        return str(target)

    def click(self, target: str, label: Optional[str] = None, timeout: float = 15_000) -> None:
        self._worker.run(self._act, "click", target, None, label, timeout, timeout=timeout / 1000 + 10)

    def fill(self, target: str, text: str, label: Optional[str] = None, timeout: float = 15_000) -> None:
        self._worker.run(self._act, "fill", target, text, label, timeout, timeout=timeout / 1000 + 10)

    def press(self, key: str, target: Optional[str] = None, label: Optional[str] = None) -> None:
        self._worker.run(self._act, "press", target, key, label, 15_000, timeout=30)

    def select_option(self, target: str, value: str, label: Optional[str] = None) -> None:
        self._worker.run(self._act, "select", target, value, label, 15_000, timeout=30)

    def hover(self, target: str, label: Optional[str] = None) -> None:
        self._worker.run(self._act, "hover", target, None, label, 15_000, timeout=30)

    def _act(self, kind: str, target: Optional[str], value: Optional[str], label: Optional[str], timeout: float) -> None:
        _, page = self._page(label)
        if kind == "press" and target is None:
            page.keyboard.press(value or "")
            return
        if not target:
            raise BrowserError(f"{kind} needs a target")
        selector = selector_for(target)
        locator = page.locator(selector).first
        if kind == "click":
            locator.click(timeout=timeout)
        elif kind == "fill":
            locator.fill(value or "", timeout=timeout)
        elif kind == "press":
            locator.press(value or "", timeout=timeout)
        elif kind == "select":
            locator.select_option(value or "", timeout=timeout)
        elif kind == "hover":
            locator.hover(timeout=timeout)
        else:  # pragma: no cover - the caller only uses the names above
            raise BrowserError(f"unknown action: {kind}")

    def evaluate(self, script: str) -> Any:
        return self._worker.run(self._evaluate, script, timeout=45)

    def _evaluate(self, script: str) -> Any:
        _, page = self._page(None)
        return page.evaluate(script)

    # -- hand-off -------------------------------------------------------------------

    @property
    def handed_off(self) -> bool:
        return self._handed_off

    def hand_off(self) -> dict[str, Any]:
        """Give the window to the user (login, CAPTCHA, 2FA). Agent actions pause."""
        self._handed_off = True
        return {"handed_off": True, "tabs": self.tabs()}

    def take_back(self) -> dict[str, Any]:
        self._handed_off = False
        return {"handed_off": False, "tabs": self.tabs()}
