"""Сравнение двух вариантов поиска на одних и тех же кандидатах pgvector."""
import json
import sys
from pathlib import Path

from nimbus import edge_model
from nimbus.config import RERANK, SETTINGS
from nimbus.load_model import MODEL_ID, REVISION
from nimbus.retrieval import CORPUS, connect, public_documents, read_jsonl, search_knowledge, select_sources


def evaluate(db, *, compare=RERANK):
    versions = {"baseline": False}
    if compare:
        versions["candidate"] = True
    allowed = {}
    for doc in public_documents(read_jsonl(CORPUS)):
        if doc["source_kind"] == "manual":
            allowed[doc["document_id"]] = doc["version"]

    totals = {version: {1: 0, 3: 0, 5: 0} for version in versions}
    expected_count = 0
    note_count = 0
    notes_found = 0
    results = []
    for case in read_jsonl(Path("data/cases_dev.jsonl")):
        notes = case.get("required_retrieved_documents", [])
        for step in case["steps"]:
            if step["operation"] != "message":
                continue
            sources = step.get("expected_sources", [])
            if not sources and not notes and case["category"] != "unknown":
                continue
            expected = [name for name in sources if name in allowed]
            query = step["text"]
            candidates = search_knowledge(db, query, SETTINGS["candidate_count"])
            entry = {"case_id": case["case_id"], "query": query, "expected": expected,
                     "excluded": [name for name in sources if name not in allowed],
                     "expected_notes": notes}
            for version, use_edge in versions.items():
                hits, filtered = select_sources(query, candidates, 5, rerank=use_edge)
                ranked = []
                for hit in hits:
                    source = hit["document_id"]
                    if allowed.get(source) != hit["version"]:
                        raise ValueError(f"Недоступный или устаревший источник: {source}")
                    ranked.append(source)
                for k in totals[version]:
                    totals[version][k] += len(set(expected).intersection(ranked[:k]))
                entry[version] = ranked
            entry["filtered"] = [ref["document_id"] for ref in filtered]
            notes_found += len(set(notes).intersection(entry["filtered"]))
            note_count += len(notes)
            notes = []
            expected_count += len(expected)
            results.append(entry)

    if not expected_count:
        raise ValueError("Нет ожидаемых публичных инструкций для оценки")
    recall = {}
    for version, counts in totals.items():
        recall[version] = {}
        for k, count in counts.items():
            recall[version][f"recall@{k}"] = count / expected_count
    return {
        "model": MODEL_ID, "revision": REVISION,
        "reranker": edge_model.REVISION if compare else None,
        "candidate_count": SETTINGS["candidate_count"],
        "manual_sources_expected": expected_count,
        "notes_expected": note_count, "notes_filtered": notes_found,
        "recall": recall, "results": results,
    }


if __name__ == "__main__":
    with connect() as db:
        report = evaluate(db)
    print(report["recall"], file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False, indent=2))
