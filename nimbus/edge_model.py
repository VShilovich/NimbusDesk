"""При сборке скачиваем только файлы, необходимые для PyTorch."""
from pathlib import Path

from huggingface_hub import snapshot_download
from huggingface_hub.constants import HF_HUB_CACHE

MODEL_ID = "sshalimov04/ru-reranker-edge-150m"
REVISION = "aa7d003322b1372533e754d6e24ee85daafffa4f"
FILES = ["config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json"]


def local_path():
    root = Path(HF_HUB_CACHE) / ("models--" + MODEL_ID.replace("/", "--"))
    return root / "snapshots" / REVISION


def available():
    return all((local_path() / name).is_file() for name in FILES)


if __name__ == "__main__":
    snapshot_download(repo_id=MODEL_ID, revision=REVISION, allow_patterns=FILES)
    if not available():
        raise RuntimeError(f"Не хватает файлов {MODEL_ID} в {local_path()}")
    print(f"{MODEL_ID} @ {REVISION} загружена в {local_path()}")
