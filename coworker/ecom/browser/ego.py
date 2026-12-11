"""Optional bridge to ego lite (an agent-native Chromium), when it is installed.

Ego is not a dependency: it is a second engine for users who already run it, and it buys
things the built-in host does not have yet (spaces that outlive a turn, semantic refs,
user hand-off in the UI). Its CLI runs a Node.js script against an existing ego browser
and prints what the script logs.

Talk to it the way the ego guide describes: one script per call, `-e` for the code (a
heredoc can be blocked by a sandbox), JSON on the last line when you want a value back.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Optional

BINARY = "ego-browser"


def available() -> bool:
    return shutil.which(BINARY) is not None


def run(script: str, timeout: float = 180) -> subprocess.CompletedProcess:
    """Run one ego script; stdout/stderr are the script's own output."""
    if not available():
        raise RuntimeError(
            "ego-browser is not installed. Install ego lite, or use the built-in browser "
            "host (coworker/ecom/browser/host.py)."
        )
    return subprocess.run(
        [BINARY, "nodejs", "-e", script],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def run_json(script: str, timeout: float = 180) -> Any:
    """Run a script whose last logged line is JSON, and return it parsed."""
    result = run(script, timeout=timeout)
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError(message[-1] if message else f"ego exited {result.returncode}")
    for line in reversed((result.stdout or "").strip().splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return {"stdout": result.stdout}


def script_preamble(space_id: Optional[int] = None, name: str = "ecomclaw") -> str:
    """The task-space claim every ego round needs (see the ego guide, "Starting and
    ending a reply"). Kept as text so a caller can append its own steps."""
    if space_id is None:
        return f'const task = await taskSpace({json.dumps(name)});'
    return (
        "const entry = (await listTaskSpaces()).find((s) => s.id === %d);\n"
        "const task = !entry ? await taskSpace(%s) :\n"
        "  entry.ownership === 'user' ? await claimTaskSpace(%d) :\n"
        "  entry.ownership === 'agentDelegatedToUser' ? await takeOverTaskSpace(%d) :\n"
        "  await taskSpace(%d);" % (space_id, json.dumps(name), space_id, space_id, space_id)
    )
