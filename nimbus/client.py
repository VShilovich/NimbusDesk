import argparse
import json
import os
from time import perf_counter

import httpx

from nimbus.common import TOKENS


def client(user):
    return httpx.Client(base_url=os.getenv("AGENT_URL", "http://127.0.0.1:8000"),
                        headers={"Authorization": "Bearer " + TOKENS[user]},
                        trust_env=False, timeout=120)


def read_events(response):
    event = None
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line.removeprefix("event: ")
        elif line.startswith("data: "):
            yield event, json.loads(line.removeprefix("data: "))


def chat(api, dialog, text, display=False, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    start = perf_counter()
    first = None
    answer = []
    result = {"state": "interrupted"}
    try:
        with api.stream("POST", "/chat", headers=headers, json={"dialog": dialog, "text": text}) as response:
            if response.is_error:
                response.read()
                response.raise_for_status()
            for event, data in read_events(response):
                if event == "text":
                    if first is None and data["text"].strip():
                        first = (perf_counter() - start) * 1000
                    answer.append(data["text"])
                    if display:
                        print(data["text"], end="", flush=True)
                elif event == "proposal":
                    result["proposal"] = data
                elif event in ("start", "finish"):
                    result.update(data)
    except httpx.RequestError as exc:
        result["error"] = type(exc).__name__
        if isinstance(exc, httpx.TimeoutException):
            result["state"] = "timeout"
    if display:
        print()
    result.update(answer="".join(answer), first_ms=first, total_ms=(perf_counter() - start) * 1000)
    return result


def command(api, args):
    if args.action == "chat":
        result = chat(api, args.dialog, args.text, display=True, key=args.key)
        result.pop("answer")
        return result
    if args.action == "confirm":
        data = {"dialog": args.dialog, "proposal_id": args.proposal_id,
                "key": args.key or args.proposal_id}
        response = api.post("/confirm", json=data)
    elif args.action == "remember":
        response = api.put("/memory/" + args.key, json={"value": args.value})
    elif args.action == "forget":
        response = api.delete("/memory/" + args.key)
    elif args.action == "memory":
        response = api.get("/memory")
    elif args.action == "history":
        response = api.get("/dialogs/" + args.dialog)
    else:
        response = api.get("/requests/" + args.request_id)
    response.raise_for_status()
    return response.json()


def parse_args():
    parser = argparse.ArgumentParser(prog="./desk", description="NimbusDesk CLI")
    parser.add_argument("--user", choices=list(TOKENS), default="alice")
    commands = parser.add_subparsers(dest="action", required=True)
    actions = {
        "chat": ("Задать вопрос", ["dialog", "text"]),
        "confirm": ("Отправить проверенный черновик обращения", ["dialog", "proposal_id"]),
        "remember": ("Сохранить или обновить факт", ["key", "value"]),
        "forget": ("Удалить факт", ["key"]),
        "memory": ("Показать сохранённые факты", []),
        "history": ("Показать историю диалога", ["dialog"]),
        "trace": ("Показать трассу запроса", ["request_id"]),
    }
    for name, (description, fields) in actions.items():
        sub = commands.add_parser(name, help=description)
        for field in fields:
            sub.add_argument(field)
        if name in ("chat", "confirm"):
            sub.add_argument("--key", help="Ключ идемпотентности для повтора запроса")
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        with client(args.user) as api:
            result = command(api, args)
    except httpx.HTTPStatusError as exc:
        response = exc.response
        raise SystemExit(f"HTTP {response.status_code} {response.text}") from None
    except httpx.RequestError as exc:
        raise SystemExit(f"Сервис недоступен ({type(exc).__name__})") from None
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.action == "chat" and result["state"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
