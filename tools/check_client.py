"""Как CLI учитывает прерванные ответы и служебные события."""
import httpx

from nimbus.client import chat


def stream(request):
    text = request.read().decode()
    if "timeout" in text:
        raise httpx.ReadTimeout("test")
    if "conflict" in text:
        return httpx.Response(409, json={"detail": "busy"})
    data = 'event: start\ndata: {"request_id":"r"}\n\nevent: text\ndata: {"text":" "}\n\n'
    if "partial" in text:
        data += 'event: text\ndata: {"text":"part"}\n\n'
    else:
        data += 'event: finish\ndata: {"state":"limit"}\n\n'
    return httpx.Response(200, text=data)


def check():
    with httpx.Client(transport=httpx.MockTransport(stream), base_url="http://agent") as api:
        result = chat(api, "s", "partial")
        assert result["state"] == "interrupted" and result["request_id"] == "r"
        assert result["first_ms"] is not None and result["answer"] == " part"
        result = chat(api, "s", "no text")
        assert result["state"] == "limit" and result["first_ms"] is None
        assert chat(api, "s", "timeout")["state"] == "timeout"
        try:
            chat(api, "s", "conflict")
        except httpx.HTTPStatusError as exc:
            assert exc.response.status_code == 409 and exc.response.json()["detail"] == "busy"
        else:
            raise AssertionError("Ожидался конфликт")
    print("OK CLI, прерванный поток, таймаут, конфликт и отсутствие текста")


if __name__ == "__main__":
    check()
