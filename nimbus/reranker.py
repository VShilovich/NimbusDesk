"""Оценка релевантности уже отобранных пар на CPU."""
import math
from functools import lru_cache
from threading import Lock

from nimbus import edge_model

_inference = Lock()


@lru_cache(maxsize=1)
def load():
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    if not edge_model.available():
        raise RuntimeError("В образе нет реранкера Edge. Выполните make up или выберите NIMBUS_CONFIG=baseline.")
    path = edge_model.local_path()
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        path, local_files_only=True, use_safetensors=True
    ).eval()
    return tokenizer, model


def score_pairs(query, documents, max_length):
    import torch

    with _inference, torch.inference_mode():
        tokenizer, model = load()
        encoded = tokenizer(
            [query] * len(documents), documents, padding=True, truncation=True,
            max_length=max_length, return_tensors="pt",
        )
        return model(**encoded).logits.squeeze(-1).tolist()


def rank(query, rows, max_length):
    if not rows:
        return []
    documents = []
    for row in rows:
        if row["source_kind"] != "manual" or not row["text"]:
            raise ValueError("Для переранжирования нужны разрешённые фрагменты")
        documents.append(f"{row['title']}\n{row['text']}")
    scores = score_pairs(query, documents, max_length)
    scored = []
    for row, score in zip(rows, scores, strict=True):
        if not math.isfinite(score):
            raise ValueError("Некорректная оценка Edge")
        scored.append(dict(row, rerank_score=score))
    return sorted(scored, key=lambda row: row["rerank_score"], reverse=True)


if __name__ == "__main__":
    from nimbus.config import SETTINGS

    values = score_pairs("Восстановление удалённого файла",
                         ["Откройте корзину удалённых файлов.", "Вход через SSO."],
                         SETTINGS["rerank_max_length"])
    if len(values) != 2 or not all(map(math.isfinite, values)) or values[0] <= values[1]:
        raise RuntimeError(f"Проверка релевантности не прошла: {values}")
    print(edge_model.MODEL_ID, edge_model.REVISION, values)
