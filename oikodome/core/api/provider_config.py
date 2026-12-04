# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local provider presets and settings resolution. No bpy.

The Blender preferences hold raw strings; this module is the one
place that turns them into an LLMConfig, so the runtime, the
preferences drawing and the connection test can never disagree
about what a preset means. A preset supplies defaults; the user's
own endpoint, model and key fields override them, which is what
makes "Custom" work with no special case beyond empty defaults.

Dialects: only the reference stack is known to accept the Qwen
thinking switch, so only it resolves to the "qwen" dialect. Every
other endpoint gets "none" - no switch is sent - and the client
still strips any reasoning blocks a reply carries.
"""

from .llm_client import LLMConfig, classify_endpoint

# identifier -> (label, base_url, model, thinking dialect)
PRESETS = {
    "OUR_STACK": (
        "Our stack (mlx-serve on this machine)",
        "http://127.0.0.1:11234/v1",
        "Qwen3.8-27B-MLX-oQ4e-mtp",
        "qwen",
    ),
    "LM_STUDIO": ("LM Studio", "http://127.0.0.1:1234/v1", "", "none"),
    "OLLAMA": ("Ollama", "http://127.0.0.1:11434/v1", "", "none"),
    "OPENAI": ("OpenAI", "https://api.openai.com/v1", "", "none"),
    "OPENROUTER": ("OpenRouter", "https://openrouter.ai/api/v1", "", "none"),
    "CUSTOM": ("Custom endpoint", "", "", "none"),
}

DEFAULT_PRESET = "OUR_STACK"


def preset_defaults(preset):
    """(base_url, model, dialect) for a preset identifier."""
    try:
        _label, base_url, model, dialect = PRESETS[preset]
    except (KeyError, TypeError):
        raise ValueError("Choose a known local provider preset") from None
    return base_url, model, dialect


def resolve_config(preset, base_url, model, api_key):
    """Resolve raw preference values into an LLMConfig.

    Empty endpoint or model fields fall back to the preset's
    defaults; a field the preset also leaves empty is a plain
    instruction to fill it in, not a stack trace.
    """
    preset_url, preset_model, dialect = preset_defaults(preset)
    url = (base_url or "").strip() or preset_url
    name = (model or "").strip() or preset_model
    if not url:
        raise ValueError("Enter the local provider endpoint, for example http://127.0.0.1:1234/v1")
    if not name:
        raise ValueError(
            "Enter the model name the endpoint serves; Test connection lists what it offers"
        )
    key = (api_key or "").strip() or None
    return LLMConfig(url, name, api_key=key, thinking_dialect=dialect)


def endpoint_is_local(base_url):
    """True when the endpoint bypasses Blender's Online Access gate (D3)."""
    return classify_endpoint(base_url) == "local"


def billing_note(base_url):
    """Billing text that never promises free for a billed endpoint.

    Oikodome itself never bills. A local endpoint bills nothing, while
    a public endpoint bills per its own pricing, outside this tool.
    When locality is unknown, callers must use the external text.
    """
    if endpoint_is_local(base_url):
        return "No billing: Oikodome and this endpoint charge nothing."
    return "Oikodome charges nothing; this endpoint bills externally."
