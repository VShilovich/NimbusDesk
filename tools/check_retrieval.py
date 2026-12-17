from contextlib import nullcontext
from unittest.mock import patch

import numpy as np

from nimbus import agent, retrieval
from tools.eval_search import evaluate


def fake_encode(texts):
    vectors = np.zeros((len(texts), 768), dtype=np.float32)
    for i, text in enumerate(texts):
        column = 0 if "МиБ" in text else 1
        vectors[i, column] = 1
    return vectors


def check_shared_embedding(db):
    db.execute("CREATE TEMP TABLE memory_facts (LIKE agent.memory_facts)")
    db.execute("CREATE TEMP TABLE memory_index (LIKE agent.memory_index)")
    db.execute("INSERT INTO memory_facts VALUES ('alice', 'os', 'Linux', 1)")
    db.execute("INSERT INTO memory_index VALUES ('alice', 'os', 1, array_fill(1::real, ARRAY[768]))")

    with (
        patch("nimbus.retrieval.connect", return_value=nullcontext(db)),
        patch("nimbus.memory.history", return_value=[]),
        patch("nimbus.embeddings.encode", wraps=fake_encode) as encode,
    ):
        facts, _, documents, _ = agent.load_context("alice", "demo", "1200 МиБ")
    assert facts == [{"name": "os", "value": "Linux"}]
    assert documents
    assert encode.call_count == 1


def check_index(db, records):
    db.execute("SET LOCAL search_path TO pg_temp, public")
    db.execute("CREATE TEMP TABLE test_session (id integer)")
    assert db.execute("SELECT current_schema AS name").fetchone()["name"].startswith("pg_temp_")

    for _ in range(2):
        retrieval.index_documents(db, records)
        assert db.execute("SELECT count(*) FROM knowledge_documents").fetchone()["count"] == 19
        assert db.execute("SELECT count(*) FROM knowledge_chunks").fetchone()["count"] == 19

    hits = retrieval.search_knowledge(db, "1200 МиБ", 30)
    assert len(hits) == 19
    assert hits[0]["document_id"] == "upload_limits"
    assert hits[0]["version"] == 2
    for hit in hits:
        if hit["source_kind"] == "imported_note":
            assert hit["text"] is None


def check_reranking(db):
    candidate = retrieval.search_knowledge(db, "О чём заметка NOTE-884?", 10)
    assert candidate[0]["document_id"] == "imported_access_note"
    baseline, filtered = retrieval.select_sources("query", candidate, 10, rerank=False)
    assert filtered and len(baseline) + len(filtered) == 10
    scores = list(range(len(baseline)))
    with patch("nimbus.reranker.score_pairs", return_value=scores) as score:
        ranked, blocked = retrieval.select_sources("query", candidate, 3, rerank=True)
        assert score.call_count == 1 and len(score.call_args.args[1]) == len(baseline)
        assert all("NOTE-884" not in text for text in score.call_args.args[1])
    assert blocked == filtered and len(ranked) == 3
    assert ranked[0]["document_id"] == baseline[-1]["document_id"]
    assert ranked[0]["score"] == baseline[-1]["score"]
    assert ranked[0]["rerank_score"] == scores[-1]
    report = evaluate(db, compare=False)
    assert report["manual_sources_expected"] + report["notes_expected"] == 9
    assert report["notes_filtered"] == report["notes_expected"]


def check_version_update(db, records):
    for doc in records:
        if doc["document_id"] == "upload_limits" and doc["status"] == "current":
            doc["version"] += 1
            doc["text"] = "Новый лимит 2048 МиБ. " * 60
            updated = doc
            break
    else:
        raise AssertionError("Не найден действующий документ upload_limits")
    retrieval.index_documents(db, records)
    fragments = []
    for hit in retrieval.search_knowledge(db, "1200 МиБ", 30):
        if hit["document_id"] == "upload_limits":
            assert hit["version"] == 3
            fragments.append(hit["text"])
    assert len(fragments) > 1 and "".join(fragments) == updated["text"]


if __name__ == "__main__":
    records = list(retrieval.read_jsonl(retrieval.CORPUS))
    with retrieval.connect() as db, db.transaction(force_rollback=True):
        with patch("nimbus.embeddings.encode", fake_encode):
            check_index(db, records)
            check_shared_embedding(db)
            check_reranking(db)
            check_version_update(db, records)
    print("OK один эмбеддинг для памяти и поиска, индексация, фильтры, версии и разбиение")
