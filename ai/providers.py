"""Talking to AI providers for the assistant (docs/AI-PLAN.md §6), with the standard library only, so neither
the server image nor the desktop sidecar needs another package (see tables/tmdb.py for the same pattern).

Two wire formats:
- Anthropic Messages API (POST /v1/messages) with tool use.
- OpenAI Chat Completions (POST /v1/chat/completions) with tools; the same code serves OpenAI and local servers
  that speak its format (Ollama, LM Studio, llama.cpp server).

A conversation keeps its messages in the format of its provider (Conversation.messages), so thinking blocks and
tool calls go back exactly as they came. `turn()` sends one request and returns a provider-neutral Reply.
"""
import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

from django.utils.translation import gettext as _

from core import netguard

from .models import Connection

USER_AGENT = "DataFluss (+https://datafluss.de)"
TIMEOUT = 180  # seconds; a model planning several tables can take a while
MAX_RESPONSE = 8 * 1024 * 1024
MAX_TOKENS = 16000
ANTHROPIC_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2026-10-21"
OPENAI_URL = "https://api.openai.com/v1"
LOCAL_URL = "http://localhost:11434/v1"
DEFAULT_MODELS = {Connection.ANTHROPIC: "claude-opus-5-5", Connection.OPENAI: "gpt-5", Connection.LOCAL: "qwen3"}


class ProviderError(Exception):
    """The message is shown to the person."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str = ""
    calls: list = field(default_factory=list)
    message: dict = None  # the assistant message to append, in the provider's format
    stop: str = ""


# ---------------------------------------------------------------- the key

def store_key(connection, key):
    from vault import crypto

    key = key.strip().strip("\"'")
    connection.key = crypto.encrypt(key, f"ai:{connection.user_id}") if key else ""
    connection.key_hint = key[-4:] if len(key) > 8 else ""


def key_of(connection):
    from vault import crypto

    if not connection.key:
        return ""
    try:
        return crypto.decrypt(connection.key, f"ai:{connection.user_id}")
    except Exception:  # another vault key (a restored backup of another database): as if there were none
        return ""


def clean_base_url(provider, text):
    """The address of a local model, or of a proxy for the others; empty: the provider's own."""
    text = (text or "").strip().rstrip("/")
    if not text:
        if provider == Connection.LOCAL:
            return LOCAL_URL
        return ""
    parts = urlparse(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ProviderError(_("Die Adresse muss mit http:// oder https:// beginnen, etwa %(example)s.") % {"example": LOCAL_URL})
    if parts.scheme == "http" and provider != Connection.LOCAL:
        raise ProviderError(_("Für Anthropic und OpenAI nur verschlüsselt (https://)."))
    return text[:300]


def model_of(connection):
    return connection.model or DEFAULT_MODELS.get(connection.provider, "")


# ---------------------------------------------------------------- HTTP

def _context():
    from sync.client import _context as context  # the computer's own certificate store in the app

    try:
        return context()
    except Exception:
        return ssl.create_default_context()


def _post(url, headers, body, provider):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT, **headers})
    try:
        with netguard.urlopen(request, TIMEOUT, context=_context() if url.startswith("https") else None) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            data = json.loads(exc.read(64 * 1024) or b"{}")
            error = data.get("error")
            detail = (error.get("message") if isinstance(error, dict) else str(error or ""))[:300]
        except (ValueError, AttributeError):
            pass
        if exc.code in (401, 403):
            raise ProviderError(_("%(provider)s lehnt den Schlüssel ab. Bitte unter Einstellungen → KI prüfen.") % {"provider": provider})
        if exc.code == 404:
            raise ProviderError(_("%(provider)s kennt dieses Modell oder diese Adresse nicht. %(detail)s") % {"provider": provider, "detail": detail})
        if exc.code == 429:
            raise ProviderError(_("%(provider)s bittet um eine Pause oder das Guthaben ist aufgebraucht. %(detail)s") % {"provider": provider, "detail": detail})
        raise ProviderError(_("%(provider)s antwortet mit einem Fehler (%(code)s). %(detail)s") % {"provider": provider, "code": exc.code, "detail": detail})
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError(_("%(provider)s ist nicht erreichbar. Besteht eine Verbindung, läuft das lokale Modell?") % {"provider": provider})
    if len(raw) > MAX_RESPONSE:
        raise ProviderError(_("Die Antwort ist zu groß."))
    try:
        return json.loads(raw)
    except ValueError:
        raise ProviderError(_("%(provider)s hat keine lesbare Antwort geschickt.") % {"provider": provider})


# ---------------------------------------------------------------- Anthropic

def _anthropic(connection, system, messages, tools):
    key = key_of(connection)
    if not key:
        raise ProviderError(_("Bitte unter Einstellungen → KI einen API-Schlüssel eingeben."))
    body = {"model": model_of(connection), "max_tokens": MAX_TOKENS, "system": system, "messages": messages}
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
    data = _post(f"{connection.base_url or ANTHROPIC_URL}/v1/messages", {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}, body, "Anthropic")
    content = data.get("content") or []
    stop = data.get("stop_reason") or ""
    if stop == "refusal":
        raise ProviderError(_("Das Modell hat diese Anfrage abgelehnt."))
    reply = Reply(stop=stop, message={"role": "assistant", "content": content})
    reply.text = "\n\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
    reply.calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in content if b.get("type") == "tool_use"]
    return reply


def _anthropic_results(results):
    """One user message holding every tool result of the turn."""
    return [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": text, **({"is_error": True} if error else {})}
                                         for call_id, text, error in results]}]


# ---------------------------------------------------------------- OpenAI and compatible servers

def _openai(connection, system, messages, tools):
    key = key_of(connection)
    if connection.provider == Connection.OPENAI and not key:
        raise ProviderError(_("Bitte unter Einstellungen → KI einen API-Schlüssel eingeben."))
    body = {"model": model_of(connection), "messages": [{"role": "system", "content": system}, *messages]}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]}} for t in tools]
    base = connection.base_url or (OPENAI_URL if connection.provider == Connection.OPENAI else LOCAL_URL)
    name = "OpenAI" if connection.provider == Connection.OPENAI else _("Das lokale Modell")
    data = _post(f"{base}/chat/completions", {"Authorization": f"Bearer {key}"} if key else {}, body, name)
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError):
        raise ProviderError(_("%(provider)s hat keine lesbare Antwort geschickt.") % {"provider": name})
    reply = Reply(stop=choice.get("finish_reason") or "", text=(message.get("content") or "").strip())
    kept = {"role": "assistant", "content": message.get("content") or ""}
    calls = message.get("tool_calls") or []
    if calls:
        kept["tool_calls"] = calls
    reply.message = kept
    for call in calls:
        function = call.get("function") or {}
        try:
            args = json.loads(function.get("arguments") or "{}")
        except ValueError:
            args = {"__unreadable__": function.get("arguments", "")}
        reply.calls.append(ToolCall(call.get("id") or "", function.get("name") or "", args if isinstance(args, dict) else {}))
    return reply


def _openai_results(results):
    return [{"role": "tool", "tool_call_id": call_id, "content": text} for call_id, text, _error in results]


# ---------------------------------------------------------------- neutral

def turn(connection, system, messages, tools):
    """One request: the model's reply to the conversation so far."""
    if connection.provider == Connection.ANTHROPIC:
        return _anthropic(connection, system, messages, tools)
    return _openai(connection, system, messages, tools)


def user_message(connection, text):
    return {"role": "user", "content": text}


def tool_results(connection, results):
    """Messages that answer the tool calls of a reply: results = [(call id, text, is_error)]."""
    if connection.provider == Connection.ANTHROPIC:
        return _anthropic_results(results)
    return _openai_results(results)


def test(connection):
    """A tiny request, to check key, model and address. Raises ProviderError."""
    turn(connection, "Answer with one word.", [user_message(connection, "Say OK.")], [])
