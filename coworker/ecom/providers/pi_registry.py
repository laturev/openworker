"""Model capabilities from Pi's model catalog.

`@earendil-works/pi-ai` ships a generated catalog of every provider it supports and what
each chat model accepts. This adapter maps it onto OpenWorker's `ModelCapabilities`, so
`capabilities_for()` answers from one maintained source instead of name heuristics.

The data is a snapshot in this repo (`pi_models.json`, refreshed with
`scripts/refresh_pi_models.py`), not a runtime dependency: resolution must work offline
and inside a packaged app.

Matching is provider-scoped on purpose. A bare id (`gpt-5.5`) is the OpenAI default route
in OpenWorker; a custom provider's id is never guessed from another provider's catalog —
that is what the gateway adapter (`declared.py`) is for.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from ...providers.base import ModelCapabilities
from ...providers.capabilities import capability_source

SNAPSHOT = Path(__file__).with_name("pi_models.json")

# OpenWorker's provider id → Pi's catalog id. Only ids whose model sets are the same
# models: no guessing across plans that merely happen to share a name.
PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
    "vertex": "google-vertex",
    "kimi": "moonshotai",
    "qwen": "qwen-token-plan",
    "bedrock": "amazon-bedrock",
}

_catalog: Optional[dict[str, Any]] = None
_lower_index: dict[str, dict[str, str]] = {}


def catalog() -> dict[str, Any]:
    global _catalog
    if _catalog is None:
        _catalog = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return _catalog


def version() -> Optional[str]:
    return (catalog().get("source") or {}).get("version")


def _lower(provider: str) -> dict[str, str]:
    """Case-insensitive id → the id as stored, built once per provider."""
    if provider not in _lower_index:
        rows = (catalog().get("providers") or {}).get(provider) or {}
        _lower_index[provider] = {str(mid).lower(): str(mid) for mid in rows}
    return _lower_index[provider]


def _split(model: str) -> tuple[str, str]:
    if ":" not in model:
        return "", model
    provider, bare = model.split(":", 1)
    return provider.lower(), bare


def _candidates(bare: str) -> list[str]:
    """Ids to try, most specific first: the id, its last namespace segment, and the same
    without the vendor's dated/version suffix (Bedrock's `…-v1:0`)."""
    out = [bare]
    if "/" in bare:
        out.append(bare.rsplit("/", 1)[-1])
    for value in list(out):
        for suffix in ("-v1:0", "-v1", ":0"):
            if value.endswith(suffix):
                out.append(value[: -len(suffix)])
    seen: set[str] = set()
    return [value for value in out if value and not (value in seen or seen.add(value))]


def _row(provider: str, bare: str) -> Optional[dict[str, Any]]:
    pi_provider = PROVIDER_ALIASES.get(provider, provider) or "openai"
    rows = (catalog().get("providers") or {}).get(pi_provider)
    if not rows:
        return None
    for candidate in _candidates(bare):
        if candidate in rows:
            return rows[candidate]
    lower = _lower(pi_provider)
    for candidate in _candidates(bare):
        hit = lower.get(candidate.lower())
        if hit is not None:
            return rows[hit]
    return None


def _capabilities(row: dict[str, Any]) -> ModelCapabilities:
    inputs = [str(value).lower() for value in row.get("input") or ["text"]]
    return ModelCapabilities(
        tools=True,
        vision="image" in inputs,
        pdf="pdf" in inputs or "file" in inputs,
        parallel_tool_calls=True,
        streaming=True,
    )


@capability_source
def pi_registry(model: str) -> Optional[ModelCapabilities]:
    """Answer from Pi's catalog for providers it knows; None otherwise.

    A model the reviewed catalog already lists keeps the catalog's answer: that row was
    checked by a human, and Pi does not carry every per-backend distinction (Groq's
    gpt-oss rows, for one, do not do parallel tool calls). Pi is here to widen coverage,
    not to overrule the curated rows.
    """
    from ...providers.matrix import entry_for

    if entry_for(model) is not None:
        return None
    provider, bare = _split(model)
    if not bare:
        return None
    row = _row(provider, bare)
    if row is None:
        return None
    return _capabilities(row)
