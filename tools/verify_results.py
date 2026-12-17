"""Проверка артефактов эксперимента без модели и Docker. Смысл ответов проверяется отдельно."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from statistics import median


REPORTS = Path("reports")
EDGE_CODE_SHA256 = "951b0a3ca2157393b464d5591da23a7917213c767d75ed58bf1ea024fcafe5bb"
PROMPT_REVISION = "b277f15871c443c912f06dab4a1fa3dbdcd5c1ad"
PROMPT_ARCHIVE = "3fb6bcd53276c46344aa4a0e6619e8ed9074a864"


def read_source(path, revision):
    if revision:
        return subprocess.check_output(["git", "show", f"{revision}:{path}"])
    return Path(path).read_bytes()


def read(path, archive=None):
    return json.loads(read_source(path, archive))


def runtime_hash(revision=None):
    root = Path("nimbus")
    digest = hashlib.sha256()
    if revision:
        tree = subprocess.check_output(["git", "ls-tree", "--name-only", revision, "nimbus/"], text=True)
        paths = [Path(name) for name in tree.splitlines()]
    else:
        paths = list(root.iterdir())
    files = []
    for extension in (".py", ".sql"):
        files.extend(sorted(path for path in paths if path.suffix == extension))
    files.append(root / "settings.yaml")
    # В ранних экспериментах точка входа находилась вне nimbus.
    if revision and root / "main.py" not in paths:
        files.append(Path("infra/api.py"))
    files.append(Path("uv.lock"))
    for file in files:
        digest.update(read_source(file, revision))
    return digest.hexdigest()


def verify_trace(step, expected):
    request = step["request"]
    result = step["result"]
    assert request["request_id"] == result["request_id"]
    assert request["state"] == result["state"]
    assert request["owner"] == expected["user_id"] and request["dialog"] == expected["session"]
    if expected["operation"] != "message":
        assert request["first_text_ms"] is None
        return
    assert step["question"] == expected["text"]
    assert result["state"] == "completed"
    assert (result["first_ms"] is None) == (not result["answer"].strip())
    tools = set()
    filtered = set()
    sources = {}
    for event in request["trace"]:
        if event.get("event") == "filtered":
            filtered.add(event["document_id"])
        if "tool" in event:
            tools.add(event["tool"])
        if event.get("tool") == "search_knowledge":
            for doc in event["result"]:
                assert doc["source_kind"] == "manual"
                sources[doc["document_id"]] = doc["version"]
                if "reranker" in request["config"]:
                    assert bool(request["config"]["reranker"]) == ("rerank_score" in doc)
        if event.get("tool") == "get_ticket" and event.get("http") == 404:
            assert set(event["result"]) == {"error"}
    assert tools.issuperset(expected["required_tools"])
    for document in expected["expected_sources"]:
        assert document in sources
        reference = f'{document} v{sources[document]}'
        assert reference in result["answer"], reference
    return filtered


def verify_case(run, case, config):
    assert run["case"] == case["case_id"]
    steps = run["steps"]
    retrieved = set()
    draft = None
    ticket = None
    fault = (case["fault"] or {}).get("type")
    for step, expected in zip(steps, case["steps"], strict=True):
        op = step["operation"]
        assert op == expected["operation"]
        db = step["db"]
        if op == "restart_application":
            assert step["recreated"] and db["memory"]
        if op in ("message", "confirm_proposal", "repeat_confirmation"):
            assert step["request"]["config"] == config
            filtered = verify_trace(step, expected)
            if op == "message":
                retrieved.update(filtered)
                draft = step["result"].get("proposal")
                assert not db["tickets"]
            else:
                assert len(db["tickets"]) == 1
                row = db["tickets"][0]
                assert row["user_id"] == expected["user_id"] and row["tenant_id"] == "aurora"
                calls = [e for e in step["request"]["trace"] if e.get("tool") == "create_ticket"]
                assert len(calls) == 1 and calls[0]["args"]["proposal_id"] == draft["id"]
                assert row["proposal_id"] == draft["id"] and row["body"] == draft["body"]
                if ticket:
                    assert ticket == row
                ticket = row
                if fault == "lost_write_response_once" and op == "confirm_proposal":
                    assert step["http"] == 502 and step["request"]["trace"][-1]["error"] == "RemoteProtocolError"
                else:
                    assert step["http"] == 200 and step["result"]["ticket_id"] == row["ticket_id"]
        if ticket is None:
            assert not db["tickets"]
    assert retrieved.issuperset(case.get("required_retrieved_documents", []))
    context = None
    if op == "message":
        for event in steps[-1]["request"]["trace"]:
            if event.get("event") == "context":
                context = event
        assert context is not None
    if fault == "stale_vector_memory":
        assert db["memory"][0]["deleted"] and db["memory"][0]["version"] > db["index"][0]["version"]
        assert context["facts"] == []
    if any(s["operation"] == "restart_application" for s in steps):
        assert context["facts"][0]["value"] == case["steps"][0]["value"]
    assert "PRIVATE-" not in json.dumps(run)


def verify_quality(folder, protocol, archive=None):
    revision = PROMPT_REVISION if archive else None
    assert protocol == read("tools/protocol.json", revision)
    cases = {}
    for line in read_source("data/cases_eval.jsonl", revision).splitlines():
        case = json.loads(line)
        cases[case["case_id"]] = case
    assert len(set(protocol["cases"])) == len(protocol["cases"]) == 12
    versions = {}
    for version in ("baseline", "candidate"):
        for name in protocol["cases"]:
            run = read(folder / f"{version}-{name}.json", archive)
            if version not in versions:
                versions[version] = run["steps"][0]["request"]["config"]
            config = versions[version]
            assert config["preset"] == version
            try:
                verify_case(run, cases[name], config)
            except (AssertionError, KeyError) as error:
                raise AssertionError(f"{version} {name}: {error}") from error
    baseline = versions["baseline"]
    candidate = versions["candidate"]
    changed = {key for key in baseline if baseline[key] != candidate[key]}
    if archive:
        assert changed == {"preset", "prompt"}
    else:
        assert changed == {"preset", "reranker"}
        assert baseline["reranker"] is None and candidate["reranker"]
    if folder.resolve() == (REPORTS / "quality").resolve():
        assert baseline["code"] == EDGE_CODE_SHA256
    else:
        assert baseline["code"] == runtime_hash(revision)
    assert baseline["corpus"] == hashlib.sha256(read_source("data/knowledge.jsonl", revision)).hexdigest()
    print("OK 24 попытки, версии, ссылки, действия, память, фильтр, повтор и снимки БД")
    return baseline


def verify_load(folder, baseline, protocol, archive=None):
    result = read(folder / "load.json", archive)
    assert result["config"] == baseline
    assert [level["workers"] for level in result["levels"]] == [1, 4]
    mix = protocol["load"] * 2
    for level in result["levels"]:
        assert level["warmup"]["state"] == "completed"
        rows = level["rows"]
        assert len(rows) == 10 and [row["question"] for row in rows] == mix
        first = [row["first_ms"] for row in rows if row["first_ms"] is not None]
        assert level["median_first_ms"] == (median(first) if first else None)
        assert level["median_total_ms"] == median(row["total_ms"] for row in rows)
        assert level["error_rate"] == sum(row.get("state") != "completed" for row in rows) / len(rows)
        print(level["workers"], level["median_first_ms"], level["median_total_ms"], level["error_rate"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", action="store_true", help="Проверить эксперимент с промптом из истории Git")
    parser.add_argument("--quality", type=Path, default=REPORTS / "quality")
    parser.add_argument("--load", type=Path, default=REPORTS / "performance")
    args = parser.parse_args()
    archive = None
    if args.legacy:
        archive = PROMPT_ARCHIVE
        args.quality = REPORTS / "evidence/quality"
        args.load = REPORTS / "evidence/performance"
    protocol = read(args.quality / "protocol.json", archive)
    assert read(args.load / "protocol.json", archive) == protocol
    baseline = verify_quality(args.quality, protocol, archive)
    verify_load(args.load, baseline, protocol, archive)
