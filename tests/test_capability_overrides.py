"""Model capability resolution (coworker/providers/capabilities.py).

The reviewed catalog only knows curated ids. Everything else — a gateway's route alias
(`group/…`), a hand-typed custom id — must still answer with the right capabilities,
because a wrong `vision=False` silently replaces images with a text placeholder before
the request is sent. These tests pin the authority order:

    user override > provider's own list (live facts) > reviewed catalog > heuristic
"""

from __future__ import annotations

import pytest

from coworker import model_config
from coworker.providers import live_models
from coworker.providers.capabilities import capabilities_for, resolved_capabilities


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("COWORKER_STATE_DIR", str(tmp_path / "state"))
    live_models.use_facts_path(tmp_path / "state" / "live_facts.json")
    yield
    live_models.use_facts_path(None)


def _facts(rows):
    live_models.write_facts(rows)


# -- what the provider's own list says -------------------------------------------------------


def test_alias_ids_get_the_facts_of_the_bare_model_name():
    _facts({"deepseek-v4.1-flash": {"vision": True, "tools": True, "pdf": False, "context": 1_000_000}})
    caps = capabilities_for("group/deepseek-v4.1-flash")
    assert caps.vision is True
    assert caps.tools is True


def test_alias_facts_work_for_provider_qualified_ids_too():
    _facts({"z-ai/glm-5.2": {"vision": True, "tools": True}})
    assert capabilities_for("openrouter:z-ai/glm-5.2").vision is True


def test_facts_for_the_exact_id_still_win():
    _facts(
        {
            "group/a-model": {"vision": False, "tools": True},
            "a-model": {"vision": True, "tools": True},
        }
    )
    assert capabilities_for("group/a-model").vision is False


# -- what the user declared ------------------------------------------------------------------


def test_a_wildcard_record_covers_every_id_under_the_prefix():
    _, error = model_config.set("group/*", {"capabilities": {"vision": True, "pdf": False}})
    assert error is None
    caps, sources = resolved_capabilities("group/deepseek-v4.1-flash")
    assert caps.vision is True and caps.pdf is False
    assert sources["vision"] == "user" and sources["pdf"] == "user"
    # Only under that prefix.
    assert capabilities_for("other/deepseek-v4.1-flash").vision is False


def test_the_exact_record_beats_the_wildcard_field_by_field():
    model_config.set("group/*", {"capabilities": {"vision": True, "pdf": False}})
    model_config.set("group/text-only", {"capabilities": {"vision": False}})
    caps = capabilities_for("group/text-only")
    assert caps.vision is False  # exact wins
    assert caps.pdf is False  # wildcard still fills the field the exact record left out


def test_the_user_beats_the_providers_list():
    _facts({"group/deepseek-v4.1-flash": {"vision": False, "tools": True}})
    model_config.set("group/deepseek-v4.1-flash", {"capabilities": {"vision": True}})
    caps, sources = resolved_capabilities("group/deepseek-v4.1-flash")
    assert caps.vision is True
    assert sources["vision"] == "user"


def test_removing_the_record_restores_the_other_layers():
    _facts({"group/deepseek-v4.1-flash": {"vision": True, "tools": True}})
    model_config.set("group/deepseek-v4.1-flash", {"capabilities": {"vision": False}})
    assert capabilities_for("group/deepseek-v4.1-flash").vision is False
    model_config.remove("group/deepseek-v4.1-flash")
    assert capabilities_for("group/deepseek-v4.1-flash").vision is True


def test_a_record_is_checked_before_it_is_saved():
    _, error = model_config.set("group/x", {"capabilities": {"visoin": True}})
    assert error and "visoin" in error
    _, error = model_config.set("group/x", {"capabilities": {"vision": "yes"}})
    assert error and "vision" in error


# -- the reviewed catalog and the last resort ------------------------------------------------


def test_catalog_rows_still_answer_for_curated_ids():
    caps, sources = resolved_capabilities("openai:gpt-5.5")
    assert caps.vision is True and caps.pdf is True
    assert sources["vision"] == "catalog"


def test_a_routed_alias_uses_the_catalog_row_of_the_model_it_points_at():
    caps = capabilities_for("group/gpt-5.5")
    assert caps.vision is True


def test_unknown_models_stay_conservative_and_say_so():
    model_config.set("vendor/never-heard-of-it", {"capabilities": {}})
    caps, sources = resolved_capabilities("vendor/never-heard-of-it")
    assert caps.vision is False
    assert sources["vision"] in {"heuristic", "default"}


def test_a_vendor_alias_still_gets_its_family_heuristics():
    # `group/deepseek-…` used to fall through the prefix checks (`group` is not a vendor),
    # losing even tool-calling defaults.
    caps = capabilities_for("group/deepseek-chat")
    assert caps.tools is True
    assert caps.parallel_tool_calls is True
