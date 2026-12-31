"""LLM providers over HTTP (stdlib only): messages > (answer, token usage)"""
import json
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Tuple

ANTHROPIC_DEFAULT_URL = "https://api.anthropic.com"
ANTHROPIC_DEFAULT_MODEL = "claude-sonnet-4-5"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MAX_TOKENS = 8000
OPENAI_DEFAULT_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-4.1"
HTTP_TIMEOUT_SEC = 300
_ERROR_BODY_CHARS = 500


def default_model(provider: str) -> str:
    return OPENAI_DEFAULT_MODEL if (provider or "").lower() == "openai" else ANTHROPIC_DEFAULT_MODEL


def default_http_post(url: str, headers: dict, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError("HTTP {} from {}: {}".format(error.code, url, _error_body(error))) from error


def _error_body(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode("utf-8", "replace")[:_ERROR_BODY_CHARS]
    except OSError:  # the body is only extra detail for the message
        return ""


def send(provider: str, model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
         http_post: Callable) -> Tuple[str, dict]:
    """`messages`: {role: system | user | assistant, text}"""
    provider = (provider or "anthropic").lower()
    model = model or default_model(provider)
    if provider == "anthropic":
        return _send_anthropic(model, api_key, base_url, messages, http_post)
    if provider == "openai":
        return _send_openai(model, api_key, base_url, messages, http_post)
    raise ValueError("unsupported provider: {}".format(provider))


def _send_anthropic(model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
                    http_post: Callable) -> Tuple[str, dict]:
    url = (base_url or ANTHROPIC_DEFAULT_URL).rstrip("/") + "/v1/messages"
    headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
    payload = {
        "model": model,
        "max_tokens": ANTHROPIC_MAX_TOKENS,
        "system": "\n\n".join(m["text"] for m in messages if m["role"] == "system"),
        "messages": [{"role": m["role"], "content": m["text"]} for m in messages if m["role"] != "system"],
    }
    response = http_post(url, headers, payload)
    blocks = response.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type", "text") == "text")
    return text, response.get("usage") or {}


def _send_openai(model: str, api_key: str, base_url: str, messages: List[Dict[str, str]],
                 http_post: Callable) -> Tuple[str, dict]:
    url = (base_url or OPENAI_DEFAULT_URL).rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + api_key, "content-type": "application/json"}
    payload = {"model": model, "messages": [{"role": m["role"], "content": m["text"]} for m in messages]}
    response = http_post(url, headers, payload)
    return response["choices"][0]["message"]["content"] or "", response.get("usage") or {}
