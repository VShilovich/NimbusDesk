"""Демонстрация смены действующего правила на копии корпуса в nimbusdesk_lab."""
import json
import os

from nimbus.client import chat, client
from nimbus.common import LAB
from nimbus.retrieval import CORPUS, connect, index_documents, read_jsonl
from tools.check_file_limits import verify_verdict


def ask(api, dialog):
    question = "Разрешён ли файл 1200 МиБ по нашему текущему тарифу?"
    result = chat(api, dialog, question)
    request = api.get("/requests/" + result["request_id"])
    request.raise_for_status()
    return {"question": question, "result": result, "request": request.json()}


def run():
    if not LAB or os.environ["NIMBUS_MOCK"] != "0":
        raise RuntimeError("Только изолированный стенд с реальной моделью")
    records = list(read_jsonl(CORPUS))
    for doc in records:
        if doc["status"] == "current" and doc["document_id"] == "upload_limits":
            doc["version"] += 1
            doc["text"] = doc["text"].replace("Team — 1024 МиБ", "Team — 2048 МиБ")
    with connect() as db, client("alice") as api:
        before = ask(api, "rule-before")
        try:
            index_documents(db, records)
            versions = db.execute("""SELECT version, count(*) FROM knowledge_chunks
                                     WHERE document_id='upload_limits' GROUP BY version""").fetchall()
            assert versions == [{"version": 3, "count": 1}]
            after = ask(api, "rule-after")
        finally:
            index_documents(db, read_jsonl(CORPUS))
    verify_answer(before, 2, 1024, allowed=False)
    verify_answer(after, 3, 2048, allowed=True)
    return {"before": before, "versions_in_test_index": versions, "after": after,
            "note": "corpus в конфигурации обозначает исходный JSONL. В тесте изменена только копия в БД."}


def verify_answer(attempt, version, limit, *, allowed):
    result = attempt["result"]
    answer = result["answer"].lower().replace("*", "")
    assert result["state"] == "completed", result
    assert "team" in answer and str(limit) in answer and "1200" in answer
    assert f"[upload_limits v{version}]" in answer
    accounts = []
    versions = set()
    for event in attempt["request"]["trace"]:
        if event.get("tool") == "get_account":
            accounts.append(event["result"]["plan"])
        if event.get("tool") == "search_knowledge":
            for doc in event["result"]:
                if doc["document_id"] == "upload_limits":
                    versions.add(doc["version"])
    assert accounts == ["Team"] and versions == {version}
    verify_verdict(answer, allowed)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
