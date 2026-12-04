# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenAI-compatible chat client for local and bring-your-own LLM endpoints.

No bpy. One client speaks to any server that offers the OpenAI chat
completions shape: a local mlx-serve, LM Studio or Ollama on loopback or
the user's LAN, or a hosted API the user points it at with their own key.
Only the operations the local provider needs live here: list models and
one chat completion. Response bodies and the API key never appear in
errors, logs or reprs, matching the SDK adapter's sanitizing rules.
"""

import ipaddress
import json
import math
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
_THINK_OPEN = re.compile(r"<think>")
_THINK_CLOSE = re.compile(r"</think>")

# Thinking control dialects: how a preset asks a server to skip reasoning.
# "qwen" covers mlx-serve and other Qwen-template servers that accept
# chat_template_kwargs; "none" sends nothing, for servers that reject
# unknown fields. Servers that reason anyway are handled by stripping.
THINKING_DIALECTS = ("qwen", "none")


class LLMError(RuntimeError):
    """Safe text for UI and worker boundaries; never a response body or a key."""


class LLMUnreachable(LLMError):
    """No HTTP reply arrived: a timeout, a refused or a dropped connection."""

    def __init__(self):
        super().__init__("Could not reach the LLM endpoint")


class LLMStatusError(LLMError):
    """The endpoint replied with a non-success HTTP status; the body stays hidden."""

    def __init__(self, status_code):
        super().__init__(f"The LLM endpoint returned HTTP {status_code}")
        self.status_code = status_code

    def __reduce__(self):
        return type(self), (self.status_code,)


class LLMProtocolError(LLMError):
    """The reply was not the documented chat-completions shape."""


class HttpError(RuntimeError):
    """A non-chat HTTP failure, mapped by callers to their own error type."""


class HttpUnreachable(HttpError):
    """No HTTP reply arrived: a timeout, a refused or a dropped connection."""


class HttpStatusError(HttpError):
    """The endpoint replied with a non-success HTTP status."""

    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


class HttpProtocolError(HttpError):
    """The reply body could not be decoded as JSON."""


class HttpResponse:
    """Status, headers and bytes for one HTTP reply, without leaking the
    transport library's types to callers."""

    def __init__(self, status_code, headers, content):
        self.status_code = status_code
        self.headers = headers
        self.content = content

    def json(self):
        try:
            return json.loads(self.content)
        except ValueError:
            raise HttpProtocolError("The reply body is not valid JSON") from None


class HttpClient:
    """A bare HTTP pool for non-chat endpoints (image backends use this).

    The same pool shape as LLMClient: no env proxies, no redirects, an
    explicit timeout. httpx lives only in this file by repo rule, so
    every other module talks HTTP through here and maps these errors
    to its own."""

    def __init__(self, *, headers=None, timeout=300.0, transport=None):
        import httpx

        self._http = httpx.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=timeout,
            headers=headers or {},
        )
        self._closed = False

    def close(self):
        if not self._closed:
            self._closed = True
            self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def request(self, method, url, **options):
        import httpx

        try:
            response = self._http.request(method, url, **options)
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HttpUnreachable() from None
        except httpx.HTTPError:
            raise HttpError("The HTTP request failed before a reply arrived") from None
        return HttpResponse(response.status_code, response.headers, response.content)

    def get(self, url, **options):
        return self.request("GET", url, **options)

    def post(self, url, **options):
        return self.request("POST", url, **options)


def classify_endpoint(base_url):
    """Return "local" for loopback or private-network endpoints, else "public".

    The Online Access gate (plan decision D3) and the plain-HTTP rule both
    key off this one classification, so it lives here and nowhere else.
    A bare hostname other than localhost counts as public: resolving it to
    prove otherwise would itself be a network operation.
    """
    host = (urlsplit(base_url).hostname or "").lower()
    if host == "localhost":
        return "local"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "public"
    if address.is_loopback or address.is_private or address.is_link_local:
        return "local"
    return "public"


def strip_thinking(text):
    """Remove reasoning blocks a thinking model left in the visible content.

    Closed blocks go wherever they sit; an unclosed opening tag means the
    rest is reasoning, so it goes too; an orphan closing tag keeps only
    what follows it. Returns the remaining visible text, stripped.
    """
    text = _THINK_BLOCK.sub("", text or "")
    orphan = _THINK_CLOSE.search(text)
    if orphan:
        text = text[orphan.end() :]
    unclosed = _THINK_OPEN.search(text)
    if unclosed:
        text = text[: unclosed.start()]
    return text.strip()


def _content_text(content):
    """Visible text from a message content value: a string, or content parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return ""


@dataclass(frozen=True, repr=False)
class LLMConfig:
    """One endpoint, one model and an optional key. The key never reprs."""

    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 300.0
    thinking_dialect: str = "qwen"

    def __post_init__(self):
        url = urlsplit(self.base_url or "")
        if url.scheme not in {"http", "https"} or not url.hostname:
            raise ValueError("Use an http or https LLM base URL with a host")
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("The LLM base URL must not carry credentials, a query or a fragment")
        if url.scheme == "http" and classify_endpoint(self.base_url) != "local":
            raise ValueError("Plain HTTP is only allowed for local endpoints")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("Choose a model the endpoint serves")
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ValueError("Timeout must be finite and positive")
        if self.thinking_dialect not in THINKING_DIALECTS:
            raise ValueError("Choose a supported thinking dialect")
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))
        object.__setattr__(self, "model", self.model.strip())


class LLMClient:
    """One configured endpoint and its owned HTTP pool; close after use.

    httpx imports lazily, like the SDK adapter's client: package
    registration must not start client work, and the bundled wheel is
    only present once Blender installs the extension.
    """

    def __init__(self, config, *, transport=None):
        if not isinstance(config, LLMConfig):
            raise TypeError("Use an LLMConfig")
        import httpx

        self._httpx = httpx
        self.config = config
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        from .user_agent import user_agent_string

        headers["User-Agent"] = user_agent_string()
        self._http = httpx.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=config.timeout,
            headers=headers,
        )
        self._closed = False

    def close(self):
        if not self._closed:
            self._closed = True
            self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def _request(self, method, path, **options):
        try:
            return self._http.request(method, f"{self.config.base_url}{path}", **options)
        except (self._httpx.TimeoutException, self._httpx.ConnectError):
            raise LLMUnreachable() from None
        except self._httpx.HTTPError:
            raise LLMError("The LLM request failed before a reply arrived") from None

    def _json(self, response):
        if response.status_code != 200:
            raise LLMStatusError(response.status_code)
        try:
            return json.loads(response.content)
        except ValueError:
            raise LLMProtocolError("The LLM endpoint returned an unreadable reply") from None

    def models(self):
        """The model IDs this endpoint serves, in the order it reports them."""
        data = self._json(self._request("GET", "/models"))
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise LLMProtocolError("The LLM endpoint returned no model list")
        models = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
                models.append(entry["id"])
        return tuple(models)

    def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
        """One chat completion; returns the visible reply text, thinking stripped.

        `thinking` asks a reasoning model to reason (its server default).
        With it off, a qwen-dialect endpoint is told so in its template
        kwargs; either way any reasoning left in the content is stripped,
        and a reply with nothing visible left is a protocol error, never
        an empty result handed to a prompt field or a Blockout plan.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        payload = {"model": self.config.model, "messages": messages}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if not thinking and self.config.thinking_dialect == "qwen":
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        data = self._json(self._request("POST", "/chat/completions", json=payload))
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMProtocolError("The LLM endpoint returned no completion")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMProtocolError("The LLM endpoint returned an unreadable completion")
        text = strip_thinking(_content_text(message.get("content")))
        if not text:
            raise LLMProtocolError("The LLM endpoint returned no visible text")
        return text
