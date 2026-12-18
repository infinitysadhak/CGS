"""Client for OpenAI-compatible servers such as vLLM, inside the cluster only."""
import base64
import json
import ssl
import time
from pathlib import Path

import httpx
import jsonschema

from . import models, settings


class ModelError(RuntimeError):
    pass


class Truncated(ModelError):
    """The answer did not fit. The caller should send less text."""


def _tls():
    c = ssl.create_default_context()
    for f in settings.CA_FILES:
        if Path(f).is_file() and Path(f).stat().st_size:
            c.load_verify_locations(f)
    return c


# trust_env=False: never use HTTP_PROXY, so prompts cannot leave through the internet proxy.
_http = httpx.Client(trust_env=False, follow_redirects=False, verify=_tls(), timeout=httpx.Timeout(1800, connect=10))


def resolve(which) -> models.Model:
    m = models.get(which) if isinstance(which, str) else which
    if not m:
        raise ModelError(f"The {which} model is not set. An admin can add it in Settings.")
    try:
        models.check_internal(m.url)              # checked on every call, in case the name now points elsewhere
    except models.Invalid as e:
        raise ModelError(str(e)) from None
    return m


def served(url: str, key: str) -> list:
    """Names and context lengths the server reports."""
    models.check_internal(url)
    try:
        r = _http.get(url + "/models", headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=10)
        if r.status_code in (401, 403):
            raise ModelError("The server needs an API key, or the key is wrong.")
        r.raise_for_status()
        return [{"name": m["id"], "context": m.get("max_model_len")} for m in r.json()["data"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise ModelError(f"No model list at {url}/models ({type(e).__name__}). Check the address, port and network policy.") from None


def relaxed(schema):
    """The same schema without length limits: servers may ignore those, and a slightly long answer is still usable."""
    if isinstance(schema, dict):
        return {k: relaxed(v) for k, v in schema.items() if k not in ("maxItems", "maxLength") or isinstance(v, dict)}
    return [relaxed(v) for v in schema] if isinstance(schema, list) else schema


def ask(which, name: str, system: str, user: str, schema: dict, max_tokens: int, image=None) -> dict:
    """`image` is (mime type, bytes) for a model that accepts pictures."""
    m = resolve(which)
    if (len(system) + len(user)) / 3 + max_tokens + (1500 if image else 0) > m.context:   # about 3 characters per token
        raise Truncated(f"Prompt too long for {m.name}")
    body = {"model": m.name, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}}
    if m.no_thinking:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if image:
        body["messages"][1]["content"] = [{"type": "image_url", "image_url": {"url": f"data:{image[0]};base64,{base64.b64encode(image[1]).decode()}"}}, {"type": "text", "text": user}]
    last = None
    for attempt in range(3):
        try:
            r = _http.post(m.url + "/chat/completions", json=body,
                           headers={"Authorization": f"Bearer {m.key}"} if m.key else {})
            if r.status_code == 400 and ("context length" in r.text or "max_tokens" in r.text or "longer than" in r.text):
                raise Truncated(f"The text is too long for {m.name}")
            if r.status_code in (400, 401, 403, 404, 422):
                raise ModelError(f"{m.name} refused the request ({r.status_code}): {r.text[:300]}")
            r.raise_for_status()
            choice = r.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                raise Truncated(f"{m.name} ran out of output tokens")
            out = json.loads(choice["message"]["content"])
            jsonschema.validate(out, relaxed(schema))
            return out
        except (httpx.HTTPError, json.JSONDecodeError, jsonschema.ValidationError, KeyError, TypeError) as e:
            last = e
            time.sleep(2 ** attempt)
    raise ModelError(f"{m.name} at {m.url} failed 3 times: {type(last).__name__}: {str(last)[:200]}")
