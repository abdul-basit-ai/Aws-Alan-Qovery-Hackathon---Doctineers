import os

from app import bedrock, gateway


class ClaudeUnavailable(Exception):
    pass


def provider() -> str:
    return os.getenv("LLM_PROVIDER", "bedrock").strip().lower()


def is_configured() -> bool:
    selected = provider()
    if selected == "gateway":
        return gateway.is_configured()
    if selected == "bedrock":
        return bedrock.is_configured()
    return False


def chat(message: str, context: str | None = None) -> dict[str, str]:
    selected = provider()
    try:
        if selected == "gateway":
            return gateway.chat(message, context)
        if selected == "bedrock":
            return bedrock.chat(message, context)
    except (bedrock.BedrockUnavailable, gateway.GatewayUnavailable):
        raise ClaudeUnavailable("Claude is unavailable. Check the selected provider configuration and access.") from None
    raise ClaudeUnavailable("Set LLM_PROVIDER to gateway or bedrock.")
