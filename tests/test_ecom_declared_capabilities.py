"""Gateway-declared capabilities (coworker/ecom/providers/declared.py).

A local gateway (Magpie) states on its /v1/models what each route can do. The adapter
registers a capability source, so `capabilities_for` asks the gateway before it falls
back to the catalog and the name heuristics — no catalog row per route, no edit to the
hopeless path for `group/…` ids.
"""

from __future__ import annotations

import pytest

from coworker.ecom.providers import declared
from coworker.providers.capabilities import capabilities_for


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setenv("COWORKER_STATE_DIR", str(tmp_path / "state"))
    declared._cache.clear()
    declared._profiles_cache = (0.0, {})
    yield
    declared._cache.clear()
    declared._profiles_cache = (0.0, {})


def _gateway(monkeypatch, rows):
    calls = {"n": 0}

    def fetch(profile):
        calls["n"] += 1
        return rows

    monkeypatch.setattr(declared, "gateway_profiles", lambda: {"magpie": {"base_url": "http://127.0.0.1:3425/v1"}})
    monkeypatch.setattr(declared, "_fetch", fetch)
    return calls


ROW = {
    "id": "group/deepseek-v4.1-flash",
    "display_name": "DeepSeek V4.1 Flash",
    "modalities": {"input": ["text", "image"], "output": ["text"]},
    "tool_call": True,
    "context_window": 1048576,
}


def test_a_gateway_route_is_judged_by_what_the_gateway_declares(monkeypatch):
    _gateway(monkeypatch, [ROW])
    caps = capabilities_for("magpie:group/deepseek-v4.1-flash")
    assert caps.vision is True
    assert caps.tools is True


def test_an_alias_is_matched_by_its_bare_name(monkeypatch):
    _gateway(monkeypatch, [{"id": "deepseek-v4.1-flash", "modalities": {"input": ["text", "image"]}}])
    assert capabilities_for("magpie:vendor/deepseek-v4.1-flash").vision is True


def test_a_silent_row_does_not_override_the_ordinary_chain(monkeypatch):
    _gateway(monkeypatch, [{"id": "group/text-only", "display_name": "text"}])
    caps = capabilities_for("magpie:group/text-only")
    assert caps.vision is False  # heuristic default, not a made-up claim


def test_a_text_only_declaration_is_honoured(monkeypatch):
    _gateway(
        monkeypatch,
        [{"id": "group/plain", "modalities": {"input": ["text"], "output": ["text"]}, "tool_call": True}],
    )
    assert capabilities_for("magpie:group/plain").vision is False


def test_only_custom_and_loopback_gateways_are_asked(monkeypatch):
    # No profile → the source answers nothing and the deepseek heuristic decides.
    monkeypatch.setattr(declared, "gateway_profiles", lambda: {})
    assert capabilities_for("magpie:group/deepseek-v4.1-flash").vision is False


def test_the_answer_is_cached(monkeypatch):
    calls = _gateway(monkeypatch, [ROW])
    capabilities_for("magpie:group/deepseek-v4.1-flash")
    capabilities_for("magpie:group/deepseek-v4.1-flash")
    assert calls["n"] == 1


def test_a_broken_gateway_falls_through(monkeypatch):
    def boom(profile):
        raise OSError("connection refused")

    monkeypatch.setattr(declared, "gateway_profiles", lambda: {"magpie": {"base_url": "http://127.0.0.1:3425/v1"}})
    monkeypatch.setattr(declared, "_fetch", boom)
    caps = capabilities_for("magpie:group/deepseek-v4.1-flash")
    assert caps.vision is False  # still answers, never raises


def test_whether_a_provider_is_asked_is_decided_by_its_endpoint():
    assert declared._is_loopback("http://127.0.0.1:3425/v1") is True
    assert declared._is_loopback("http://localhost:11434/v1") is True
    assert declared._is_loopback("https://api.example.com/v1") is False
