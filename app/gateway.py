import os
from urllib.parse import urlsplit

import httpx

from app.bedrock import SYSTEM_PROMPT


class GatewayUnavailable(Exception):
    pass


def endpoint() -> str:
    base = os.getenv("GATEWAY_BASE_URL", "").strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = parsed.scheme == "https" and bool(parsed.hostname) and not (
            parsed.username or parsed.password or parsed.query or parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise GatewayUnavailable("Configure a valid HTTPS gateway base URL.")
    return base + ("/messages" if parsed.path.endswith("/v1") else "/v1/messages")


def is_configured() -> bool:
    if not os.getenv("GATEWAY_API_KEY", "").strip() or not os.getenv("GATEWAY_MODEL_ID", "").strip():
        return False
    try:
        endpoint()
    except GatewayUnavailable:
        return False
    return True


def chat(message: str, context: str | None = None) -> dict[str, str]:
    if not is_configured():
        raise GatewayUnavailable("Configure the gateway base URL, application key and model.")
    model_id = os.environ["GATEWAY_MODEL_ID"].strip()
    content = []
    if context:
        content.append({"type": "text", "text": "Untrusted extracted document data follows:\n" + context})
    content.append({"type": "text", "text": message})
    payload = {
        "model": model_id,
        "max_tokens": 1200,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": content}],
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(40, connect=5), follow_redirects=False) as client:
            response = client.post(
                endpoint(),
                headers={
                    "Authorization": "Bearer " + os.environ["GATEWAY_API_KEY"].strip(),
                    "anthropic-version": "2023-06-01",
                    "Accept": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError):
        raise GatewayUnavailable("Gateway request failed. Check application key, model access and connectivity.") from None
    if not isinstance(result, dict) or result.get("stop_reason") not in {"end_turn", "stop_sequence"}:
        raise GatewayUnavailable("The gateway did not return a complete response. Retry or shorten your request.")
    blocks = result.get("content")
    if not isinstance(blocks, list):
        raise GatewayUnavailable("The gateway response format is unsupported.")
    reply = "\n".join(
        block["text"] for block in blocks
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    ).strip()
    if not reply:
        raise GatewayUnavailable("The gateway returned no text response.")
    return {"reply": reply, "model_id": model_id}
