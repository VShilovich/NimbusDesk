import asyncio
import json

from langchain.agents import create_agent
from langchain.agents.middleware import wrap_model_call, wrap_tool_call
from langchain_core.messages import AIMessageChunk
from langgraph.errors import GraphRecursionError

from nimbus import memory
from nimbus.config import SETTINGS
from nimbus.file_limits import file_rule
from nimbus.llm import create_chat_model
from nimbus.output import format_draft, split_references
from nimbus.prompt import build_context
from nimbus.tools import make_tools, record_search


def limits(trace):
    calls = {}
    steps = 0

    @wrap_model_call
    async def model_limit(request, handler):
        nonlocal steps
        steps += 1
        if steps > SETTINGS["max_steps"]:
            raise GraphRecursionError("model steps")
        chars = sum(len(str(message.content)) for message in request.messages)
        if chars > SETTINGS["step_chars"]:
            trace.append({"event": "input_limit", "chars": chars})
            raise GraphRecursionError("input budget")
        trace.append({"event": "model", "step": steps, "chars": chars})
        return await handler(request)

    @wrap_tool_call
    async def tool_limit(request, handler):
        call = request.tool_call
        key = (call["name"], json.dumps(call["args"], sort_keys=True))
        calls[key] = calls.get(key, 0) + 1
        if calls[key] > SETTINGS["max_same"] or sum(calls.values()) > SETTINGS["max_calls"]:
            raise GraphRecursionError("tool calls")
        if request.tool is None:
            trace.append({"event": "unknown_tool"})
            raise ValueError("unknown tool")
        request.tool.args_schema.model_validate(call["args"])
        return await handler(request)

    return [model_limit, tool_limit]


def load_context(user, dialog, text):
    from nimbus.embeddings import embed_query
    from nimbus.retrieval import connect, retrieve

    vector = embed_query(text)
    with connect() as db:
        facts, history = memory.context(db, user, dialog, vector)
        rows, filtered = retrieve(db, text, SETTINGS["top_k"], vector=vector)
    return facts, history, rows, filtered


async def model_stream(prompt, messages, tools, trace):
    agent = create_agent(create_chat_model(), tools, system_prompt=prompt, middleware=limits(trace))
    stream = agent.astream(
        {"messages": messages}, stream_mode="messages", version="v1",
        config={"recursion_limit": SETTINGS["max_steps"] * 2 + 2},
    )
    async for chunk, _ in stream:
        if not isinstance(chunk, AIMessageChunk) or chunk.tool_call_chunks:
            continue
        if isinstance(chunk.content, str) and chunk.content:
            yield chunk.content


async def answer(user, dialog, text, trace, state, emit):
    facts, history, rows, filtered = await asyncio.to_thread(load_context, user, dialog, text)
    documents = record_search(text, rows, filtered, trace)
    rule = file_rule(text, documents)
    prompt, messages, event, references = build_context(
        text, facts, history, documents,
        file_check=bool(rule), filtered=bool(filtered), revise_draft="superseded" in state,
    )
    trace.append(event)

    tools = make_tools(user, state, trace, references=references, rule=rule)
    pending = ""
    async for text_part in model_stream(prompt, messages, tools, trace):
        if "draft" in state or "size_answer" in state:
            continue
        piece, pending = split_references(pending + text_part, references)
        if piece:
            await emit(piece)

    if "draft" in state:
        await emit(format_draft(state["draft"]["body"]))
    elif "size_answer" in state:
        await emit(state["size_answer"])
    elif pending:
        piece, _ = split_references(pending, references, final=True)
        if piece:
            await emit(piece)
