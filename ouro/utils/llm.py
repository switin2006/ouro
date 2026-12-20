"""
One place to create the model client and the provider-specific request options,
shared by the agent loop and the persona router.
"""
from typing import Any, Dict, Optional

from openai import OpenAI

from ouro.utils.config import Config
from ouro.utils.paths import ENV_FILE

NO_KEY_MESSAGE = (
    "No API key found. Get a free one at https://build.nvidia.com and put this line in "
    f"{ENV_FILE}:  NVIDIA_API_KEY=nvapi-...  (or use OPENROUTER_API_KEY)"
)


def make_client(api_key: Optional[str] = None) -> OpenAI:
    """An OpenAI-compatible client for the configured provider."""
    key = api_key or Config.OPENAI_API_KEY
    if not key:
        raise ValueError(NO_KEY_MESSAGE)
    return OpenAI(base_url=Config.OPENAI_BASE_URL, api_key=key)


def extra_body() -> Dict[str, Any]:
    """
    Provider options sent with every request.

    On OpenRouter, OURO_PROVIDER_ORDER pins which hosts serve the model and
    turns off fallback, so results aren't mixed across different model builds.
    """
    if Config.IS_OPENROUTER and Config.PROVIDER_ORDER:
        return {"provider": {"order": list(Config.PROVIDER_ORDER), "allow_fallbacks": False}}
    return {}
