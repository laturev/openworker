"""Pi's model catalog as the capability source (coworker/ecom/providers/pi_registry.py).

Pi ships a generated catalog for 43 providers and ~1,700 chat models. The adapter maps
`input` modalities onto ModelCapabilities, provider-scoped — a custom provider is never
guessed from someone else's row. A model the reviewed catalog already lists keeps the
catalog's answer.
"""

from __future__ import annotations

import pytest

from coworker.ecom.providers import declared, pi_registry
from coworker.providers.capabilities import capabilities_for


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("COWORKER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("ECOMCLAW_CAPABILITY_GATEWAYS", raising=False)
    declared._cache.clear()
    declared._profiles_cache = (0.0, {})
    yield


def test_the_snapshot_is_a_pi_catalog():
    assert pi_registry.version() == "1.9.1"
    assert len(pi_registry.catalog()["providers"]) >= 40


def test_a_model_the_catalog_does_not_list_is_answered_from_pi():
    # chat-latest is in Pi's openai catalog but not in OpenWorker's reviewed rows.
    direct = pi_registry.pi_registry("openai:chat-latest")
    assert direct is not None and direct.vision is True
    caps = capabilities_for("openai:chat-latest")
    assert caps.vision is True and caps.tools is True


def test_a_bare_id_is_the_openai_route():
    assert capabilities_for("chat-latest").vision is True


def test_provider_aliases_are_followed():
    # gemini → google, vertex → google-vertex in Pi's naming.
    assert capabilities_for("gemini:gemini-3.5-flash").vision is True


def test_bedrock_ids_lose_their_family_prefix_and_version_suffix():
    caps = capabilities_for("bedrock:claude/anthropic.claude-sonnet-4-6-v1:0")
    assert caps.vision is True


def test_a_text_only_row_stays_text_only():
    direct = pi_registry.pi_registry("bedrock:deepseek.v3.2")
    assert direct is not None and direct.vision is False
    assert capabilities_for("bedrock:deepseek.v3.2").vision is False


def test_a_custom_provider_is_not_guessed_from_another_catalog():
    # No gateway profile in this test: the source must decline rather than borrow a row.
    assert pi_registry.pi_registry("magpie:group/deepseek-v4.1-flash") is None
    assert capabilities_for("magpie:group/deepseek-v4.1-flash").vision is False


def test_the_reviewed_catalog_keeps_its_pinned_answer():
    # Pi says every chat model calls tools in parallel; Groq's gpt-oss rows do not.
    from coworker.providers.matrix import entry_for

    entry = entry_for("groq:openai/gpt-oss-120b")
    assert entry is not None and entry.caps.parallel_tool_calls is False
    assert pi_registry.pi_registry("groq:openai/gpt-oss-120b") is None
    assert capabilities_for("groq:openai/gpt-oss-120b").parallel_tool_calls is False
