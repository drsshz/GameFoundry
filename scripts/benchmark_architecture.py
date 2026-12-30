import argparse
import asyncio
import json
import math
import os
import random
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import resource
from a2a.client import ClientConfig, create_client
from a2a.helpers import new_text_message
from a2a.types import Role, SendMessageRequest
from mcp import Client as MCPClient

from gamefoundry.contracts import (
    Action,
    BoardMap,
    ExecutionMode,
    GameObservation,
    PlayerObservation,
    GhostObservation,
    BoardItems,
    GameRules,
    GameStatus,
    MissionObjective,
    MissionReport,
    MissionRequest,
)
from gamefoundry.risk_analyzer import assess_risk
from gamefoundry.route_planner import plan_routes
from gamefoundry.settings import settings
from gamefoundry.strategy_policy import choose_action


PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Berkeley's course engine is a local dependency and is excluded from Git.
sys.path.insert(0, str(settings.engine_dir))
from game import Grid  # noqa: E402
from ghostAgents import RandomGhost  # noqa: E402
from layout import Layout, tryToLoad  # noqa: E402
from pacman import COLLISION_TOLERANCE, SCARED_TIME, GameState  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run matched GameFoundry B0/B1/B2 architecture workloads."
    )
    parser.add_argument(
        "--experiment",
        choices=("architecture", "policy", "both"),
        default="both",
    )
    parser.add_argument("--seeds", default="0,1,2")
    parser.add_argument("--layout", default="smallClassic")
    parser.add_argument("--max-turns", type=int, default=25)
    parser.add_argument(
        "--objective",
        choices=[item.value for item in MissionObjective],
        default=MissionObjective.SURVIVAL_FIRST.value,
    )
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def load_selected_layout(name: str) -> Layout:
    filename = name if name.endswith(".lay") else f"{name}.lay"
    loaded = tryToLoad(str(settings.layout_dir / filename))
    if loaded is None:
        raise RuntimeError(f"Layout not found: {filename}")
    return loaded


def observation_from_state(
    state: GameState,
    *,
    game_id: str,
    version: int,
) -> GameObservation:
    food_grid = state.getFood()
    if not isinstance(food_grid, Grid):
        raise TypeError("Berkeley getFood() did not return Grid.")
    ghosts = state.getGhostStates()
    return GameObservation(
        game_id=game_id,
        version=version,
        player=PlayerObservation(
            position=state.getPacmanPosition(),
            direction=Action(state.getPacmanState().getDirection()),
            legal_actions=tuple(state.getLegalActions(0)),
        ),
        ghosts=tuple(
            GhostObservation(
                position=ghost.getPosition(),
                start_position=ghost.start.getPosition(),
                direction=Action(ghost.getDirection()),
                scared_timer=ghost.scaredTimer,
            )
            for ghost in ghosts
        ),
        items=BoardItems(
            food_positions=tuple(food_grid.asList()),
            capsule_positions=tuple(state.getCapsules()),
        ),
        rules=GameRules(
            ghost_policy="RandomGhost",
            scared_time_duration=SCARED_TIME,
            collision_tolerance=COLLISION_TOLERANCE,
        ),
        score=state.getScore(),
        status=GameStatus.from_flags(won=state.isWin(), lost=state.isLose()),
    )


def board_from_layout(layout: Layout, name: str) -> BoardMap:
    walls = layout.walls
    return BoardMap(
        layout_id=name.removesuffix(".lay"),
        width=walls.width,
        height=walls.height,
        wall_positions=tuple(walls.asList()),
    )


def run_direct_episode(
    *,
    seed: int,
    layout: Layout,
    layout_name: str,
    objective: MissionObjective,
    max_turns: int,
) -> dict[str, Any]:
    random.seed(seed)
    state = GameState()
    state.initialize(layout, layout.getNumGhosts())
    game_id = str(uuid4())
    board_map = board_from_layout(layout, layout_name)
    initial = observation_from_state(state, game_id=game_id, version=0)
    current = initial
    decisions: list[dict[str, Any]] = []
    started = time.perf_counter()

    while len(decisions) < max_turns and not current.done:
        before_decision = time.perf_counter()
        decision = choose_action(
            observation=current,
            board_map=board_map,
            execution_mode=ExecutionMode.INLINE_ANALYSIS,
            objective=objective,
            routes=plan_routes(current, board_map),
            risks=assess_risk(current, board_map),
        )
        next_state = state.generateSuccessor(0, decision.action.value)
        for ghost_index in range(1, next_state.getNumAgents()):
            if next_state.isWin() or next_state.isLose():
                break
            ghost = RandomGhost(ghost_index)
            next_state = next_state.generateSuccessor(
                ghost_index,
                ghost.getAction(next_state),
            )
        state = next_state
        current = observation_from_state(
            state,
            game_id=game_id,
            version=current.version + 1,
        )
        decisions.append(
            {
                "action": decision.action.value,
                "decision_latency_ms": (time.perf_counter() - before_decision)
                * 1000,
                "death_probability": (
                    decision.risk.death_probability if decision.risk else None
                ),
            }
        )

    elapsed = time.perf_counter() - started
    return {
        "seed": seed,
        "outcome": current.status.value,
        "stop_reason": "terminal" if current.done else "max_turns",
        "score": current.score,
        "score_delta": current.score - initial.score,
        "food_collected": initial.items.food_remaining - current.items.food_remaining,
        "turns": len(decisions),
        "client_elapsed_seconds": elapsed,
        "server_elapsed_seconds": None,
        "call_count": 0,
        "mcp_reads": 0,
        "mcp_actions": 0,
        "strategy_a2a_calls": 0,
        "route_agent_calls": 0,
        "risk_agent_calls": 0,
        "stale_conflicts": 0,
        "invalid_actions": 0,
        "failures": [],
        "decisions": decisions,
    }


def _process_usage_bytes(raw_value: int) -> int:
    return raw_value if sys.platform == "darwin" else raw_value * 1024


def stop_process(process: subprocess.Popen[Any]) -> dict[str, float | int] | None:
    if process.returncode is not None:
        return None
    try:
        process.terminate()
    except ProcessLookupError:
        pass

    timeout_at = time.monotonic() + 5.0
    while True:
        try:
            waited_pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        except ChildProcessError:
            return None
        if waited_pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            return {
                "cpu_seconds": usage.ru_utime + usage.ru_stime,
                "max_rss_bytes": _process_usage_bytes(usage.ru_maxrss),
            }
        if time.monotonic() >= timeout_at:
            process.kill()
            waited_pid, status, usage = os.wait4(process.pid, 0)
            process.returncode = os.waitstatus_to_exitcode(status)
            return {
                "cpu_seconds": usage.ru_utime + usage.ru_stime,
                "max_rss_bytes": _process_usage_bytes(usage.ru_maxrss),
            }
        time.sleep(0.05)


def wait_for_service(
    url: str,
    process: subprocess.Popen[Any],
    *,
    timeout_seconds: float = 15.0,
) -> None:
    parsed = urlsplit(url)
    if parsed.hostname is None:
        raise ValueError(f"Service URL has no host: {url}")
    port = parsed.port or 80
    end = time.monotonic() + timeout_seconds
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"Service exited with code {process.returncode}: {url}")
        try:
            with socket.create_connection((parsed.hostname, port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Service did not become ready: {url}")


def child_environment(*, layout: str, seed: int | None = None) -> dict[str, str]:
    env = dict(os.environ)
    source_path = str(PROJECT_ROOT / "src")
    env["PYTHONPATH"] = os.pathsep.join(
        value for value in (source_path, env.get("PYTHONPATH", "")) if value
    )
    env["GAMEFOUNDRY_LAYOUT"] = layout
    if seed is not None:
        env["GAMEFOUNDRY_GHOST_SEED"] = str(seed)
    return env


def start_module(module: str, *, layout: str) -> subprocess.Popen[Any]:
    return subprocess.Popen(
        [sys.executable, "-m", module],
        cwd=PROJECT_ROOT,
        env=child_environment(layout=layout),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )


def start_a2a_services(
    *,
    mode: ExecutionMode,
    layout: str,
) -> list[subprocess.Popen[Any]]:
    modules = ["gamefoundry.strategy_server"]
    if mode == ExecutionMode.MULTI_AGENT:
        modules.extend(
            [
                "gamefoundry.route_planner_server",
                "gamefoundry.risk_analyst_server",
            ]
        )
    processes: list[subprocess.Popen[Any]] = []
    urls = {
        "gamefoundry.strategy_server": str(settings.strategy_url),
        "gamefoundry.route_planner_server": str(settings.route_planner_url),
        "gamefoundry.risk_analyst_server": str(settings.risk_analyst_url),
    }
    try:
        for module in modules:
            process = start_module(module, layout=layout)
            processes.append(process)
            wait_for_service(urls[module], process)
    except Exception:
        for process in reversed(processes):
            stop_process(process)
        raise
    return processes


async def run_remote_episode(
    *,
    seed: int,
    mode: ExecutionMode,
    objective: MissionObjective,
    max_turns: int,
    layout_name: str,
) -> dict[str, Any]:
    layout = layout_name if layout_name.endswith(".lay") else f"{layout_name}.lay"
    env = child_environment(layout=layout, seed=seed)
    mcp_process = subprocess.Popen(
        [sys.executable, "-m", "gamefoundry.mcp_server"],
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    mcp_usage: dict[str, float | int] | None = None
    process_started = time.perf_counter()
    client_cpu_before = resource.getrusage(resource.RUSAGE_SELF)
    try:
        wait_for_service(str(settings.mcp_server_url), mcp_process)
        async with MCPClient(str(settings.mcp_server_url)) as mcp_client:
            state_result = await mcp_client.call_tool("get_game_state", {})
        if state_result.is_error or state_result.structured_content is None:
            raise RuntimeError("MCP pre-mission game read failed.")

        mission_started = time.perf_counter()
        mission = MissionRequest(
            mission_id=str(uuid4()),
            game_id=state_result.structured_content["game_id"],
            objective=objective,
            execution_mode=mode,
            max_turns=max_turns,
            call_budget=2 + 5 * max_turns,
            deadline_seconds=max(180.0, 12.0 * max_turns),
            max_acceptable_risk=0.05,
        )
        client = await create_client(
            agent=str(settings.strategy_url),
            client_config=ClientConfig(streaming=False),
        )
        try:
            request = SendMessageRequest(
                message=new_text_message(
                    mission.model_dump_json(),
                    media_type="application/json",
                    role=Role.ROLE_USER,
                )
            )
            report: MissionReport | None = None
            async for response in client.send_message(request):
                if response.HasField("task"):
                    for artifact in response.task.artifacts:
                        for part in artifact.parts:
                            if part.text:
                                report = MissionReport.model_validate_json(part.text)
                elif response.HasField("artifact_update"):
                    for part in response.artifact_update.artifact.parts:
                        if part.text:
                            report = MissionReport.model_validate_json(part.text)
        finally:
            await client.close()
        if report is None:
            raise RuntimeError("Strategy returned no mission-report artifact.")

        elapsed = time.perf_counter() - mission_started
        return {
            "seed": seed,
            "outcome": report.outcome,
            "stop_reason": report.stop_reason.value,
            "score": report.progress.final.score if report.progress.final is not None else None,
            "score_delta": report.progress.score_delta,
            "food_collected": report.progress.food_collected,
            "turns": report.progress.turns_completed,
            "client_elapsed_seconds": elapsed,
            "mcp_startup_seconds": mission_started - process_started,
            "server_elapsed_seconds": report.metrics.elapsed_seconds,
            "call_count": report.metrics.calls.call_count + 1,
            "mcp_reads": report.metrics.calls.mcp_reads + 1,
            "mcp_actions": report.metrics.calls.mcp_actions,
            "strategy_a2a_calls": 1,
            "route_agent_calls": report.metrics.calls.route_agent_calls,
            "risk_agent_calls": report.metrics.calls.risk_agent_calls,
            "stale_conflicts": report.metrics.stale_conflicts,
            "invalid_actions": report.metrics.invalid_actions,
            "failures": report.failures,
            "decisions": [item.model_dump(mode="json") for item in report.decisions],
            "mission_id": report.mission_id,
        }
    finally:
        mcp_usage = stop_process(mcp_process)
        if mcp_usage is not None:
            _PROCESS_USAGE.append(mcp_usage)
        client_cpu_after = resource.getrusage(resource.RUSAGE_SELF)
        _CLIENT_CPU.append(
            (client_cpu_after.ru_utime + client_cpu_after.ru_stime)
            - (client_cpu_before.ru_utime + client_cpu_before.ru_stime)
        )


_PROCESS_USAGE: list[dict[str, float | int]] = []
_CLIENT_CPU: list[float] = []


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + fraction * (ordered[upper] - ordered[lower])


def bootstrap_mean_ci95(
    values: list[float],
    *,
    seed: int = 20261228,
) -> dict[str, float] | None:
    if len(values) < 2:
        return None
    generator = random.Random(seed)
    means = [
        statistics.mean(generator.choices(values, k=len(values)))
        for _ in range(2000)
    ]
    return {
        "lower": float(percentile(means, 0.025)),
        "upper": float(percentile(means, 0.975)),
    }


def paired_comparison(
    reference: list[dict[str, Any]],
    candidate: list[dict[str, Any]],
) -> dict[str, Any]:
    reference_by_seed = {int(item["seed"]): item for item in reference}
    candidate_by_seed = {int(item["seed"]): item for item in candidate}
    paired_seeds = sorted(reference_by_seed.keys() & candidate_by_seed.keys())
    metrics = ("score_delta", "food_collected", "turns", "client_elapsed_seconds")
    result: dict[str, Any] = {"paired_seeds": paired_seeds, "metrics": {}}
    for metric in metrics:
        differences = [
            float(candidate_by_seed[seed][metric] or 0)
            - float(reference_by_seed[seed][metric] or 0)
            for seed in paired_seeds
        ]
        result["metrics"][metric] = {
            "candidate_minus_reference_mean": (
                statistics.mean(differences) if differences else None
            ),
            "bootstrap_ci95": bootstrap_mean_ci95(
                differences,
                seed=20261228 + len(metric),
            ),
        }
    return result


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(item["client_elapsed_seconds"]) for item in records]
    service_latencies = [
        float(item["server_elapsed_seconds"])
        for item in records
        if item["server_elapsed_seconds"] is not None
    ]
    startup_latencies = [
        float(item["mcp_startup_seconds"])
        for item in records
        if item.get("mcp_startup_seconds") is not None
    ]
    turn_latencies = [
        float(decision["decision_latency_ms"])
        for item in records
        for decision in item["decisions"]
    ]
    scores = [float(item["score"] or 0) for item in records]
    foods = [int(item["food_collected"] or 0) for item in records]
    total_time = sum(latencies)
    return {
        "sample_size": len(records),
        "win_rate": sum(item["outcome"] == "win" for item in records)
        / max(1, len(records)),
        "mean_score": statistics.mean(scores) if scores else None,
        "median_score": statistics.median(scores) if scores else None,
        "score_mean_bootstrap_ci95": bootstrap_mean_ci95(scores),
        "mean_food_collected": statistics.mean(foods) if foods else None,
        "food_mean_bootstrap_ci95": bootstrap_mean_ci95(
            [float(food) for food in foods],
            seed=20261229,
        ),
        "win_rate_bootstrap_ci95": bootstrap_mean_ci95(
            [float(item["outcome"] == "win") for item in records],
            seed=20261230,
        ),
        "mission_latency_seconds": {
            "p50": percentile(latencies, 0.50),
            "p95": percentile(latencies, 0.95),
            "p99": percentile(latencies, 0.99),
        },
        "strategy_service_latency_seconds": {
            "p50": percentile(service_latencies, 0.50),
            "p95": percentile(service_latencies, 0.95),
            "p99": percentile(service_latencies, 0.99),
        },
        "mcp_process_startup_seconds": {
            "p50": percentile(startup_latencies, 0.50),
            "p95": percentile(startup_latencies, 0.95),
            "p99": percentile(startup_latencies, 0.99),
        },
        "turn_decision_latency_ms": {
            "p50": percentile(turn_latencies, 0.50),
            "p95": percentile(turn_latencies, 0.95),
            "p99": percentile(turn_latencies, 0.99),
        },
        "missions_per_minute": 60 * len(records) / total_time if total_time else 0,
        "total_mcp_reads": sum(int(item["mcp_reads"]) for item in records),
        "total_mcp_actions": sum(int(item["mcp_actions"]) for item in records),
        "total_strategy_a2a_calls": sum(
            int(item["strategy_a2a_calls"]) for item in records
        ),
        "total_route_agent_calls": sum(
            int(item["route_agent_calls"]) for item in records
        ),
        "total_risk_agent_calls": sum(
            int(item["risk_agent_calls"]) for item in records
        ),
        "stale_conflicts": sum(int(item["stale_conflicts"]) for item in records),
        "invalid_actions": sum(int(item["invalid_actions"]) for item in records),
        "timeouts": sum(
            item["stop_reason"] == "deadline"
            or any("timed out" in failure.lower() for failure in item["failures"])
            for item in records
        ),
        "failed_or_degraded_missions": sum(
            item["stop_reason"]
            in {
                "call_budget",
                "deadline",
                "no_route_available",
                "specialist_failure",
                "invalid_assessment",
                "mcp_failure",
                "stale_conflict",
                "action_outcome_unknown",
            }
            for item in records
        ),
    }


async def run_remote_group(
    *,
    label: str,
    mode: ExecutionMode,
    seeds: list[int],
    objective: MissionObjective,
    max_turns: int,
    layout: str,
) -> tuple[list[dict[str, Any]], dict[str, float | int]]:
    processes = start_a2a_services(mode=mode, layout=layout)
    service_usage: list[dict[str, float | int]] = []
    try:
        records = []
        for seed in seeds:
            record = await run_remote_episode(
                seed=seed,
                mode=mode,
                objective=objective,
                max_turns=max_turns,
                layout_name=layout,
            )
            record["architecture"] = label
            records.append(record)
    finally:
        for process in reversed(processes):
            usage = stop_process(process)
            if usage is not None:
                service_usage.append(usage)
    service_measurement = {
        "service_cpu_seconds": sum(
            float(item["cpu_seconds"]) for item in service_usage
        )
        + sum(float(item["cpu_seconds"]) for item in _PROCESS_USAGE),
        "service_max_rss_bytes": max(
            [int(item["max_rss_bytes"]) for item in service_usage + _PROCESS_USAGE],
            default=0,
        ),
        "client_cpu_seconds": sum(_CLIENT_CPU),
    }
    _PROCESS_USAGE.clear()
    _CLIENT_CPU.clear()
    return records, service_measurement


async def main() -> None:
    args = parse_args()
    seeds = [int(value.strip()) for value in args.seeds.split(",") if value.strip()]
    if not seeds:
        raise ValueError("At least one seed is required.")
    if args.max_turns < 1:
        raise ValueError("--max-turns must be at least one.")
    objective = MissionObjective(args.objective)
    results: dict[str, Any] = {
        "environment": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "layout": args.layout,
            "seeds": seeds,
            "max_turns": args.max_turns,
            "objective": objective.value,
        },
        "experiments": {},
        "measurement_notes": [
            "All B0/B1/B2 runs use the same route/risk algorithms, objective, "
            "layout, seed, and turn cap.",
            "B0 calls the local environment directly; B1 uses MCP with the same "
            "analysis inline; B2 delegates both analyses over A2A and acts via MCP.",
            "MCP process and A2A service CPU/RSS are collected from terminated "
            "child processes with resource.getrusage; client CPU is separate.",
            "Service startup time is excluded from per-mission latency. The "
            "pre-mission MCP game-ID read is included in B1/B2 call counts.",
            "Paired bootstrap intervals use the same seed IDs; differing actions "
            "can still produce different subsequent ghost trajectories.",
            "Intervals are descriptive with the supplied sample size and do not "
            "establish a causal or general performance improvement.",
        ],
    }

    if args.experiment in {"architecture", "both"}:
        architecture_records: list[dict[str, Any]] = []
        direct_usage_before = resource.getrusage(resource.RUSAGE_SELF)
        for seed in seeds:
            record = run_direct_episode(
                seed=seed,
                layout=load_selected_layout(args.layout),
                layout_name=args.layout,
                objective=objective,
                max_turns=args.max_turns,
            )
            record["architecture"] = "B0_direct_inline"
            architecture_records.append(record)
        direct_usage_after = resource.getrusage(resource.RUSAGE_SELF)
        direct_cpu = (
            direct_usage_after.ru_utime
            + direct_usage_after.ru_stime
            - direct_usage_before.ru_utime
            - direct_usage_before.ru_stime
        )
        direct_rss = _process_usage_bytes(direct_usage_after.ru_maxrss)

        for label, mode in (
            ("B1_mcp_inline", ExecutionMode.INLINE_ANALYSIS),
            ("B2_multi_agent", ExecutionMode.MULTI_AGENT),
        ):
            records, measurement = await run_remote_group(
                label=label,
                mode=mode,
                seeds=seeds,
                objective=objective,
                max_turns=args.max_turns,
                layout=args.layout,
            )
            architecture_records.extend(records)
            results["experiments"][label] = {
                "summary": summarize_records(records),
                "resource_measurement": measurement,
                "episodes": records,
            }

        direct_records = [
            item for item in architecture_records
            if item["architecture"] == "B0_direct_inline"
        ]
        results["experiments"]["B0_direct_inline"] = {
            "summary": summarize_records(direct_records),
            "resource_measurement": {
                "client_cpu_seconds": direct_cpu,
                "client_max_rss_bytes_high_water": direct_rss,
                "service_cpu_seconds": 0.0,
                "service_max_rss_bytes": 0,
            },
            "episodes": direct_records,
        }
        results["experiments"]["architecture_pairwise"] = {
            "B1_mcp_inline_vs_B0_direct_inline": paired_comparison(
                direct_records,
                results["experiments"]["B1_mcp_inline"]["episodes"],
            ),
            "B2_multi_agent_vs_B1_mcp_inline": paired_comparison(
                results["experiments"]["B1_mcp_inline"]["episodes"],
                results["experiments"]["B2_multi_agent"]["episodes"],
            ),
        }

    if args.experiment in {"policy", "both"}:
        policy_experiments: dict[str, Any] = {}
        policy_records: dict[str, list[dict[str, Any]]] = {}
        for label, mode in (
            ("P0_manhattan_mcp_baseline", ExecutionMode.MCP_BASELINE),
            ("P1_inline_route_risk", ExecutionMode.INLINE_ANALYSIS),
            ("P2_a2a_route_risk", ExecutionMode.MULTI_AGENT),
        ):
            records, measurement = await run_remote_group(
                label=label,
                mode=mode,
                seeds=seeds,
                objective=objective,
                max_turns=args.max_turns,
                layout=args.layout,
            )
            policy_experiments[label] = {
                "summary": summarize_records(records),
                "resource_measurement": measurement,
                "episodes": records,
            }
            policy_records[label] = records
        policy_experiments["pairwise"] = {
            "P1_inline_vs_P0_baseline": paired_comparison(
                policy_records["P0_manhattan_mcp_baseline"],
                policy_records["P1_inline_route_risk"],
            ),
            "P2_multi_agent_vs_P1_inline": paired_comparison(
                policy_records["P1_inline_route_risk"],
                policy_records["P2_a2a_route_risk"],
            ),
        }
        results["experiments"]["policy_comparison"] = policy_experiments

    output = json.dumps(results, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
        print(f"Wrote benchmark report to {args.output}")
    else:
        print(output)


if __name__ == "__main__":
    asyncio.run(main())
