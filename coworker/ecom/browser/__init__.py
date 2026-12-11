"""The EcomClaw browser layer.

Starts stronger than the upstream Playwright tools (persistent profiles, stable tab
labels, ref-tagged snapshots, hand-off) without replacing them: `browser_automation.py`
stays the fallback for plain chat, and every navigation here still passes the same
address guard.

Optional: `ego` bridges to an installed ego lite for machines that have it.
"""

from .engine import Engine, candidates, profile_dir, resolve
from .host import BlockedURL, BrowserError, BrowserHost, HandedOff
from .snapshot import format_snapshot, selector_for

__all__ = [
    "BrowserHost",
    "BrowserError",
    "BlockedURL",
    "HandedOff",
    "Engine",
    "candidates",
    "resolve",
    "profile_dir",
    "format_snapshot",
    "selector_for",
]
