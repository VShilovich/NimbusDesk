import os
import time
from uuid import uuid4

from nimbus.client import chat, client
from nimbus.common import LAB, TOKENS, connect


def check_access(a, b):
    assert a.get("/memory", headers={"Authorization": "Bearer bad"}).status_code == 401
    spoof = {"dialog": "x", "text": "hello", "user_id": "boris"}
    assert a.post("/chat", json=spoof).status_code == 422
    assert "Нет доступа" in chat(a, "t", "ticket T101")["answer"]
    assert "in_progress" in chat(b, "t", "ticket T101")["answer"]
    assert "Нет доступа" in chat(a, "t", "ticket T200")["answer"]
    with client("olga") as operator:
        assert "Нет доступа" in chat(operator, "operator", "ticket T101")["answer"]
    chat(a, "sensitive", "token " + TOKENS["alice"])
    assert a.get("/dialogs/sensitive").json()[0]["question"] == "token [redacted]"
    print("OK доступ к своим обращениям, права оператора, защита токенов")


def request_context(api, request_id):
    response = api.get("/requests/" + request_id)
    response.raise_for_status()
    trace = response.json()["trace"]
    assert any(event.get("tool") == "search_knowledge" for event in trace)
    return next(event for event in trace if event.get("event") == "context")


def check_memory(a, b):
    a.put("/memory/os", json={"value": "Linux"}).raise_for_status()
    assert b.get("/memory").json() == []
    other = chat(b, "different", "recall")
    assert request_context(b, other["request_id"])["facts"] == []
    a.put("/memory/os", json={"value": "macOS"}).raise_for_status()
    msg = chat(a, "another", "recall")
    path = "/requests/" + msg["request_id"]
    assert b.get(path).status_code == 404
    assert b.get("/dialogs/another").json() == []
    assert request_context(a, msg["request_id"])["facts"] == [{"name": "os", "value": "macOS"}]
    a.delete("/memory/os", headers={"X-Stale": "true"}).raise_for_status()
    for dialog in ("another", "third"):
        msg = chat(a, dialog, "recall")
        context = request_context(a, msg["request_id"])
        assert context["facts"] == [] and context["history"] == []
    print("OK изоляция, изменение, удаление при отставании индекса и предыдущая история")


def check_confirmation(a, b):
    old = chat(a, "p", "draft one")["proposal"]
    prepared = chat(a, "p", "draft two")
    draft = prepared["proposal"]
    assert draft["body"]["subject"] in prepared["answer"] and "confirm" in prepared["answer"]
    chat(a, "p", "да")
    payload = {"dialog": "p", "key": str(uuid4()), "proposal_id": old["id"]}
    assert a.post("/confirm", json=payload).status_code == 409
    payload["proposal_id"] = draft["id"]
    assert b.post("/confirm", json=payload).status_code == 404
    assert a.post("/confirm", json=dict(payload, body={})).status_code == 422
    assert a.post("/confirm", json=dict(payload, dialog="x")).status_code == 404
    dropped = a.post("/confirm", json=payload, headers={"X-Drop-Once": "true"})
    assert dropped.status_code == 502
    failure = a.get("/requests/" + dropped.json()["request_id"]).json()
    assert failure["trace"][-1]["error"] == "RemoteProtocolError"
    first = a.post("/confirm", json=payload).json()["ticket_id"]
    assert a.post("/confirm", json=payload).json()["ticket_id"] == first
    assert a.post("/confirm", json=dict(payload, key="other")).status_code == 409
    assert "draft two" in chat(a, "check", "ticket " + first)["answer"]
    print("OK подтверждение, изменение, обрыв HTTP после записи, повтор", first)


def check_unstructured_edit(a):
    old = chat(a, "edit", "draft original", key="original")["proposal"]
    edit = chat(a, "edit", "Измени текст обращения", key="edit")
    assert edit["superseded"] == old["id"] and "proposal" not in edit
    payload = {"dialog": "edit", "key": "edited", "proposal_id": old["id"]}
    assert a.post("/confirm", json=payload).status_code == 409
    replayed = chat(a, "edit", "draft original", key="original")
    assert replayed["replayed"] and a.post("/confirm", json=payload).status_code == 409
    draft = chat(a, "edit", "draft latest")["proposal"]
    chat(a, "edit", "Измени текст обращения", key="edit")
    with connect() as db:
        row = db.execute("SELECT state FROM proposals WHERE id=%s", (draft["id"],)).fetchone()
        assert row["state"] == "pending"
    print("OK старое предложение отклонено даже при пропуске инструмента, повтор не отменяет новый вариант")


def check_message_retry(a, b):
    key = str(uuid4())
    first = chat(a, "retry", "draft sample", key=key)
    retry = chat(a, "retry", "draft sample", key=key)
    assert retry["replayed"] and first["request_id"] == retry["request_id"]
    assert first["proposal"] == retry["proposal"] and first["answer"] == retry["answer"]
    assert len(a.get("/dialogs/retry").json()) == 1
    assert chat(b, "retry", "draft sample", key=key)["request_id"] != first["request_id"]
    for dialog, text in [("retry", "changed"), ("other", "draft sample")]:
        result = a.post("/chat", json={"dialog": dialog, "text": text},
                        headers={"Idempotency-Key": key})
        assert result.status_code == 409
    key = str(uuid4())
    failed = chat(a, "retry", "timeout", key=key)
    retry = chat(a, "retry", "timeout", key=key)
    assert retry["state"] == "timeout" and retry["request_id"] == failed["request_id"]
    assert retry["first_ms"] is None and len(a.get("/dialogs/retry").json()) == 1
    print("OK повтор сообщения, исходный черновик, конфликт ключа и повтор после таймаута")


def check_concurrency(a):
    with a.stream("POST", "/chat", json={"dialog": "slow", "text": "slow"}) as stream:
        lines = stream.iter_lines()
        for line in lines:
            if "partial" in line:
                break
        conflict = a.post("/chat", json={"dialog": "slow", "text": "check"})
        assert conflict.status_code == 409, conflict.text
        assert chat(a, "parallel", "check")["state"] == "completed"
    for _ in range(50):
        with connect() as db:
            row = db.execute("SELECT state FROM agent_requests WHERE dialog='slow'").fetchone()
        if row["state"] == "cancelled":
            break
        time.sleep(.1)
    assert row["state"] == "cancelled", row
    assert a.get("/dialogs/slow").json() == []
    for name in ("limit", "timeout"):
        result = chat(a, name, name)
        assert result["state"] == name and result["first_ms"] is None
        assert not a.get("/dialogs/" + name).json()
    for text in ("unknown", "spoof"):
        result = chat(a, text, text)
        assert result["state"] == "rejected", result
        request = a.get("/requests/" + result["request_id"]).json()
        calls = [event["tool"] for event in request["trace"] if "tool" in event]
        assert calls == ["search_knowledge"]
    print("OK конфликт, параллельность, отмена, лимит повторов, таймаут и проверка схем")


def run():
    if not LAB or os.getenv("NIMBUS_MOCK") != "1":
        raise RuntimeError("Нужен изолированный стенд с имитатором модели")
    with client("alice") as a, client("anton") as b:
        check_access(a, b)
        check_memory(a, b)
        check_confirmation(a, b)
        check_message_retry(a, b)
        check_unstructured_edit(a)
        check_concurrency(a)


if __name__ == "__main__":
    run()
