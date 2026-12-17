import os
from functools import lru_cache

from langchain_openai import ChatOpenAI


@lru_cache(maxsize=1)
def create_chat_model() -> ChatOpenAI:
    """Создать клиент Chat Completions для локального или внешнего сервера."""
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        if not os.getenv(name, "").strip():
            raise ValueError(f"Не задана переменная {name}")

    from nimbus.config import SETTINGS

    return ChatOpenAI(
        temperature=SETTINGS["temperature"],
        max_tokens=SETTINGS["max_output"],
        base_url=os.environ["LLM_BASE_URL"],
        model=os.environ["LLM_MODEL"],
        api_key=os.environ["LLM_API_KEY"],
        timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
        max_retries=0,
        streaming=True,
        use_responses_api=False,
    )
