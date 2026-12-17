"""Запускается на хосте. Состояние основного Compose-проекта не используется."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from datetime import datetime, timezone

COMPOSE = ["docker", "compose", "-p", "nimbusdesk-lab", "-f", "compose.yaml", "-f", "compose.lab.yaml"]
UP = ["up", "-d", "--wait", "--wait-timeout", "90", "--pull", "never", "--no-build"]


def compose(*args, capture=False):
    result = subprocess.run([*COMPOSE, *args], text=True, check=True,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.strip()


def sql(statement):
    return compose("exec", "-T", "postgres", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                   "-U", "postgres", "-d", "nimbusdesk_lab", "-c", statement, capture=True)


def reset():
    if sql("SELECT current_database()") != "nimbusdesk_lab":
        raise RuntimeError("Нужна отдельная БД лабораторного стенда")
    sql("""BEGIN;
        TRUNCATE agent.messages, agent.agent_requests, agent.dialogs, agent.proposals,
                 agent.memory_facts, agent.memory_index RESTART IDENTITY;
        DELETE FROM domain.tickets WHERE proposal_id IS NOT NULL;
        COMMIT;""")


def snapshot():
    return json.loads(sql("""SELECT json_build_object(
        'tickets', ARRAY(SELECT row_to_json(t) FROM domain.tickets t WHERE proposal_id IS NOT NULL),
        'messages', (SELECT count(*) FROM agent.messages),
        'memory', ARRAY(SELECT json_build_object('owner',owner,'key',name,'version',version,
                         'deleted', value IS NULL) FROM agent.memory_facts),
        'index', ARRAY(SELECT json_build_object('owner',owner,'key',name,'version',version)
                        FROM agent.memory_index))"""))


def recreate():
    compose(*UP, "--force-recreate", "--no-deps", "agent")


def agent_module(module, *args, capture=False):
    return compose("exec", "-T", "agent", "python", "-m", module, *args, capture=capture)


def tests():
    reset()
    for module in ("check_client", "check_context", "check_file_limits", "check_retrieval",
                   "check_memory_index", "contracts"):
        agent_module("tools." + module)
    before = snapshot()
    assert len(before["tickets"]) == 1 and before["messages"] > 0
    compose("exec", "-T", "domain", "python", "-m", "nimbus.domain")
    recreate()
    assert snapshot() == before
    history = agent_module("nimbus.client", "--user", "alice", "history", "p", capture=True)
    assert len(json.loads(history)) == 3
    print("OK повтор seed, ровно одна запись, история после перезапуска")


def run_case(name):
    reset()
    result = {"case": name, "steps": []}
    proposals = {}
    while True:
        index = len(result["steps"])
        output = agent_module("tools.scenario", name, str(index), json.dumps(proposals), capture=True)
        step = json.loads(output)
        if "proposal" in step.get("result", {}):
            proposals["latest"] = step["result"]["proposal"]["id"]
        if step["operation"] == "capture_proposal":
            proposals[step["save_as"]] = step["proposal_id"]
        if step["operation"] == "restart_application":
            recreate()
            step["recreated"] = True
        step["db"] = snapshot()
        result["steps"].append(step)
        if step["last"]:
            break
    return result


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(path, flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description="Изолированный стенд NimbusDesk")
    parser.add_argument("task", choices=["test", "eval", "dev", "load", "rule", "down"])
    parser.add_argument("--out", type=Path, help="Новый каталог результатов эксперимента")
    parser.add_argument("--cases", nargs="+", help="Только для dev: dev-11 dev-12 или all")
    args = parser.parse_args()
    if args.cases and args.task != "dev":
        parser.error("--cases разрешён только для dev")
    if args.task == "dev":
        with Path("data/cases_dev.jsonl").open(encoding="utf-8") as file:
            available = [json.loads(line)["case_id"] for line in file]
        if args.cases == ["all"]:
            args.cases = available
        elif not args.cases:
            args.cases = ["dev-08", "dev-01", "dev-17", "dev-21"]
        if not set(args.cases).issubset(available) or len(set(args.cases)) != len(args.cases):
            parser.error("Нужны уникальные идентификаторы dev из cases_dev.jsonl")
    if args.task in ("test", "down"):
        if args.out:
            parser.error("--out доступен только для экспериментов")
    else:
        if args.out is None:
            args.out = Path("reports/runs") / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if args.out.exists():
            parser.error(f"Каталог результатов уже существует: {args.out}")
    return args


def main():
    args = parse_args()
    if args.task == "down":
        compose("down")
        return
    if args.task != "test":
        protocol = json.loads(Path(__file__).with_name("protocol.json").read_text(encoding="utf-8"))
    preset = "candidate" if args.task in ("rule", "dev") else "baseline"
    os.environ.update(NIMBUS_CONFIG=preset, NIMBUS_MOCK="1" if args.task == "test" else "0")
    compose(*UP, "postgres")
    compose(*UP, "--force-recreate", "--no-deps", "agent", "domain")
    agent_module("nimbus.retrieval", "--index")
    if args.task == "test":
        tests()
        return
    if args.task in ("eval", "dev", "rule"):
        agent_module("nimbus.reranker")
    folder = args.out
    folder.mkdir(parents=True)
    save(folder / "protocol.json", protocol)
    if args.task in ("rule", "load"):
        reset()
        command = ("tools.rule_change",) if args.task == "rule" else ("tools.scenario", "load")
        raw = agent_module(*command, capture=True)
        save(folder / f"{args.task}.json", json.loads(raw))
        return
    versions = ["baseline", "candidate"] if args.task == "eval" else [preset]
    cases = protocol["cases"] if args.task == "eval" else args.cases
    for version in versions:
        if version != preset:
            os.environ["NIMBUS_CONFIG"] = version
            recreate()
        for case in cases:
            save(folder / f"{version}-{case}.json", run_case(case))


if __name__ == "__main__":
    main()
