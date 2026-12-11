"""Capabilities a live gateway declares about its own routes.

A custom provider in OpenWorker is "no catalog or capability claim": the app stores its
base URL and key, and the ids the user typed — nothing else. When that provider is a
gateway whose ``/v1/models`` states ``modalities`` and ``tool_call`` (Magpie does), we
can take it at its word instead of falling back to name heuristics, without editing the
catalog for every route.

This module is a *capability source*: it answers for the models of an opted-in gateway
and returns ``None`` for everything else, so the ordinary chain (catalog → heuristics)
still decides.

Opt-in:

- a provider is asked automatically when its endpoint is loopback (a local gateway), or
- when it is named in ``ECOMCLAW_CAPABILITY_GATEWAYS`` (comma-separated, for remote ones).

Answers are cached for five minutes; failures cache briefly and always fall through.
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.parse
import urllib.request
from typing import Any, Optional

from ...providers.base import ModelCapabilities
from ...providers.capabilities import capability_source

CACHE_TTL = 300.0
FAILURE_TTL = 30.0
TIMEOUT = 2.0

_cache: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_profiles_cache: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})


def _secrets():
    from ...secrets import SecretStore

    return SecretStore()


def _split(model: str) -> tuple[str, str]:
    if ":" not in model:
        return "", model
    provider, bare = model.split(":", 1)
    return provider, bare


def _normalized(model: str) -> str:
    return model.rsplit("/", 1)[-1].strip().lower()


def _is_loopback(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
    except ValueError:
        return False
    if host in ("localhost", "::1", "0.0.0.0"):
        return True
    if host.startswith("127."):
        return True
    return False


def _forced() -> set[str]:
    raw = os.environ.get("ECOMCLAW_CAPABILITY_GATEWAYS", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def gateway_profiles() -> dict[str, dict[str, Any]]:
    """Custom providers whose endpoint we may ask, by name. Cached for a minute: the
    secret store is a file, and capability resolution runs on every request."""
    global _profiles_cache
    now = time.monotonic()
    if now - _profiles_cache[0] < 60:
        return _profiles_cache[1]
    profiles: dict[str, dict[str, Any]] = {}
    try:
        from ...providers.registry import is_custom_provider, provider_names

        secrets = _secrets()
        forced = _forced()
        for name in set(provider_names(secrets)) | forced:
            if name not in forced and not is_custom_provider(name, secrets):
                continue
            profile = secrets.get(f"provider:{name}") or {}
            base_url = str(profile.get("base_url") or "").strip()
            if not base_url:
                continue
            if name in forced or _is_loopback(base_url):
                profiles[name] = profile
    except Exception:  # noqa: BLE001 - no store, no declarations; the chain still works
        profiles = {}
    _profiles_cache = (now, profiles)
    return profiles


def _fetch(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """The gateway's /v1/models rows, as served. Raises on any failure."""
    base = str(profile.get("base_url") or "").strip().rstrip("/")
    if not base:
        return []
    key = str(profile.get("api_key") or "").strip()
    request = urllib.request.Request(base + "/models")
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        payload = json.load(response)
    rows = payload.get("data") if isinstance(payload, dict) else payload
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _capabilities(row: dict[str, Any]) -> Optional[ModelCapabilities]:
    """What this row declares, or None when it declares nothing we can trust."""
    modalities = row.get("modalities")
    inputs: list[str] = []
    if isinstance(modalities, dict):
        raw = modalities.get("input")
        if isinstance(raw, list):
            inputs = [str(item).lower() for item in raw]
    tool_call = row.get("tool_call")
    supported = row.get("supported_parameters")
    supported = [str(item).lower() for item in supported] if isinstance(supported, list) else []
    declared = bool(inputs) or isinstance(tool_call, bool) or bool(supported)
    if not declared:
        return None
    tools = tool_call if isinstance(tool_call, bool) else True
    return ModelCapabilities(
        tools=bool(tools),
        vision="image" in inputs,
        pdf="pdf" in inputs or "file" in inputs,
        parallel_tool_calls=True,
        streaming=True,
    )


def _rows(name: str, profile: dict[str, Any]) -> dict[str, ModelCapabilities]:
    """{id: declared caps} for one gateway, cached; empty on failure."""
    now = time.monotonic()
    cached = _cache.get(name)
    if cached and now < cached[0]:
        return cached[1]
    try:
        rows = _fetch(profile)
        table: dict[str, ModelCapabilities] = {}
        for row in rows:
            caps = _capabilities(row)
            mid = str(row.get("id") or "").strip()
            if caps is not None and mid:
                table[mid] = caps
        _cache[name] = (now + CACHE_TTL, table)
        return table
    except (OSError, ValueError, socket.timeout):
        _cache[name] = (now + FAILURE_TTL, {})
        return {}


def _lookup(table: dict[str, ModelCapabilities], bare: str) -> Optional[ModelCapabilities]:
    caps = table.get(bare)
    if caps is None:
        wanted = _normalized(bare)
        for mid, row_caps in table.items():
            if _normalized(mid) == wanted:
                caps = row_caps
                break
    return caps


@capability_source
def gateway_declared(model: str) -> Optional[ModelCapabilities]:
    """Ask the model's own gateway what it can do, before catalog and heuristics."""
    provider, bare = _split(model)
    if not provider or not bare:
        return None
    profile = gateway_profiles().get(provider)
    if not profile:
        return None
    return _lookup(_rows(provider, profile), bare)
