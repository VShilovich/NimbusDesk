"""Диагностика локального стенда без запуска генерации."""
import os
from urllib.parse import urlparse

import httpx

from nimbus import edge_model
from nimbus.common import connect
from nimbus.config import PRESET, RERANK


def check_services():
    for service in ("agent", "domain"):
        response = httpx.get(f"http://{service}:8000/health", timeout=6, trust_env=False)
        response.raise_for_status()
        print(service, response.status_code, response.text)


def check_search():
    with connect() as db:
        ready = db.execute("SELECT to_regclass('knowledge_documents') AS docs").fetchone()["docs"]
        count = db.execute("SELECT count(*) AS n FROM knowledge_documents").fetchone()["n"] if ready else 0
    print("Документы:", count if count else "индекс пуст, нужен make seed")
    installed = edge_model.available()
    print("Режим:", PRESET, "· Реранкер Edge:", "установлен" if installed else "отсутствует")
    if RERANK and not installed:
        raise SystemExit("Для candidate нужен образ с реранкером Edge. Выполните make up.")


def check_llm():
    url = os.environ["LLM_BASE_URL"].rstrip("/")
    if urlparse(url).hostname not in ("host.docker.internal", "localhost", "127.0.0.1"):
        print("Проверка внешней модели пропущена. Выполните ./desk chat для запроса.")
        return
    try:
        response = httpx.get(url + "/models", timeout=5, trust_env=False)
        response.raise_for_status()
        ids = [row["id"] for row in response.json()["data"]]
        model = os.environ["LLM_MODEL"]
        print("Локальная LLM:", model if model in ids else f"проверьте alias {model}, доступны {ids}")
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        print(f"Локальный /models недоступен ({type(exc).__name__}). Проверьте llama-server.")


if __name__ == "__main__":
    check_services()
    check_search()
    check_llm()
