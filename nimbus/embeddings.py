from functools import lru_cache
from statistics import median
from time import perf_counter
from threading import Lock

import numpy as np
import torch
from transformers import AutoConfig, AutoModel, AutoTokenizer

from nimbus.load_model import MODEL_ID, REVISION, load_model


_loading = Lock()


def get_embedder():
    with _loading:
        return _load_embedder()


@lru_cache(maxsize=1)
def _load_embedder():
    path = load_model()
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    config = AutoConfig.from_pretrained(path, local_files_only=True)
    config.vision_config = None
    config.audio_config = None
    model = AutoModel.from_pretrained(
        path, config=config, local_files_only=True, dtype=torch.float32
    ).eval()
    return tokenizer, model


@torch.inference_mode()
def encode(texts):
    tokenizer, model = get_embedder()
    batches = []
    batch_size = 8
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        inputs = tokenizer(
            batch, padding=True, truncation=True, max_length=8192, return_tensors="pt"
        )
        tokens = model(**inputs).last_hidden_state
        # Усредняем только токены текста, включая префикс задачи.
        mask = inputs["attention_mask"].unsqueeze(-1)
        pooled = (tokens * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1)
        batches.append(torch.nn.functional.normalize(pooled, dim=1).numpy())

    vectors = np.concatenate(batches, axis=0)
    if vectors.shape != (len(texts), 768) or not np.isfinite(vectors).all():
        raise ValueError("Ожидались конечные значения векторов размерности 768")
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-4):
        raise ValueError("Получен ненормированный вектор")
    return vectors


def embed_query(text):
    return encode([f"task: search result | query: {text}"])[0]


def embed_chunks(chunks):
    texts = []
    for chunk in chunks:
        texts.append(f"title: {chunk['title']} | text: {chunk['text']}")
    return encode(texts)


def benchmark():
    start = perf_counter()
    _, model = get_embedder()
    print(f"{MODEL_ID} @ {REVISION}, {model.device}, загрузка {perf_counter() - start:.2f} с")
    query = "Можно ли загрузить файл размером 1200 МиБ?"
    vector = embed_query(query)
    print(f"Размерность {vector.size}, тип {vector.dtype}")
    times = []
    for _ in range(10):
        start = perf_counter()
        embed_query(query)
        times.append((perf_counter() - start) * 1000)
    print(f"Медиана 10 запросов после прогрева: {median(times):.1f} мс")


if __name__ == "__main__":
    benchmark()
