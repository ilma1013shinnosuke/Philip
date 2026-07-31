from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .context import build_context_pack, session_status
from .backtest import run_sma_crossover
from .indexer import index
from .logs import summarize_log
from .metrics import experiment_report, metrics_report, record_experiment
from .macos_storage import install_schedule as install_storage_schedule
from .macos_storage import schedule_status as storage_schedule_status
from .savings import (
    acknowledge_notification, configure_cycle, cycle_status,
    finish_measurement, install_notification_schedule,
    notification_check, record_investment, savings_report,
)
from .advisory import action_plan, route_recommend
from .evidence import (
    build_proof_bundle, compile_facts, expand_evidence, get_evidence,
    get_proof_bundle, local_answer, proof_delta, proof_handoff, task_capsule,
)
from .delta import structural_delta, verification_delta
from .delivery import (
    acknowledge_delivery, delivery_status, prepare_task,
)
from .identity import product_identity
from .analysis import affected, build_graph
from .consistency import review_consistency
from .memory import (
    get_memory, get_recipe, list_memories, list_recipes, replay_plan, save_memory,
    save_recipe, search_memories, supersede_memory,
)
from .tasks import TaskCoordinator
from .task_contract import build_task_contract
from .reuse_store import lookup as reuse_lookup, report as reuse_report
from .handoff import build_handoff
from .portfolio import summarize_projects
from .development_control import finalize_control, prepare_control
from .resources import resource_snapshot
from .plugins import homecore_adapters, homecore_health, stocks_dataset_status
from .reports import findings, git_review, inspect, search, security_scan, storage
from .storage_maintenance import (
    inventory as storage_inventory,
    maintenance_plan,
    run_maintenance,
)
from .runner import quality
from .store import add_project, connect, project, record_run


def envelope(command: str, data: Any, project_name: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": "1.1",
        "schema_compatibility": ["1.0"],
        "ok": True,
        "command": command,
        "project": project_name,
        "product": product_identity(),
        "data": data,
    }


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="philip",
        description="必要な根拠だけを整えるローカル開発執事（旧Tsumu）",
    )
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
    search_p.add_argument("--session-id")
    inspect_p = subs.add_parser("inspect")
    inspect_p.add_argument("target")
    inspect_p.add_argument("--project")
    inspect_p.add_argument("--snapshot", type=int)
    inspect_p.add_argument("--session-id")

    test_p = subs.add_parser("test")
    test_p.add_argument("--project")
    test_p.add_argument("--task", default="")
    test_p.add_argument(
        "--criterion", dest="criteria", action="append", default=[]
    )
    test_p.add_argument("--plan-only", action="store_true")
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
    inventory_p = storage_sub.add_parser("inventory")
    inventory_p.add_argument("--max-delete", type=int, default=1000)
    maintain_p = storage_sub.add_parser("maintain")
    mode = maintain_p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--scheduled", action="store_true")
    maintain_p.add_argument("--max-delete", type=int, default=1000)
    schedule_p = storage_sub.add_parser("schedule")
    schedule_sub = schedule_p.add_subparsers(
        dest="schedule_action", required=True
    )
    schedule_sub.add_parser("status")
    schedule_install = schedule_sub.add_parser("install")
    schedule_install.add_argument("--interval-hours", type=int, default=24)
    metrics_p = subs.add_parser("metrics")
    metrics_sub = metrics_p.add_subparsers(dest="action", required=True)
    metrics_report_p = metrics_sub.add_parser("report")
    metrics_report_p.add_argument("--project")
    metrics_report_p.add_argument("--limit", type=int, default=100)
    savings_p = subs.add_parser("savings")
    savings_sub = savings_p.add_subparsers(dest="action", required=True)
    savings_report_p = savings_sub.add_parser("report")
    savings_report_p.add_argument("--project")
    savings_report_p.add_argument("--since")
    savings_report_p.add_argument("--until")
    savings_report_p.add_argument("--recent-days", type=int, default=30)
    savings_report_p.add_argument("--task-class")
    savings_report_p.add_argument("--receiver")
    savings_report_p.add_argument("--route")
    savings_report_p.add_argument("--summary", action="store_true")
    savings_report_p.add_argument("--all-projects", action="store_true")
    savings_finish_p = savings_sub.add_parser("finish")
    savings_finish_p.add_argument("measurement_id")
    savings_finish_p.add_argument("--project")
    savings_finish_p.add_argument("--data-json", default="{}")
    savings_investment_p = savings_sub.add_parser("investment")
    savings_investment_p.add_argument("--project")
    savings_investment_p.add_argument("--data-json", required=True)
    savings_cycle_p = savings_sub.add_parser("cycle")
    savings_cycle_sub = savings_cycle_p.add_subparsers(
        dest="cycle_action", required=True
    )
    savings_cycle_status = savings_cycle_sub.add_parser("status")
    savings_cycle_status.add_argument("--version")
    savings_cycle_configure = savings_cycle_sub.add_parser("configure")
    savings_cycle_configure.add_argument("--version", required=True)
    savings_cycle_configure.add_argument("--codename", required=True)
    savings_cycle_configure.add_argument("--development-tokens", type=int)
    savings_cycle_configure.add_argument("--development-seconds", type=float)
    savings_cycle_configure.add_argument(
        "--token-multiplier", type=float, default=2.0
    )
    savings_cycle_configure.add_argument(
        "--time-multiplier", type=float, default=2.0
    )
    savings_notify_p = savings_sub.add_parser("notify")
    savings_notify_sub = savings_notify_p.add_subparsers(
        dest="notify_action", required=True
    )
    savings_notify_check = savings_notify_sub.add_parser("check")
    savings_notify_check.add_argument("--dry-run", action="store_true")
    savings_notify_ack = savings_notify_sub.add_parser("acknowledge")
    savings_notify_ack.add_argument("--version")
    savings_notify_install = savings_notify_sub.add_parser("install")
    savings_notify_install.add_argument(
        "--interval-hours", type=int, default=3
    )
    experiment_p = subs.add_parser("experiment")
    experiment_sub = experiment_p.add_subparsers(dest="action", required=True)
    experiment_record_p = experiment_sub.add_parser("record")
    experiment_record_p.add_argument("--project")
    experiment_record_p.add_argument("--data-json", required=True)
    experiment_report_p = experiment_sub.add_parser("report")
    experiment_report_p.add_argument("--project")
    experiment_report_p.add_argument("--limit", type=int, default=100)
    route_p = subs.add_parser("route")
    route_sub = route_p.add_subparsers(dest="action", required=True)
    route_recommend_p = route_sub.add_parser("recommend")
    route_recommend_p.add_argument("--project")
    route_recommend_p.add_argument("--task", required=True)
    plan_p = subs.add_parser("plan")
    plan_sub = plan_p.add_subparsers(dest="action", required=True)
    plan_action_p = plan_sub.add_parser("action")
    plan_action_p.add_argument("--project")
    plan_action_p.add_argument(
        "--kind", dest="planned_action", required=True,
        choices=("write", "delete", "git", "db", "external_api", "device"),
    )
    plan_action_p.add_argument("--target", dest="targets", action="append", required=True)
    reuse_p = subs.add_parser("reuse")
    reuse_sub = reuse_p.add_subparsers(dest="action", required=True)
    reuse_check = reuse_sub.add_parser("check")
    reuse_check.add_argument("--conditions-json", required=True)
    reuse_sub.add_parser("report")
    handoff_p = subs.add_parser("handoff")
    handoff_sub = handoff_p.add_subparsers(dest="action", required=True)
    handoff_build = handoff_sub.add_parser("build")
    handoff_build.add_argument("--contract-json", required=True)
    handoff_build.add_argument("--fact-id", action="append", default=[])
    handoff_build.add_argument("--unresolved", action="append", default=[])
    handoff_build.add_argument("--file", dest="files", action="append", default=[])
    handoff_build.add_argument("--forbid", action="append", default=[])
    handoff_build.add_argument(
        "--verification-command", action="append", default=[]
    )
    handoff_build.add_argument("--next-action", required=True)
    handoff_build.add_argument("--done-when", action="append", default=[])
    handoff_build.add_argument("--input-characters", type=int)
    handoff_build.add_argument("--gemini-available", action="store_true")
    portfolio_p = subs.add_parser("portfolio")
    portfolio_sub = portfolio_p.add_subparsers(dest="action", required=True)
    portfolio_summary = portfolio_sub.add_parser("summarize")
    portfolio_summary.add_argument("--states-json", required=True)
    control_p = subs.add_parser("control")
    control_sub = control_p.add_subparsers(dest="action", required=True)
    control_prepare = control_sub.add_parser("prepare")
    control_prepare.add_argument("--task", required=True)
    control_prepare.add_argument(
        "--criterion", dest="criteria", action="append", default=[]
    )
    control_prepare.add_argument("--alternatives-json")
    control_prepare.add_argument("--reuse-conditions-json")
    control_prepare.add_argument("--fact-id", action="append", default=[])
    control_prepare.add_argument(
        "--counter-evidence", action="append", default=[]
    )
    control_prepare.add_argument("--unresolved", action="append", default=[])
    control_prepare.add_argument(
        "--file", dest="control_files", action="append", default=[]
    )
    control_prepare.add_argument(
        "--forbid", dest="control_forbidden", action="append", default=[]
    )
    control_prepare.add_argument(
        "--verification-command",
        dest="control_verification_commands",
        action="append",
        default=[],
    )
    control_prepare.add_argument("--project-states-json")
    control_prepare.add_argument("--input-characters", type=int)
    control_prepare.add_argument("--gemini-available", action="store_true")
    control_finalize = control_sub.add_parser("finalize")
    control_finalize.add_argument("--control-json", required=True)
    control_finalize.add_argument("--verification-json", required=True)
    control_finalize.add_argument("--savings-json", required=True)
    prepare_p = subs.add_parser("prepare")
    prepare_p.add_argument("--project")
    prepare_p.add_argument("--task", required=True)
    prepare_p.add_argument("--receiver", required=True)
    prepare_p.add_argument(
        "--criterion", dest="criteria", action="append", default=[]
    )
    prepare_p.add_argument("--snapshot", type=int)
    prepare_p.add_argument("--max-facts", type=int)
    prepare_p.add_argument(
        "--profile",
        choices=("compact", "standard", "review"),
        default="compact",
    )
    prepare_p.add_argument("--force-full", action="store_true")
    delivery_p = subs.add_parser("delivery")
    delivery_sub = delivery_p.add_subparsers(dest="action", required=True)
    delivery_ack = delivery_sub.add_parser("acknowledge")
    delivery_ack.add_argument("delivery_id")
    delivery_ack.add_argument("--project")
    delivery_ack.add_argument("--receiver", required=True)
    delivery_status_p = delivery_sub.add_parser("status")
    delivery_status_p.add_argument("--project")
    delivery_status_p.add_argument("--receiver", required=True)
    facts_p = subs.add_parser("facts")
    facts_sub = facts_p.add_subparsers(dest="action", required=True)
    facts_build_p = facts_sub.add_parser("build")
    facts_build_p.add_argument("--project")
    facts_build_p.add_argument("--snapshot", type=int)
    facts_build_p.add_argument("--limit", type=int, default=5000)
    facts_build_p.add_argument("--include-facts", action="store_true")
    proof_p = subs.add_parser("proof")
    proof_sub = proof_p.add_subparsers(dest="action", required=True)
    proof_build_p = proof_sub.add_parser("build")
    proof_build_p.add_argument("--project")
    proof_build_p.add_argument("--task", required=True)
    proof_build_p.add_argument(
        "--criterion", dest="criteria", action="append", default=[]
    )
    proof_build_p.add_argument("--snapshot", type=int)
    proof_build_p.add_argument("--max-facts", type=int)
    proof_build_p.add_argument("--base-bundle-id")
    proof_get_p = proof_sub.add_parser("get")
    proof_get_p.add_argument("proof_bundle_id")
    proof_get_p.add_argument("--project")
    proof_expand_p = proof_sub.add_parser("expand")
    proof_expand_p.add_argument("proof_bundle_id")
    proof_expand_p.add_argument("--fact", required=True)
    proof_expand_p.add_argument("--project")
    proof_expand_p.add_argument("--detail", action="store_true")
    proof_expand_p.add_argument("--max-bytes", type=int)
    proof_handoff_p = proof_sub.add_parser("handoff")
    proof_handoff_p.add_argument("proof_bundle_id")
    proof_handoff_p.add_argument("--project")
    evidence_p = subs.add_parser("evidence")
    evidence_sub = evidence_p.add_subparsers(dest="action", required=True)
    evidence_get_p = evidence_sub.add_parser("get")
    evidence_get_p.add_argument("fact_id")
    evidence_get_p.add_argument("--project")
    evidence_get_p.add_argument("--snapshot", type=int, required=True)
    capsule_p = subs.add_parser("capsule")
    capsule_sub = capsule_p.add_subparsers(dest="action", required=True)
    capsule_get_p = capsule_sub.add_parser("get")
    capsule_get_p.add_argument("proof_bundle_id")
    capsule_get_p.add_argument("--project")
    answer_p = subs.add_parser("answer")
    answer_sub = answer_p.add_subparsers(dest="action", required=True)
    answer_local_p = answer_sub.add_parser("local")
    answer_local_p.add_argument("question")
    answer_local_p.add_argument("--project")
    answer_local_p.add_argument("--snapshot", type=int)
    delta_p = subs.add_parser("delta")
    delta_sub = delta_p.add_subparsers(dest="action", required=True)
    delta_structural_p = delta_sub.add_parser("structural")
    delta_structural_p.add_argument("--project")
    delta_structural_p.add_argument("--base", type=int, required=True)
    delta_structural_p.add_argument("--snapshot", type=int, required=True)
    delta_verification_p = delta_sub.add_parser("verification")
    delta_verification_p.add_argument("--project")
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
    summarize.add_argument("--previous-summary-json")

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
    task_contract = task_sub.add_parser("contract")
    task_contract.add_argument("--task", required=True)
    task_contract.add_argument(
        "--criterion", dest="criteria", action="append", default=[]
    )
    task_contract.add_argument("--alternatives-json")
    task_contract.add_argument("--project")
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
        if args.action == "contract":
            alternatives = (
                json.loads(args.alternatives_json)
                if args.alternatives_json is not None else None
            )
            return envelope(
                command,
                build_task_contract(
                    args.task,
                    criteria=args.criteria,
                    alternatives=alternatives,
                ),
                args.project,
            )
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
    if args.area == "reuse":
        data = (
            reuse_lookup(json.loads(args.conditions_json))
            if args.action == "check" else reuse_report()
        )
        return envelope(command, data)
    if args.area == "storage" and args.action != "report":
        if args.action == "inventory":
            data = storage_inventory(max_delete=args.max_delete)
        elif args.action == "schedule":
            data = (
                storage_schedule_status()
                if args.schedule_action == "status"
                else install_storage_schedule(
                    interval_hours=args.interval_hours
                )
            )
        elif args.apply or args.scheduled:
            data = run_maintenance(
                scheduled=args.scheduled, max_delete=args.max_delete
            )
        else:
            data = maintenance_plan(max_delete=args.max_delete)
        return envelope(command, data)
    if args.area == "handoff":
        return envelope(
            command,
            build_handoff(
                json.loads(args.contract_json),
                fact_ids=args.fact_id,
                unresolved=args.unresolved,
                files=args.files,
                forbidden_actions=args.forbid,
                verification_commands=args.verification_command,
                next_action=args.next_action,
                done_when=args.done_when,
                input_characters=args.input_characters,
                gemini_available=args.gemini_available,
            ),
        )
    if args.area == "portfolio":
        return envelope(
            command, summarize_projects(json.loads(args.states_json))
        )
    if args.area == "control":
        if args.action == "finalize":
            return envelope(
                command,
                finalize_control(
                    json.loads(args.control_json),
                    verification=json.loads(args.verification_json),
                    savings_measurement=json.loads(args.savings_json),
                ),
            )
        return envelope(
            command,
            prepare_control(
                args.task,
                criteria=args.criteria,
                alternatives=(
                    json.loads(args.alternatives_json)
                    if args.alternatives_json is not None else None
                ),
                reuse_conditions=(
                    json.loads(args.reuse_conditions_json)
                    if args.reuse_conditions_json is not None else None
                ),
                fact_ids=args.fact_id,
                counter_evidence=args.counter_evidence,
                unresolved=args.unresolved,
                files=args.control_files,
                forbidden_actions=args.control_forbidden,
                verification_commands=args.control_verification_commands,
                project_states=(
                    json.loads(args.project_states_json)
                    if args.project_states_json is not None else None
                ),
                input_characters=args.input_characters,
                gemini_available=args.gemini_available,
            ),
        )
    if args.area == "savings":
        if args.action == "report" and args.all_projects:
            data = savings_report(
                None,
                since=args.since,
                until=args.until,
                recent_days=args.recent_days,
                task_class=args.task_class,
                receiver_id=args.receiver,
                route=args.route,
                summary_only=args.summary,
            )
            return envelope(command, data)
        if args.action == "cycle":
            data = (
                cycle_status(version=args.version)
                if args.cycle_action == "status"
                else configure_cycle(
                    version=args.version,
                    codename=args.codename,
                    development_tokens=args.development_tokens,
                    development_seconds=args.development_seconds,
                    token_multiplier=args.token_multiplier,
                    time_multiplier=args.time_multiplier,
                )
            )
            return envelope(command, data)
        if args.action == "notify":
            if args.notify_action == "check":
                data = notification_check(notify=not args.dry_run)
            elif args.notify_action == "acknowledge":
                data = acknowledge_notification(version=args.version)
            else:
                data = install_notification_schedule(
                    interval_hours=args.interval_hours
                )
            return envelope(command, data)
    row = project(getattr(args, "project", None))
    name, root = row["name"], Path(row["root"])
    if args.area == "project":
        result = index(name, root)
        return envelope(command, {"root": str(root), "mode": "read-only", **result}, name)
    if args.area == "session":
        return envelope(command, session_status(name, args.session_id), name)
    if args.area == "route":
        return envelope(command, route_recommend(args.task), name)
    if args.area == "plan":
        return envelope(
            command, action_plan(name, args.planned_action, args.targets), name
        )
    if args.area == "prepare":
        return envelope(
            command,
            prepare_task(
                name,
                args.task,
                args.receiver,
                criteria=args.criteria,
                snapshot_id=args.snapshot,
                max_facts=args.max_facts,
                profile=args.profile,
                force_full=args.force_full,
            ),
            name,
        )
    if args.area == "delivery":
        data = (
            acknowledge_delivery(
                name, args.delivery_id, args.receiver
            )
            if args.action == "acknowledge"
            else delivery_status(name, args.receiver)
        )
        return envelope(command, data, name)
    if args.area == "savings":
        if args.action == "report":
            data = savings_report(
                name,
                since=args.since,
                until=args.until,
                recent_days=args.recent_days,
                task_class=args.task_class,
                receiver_id=args.receiver,
                route=args.route,
                summary_only=args.summary,
            )
        elif args.action in {"finish", "investment"}:
            try:
                values = json.loads(args.data_json)
            except json.JSONDecodeError as exc:
                raise ValueError("--data-json must be valid JSON") from exc
            data = (
                finish_measurement(name, args.measurement_id, values)
                if args.action == "finish"
                else record_investment(name, values)
            )
        else:
            raise ValueError("global savings command must not use a project")
        return envelope(command, data, name)
    if args.area == "experiment":
        if args.action == "report":
            data = experiment_report(name, args.limit)
        else:
            try:
                values = json.loads(args.data_json)
            except json.JSONDecodeError as exc:
                raise ValueError("--data-json must be valid JSON") from exc
            data = record_experiment(name, values)
        return envelope(command, data, name)
    if args.area == "facts":
        graph = compile_facts(name, args.snapshot, limit=args.limit)
        if not args.include_facts:
            graph["fact_preview"] = [
                {
                    "fact_id": item["fact_id"], "kind": item["kind"],
                    "evidence_class": item["evidence_class"],
                    "path": item["path"], "line_start": item["line_start"],
                }
                for item in graph.pop("facts")[:10]
            ]
        return envelope(
            command, graph, name,
        )
    if args.area == "proof":
        if args.action == "get":
            return envelope(
                command, get_proof_bundle(name, args.proof_bundle_id), name
            )
        if args.action == "expand":
            return envelope(
                command,
                expand_evidence(
                    name, args.proof_bundle_id, args.fact,
                    detail=args.detail, max_bytes=args.max_bytes,
                ),
                name,
            )
        if args.action == "handoff":
            return envelope(
                command, proof_handoff(name, args.proof_bundle_id), name
            )
        proof = build_proof_bundle(
                name, args.task, criteria=args.criteria,
                snapshot_id=args.snapshot, max_facts=args.max_facts,
            )
        data = (
            proof_delta(
                name, proof["proof_bundle_id"], args.base_bundle_id,
            )
            if args.base_bundle_id else proof
        )
        return envelope(command, data, name)
    if args.area == "evidence":
        return envelope(
            command, get_evidence(name, args.fact_id, args.snapshot), name
        )
    if args.area == "capsule":
        return envelope(
            command, task_capsule(name, args.proof_bundle_id), name
        )
    if args.area == "answer":
        return envelope(
            command,
            local_answer(name, args.question, snapshot_id=args.snapshot),
            name,
        )
    if args.area == "delta":
        data = (
            structural_delta(name, args.base, args.snapshot)
            if args.action == "structural"
            else verification_delta(name)
        )
        return envelope(command, data, name)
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
        started = time.perf_counter()
        selected = args.snapshot
        if selected is None:
            selected = index(name, root)["snapshot"]
        result = envelope(
            command,
            {"query": args.query, "snapshot": selected,
             "matches": search(name, args.query, args.limit, selected)},
            name,
        )
        if args.session_id:
            record_run(name, "context_followup", round(
                (time.perf_counter() - started) * 1000
            ), {
                "session_id": args.session_id,
                "command": "search",
                "snapshot_id": selected,
            })
        return result
    if args.area == "inspect":
        started = time.perf_counter()
        selected = args.snapshot
        if selected is None:
            selected = index(name, root)["snapshot"]
        result = envelope(command, inspect(name, args.target, selected), name)
        if args.session_id:
            record_run(name, "context_followup", round(
                (time.perf_counter() - started) * 1000
            ), {
                "session_id": args.session_id,
                "command": "inspect",
                "snapshot_id": selected,
            })
        return result
    if args.area == "test":
        result = quality(
            root,
            args.approve_isolated_execution and not args.plan_only,
            task=args.task,
            criteria=args.criteria,
        )
        if result.get("executed"):
            record_run(name, "verification", 0, {
                "passed": result.get("passed"),
                "failures": result.get("failures", []),
                "result_count": len(result.get("results", [])),
            })
        return envelope(command, result, name)
    if args.area == "security":
        selected = args.snapshot if args.snapshot is not None else index(name, root)["snapshot"]
        return envelope(command, security_scan(name, snapshot_id=selected), name)
    if args.area == "git":
        return envelope(command, git_review(root), name)
    if args.area == "storage":
        selected = (
            args.snapshot
            if args.snapshot is not None
            else index(name, root)["snapshot"]
        )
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
        previous_summary = None
        if args.previous_summary_json:
            try:
                previous_summary = json.loads(args.previous_summary_json)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "--previous-summary-json must be valid JSON"
                ) from exc
            if not isinstance(previous_summary, dict):
                raise ValueError("--previous-summary-json must be a JSON object")
        return envelope(
            command,
            summarize_log(
                name, args.path, max_bytes=args.max_bytes,
                max_lines=args.max_lines, previous_summary=previous_summary,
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
        payload = {
            "schema_version": "1.1",
            "schema_compatibility": ["1.0"],
            "ok": False,
            "error": {"type": type(exc).__name__, "message": str(exc)},
        }
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if json_mode else f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
