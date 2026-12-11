"""Per-model capability probe.

A heuristic table for now (refined as we probe real providers/endpoints). Accepts
either bare model names (`gpt-5.5`) or provider-qualified ones (`openai:gpt-5.5`).

Extension point: a module can register a *capability source* — a function that answers
for an id it knows (a gateway declaring what its routes can do) and returns ``None`` for
everything else. Sources run before the catalog and the heuristics; a source that raises
or is slow to import must never break resolution, so failures fall through.
"""

from __future__ import annotations

from typing import Callable, Optional

from .base import ModelCapabilities

Source = Callable[[str], Optional[ModelCapabilities]]

# Registered sources, tried in registration order. Empty unless an adapter opted in.
_SOURCES: list[Source] = []
_sources_loaded = False


def capability_source(fn: Source) -> Source:
    """Register `fn` as a capability source. Use it as a decorator:

        @capability_source
        def magpie(model: str) -> Optional[ModelCapabilities]: ...
    """
    _SOURCES.append(fn)
    return fn


def _load_optional_sources() -> None:
    """Import the optional adapters that register sources (EcomClaw's gateways).

    Done lazily, once, so a plain OpenWorker checkout pays nothing and a broken extra
    module cannot stop the engine from starting. The import is the registration.
    """
    global _sources_loaded
    if _sources_loaded:
        return
    _sources_loaded = True
    try:
        from ..ecom import providers as _providers  # noqa: F401
    except Exception:  # noqa: BLE001 - an optional adapter must never break resolution
        return


def capabilities_for(model: str) -> ModelCapabilities:
    _load_optional_sources()
    # Sources answer in registration order: an exact gateway claim first, then the Pi
    # catalog; the reviewed catalog and the heuristics below are the last resort.
    for source in _SOURCES:
        try:
            caps = source(model)
        except Exception:  # noqa: BLE001 - a broken source falls through
            continue
        if caps is not None:
            return caps

    # Curated models answer from the matrix (exact full-id match — including reseller ids
    # like `together:zai-org/GLM-5.2`, whose names defeat the prefix heuristics below).
    # Custom user-added models fall through to the heuristics, at their own risk.
    from .matrix import entry_for

    # What the provider's own model list said about a picker model (OPE-252): per field,
    # the list's flag for this exact id today beats the reviewed catalog's, and the catalog
    # fills what the list left out.
    from .live_models import facts_for

    entry = entry_for(model)
    facts = facts_for(model)
    if entry is not None:
        caps = entry.caps
        if not facts:
            return caps
        return ModelCapabilities(
            tools=facts["tools"] if isinstance(facts.get("tools"), bool) else caps.tools,
            vision=facts["vision"] if isinstance(facts.get("vision"), bool) else caps.vision,
            pdf=facts["pdf"] if isinstance(facts.get("pdf"), bool) else caps.pdf,
            parallel_tool_calls=caps.parallel_tool_calls,
            streaming=caps.streaming,
        )

    if facts.get("tools") is not None or facts.get("vision") is not None:
        return ModelCapabilities(
            tools=facts.get("tools") is not False,
            vision=bool(facts.get("vision")),
            pdf=bool(facts.get("pdf")),
            parallel_tool_calls=True,
            streaming=True,
        )

    provider = model.split(":", 1)[0].lower() if ":" in model else ""
    name = model.split(":", 1)[-1].lower()  # strip a provider prefix if present

    # Ollama (local) models vary widely and many fake/mishandle parallel tool calls — assume
    # tools work (we only point at tool-capable models) but stay conservative otherwise.
    # Vision is detected from common model naming conventions (-vl, vision, llava, etc.).
    from .local_server import LOCAL_SERVERS

    if provider == "ollama" or provider in LOCAL_SERVERS:
        _vision_patterns = ("-vl", "vision", "llava", "bakllava", "cogvlm", "minicpm-v")
        has_vision = any(p in name for p in _vision_patterns)
        return ModelCapabilities(
            tools=True, vision=has_vision, parallel_tool_calls=False, streaming=True
        )

    # Cloud-account providers (custom-added ids; curated ones answered from the matrix).
    # The family segment decides: Claude keeps its native capabilities; everything else
    # stays conservative until probed (Converse tool calling works across families, but
    # parallel calls and vision vary per model).
    if provider in ("bedrock", "vertex"):
        if name.startswith(("claude/", "gemini/")):
            return ModelCapabilities(
                tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True
            )
        return ModelCapabilities(
            tools=True, vision=False, parallel_tool_calls=False, streaming=True
        )

    # Claude / Gemini (both native): tools + vision + parallel tool calls + streaming. The
    # engine executes parallel calls sequentially and each converter folds the results into
    # the single next user message — exactly what both APIs require.
    if provider in ("anthropic", "gemini"):
        return ModelCapabilities(
            tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True
        )

    # Modern OpenAI GPT models: tools + vision + parallel tool calls + streaming.
    if name.startswith(("gpt-5", "gpt-4")):
        return ModelCapabilities(
            tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True
        )

    # OpenAI reasoning models: tools yes, parallel tool calls constrained.
    if name.startswith(("o1", "o3", "o4")):
        return ModelCapabilities(
            tools=True, vision=False, parallel_tool_calls=False, streaming=True
        )

    # OpenAI-compatible vendors (DeepSeek, Z AI/GLM, Kimi, MiniMax, Qwen, xAI/Grok, Mistral,
    # Upstage/Solar, Sarvam): tool calling + streaming across their current lineups; vision left off
    # until probed per-model (several have vision variants, but the text flagships are what
    # we suggest).
    if name.startswith(
        (
            "deepseek",
            "glm",
            "kimi",
            "minimax",
            "qwen",
            "grok",
            "mistral",
            "magistral",
            "solar",
            "sarvam",
        )
    ):
        return ModelCapabilities(
            tools=True, vision=False, parallel_tool_calls=True, streaming=True
        )

    # Azure OpenAI: the id is the user's deployment name, which may say nothing about
    # the model behind it (the GPT / o-series name checks above still apply when it
    # does). Every current OpenAI model there calls tools in parallel; vision stays
    # off until the name says otherwise, so images degrade to text instead of a 400.
    if provider == "azure":
        return ModelCapabilities(
            tools=True, vision=False, parallel_tool_calls=True, streaming=True
        )

    # Conservative default for unknown models.
    return ModelCapabilities(
        tools=True, vision=False, parallel_tool_calls=False, streaming=True
    )
