"""Инструменты чтения и подготовки черновика. Запись недоступна модели."""
import asyncio
from uuid import uuid4

from langchain_core.tools import StructuredTool
from pydantic import TypeAdapter

from nimbus.actions import NoArgs, StatusArgs, TicketArgs, domain_call
from nimbus.common import Draft, Text, schema
from nimbus.config import SETTINGS
from nimbus.file_limits import size_answer


SearchArgs = schema("SearchArgs", query=Text)
SizeArgs = schema("SizeArgs", use_account=bool)
Source = schema("Source", document_id=str, version=int, chunk_id=int, title=str,
                source_kind=str, text=str, score=float, rerank_score=(float | None, None))
Sources = TypeAdapter(list[Source])
Proposal = schema("Proposal", id=str, body=Draft)


def lookup(query):
    from nimbus.retrieval import connect, retrieve

    with connect() as db:
        return retrieve(db, query, SETTINGS["top_k"])


def record_search(query, rows, filtered, trace):
    for reference in filtered:
        trace.append({"event": "filtered", **reference})

    sources = []
    for source in Sources.validate_python(rows):
        sources.append(source.model_dump(exclude_none=True))
    trace.append({"tool": "search_knowledge", "args": {"query": query}, "result": sources})
    return sources


def as_tool(handler, args_schema, *, direct=False):
    return StructuredTool.from_function(
        coroutine=handler, args_schema=args_schema, return_direct=direct,
    )


def make_tools(user, state, trace, *, references, rule=None):
    account_lock = asyncio.Lock()

    async def get_account():
        """Фактический тариф, регион и квота своей организации."""
        async with account_lock:
            if "account" not in state:
                state["account"] = await domain_call(user, "get_account", {}, trace)
            return state["account"]

    async def get_service_status(service_id):
        """Актуальный сбой загрузки upload, входа auth или поиска search."""
        await get_account()
        return await domain_call(user, "get_service_status", {"service_id": service_id}, trace)

    async def get_ticket(ticket_id):
        """Получить статус своего обращения по номеру."""
        return await domain_call(user, "get_ticket", {"ticket_id": ticket_id}, trace)

    async def search_knowledge(query):
        """Найти действующие правила и лимиты NimbusDesk по вопросу."""
        rows, filtered = await asyncio.to_thread(lookup, query)
        sources = record_search(query, rows, filtered, trace)
        for doc in sources:
            references.add((doc["document_id"], doc["version"]))
        return sources

    async def prepare_ticket(**fields):
        """Подготовить или исправить проект обращения. Отправки нет. P1 авария, P2 ошибка, P3 вопрос."""
        draft = Draft.model_validate(fields)
        if draft.priority == "P1":
            actual = await get_service_status(draft.service_id)
            if actual.get("status") != "outage":
                draft.priority = "P2"
        proposal = Proposal(id=str(uuid4()), body=draft).model_dump()
        state["draft"] = proposal
        trace.append({"tool": "prepare_ticket", "result": proposal})
        return proposal

    async def check_file_size(use_account: bool):
        """Проверить размер файла. Для своего тарифа use_account=true, для явно названного тарифа false."""
        if use_account:
            account = await get_account()
            plan = account["plan"]
        else:
            plan = rule["mentioned_plan"]
        answer = size_answer(rule, plan)
        trace.append({"tool": "check_file_size", "args": {"use_account": use_account},
                      "plan": plan, "result": answer})
        state["size_answer"] = answer
        return answer

    tools = [
        as_tool(get_account, NoArgs),
        as_tool(get_service_status, StatusArgs),
        as_tool(get_ticket, TicketArgs),
        as_tool(search_knowledge, SearchArgs),
        as_tool(prepare_ticket, Draft, direct=True),
    ]
    if rule:
        tools.append(as_tool(check_file_size, SizeArgs, direct=True))
    return tools
