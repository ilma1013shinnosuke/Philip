from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .context import build_context_pack, session_status
from .backtest import run_sma_crossover
from .indexer import index
from .logs import summarize_log
from .metrics import metrics_report
from .analysis import affected, build_graph
from .consistency import review_consistency
from .memory import (
    get_memory, get_recipe, list_memories, list_recipes, replay_plan, save_memory,
    save_recipe, search_memories, supersede_memory,
)
from .tasks import TaskCoordinator
from .resources import resource_snapshot
from .plugins import homecore_adapters, homecore_health, stocks_dataset_status
from .reports import findings, git_review, inspect, search, security_scan, storage
from .runner import quality
from .store import add_project, connect, project


def envelope(command: str, data: Any, project_name: str | None = None) -> dict[str, Any]:
    return {"schema_version": "1.0", "ok": True, "command": command, "project": project_name, "data": data}


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="tsumu", description="必要な情報だけを紡ぐローカル開発の相棒")
    root.add_argument("--version", action="version", version=__version__)
    subs = root.add_subparsers(dest="area", required=True)

    project_p = subs.add_parser("project")
    project_sub = project_p.add_subparsers(dest="action", required=True)
    add = project_sub.add_parser("add")
    add.add_argument("path", type=Path)
    add.add_argument("--name", required=True)
    status = project_sub.add_parser("status")
    status.add_argument("--project")

    context_p = subs.add_parser("context")
    context_sub = context_p.add_subparsers(dest="action", required=True)
    for action in ("build", "changed"):
        p = context_sub.add_parser(action)
        p.add_argument("--project")
        if action == "build":
            p.add_argument("--query", default="recent project changes and risks")
            p.add_argument("--limit", type=int, default=20)
            p.add_argument("--max-bytes", type=int, default=12000)
            p.add_argument("--snapshot", type=int)
            p.add_argument("--base-pack-id")
            p.add_argument("--session-id")
            p.add_argument("--adaptive-budget", action="store_true")

    session_p = subs.add_parser("session")
    session_sub = session_p.add_subparsers(dest="action", required=True)
    session_status_p = session_sub.add_parser("status")
    session_status_p.add_argument("session_id")
    session_status_p.add_argument("--project")

    search_p = subs.add_parser("search")
    search_p.add_argument("query")
    search_p.add_argument("--project")
    search_p.add_argument("--limit", type=int, default=20)
    search_p.add_argument("--snapshot", type=int)
    inspect_p = subs.add_parser("inspect")
    inspect_p.add_argument("target")
    inspect_p.add_argument("--project")
    inspect_p.add_argument("--snapshot", type=int)

    test_p = subs.add_parser("test")
    test_p.add_argument("--project")
    test_p.add_argument("--approve-local-generation", action="store_true")
    test_p.add_argument("--approve-isolated-execution", action="store_true")

    security_p = subs.add_parser("security")
    security_sub = security_p.add_subparsers(dest="action", required=True)
    scan = security_sub.add_parser("scan")
    scan.add_argument("--project")
    scan.add_argument("--snapshot", type=int)
    git_p = subs.add_parser("git")
    git_sub = git_p.add_subparsers(dest="action", required=True)
    review = git_sub.add_parser("review")
    review.add_argument("--project")
    storage_p = subs.add_parser("storage")
    storage_sub = storage_p.add_subparsers(dest="action", required=True)
    report = storage_sub.add_parser("report")
    report.add_argument("--project")
    report.add_argument("--snapshot", type=int)
    metrics_p = subs.add_parser("metrics")
    metrics_sub = metrics_p.add_subparsers(dest="action", required=True)
    metrics_report_p = metrics_sub.add_parser("report")
    metrics_report_p.add_argument("--project")
    metrics_report_p.add_argument("--limit", type=int, default=100)
    resources_p = subs.add_parser("resources")
    resources_sub = resources_p.add_subparsers(dest="action", required=True)
    resources_sub.add_parser("status")
    analysis_p = subs.add_parser("analysis")
    analysis_sub = analysis_p.add_subparsers(dest="action", required=True)
    graph = analysis_sub.add_parser("graph")
    graph.add_argument("--project")
    graph.add_argument("--snapshot", type=int)
    impact = analysis_sub.add_parser("affected")
    impact.add_argument("paths", nargs="+")
    impact.add_argument("--project")
    impact.add_argument("--snapshot", type=int, required=True)
    consistency = analysis_sub.add_parser("consistency")
    consistency.add_argument("--project")
    consistency.add_argument("--snapshot", type=int)
    logs_p = subs.add_parser("logs")
    logs_sub = logs_p.add_subparsers(dest="action", required=True)
    summarize = logs_sub.add_parser("summarize")
    summarize.add_argument("path")
    summarize.add_argument("--project")
    summarize.add_argument("--max-bytes", type=int, default=2_000_000)
    summarize.add_argument("--max-lines", type=int, default=20_000)

    home_p = subs.add_parser("homecore")
    home_sub = home_p.add_subparsers(dest="action", required=True)
    for action in ("adapters", "health"):
        p = home_sub.add_parser(action)
        p.add_argument("--project")
        p.add_argument("--snapshot", type=int)
    stocks_p = subs.add_parser("stocks")
    stocks_sub = stocks_p.add_subparsers(dest="action", required=True)
    dataset = stocks_sub.add_parser("dataset")
    dataset_sub = dataset.add_subparsers(dest="dataset_action", required=True)
    ds_status = dataset_sub.add_parser("status")
    ds_status.add_argument("--project")
    ds_status.add_argument("--snapshot", type=int)
    backtest = stocks_sub.add_parser("backtest")
    backtest.add_argument("strategy")
    backtest.add_argument("--project")
    backtest.add_argument("--dataset", required=True)
    backtest.add_argument("--short-window", type=int, default=20)
    backtest.add_argument("--long-window", type=int, default=50)
    backtest.add_argument("--initial-cash", type=float, default=100_000)
    backtest.add_argument("--fee-rate", type=float, default=0.001)
    backtest.add_argument("--slippage-rate", type=float, default=0.0005)
    backtest.add_argument("--tax-rate", type=float, default=0.0)

    memory_p = subs.add_parser("memory")
    memory_sub = memory_p.add_subparsers(dest="action", required=True)
    memory_list = memory_sub.add_parser("list")
    memory_list.add_argument("--project")
    memory_list.add_argument("--kind")
    memory_list.add_argument("--include-stale", action="store_true")
    memory_search = memory_sub.add_parser("search")
    memory_search.add_argument("query")
    memory_search.add_argument("--project")
    memory_search.add_argument("--include-stale", action="store_true")
    memory_get = memory_sub.add_parser("get")
    memory_get.add_argument("memory_id")
    memory_get.add_argument("--project")
    memory_save = memory_sub.add_parser("save")
    memory_save.add_argument("kind")
    memory_save.add_argument("title")
    memory_save.add_argument("body")
    memory_save.add_argument("--project")
    memory_save.add_argument("--scope", default="")
    memory_save.add_argument("--snapshot", type=int)
    memory_save.add_argument("--confidence", type=float, default=1.0)
    memory_save.add_argument("--expires-at")
    memory_save.add_argument("--evidence-json", default="[]")
    memory_supersede = memory_sub.add_parser("supersede")
    memory_supersede.add_argument("memory_id")
    memory_supersede.add_argument("superseded_by")
    memory_supersede.add_argument("--project")

    recipe_p = subs.add_parser("recipe")
    recipe_sub = recipe_p.add_subparsers(dest="action", required=True)
    recipe_list = recipe_sub.add_parser("list")
    recipe_list.add_argument("--project")
    recipe_get = recipe_sub.add_parser("get")
    recipe_get.add_argument("recipe_id")
    recipe_get.add_argument("--project")
    recipe_save = recipe_sub.add_parser("save")
    recipe_save.add_argument("name")
    recipe_save.add_argument("--steps-json", required=True)
    recipe_save.add_argument("--project")
    recipe_plan = recipe_sub.add_parser("plan")
    recipe_plan.add_argument("recipe_id")
    recipe_plan.add_argument("--project")

    task_p = subs.add_parser("task")
    task_sub = task_p.add_subparsers(dest="action", required=True)
    task_submit = task_sub.add_parser("submit")
    task_submit.add_argument("--project", required=True)
    task_submit.add_argument("--priority", type=int, default=0)
    task_submit.add_argument("--depends-on", action="append", default=[])
    task_submit.add_argument("--cache-key")
    task_submit.add_argument("--timeout", type=float, default=300)
    task_submit.add_argument("argv", nargs=argparse.REMAINDER)
    task_list = task_sub.add_parser("list")
    task_list.add_argument("--state")
    task_list.add_argument("--limit", type=int, default=100)
    for task_action in ("status", "result", "cancel", "resume"):
        task_command = task_sub.add_parser(task_action)
        task_command.add_argument("task_id")
    task_wait = task_sub.add_parser("wait")
    task_wait.add_argument("task_id")
    task_wait.add_argument("--timeout", type=float, default=30)
    return root


def execute(args: argparse.Namespace) -> dict[str, Any]:
    command = " ".join(str(x) for x in (args.area, getattr(args, "action", None), getattr(args, "dataset_action", None)) if x)
    if args.area == "project" and args.action == "add":
        return envelope(command, add_project(args.name, args.path), args.name)
    if args.area == "task":
        coordinator = TaskCoordinator(recover_interrupted=False)
        try:
            if args.action == "submit":
                if not args.argv:
                    raise ValueError("task submit requires a command after --")
                argv = args.argv[1:] if args.argv[0] == "--" else args.argv
                task = coordinator.submit(
                    argv, args.project, args.priority,
                    dependencies=args.depends_on, cache_key=args.cache_key,
                )
                return envelope(
                    command,
                    coordinator.wait(task["id"], timeout=args.timeout),
                    args.project,
                )
            if args.action == "list":
                return envelope(command, coordinator.list(args.state, args.limit))
            if args.action == "status":
                return envelope(command, coordinator.status(args.task_id))
            if args.action == "result":
                return envelope(command, coordinator.result(args.task_id))
            if args.action == "cancel":
                return envelope(command, coordinator.cancel(args.task_id))
            if args.action == "resume":
                return envelope(command, coordinator.resume(args.task_id))
            if args.action == "wait":
                return envelope(command, coordinator.wait(args.task_id, args.timeout))
        finally:
            coordinator.close()
    if args.area == "resources":
        return envelope(command, resource_snapshot())
    row = project(getattr(args, "project", None))
    name, root = row["name"], Path(row["root"])
    if args.area == "project":
        result = index(name, root)
        return envelope(command, {"root": str(root), "mode": "read-only", **result}, name)
    if args.area == "session":
        return envelope(command, session_status(name, args.session_id), name)
    if args.area == "context":
        if args.action == "build":
            selected = args.snapshot
            if selected is None:
                selected = index(name, root)["snapshot"]
            return envelope(
                command,
                build_context_pack(
                    name, args.query, snapshot_id=selected, max_bytes=args.max_bytes,
                    limit=args.limit, base_pack_id=args.base_pack_id,
                    session_id=args.session_id, adaptive_budget=args.adaptive_budget,
                ),
                name,
            )
        return envelope(command, index(name, root), name)
    if args.area == "search":
        selected = args.snapshot
        if selected is None:
            selected = index(name, root)["snapshot"]
        return envelope(
            command,
            {"query": args.query, "snapshot": selected,
             "matches": search(name, args.query, args.limit, selected)},
            name,
        )
    if args.area == "inspect":
        selected = args.snapshot
        if selected is None:
            selected = index(name, root)["snapshot"]
        return envelope(command, inspect(name, args.target, selected), name)
    if args.area == "test":
        return envelope(command, quality(root, args.approve_isolated_execution), name)
    if args.area == "security":
        selected = args.snapshot if args.snapshot is not None else index(name, root)["snapshot"]
        return envelope(command, security_scan(name, snapshot_id=selected), name)
    if args.area == "git":
        return envelope(command, git_review(root), name)
    if args.area == "storage":
        selected = args.snapshot if args.snapshot is not None else index(name, root)["snapshot"]
        return envelope(command, storage(name, selected), name)
    if args.area == "metrics":
        return envelope(command, metrics_report(name, args.limit), name)
    if args.area == "analysis":
        if args.action == "graph":
            data = build_graph(name, args.snapshot)
        elif args.action == "affected":
            data = affected(name, args.paths, args.snapshot)
        else:
            data = review_consistency(name, args.snapshot)
        return envelope(command, data, name)
    if args.area == "logs":
        return envelope(
            command,
            summarize_log(
                name, args.path, max_bytes=args.max_bytes, max_lines=args.max_lines
            ),
            name,
        )
    if args.area == "memory":
        if args.action == "list":
            data = list_memories(
                name, kind=args.kind, include_stale=args.include_stale
            )
        elif args.action == "search":
            data = search_memories(
                name, args.query, include_stale=args.include_stale
            )
        elif args.action == "get":
            data = get_memory(name, args.memory_id)
        elif args.action == "save":
            try:
                evidence = json.loads(args.evidence_json)
            except json.JSONDecodeError as exc:
                raise ValueError("--evidence-json must be valid JSON") from exc
            data = save_memory(
                name, args.kind, args.title, args.body, scope=args.scope,
                snapshot_id=args.snapshot, confidence=args.confidence,
                expires_at=args.expires_at, evidence=evidence,
            )
        else:
            data = supersede_memory(name, args.memory_id, args.superseded_by)
        return envelope(command, data, name)
    if args.area == "recipe":
        if args.action == "list":
            data = list_recipes(name)
        elif args.action == "get":
            data = get_recipe(name, args.recipe_id)
        elif args.action == "plan":
            data = replay_plan(name, args.recipe_id)
        else:
            try:
                steps = json.loads(args.steps_json)
            except json.JSONDecodeError as exc:
                raise ValueError("--steps-json must be valid JSON") from exc
            data = save_recipe(name, args.name, steps)
        return envelope(command, data, name)
    if args.area == "homecore":
        selected = args.snapshot if args.snapshot is not None else index(name, root)["snapshot"]
        data = (
            homecore_adapters(name, selected)
            if args.action == "adapters"
            else homecore_health(name, selected)
        )
        return envelope(command, data, name)
    if args.area == "stocks" and args.action == "dataset":
        selected = args.snapshot if args.snapshot is not None else index(name, root)["snapshot"]
        return envelope(command, stocks_dataset_status(name, selected), name)
    if args.area == "stocks" and args.action == "backtest":
        if args.strategy != "sma_crossover":
            raise ValueError("supported offline strategy: sma_crossover")
        return envelope(
            command,
            run_sma_crossover(
                name, args.dataset, short_window=args.short_window,
                long_window=args.long_window, initial_cash=args.initial_cash,
                fee_rate=args.fee_rate, slippage_rate=args.slippage_rate,
                tax_rate=args.tax_rate,
            ),
            name,
        )
    raise ValueError("unsupported command")


def _human(payload: dict[str, Any]) -> str:
    data = payload.get("data", {})
    return f"{payload['command']} [{payload.get('project') or '-'}]\n{json.dumps(data, ensure_ascii=False, indent=2)}"


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in raw
    raw = [arg for arg in raw if arg != "--json"]
    try:
        payload = execute(parser().parse_args(raw))
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if json_mode else _human(payload))
        return 0
    except (ValueError, OSError) as exc:
        payload = {"schema_version": "1.0", "ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}}
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if json_mode else f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
