"""LLM providers over HTTP (stdlib only): messages > (answer, token usage)"""
import json
import re
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Tuple

ANTHROPIC_DEFAULT_URL = "https://api.anthropic.com"
ANTHROPIC_DEFAULT_MODEL = "claude-sonnet-5-6"
ANTHROPIC_VERSION = "2023-06-01"
# upper limit, not a price; current Claude models think before answering and the thinking counts against it
ANTHROPIC_MAX_TOKENS = 16000
OPENAI_DEFAULT_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-6.2-sol"
HTTP_TIMEOUT_SEC = 300
_ERROR_BODY_CHARS = 500
# how the providers answer for a model name they do not serve (any more); other 400s mention models too
_MODEL_GONE_RE = re.compile(r'model_not_found|model_decommissioned|"message":\s*"model: |'
                            r'model [^"]{0,120}?(does not exist|not found|deprecated|retired|decommissioned|shut ?down)',
                            re.IGNORECASE)


class ModelUnavailable(RuntimeError):
    """The provider does not serve the model that was asked for"""


def provider_name(provider: str) -> str:
    """'' > anthropic; openai-compatible > openai (the address is `base_url`)"""
    name = (provider or "anthropic").lower()
    return "openai" if name == "openai-compatible" else name


def default_model(provider: str) -> str:
    return OPENAI_DEFAULT_MODEL if provider_name(provider) == "openai" else ANTHROPIC_DEFAULT_MODEL


def is_reachable(api_key: str, base_url: str) -> bool:
    """A key, or an address the user chose (a local server needs no key)"""
    return bool(api_key or base_url)


def default_http_post(url: str, headers: dict, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = _error_body(error)
        error_type = ModelUnavailable if error.code in (400, 404) and _MODEL_GONE_RE.search(body) else RuntimeError
        raise error_type("HTTP {} from {}: {}".format(error.code, url, body)) from error


def _error_body(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode("utf-8", "replace")[:_ERROR_BODY_CHARS]
    except OSError:  # the body is only extra detail for the message
        return ""


def send(provider: str, model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
         http_post: Callable, should_cache: bool = False) -> Tuple[str, dict, bool]:
    """`messages`: {role: system | user | assistant, text} > (answer, usage, is cut at the output limit)"""
    provider = provider_name(provider)
    model = model or default_model(provider)
    if provider == "anthropic":
        return _send_anthropic(model, api_key, base_url, messages, http_post, should_cache)
    if provider == "openai":
        return _send_openai(model, api_key, base_url, messages, http_post)
    raise ValueError("unsupported provider: {}".format(provider))


def _send_anthropic(model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
                    http_post: Callable, should_cache: bool) -> Tuple[str, dict, bool]:
    url = (base_url or ANTHROPIC_DEFAULT_URL).rstrip("/") + "/v1/messages"
    headers = {"anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
    if api_key:
        headers["x-api-key"] = api_key
    turns = [{"role": m["role"], "content": m["text"]} for m in messages if m["role"] != "system"]
    if should_cache:  # the next call of this conversation reads everything up to here from the cache
        turns[-1]["content"] = [{"type": "text", "text": turns[-1]["content"], "cache_control": {"type": "ephemeral"}}]
    payload = {
        "model": model,
        "max_tokens": ANTHROPIC_MAX_TOKENS,
        "system": "\n\n".join(m["text"] for m in messages if m["role"] == "system"),
        "messages": turns,
    }
    response = http_post(url, headers, payload)
    blocks = response.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type", "text") == "text")
    # usage carries cache_creation_input_tokens and cache_read_input_tokens as the API sends them
    return text, response.get("usage") or {}, response.get("stop_reason") == "max_tokens"


def _send_openai(model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
                 http_post: Callable) -> Tuple[str, dict, bool]:
    url = (base_url or OPENAI_DEFAULT_URL).rstrip("/") + "/chat/completions"
    headers = {"content-type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    payload = {"model": model, "messages": [{"role": m["role"], "content": m["text"]} for m in messages]}
    response = http_post(url, headers, payload)
    choice = response["choices"][0]
    return choice["message"]["content"] or "", response.get("usage") or {}, choice.get("finish_reason") == "length"
