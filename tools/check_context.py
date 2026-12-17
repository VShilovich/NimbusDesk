import asyncio
from unittest.mock import AsyncMock, patch

from nimbus import agent
from nimbus.config import SETTINGS
from nimbus.output import split_references
from nimbus.prompt import build_context
from nimbus.tools import make_tools


def check_stream():
    text = "См. [rule v2](https://bad.invalid/) и [rule v1], [hidden v1]. [текст]"
    for width in range(1, len(text) + 1):
        output = ""
        pending = ""
        for i in range(0, len(text), width):
            piece, pending = split_references(pending + text[i:i+width], {("rule", 2)})
            output += piece
        piece, pending = split_references(pending, {("rule", 2)}, final=True)
        assert not pending and output + piece == "См. [rule v2] и , . [текст]"


def check_context():
    previous = [{"question": "first", "answer": "x" * 10000},
                {"question": "last", "answer": "short"}]
    facts = [{"name": "os", "value": "Linux"}]
    documents = [{"document_id": "id", "version": 5, "text": "source"}]
    prompt, messages, info, references = build_context(
        "question", facts, previous, documents, file_check=False, filtered=True,
    )
    assert references == {("id", 5)}
    assert info["chars"] <= SETTINGS["context_chars"]
    assert info["history"] == previous[1:] and info["facts"] == facts
    assert "Linux" not in prompt and "Linux" in messages[-1][1]
    assert "[id v5]" in messages[-1][1] and messages[-1][1].endswith("question")


async def check_source_visibility():
    first = {"document_id": "first", "version": 1, "chunk_id": 0, "title": "Doc",
             "text": "public", "source_kind": "manual", "score": 1.0}
    large = dict(first, document_id="large", text="x" * SETTINGS["context_chars"])
    extra = dict(first, document_id="extra")

    async def stream(prompt, messages, tools, trace):
        assert "[large v1]" not in messages[-1][1]
        yield "[first v1] [large v1] "
        search = next(tool for tool in tools if tool.name == "search_knowledge")
        await search.ainvoke({"query": "more"})
        yield "[extra v1]"

    emit = AsyncMock()
    with (
        patch("nimbus.agent.load_context", return_value=([], [], [first, large], [])),
        patch("nimbus.tools.lookup", return_value=([extra], [])),
        patch("nimbus.agent.model_stream", stream),
    ):
        await agent.answer("alice", "demo", "question", [], {}, emit)
    output = "".join(call.args[0] for call in emit.await_args_list)
    assert "[first v1]" in output and "[extra v1]" in output
    assert "[large v1]" not in output


async def check_account():
    tools = make_tools("alice", {}, [], references=set())
    account = next(tool for tool in tools if tool.name == "get_account")
    assert "create_ticket" not in [tool.name for tool in tools]
    call = AsyncMock(return_value={"plan": "test"})
    with patch("nimbus.tools.domain_call", call):
        results = await asyncio.gather(account.ainvoke({}), account.ainvoke({}), account.ainvoke({}))
        assert all(result["plan"] == "test" for result in results)
        assert call.await_count == 1


if __name__ == "__main__":
    check_stream()
    check_context()
    asyncio.run(check_source_visibility())
    asyncio.run(check_account())
    print("OK ссылки в SSE, бюджет контекста, повторный поиск и один запрос тарифа")
