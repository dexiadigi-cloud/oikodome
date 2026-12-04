# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local provider presets and settings resolution."""

import pytest

from oikodome.core.api.provider_config import (
    billing_note,
    endpoint_is_local,
    preset_defaults,
    resolve_config,
)


def test_our_stack_preset_is_the_reference_rig():
    config = resolve_config("OUR_STACK", "", "", "")
    assert config.base_url == "http://127.0.0.1:11234/v1"
    assert config.model == "Qwen3.8-27B-MLX-oQ4e-mtp"
    assert config.thinking_dialect == "qwen"
    assert config.api_key is None
    assert endpoint_is_local(config.base_url)


def test_user_fields_override_preset_defaults():
    config = resolve_config("LM_STUDIO", "", "my-local-model", "")
    assert config.base_url == "http://127.0.0.1:1234/v1"
    assert config.model == "my-local-model"
    assert config.thinking_dialect == "none"


def test_public_presets_stay_public_and_keyed():
    config = resolve_config("OPENAI", "", "gpt-x", "sk-test")
    assert config.base_url == "https://api.openai.com/v1"
    assert config.api_key == "sk-test"
    assert not endpoint_is_local(config.base_url)


def test_custom_preset_needs_an_endpoint_and_a_model():
    with pytest.raises(ValueError) as caught:
        resolve_config("CUSTOM", "", "", "")
    assert "endpoint" in str(caught.value)
    with pytest.raises(ValueError) as caught:
        resolve_config("CUSTOM", "http://127.0.0.1:9999/v1", "", "")
    assert "model" in str(caught.value)


def test_unknown_preset_is_a_plain_error():
    with pytest.raises(ValueError):
        preset_defaults("NOPE")
    with pytest.raises(ValueError):
        resolve_config(None, "", "", "")


def test_private_lan_endpoint_counts_as_local():
    config = resolve_config("CUSTOM", "http://192.168.1.50:1234/v1", "m", "")
    assert endpoint_is_local(config.base_url)


def test_billing_note_never_promises_free_for_a_public_endpoint():
    assert "charge nothing" in billing_note("http://127.0.0.1:11234/v1")
    assert "free" not in billing_note("https://openrouter.ai/api/v1").lower()
    assert "bills externally" in billing_note("https://openrouter.ai/api/v1")
    assert "Oikodome charges nothing" in billing_note("https://openrouter.ai/api/v1")
