import asyncio
import json
from time import perf_counter
from typing import Annotated
from uuid import UUID

import httpx
import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from langgraph.errors import GraphRecursionError
from pydantic import Field

from nimbus import agent, memory, storage
from nimbus.actions import confirm
from nimbus.common import LAB, Short, Text, current_user, schema
from nimbus.config import SETTINGS

router = APIRouter()
Label = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Chat = schema("Chat", dialog=Label, text=Text)
Confirmation = schema("Confirmation", dialog=Label, proposal_id=UUID, key=Short)
Fact = schema("Fact", value=Text)


def packet(event, **data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/requests/{request_id}")
def status(request_id: UUID, user=Depends(current_user)):
    row = storage.get_request(user, request_id)
    if not row:
        raise HTTPException(404, "Запрос не найден")
    return row


@router.get("/dialogs/{dialog}")
def messages(dialog: Label, user=Depends(current_user)):
    return memory.dialog_messages(user, dialog)


@router.get("/memory")
def list_memory(user=Depends(current_user)):
    return memory.list_facts(user)


@router.put("/memory/{key}")
def remember(key: Label, fact: Fact, user=Depends(current_user)):
    return memory.remember(user, key, storage.redact(fact.value))


@router.delete("/memory/{key}")
def forget(key: Label, user=Depends(current_user), x_stale: bool = Header(False)):
    memory.forget(user, key, LAB and x_stale)
    return {"deleted": key}


def elapsed_ms(start):
    return (perf_counter() - start) * 1000


def failure(exc):
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, GraphRecursionError):
        return "limit"
    if isinstance(exc, (ValueError, HTTPException)):
        return "rejected"
    return "dependency_error"


@router.post("/confirm")
async def confirm_proposal(data: Confirmation, response: Response, user=Depends(current_user),
                           x_drop_once: bool = Header(False)):
    start = perf_counter()
    db, rid, _ = storage.start_request(user, data.dialog)
    trace = [{"event": "confirmation"}]
    state = "cancelled"
    result = {"request_id": rid}
    try:
        async with asyncio.timeout(SETTINGS["timeout"]):
            result["ticket_id"] = await confirm(db, user, data.dialog, data.proposal_id,
                                                data.key, trace, x_drop_once)
        state = "completed"
    except HTTPException as exc:
        response.status_code = exc.status_code
        result["detail"] = exc.detail
        state = "rejected"
    except psycopg.errors.UniqueViolation:
        state = "rejected"
        response.status_code = 409
        result["detail"] = "Ключ уже использован для другого предложения"
    except Exception as exc:
        state = failure(exc)
        response.status_code = 502
        result["detail"] = "Итог записи неизвестен. Повторите подтверждение с тем же ключом."
        trace.append({"error": type(exc).__name__})
    finally:
        with db:
            storage.finish(db, rid, state, trace, elapsed_ms(start))
    return {**result, "state": state}


def replay(rid, saved):
    yield packet("start", request_id=rid, replayed=True)
    if saved["state"] == "completed":
        yield packet("text", text=saved["answer"])
        for event in reversed(saved["trace"]):
            if event.get("tool") == "prepare_ticket":
                yield packet("proposal", **event["result"])
                break
    yield packet("finish", request_id=rid, state=saved["state"])


def stream_response(events):
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat")
async def chat(data: Chat, request: Request, user=Depends(current_user),
               idempotency_key: Short | None = Header(None)):
    start = perf_counter()
    db, rid, saved = storage.start_request(user, data.dialog, key=idempotency_key, text=data.text)
    if saved:
        return stream_response(replay(rid, saved))

    data.text = storage.redact(data.text)
    return stream_response(stream_chat(request, user, data, db, rid, start))


async def generate(db, user, data, trace, state, queue):
    try:
        async with asyncio.timeout(SETTINGS["timeout"]):
            retired = storage.retire_pending(db, user, data.dialog, data.text)
            if retired:
                state["superseded"] = str(retired["id"])
                trace.append({"event": "superseded", "proposal": state["superseded"]})
            await agent.answer(user, data.dialog, data.text, trace, state, queue.put)
    finally:
        queue.put_nowait(None)


async def stream_chat(request, user, data, db, rid, start):
    trace = [{"event": "chat"}]
    state = {}
    parts = []
    first = None
    outcome = "cancelled"
    queue = asyncio.Queue()
    task = asyncio.create_task(generate(db, user, data, trace, state, queue))

    with db:
        try:
            yield packet("start", request_id=rid)
            while True:
                if await request.is_disconnected():
                    return
                try:
                    fragment = await asyncio.wait_for(queue.get(), 0.2)
                except TimeoutError:
                    continue
                if fragment is None:
                    break
                if first is None and fragment.strip():
                    first = elapsed_ms(start)
                parts.append(fragment)
                yield packet("text", text=fragment)

            await task
            draft = state.get("draft")
            if first is None and not draft:
                raise ValueError("empty response")
            if await request.is_disconnected():
                return

            with db.transaction():
                storage.save_answer(db, user, data.dialog, rid, data.text, "".join(parts), draft)
                storage.finish(db, rid, "completed", trace, elapsed_ms(start), first)
            outcome = "completed"
            if draft:
                yield packet("proposal", **draft)
        except Exception as exc:
            outcome = failure(exc)
            trace.append({"error": type(exc).__name__})
        finally:
            task.cancel()
            if outcome != "completed":
                storage.finish(db, rid, outcome, trace, elapsed_ms(start), first)
            await asyncio.gather(task, return_exceptions=True)

    details = {"superseded": state["superseded"]} if "superseded" in state else {}
    yield packet("finish", request_id=rid, state=outcome, **details)
