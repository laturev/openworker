"""Per-model capability resolution.

Order of authority (highest first):

1. what the user declared for this model (`model_config.capabilities`, exact id then a
   `prefix/*` wildcard);
2. what the provider's own model list said about this id today (live facts);
3. the reviewed catalog (`model_catalog.json`);
4. the name/provider heuristics below;
5. the conservative default.

Lookups are alias-aware: a routed alias such as `group/deepseek-v4.1-flash` or
`openrouter:z-ai/glm-5.2` is tried as-is first, then by its bare model name, so a fact
or catalog row for `deepseek-v4.1-flash` still answers for the alias. That matters most
before the first request: a wrong `vision=False` silently replaces images with text.
"""

from __future__ import annotations

from typing import Any, Optional

from .base import ModelCapabilities

_FIELDS = ("tools", "vision", "pdf", "parallel_tool_calls")


def _split(model: str) -> tuple[str, str]:
    """The provider prefix ("" when the id carries none) and the rest of the id."""
    if ":" in model:
        provider, rest = model.split(":", 1)
        return provider.lower(), rest
    return "", model


def _normalized(model: str) -> str:
    """The bare model name used to match aliases across providers: drop the provider
    prefix, then a routing namespace (`group/…`, `z-ai/…`), and lower-case it."""
    _, rest = _split(model)
    return rest.rsplit("/", 1)[-1].strip().lower()


def _candidates(model: str) -> list[str]:
    """Ids to try when an exact lookup misses, most specific first: the id without its
    provider prefix, then each trailing segment of a routed alias."""
    out: list[str] = []
    _, rest = _split(model)
    if rest != model:
        out.append(rest)
    parts = rest.split("/")
    for i in range(1, len(parts)):
        out.append("/".join(parts[i:]))
    seen: set[str] = set()
    return [c for c in out if c and not (c in seen or seen.add(c))]


def _alias_name_lookup_allowed(model: str) -> bool:
    """Whether the id carries a routing namespace (`group/…`, `z-ai/…`) that the
    catalog cannot list verbatim. A bare id routes to the OpenAI default, so its name
    is not an alias of some other provider's row — matching it by name would be a
    guess, not a lookup."""
    _, rest = _split(model)
    return "/" in rest


def _entry_for(model: str):
    """The catalog row for this id, by exact id, then by alias, then by bare name."""
    from .matrix import MATRIX, entry_for

    entry = entry_for(model)
    if entry is not None:
        return entry
    for candidate in _candidates(model):
        entry = entry_for(candidate)
        if entry is not None:
            return entry
    if not _alias_name_lookup_allowed(model):
        return None
    name = _normalized(model)
    for key in MATRIX:
        if _normalized(key) == name:
            return MATRIX[key]
    return None


def _facts_for(model: str) -> dict[str, Any]:
    """What the provider's list said about this id, by exact id, alias, or bare name."""
    from .live_models import all_facts, facts_for

    facts = facts_for(model)
    if facts:
        return facts
    for candidate in _candidates(model):
        facts = facts_for(candidate)
        if facts:
            return facts
    if not _alias_name_lookup_allowed(model):
        return {}
    name = _normalized(model)
    for key, value in all_facts().items():
        if _normalized(key) == name and isinstance(value, dict):
            return dict(value)
    return {}


def _base_capabilities(model: str, sources: dict[str, str]) -> ModelCapabilities:
    entry = _entry_for(model)
    facts = _facts_for(model)

    if entry is not None:
        caps = entry.caps
        for field in _FIELDS:
            sources[field] = "catalog"
        if not facts:
            return caps
        # Per field, the provider's own list for today beats the reviewed catalog; the
        # catalog fills what the list left out.
        for field in ("tools", "vision", "pdf"):
            if isinstance(facts.get(field), bool):
                sources[field] = "provider"
        return ModelCapabilities(
            tools=facts["tools"] if isinstance(facts.get("tools"), bool) else caps.tools,
            vision=facts["vision"] if isinstance(facts.get("vision"), bool) else caps.vision,
            pdf=facts["pdf"] if isinstance(facts.get("pdf"), bool) else caps.pdf,
            parallel_tool_calls=caps.parallel_tool_calls,
            streaming=caps.streaming,
        )

    if facts.get("tools") is not None or facts.get("vision") is not None:
        for field in ("tools", "vision", "pdf"):
            sources[field] = "provider"
        sources["parallel_tool_calls"] = "default"
        return ModelCapabilities(
            tools=facts.get("tools") is not False,
            vision=bool(facts.get("vision")),
            pdf=bool(facts.get("pdf")),
            parallel_tool_calls=True,
            streaming=True,
        )

    return _heuristic(model, sources)


def _heuristic(model: str, sources: dict[str, str]) -> ModelCapabilities:
    """The last resort: provider and model-name rules. Alias prefixes are stripped first
    so a routed id is judged by the model name it points at, not by the route."""
    provider, raw_name = _split(model)
    name = raw_name.rsplit("/", 1)[-1].lower()
    for field in _FIELDS:
        sources[field] = "heuristic"

    def caps(**kwargs: Any) -> ModelCapabilities:
        return ModelCapabilities(**kwargs)

    # Ollama (local) models vary widely and many fake/mishandle parallel tool calls — assume
    # tools work (we only point at tool-capable models) but stay conservative otherwise.
    # Vision is detected from common model naming conventions (-vl, vision, llava, etc.).
    from .local_server import LOCAL_SERVERS

    if provider == "ollama" or provider in LOCAL_SERVERS:
        _vision_patterns = ("-vl", "vision", "llava", "bakllava", "cogvlm", "minicpm-v")
        has_vision = any(p in name for p in _vision_patterns)
        return caps(tools=True, vision=has_vision, parallel_tool_calls=False, streaming=True)

    # Cloud-account providers (custom-added ids; curated ones answered from the matrix).
    # The family segment decides: Claude keeps its native capabilities; everything else
    # stays conservative until probed (Converse tool calling works across families, but
    # parallel calls and vision vary per model).
    if provider in ("bedrock", "vertex"):
        if raw_name.startswith(("claude/", "gemini/")):
            return caps(tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True)
        return caps(tools=True, vision=False, parallel_tool_calls=False, streaming=True)

    # Claude / Gemini (both native): tools + vision + parallel tool calls + streaming. The
    # engine executes parallel calls sequentially and each converter folds the results into
    # the single next user message — exactly what both APIs require.
    if provider in ("anthropic", "gemini"):
        return caps(tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True)

    # Modern OpenAI GPT models: tools + vision + parallel tool calls + streaming.
    if name.startswith(("gpt-5", "gpt-4")):
        return caps(tools=True, vision=True, pdf=True, parallel_tool_calls=True, streaming=True)

    # OpenAI reasoning models: tools yes, parallel tool calls constrained.
    if name.startswith(("o1", "o3", "o4")):
        return caps(tools=True, vision=False, parallel_tool_calls=False, streaming=True)

    # OpenAI-compatible vendors (DeepSeek, Z AI/GLM, Kimi, MiniMax, Qwen, xAI/Grok, Mistral,
    # Upstage/Solar, Sarvam): tool calling + streaming across their current lineups; vision
    # left off until the provider's list or the user says otherwise (several have vision
    # variants, but the text flagships are what we suggest).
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
        return caps(tools=True, vision=False, parallel_tool_calls=True, streaming=True)

    # Azure OpenAI: the id is the user's deployment name, which may say nothing about
    # the model behind it (the GPT / o-series name checks above still apply when it
    # does). Every current OpenAI model there calls tools in parallel; vision stays
    # off until the name says otherwise, so images degrade to text instead of a 400.
    if provider == "azure":
        return caps(tools=True, vision=False, parallel_tool_calls=True, streaming=True)

    # Conservative default for unknown models.
    for field in sources:
        sources[field] = "default"
    return ModelCapabilities(tools=True, vision=False, parallel_tool_calls=False, streaming=True)


def _user_overrides(model: str) -> dict[str, bool]:
    from ..model_config import saved_capabilities

    return saved_capabilities(model)


def resolved_capabilities(model: str) -> tuple[ModelCapabilities, dict[str, str]]:
    """The capabilities in force for `model`, and where each field came from
    (`user`, `provider`, `catalog`, `heuristic`, `default`)."""
    sources: dict[str, str] = {}
    caps = _base_capabilities(model, sources)
    overrides = _user_overrides(model)
    if not overrides:
        return caps, sources
    values = {field: getattr(caps, field) for field in _FIELDS}
    for field, value in overrides.items():
        if field in values:
            values[field] = value
            sources[field] = "user"
    return ModelCapabilities(streaming=caps.streaming, **values), sources


def capabilities_for(model: str) -> ModelCapabilities:
    return resolved_capabilities(model)[0]
