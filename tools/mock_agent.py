"""Детерминированная замена генерации только в изолированном тестовом процессе."""
import asyncio
from types import SimpleNamespace

from nimbus import agent
from nimbus.config import SETTINGS


async def model_stream(prompt, messages, tools, trace):
    text = messages[-1][1].splitlines()[-1]
    by_name = {}
    for tool in tools:
        by_name[tool.name] = tool
    if text.startswith("draft "):
        await by_name["prepare_ticket"].ainvoke({"subject": text, "description": text,
                                                 "service_id": "search", "priority": "P3"})
    if text.startswith("ticket "):
        result = await by_name["get_ticket"].ainvoke({"ticket_id": text.split()[1]})
        yield str(result)
    if text == "slow":
        yield "partial"
        await asyncio.sleep(10)
    if text in ("limit", "unknown", "spoof"):
        _, guard = agent.limits(trace)
        tool = by_name.get("get_account") if text != "unknown" else None
        call = {"name": tool.name if tool else "raw_sql", "args": {}}
        if text == "spoof":
            call["args"]["tenant_id"] = "borealis"
        request = SimpleNamespace(tool=tool, tool_call=call)

        async def handler(req):
            return await req.tool.ainvoke(req.tool_call["args"])

        for _ in range(SETTINGS["max_same"] + 1):
            await guard.awrap_tool_call(request, handler)
    if text == "timeout":
        async with asyncio.timeout(.01):
            await asyncio.sleep(1)
    yield "OK"
