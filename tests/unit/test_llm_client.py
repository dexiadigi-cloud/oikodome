# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The local LLM client: request shape, reply parsing and safe errors.

Every transport here is an httpx MockTransport; nothing in this file
reaches a real endpoint, and no reply body or key may leak into an error.
"""

import json

import httpx
import pytest

from oikodome.core.api.llm_client import (
    LLMClient,
    LLMConfig,
    LLMProtocolError,
    LLMStatusError,
    LLMUnreachable,
    classify_endpoint,
    strip_thinking,
)

LOCAL = "http://127.0.0.1:11234/v1"
MODEL = "Qwen3.8-27B-MLX-oQ4e-mtp"


def reply(payload, status=200):
    return httpx.Response(status, json=payload)


def completion(content, **extra):
    message = {"role": "assistant", "content": content}
    message.update(extra)
    return {"choices": [{"message": message}]}


def make_client(handler, **config_kwargs):
    config_kwargs.setdefault("base_url", LOCAL)
    config_kwargs.setdefault("model", MODEL)
    captured = {}

    def recording(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content) if request.content else None
        return handler(request)

    client = LLMClient(LLMConfig(**config_kwargs), transport=httpx.MockTransport(recording))
    return client, captured


def test_chat_posts_the_openai_shape_and_returns_text():
    client, captured = make_client(lambda request: reply(completion("A prompt.")))
    assert client.chat("Be brief.", "Write a prompt about a lighthouse") == "A prompt."
    request = captured["request"]
    assert request.url == f"{LOCAL}/chat/completions"
    assert "authorization" not in request.headers
    assert captured["body"] == {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Write a prompt about a lighthouse"},
        ],
        "chat_template_kwargs": {"enable_thinking": False},
    }


def test_chat_without_a_system_message_sends_only_the_user_turn():
    client, captured = make_client(lambda request: reply(completion("ok")))
    assert client.chat("", "Hello") == "ok"
    assert captured["body"]["messages"] == [{"role": "user", "content": "Hello"}]


def test_chat_sends_the_key_as_a_bearer_header_when_configured():
    client, captured = make_client(
        lambda request: reply(completion("ok")),
        base_url="https://api.example.com/v1",
        api_key="sk-test-key",
    )
    client.chat("", "Hello")
    assert captured["request"].headers["authorization"] == "Bearer sk-test-key"


def test_thinking_on_sends_no_template_kwargs():
    client, captured = make_client(lambda request: reply(completion("ok")))
    client.chat("", "Think hard", thinking=True)
    assert "chat_template_kwargs" not in captured["body"]


def test_thinking_off_sends_nothing_for_the_none_dialect():
    client, captured = make_client(lambda request: reply(completion("ok")), thinking_dialect="none")
    client.chat("", "Hello")
    assert "chat_template_kwargs" not in captured["body"]


def test_temperature_and_max_tokens_pass_through_only_when_set():
    client, captured = make_client(lambda request: reply(completion("ok")))
    client.chat("", "Hello", temperature=0.2, max_tokens=128)
    assert captured["body"]["temperature"] == 0.2
    assert captured["body"]["max_tokens"] == 128


def test_closed_think_blocks_are_stripped():
    client, _ = make_client(
        lambda request: reply(completion("<think>planning the answer</think>The answer."))
    )
    assert client.chat("", "Hello") == "The answer."


def test_reasoning_content_field_is_not_the_reply():
    client, _ = make_client(
        lambda request: reply(completion("Visible.", reasoning_content="hidden reasoning"))
    )
    assert client.chat("", "Hello") == "Visible."


def test_content_parts_are_joined_in_order():
    parts = [{"type": "text", "text": "First "}, {"type": "text", "text": "second."}]
    client, _ = make_client(lambda request: reply(completion(parts)))
    assert client.chat("", "Hello") == "First second."


def test_a_reply_with_only_thinking_is_a_protocol_error():
    client, _ = make_client(lambda request: reply(completion("<think>all of it")))
    with pytest.raises(LLMProtocolError):
        client.chat("", "Hello")


def test_status_error_names_only_the_status_never_the_body():
    client, _ = make_client(lambda request: reply({"error": "sk-secret-detail"}, status=500))
    with pytest.raises(LLMStatusError) as raised:
        client.chat("", "Hello")
    assert raised.value.status_code == 500
    assert "sk-secret-detail" not in str(raised.value)


def test_connect_and_timeout_errors_are_unreachable():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    def stall(request):
        raise httpx.ReadTimeout("stalled", request=request)

    for handler in (refuse, stall):
        client, _ = make_client(handler)
        with pytest.raises(LLMUnreachable):
            client.chat("", "Hello")


def test_malformed_replies_are_protocol_errors():
    for payload in ({"nope": True}, {"choices": []}, {"choices": [{"message": "text"}]}):
        client, _ = make_client(lambda request, payload=payload: reply(payload))
        with pytest.raises(LLMProtocolError):
            client.chat("", "Hello")
    client, _ = make_client(lambda request: httpx.Response(200, content=b"not json"))
    with pytest.raises(LLMProtocolError):
        client.chat("", "Hello")


def test_models_lists_the_served_ids_in_order():
    payload = {"data": [{"id": "model-a"}, {"id": "model-b"}, {"no_id": True}]}
    client, captured = make_client(lambda request: reply(payload))
    assert client.models() == ("model-a", "model-b")
    assert captured["request"].url == f"{LOCAL}/models"
    assert captured["request"].method == "GET"


def test_models_without_a_data_list_is_a_protocol_error():
    client, _ = make_client(lambda request: reply({"models": []}))
    with pytest.raises(LLMProtocolError):
        client.models()


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:11234/v1",
        "http://localhost:1234/v1",
        "http://[::1]:8080/v1",
        "http://192.168.1.20:11434/v1",
        "http://10.0.0.4/v1",
        "http://172.16.0.9/v1",
    ],
)
def test_local_endpoints_classify_local(base_url):
    assert classify_endpoint(base_url) == "local"


@pytest.mark.parametrize(
    "base_url",
    ["https://api.openai.com/v1", "https://openrouter.ai/api/v1", "http://8.8.8.8/v1"],
)
def test_public_endpoints_classify_public(base_url):
    assert classify_endpoint(base_url) == "public"


def test_config_rejects_plain_http_for_a_public_endpoint():
    with pytest.raises(ValueError):
        LLMConfig(base_url="http://api.example.com/v1", model="m")


def test_config_rejects_bad_urls_models_and_timeouts():
    for kwargs in (
        {"base_url": "ftp://127.0.0.1/v1", "model": "m"},
        {"base_url": "http://127.0.0.1/v1?key=1", "model": "m"},
        {"base_url": LOCAL, "model": "  "},
        {"base_url": LOCAL, "model": "m", "timeout": 0},
        {"base_url": LOCAL, "model": "m", "thinking_dialect": "other"},
    ):
        with pytest.raises(ValueError):
            LLMConfig(**kwargs)


def test_config_normalizes_the_base_url_and_hides_the_key():
    config = LLMConfig(base_url=f"{LOCAL}/", model=f" {MODEL} ", api_key="sk-hidden")
    assert config.base_url == LOCAL
    assert config.model == MODEL
    assert "sk-hidden" not in repr(config)


def test_strip_thinking_handles_each_shape():
    assert strip_thinking("plain") == "plain"
    assert strip_thinking("<think>x</think>kept") == "kept"
    assert strip_thinking("kept<think>x</think>also") == "keptalso"
    assert strip_thinking("reasoning</think>kept") == "kept"
    assert strip_thinking("<think>unclosed") == ""
