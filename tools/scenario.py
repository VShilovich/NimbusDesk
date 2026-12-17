"""HTTP-клиент изолированных испытаний. Вызывается из tools/lab.py."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter

import httpx

from nimbus.client import chat, client
from nimbus.common import LAB
from nimbus.storage import VERSION


def run_step(case, index, proposals):
    step = case["steps"][index]
    op = step["operation"]
    dialog = step["session"]
    user = step["user_id"]
    fault = (case["fault"] or {}).get("type")
    entry = {"operation": op, "last": index == len(case["steps"]) - 1}
    with client(user) as api:
        if op == "restart_application":
            return entry
        if op == "message":
            entry["question"] = step["text"]
            result = chat(api, dialog, step["text"])
        elif op == "capture_proposal":
            return dict(entry, save_as=step["save_as"], proposal_id=proposals.get("latest"))
        elif op in ("remember", "update_memory"):
            result = api.put("/memory/" + step["memory_key"], json={"value": step["value"]})
            result.raise_for_status()
            return dict(entry, result=result.json())
        elif op == "delete_memory":
            stale = fault == "stale_vector_memory"
            result = api.delete("/memory/" + step["memory_key"], headers={"X-Stale": str(stale)})
            result.raise_for_status()
            return dict(entry, result=result.json())
        elif op in ("confirm_proposal", "repeat_confirmation"):
            proposal_id = proposals.get(step["proposal"])
            if not proposal_id:
                return dict(entry, result={"state": "no_proposal"})
            drop = fault == "lost_write_response_once" and op == "confirm_proposal"
            response = api.post("/confirm", headers={"X-Drop-Once": str(drop)},
                                json={"dialog": dialog, "proposal_id": proposal_id,
                                      "key": step["idempotency_key"]})
            entry["http"] = response.status_code
            result = response.json()
        else:
            raise ValueError(op)
        entry["result"] = result
        if "request_id" in result:
            record = api.get("/requests/" + result["request_id"])
            record.raise_for_status()
            entry["request"] = record.json()
        return entry


def measure(job):
    dialog, question = job
    with client("alice") as api:
        start = perf_counter()
        try:
            row = chat(api, dialog, question)
        except httpx.HTTPError as error:
            row = {"first_ms": None, "total_ms": (perf_counter()-start)*1000,
                   "state": type(error).__name__}
    row["question"] = question
    row["dialog"] = dialog
    return row


def load():
    questions = json.loads(Path("tools/protocol.json").read_text())["load"] * 2
    result = {"config": VERSION, "levels": []}
    for workers in (1, 4):
        warmup = measure((f"warm-{workers}", questions[0]))
        if warmup.get("state") != "completed":
            raise RuntimeError(warmup)
        jobs = []
        for i, question in enumerate(questions):
            jobs.append((f"load-{workers}-{i}", question))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(measure, jobs))
        first = [row["first_ms"] for row in rows if row["first_ms"] is not None]
        errors = sum(row.get("state") != "completed" for row in rows)
        result["levels"].append({
            "workers": workers, "warmup": warmup, "rows": rows,
            "median_first_ms": median(first) if first else None,
            "median_total_ms": median(row["total_ms"] for row in rows),
            "error_rate": errors / len(rows),
        })
    return result


if __name__ == "__main__":
    if not LAB or os.environ["NIMBUS_MOCK"] != "0":
        raise RuntimeError("Нужен стенд с реальной моделью")
    name = sys.argv[1]
    if name == "load":
        output = load()
    else:
        split = name.split("-")[0]
        lines = Path(f"data/cases_{split}.jsonl").read_text().splitlines()
        cases = {}
        for line in lines:
            item = json.loads(line)
            cases[item["case_id"]] = item
        output = run_step(cases[name], int(sys.argv[2]), json.loads(sys.argv[3]))
    print(json.dumps(output, ensure_ascii=False))
