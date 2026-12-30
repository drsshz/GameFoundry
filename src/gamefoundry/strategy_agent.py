import asyncio
import time
from typing import Any, Literal
from uuid import uuid4

from a2a.client import ClientConfig, create_client
from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role, SendMessageRequest
from mcp import Client as MCPClient

from gamefoundry.contracts import (
    ActionReceipt,
    Action,
    BoardMap,
    ExecutionMode,
    GameObservation,
    GameStatus,
    MissionObjective,
    MissionReport,
    MissionSnapshot,
    MissionProgress,
    MissionCallMetrics,
    MissionExecutionMetrics,
    MissionRequest,
    MissionStopReason,
    RiskAnalysisRequest,
    RiskAssessment,
    RouteAssessment,
    TurnDecision,
)
from gamefoundry.settings import settings
from gamefoundry.route_planner import plan_routes
from gamefoundry.risk_analyzer import assess_risk
from gamefoundry.strategy_policy import (
    AssessmentError,
    NoRouteError,
    RiskThresholdError,
    choose_action,
)


class _MissionHalt(Exception):
    def __init__(self, reason: MissionStopReason, message: str):
        super().__init__(message)
        self.reason = reason


async def run_mission(
    request: MissionRequest,
    cancellation: asyncio.Event | None = None,
) -> MissionReport:
    """Run one bounded mission using MCP for state and action ownership."""

    started_at = time.monotonic()
    deadline = started_at + request.deadline_seconds
    counters = {
        "call_count": 0,
        "mcp_reads": 0,
        "mcp_actions": 0,
        "receipt_lookups": 0,
        "stale_conflicts": 0,
        "invalid_actions": 0,
        "route_agent_calls": 0,
        "risk_agent_calls": 0,
    }
    decisions: list[TurnDecision] = []
    failures: list[str] = []
    initial: GameObservation | None = None
    current: GameObservation | None = None
    stop_reason = MissionStopReason.MCP_FAILURE
    confirmed_turns = 0

    def remaining_seconds() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _MissionHalt(
                MissionStopReason.DEADLINE,
                "Mission deadline elapsed.",
            )
        return remaining

    def reserve_call(counter_name: str) -> float:
        if cancellation is not None and cancellation.is_set():
            raise _MissionHalt(
                MissionStopReason.CANCELLED,
                "Cancellation requested; no new call was started.",
            )
        if counters["call_count"] >= request.call_budget:
            raise _MissionHalt(
                MissionStopReason.CALL_BUDGET,
                "Mission call budget is exhausted.",
            )
        timeout = remaining_seconds()
        counters["call_count"] += 1
        counters[counter_name] += 1
        return timeout

    async def call_mcp(name: str, arguments: dict) -> Any:
        kind = "mcp_actions" if name == "apply_action" else "mcp_reads"
        timeout = reserve_call(kind)
        if name == "get_action_receipt":
            counters["receipt_lookups"] += 1

        async def perform_call() -> object:
            async with MCPClient(str(settings.mcp_server_url)) as client:
                return await client.call_tool(name, arguments)

        return await asyncio.wait_for(perform_call(), timeout=timeout)

    async def call_specialist(url: str, payload: str) -> str:
        async def perform_call() -> str:
            client = await create_client(
                agent=url,
                client_config=ClientConfig(streaming=False),
            )
            try:
                message = new_text_message(
                    payload,
                    media_type="application/json",
                    role=Role.ROLE_USER,
                )
                async for response in client.send_message(
                    SendMessageRequest(message=message)
                ):
                    if response.HasField("message"):
                        return get_message_text(response.message)
                raise RuntimeError("Specialist returned no direct message.")
            finally:
                await client.close()

        return await asyncio.wait_for(
            perform_call(),
            timeout=remaining_seconds(),
        )

    async def read_observation() -> GameObservation:
        result = await call_mcp("get_game_state", {})
        if result.is_error or result.structured_content is None:
            raise _MissionHalt(
                MissionStopReason.MCP_FAILURE,
                "MCP get_game_state did not return an observation.",
            )
        try:
            observation = GameObservation.model_validate(result.structured_content)
        except Exception as exc:
            raise _MissionHalt(
                MissionStopReason.MCP_FAILURE,
                "MCP returned an invalid observation contract.",
            ) from exc
        if observation.game_id != request.game_id:
            raise _MissionHalt(
                MissionStopReason.MCP_FAILURE,
                "Requested game_id does not match the MCP game.",
            )
        return observation

    async def read_board_map() -> BoardMap:
        result = await call_mcp("get_board_map", {})
        if result.is_error or result.structured_content is None:
            raise _MissionHalt(
                MissionStopReason.MCP_FAILURE,
                "MCP get_board_map did not return a board map.",
            )
        try:
            return BoardMap.model_validate(result.structured_content)
        except Exception as exc:
            raise _MissionHalt(
                MissionStopReason.MCP_FAILURE,
                "MCP returned an invalid board map contract.",
            ) from exc

    def reserve_specialist_calls() -> None:
        if cancellation is not None and cancellation.is_set():
            raise _MissionHalt(
                MissionStopReason.CANCELLED,
                "Cancellation requested; no new call was started.",
            )
        if counters["call_count"] + 2 > request.call_budget:
            raise _MissionHalt(
                MissionStopReason.CALL_BUDGET,
                "Mission budget cannot cover both specialist calls.",
            )
        remaining_seconds()
        counters["call_count"] += 2
        counters["route_agent_calls"] += 1
        counters["risk_agent_calls"] += 1

    async def request_assessments(
        observation: GameObservation,
        board_map: BoardMap,
    ) -> tuple[RouteAssessment, RiskAssessment]:
        analysis_request = RiskAnalysisRequest(
            observation=observation,
            board_map=board_map,
        ).model_dump_json()
        reserve_specialist_calls()
        try:
            route_json, risk_json = await asyncio.gather(
                call_specialist(
                    str(settings.route_planner_url),
                    analysis_request,
                ),
                call_specialist(
                    str(settings.risk_analyst_url),
                    analysis_request,
                ),
            )
        except _MissionHalt:
            raise
        except TimeoutError as exc:
            if time.monotonic() >= deadline:
                raise _MissionHalt(
                    MissionStopReason.DEADLINE,
                    "Mission deadline elapsed during specialist analysis.",
                ) from exc
            raise _MissionHalt(
                MissionStopReason.SPECIALIST_FAILURE,
                "Route or risk specialist request timed out.",
            ) from exc
        except Exception as exc:
            raise _MissionHalt(
                MissionStopReason.SPECIALIST_FAILURE,
                "Route or risk specialist request failed.",
            ) from exc
        try:
            return (
                RouteAssessment.model_validate_json(route_json),
                RiskAssessment.model_validate_json(risk_json),
            )
        except Exception as exc:
            raise _MissionHalt(
                MissionStopReason.INVALID_ASSESSMENT,
                "A specialist returned an invalid assessment contract.",
            ) from exc

    def validate_receipt(
        raw: object,
        *,
        command_id: str,
        action: Action,
        previous: GameObservation,
    ) -> ActionReceipt:
        try:
            receipt = ActionReceipt.model_validate(raw)
        except Exception as exc:
            raise _MissionHalt(
                MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                "Action response did not contain a valid receipt.",
            ) from exc
        if (
            receipt.command_id != command_id
            or receipt.game_id != previous.game_id
            or receipt.action != action
            or receipt.previous_version != previous.version
            or receipt.new_version != previous.version + 1
            or receipt.observation.game_id != previous.game_id
            or receipt.observation.version != receipt.new_version
        ):
            raise _MissionHalt(
                MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                "Action receipt did not match the submitted command.",
            )
        return receipt

    async def lookup_receipt(
        command_id: str,
        *,
        action: Action,
        previous: GameObservation,
    ) -> ActionReceipt:
        result = await call_mcp(
            "get_action_receipt",
            {"command_id": command_id},
        )
        if result.is_error or result.structured_content is None:
            raise _MissionHalt(
                MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                "MCP could not reconcile the action receipt.",
            )
        return validate_receipt(
            result.structured_content,
            command_id=command_id,
            action=action,
            previous=previous,
        )

    try:
        initial = await read_observation()
        current = initial
        if current.done:
            stop_reason = MissionStopReason.TERMINAL
        else:
            board_map = await read_board_map()

            while confirmed_turns < request.max_turns:
                if current.done:
                    stop_reason = MissionStopReason.TERMINAL
                    break

                stale_retries = 0
                while True:
                    decision_started = time.monotonic()
                    routes: RouteAssessment | None = None
                    risks: RiskAssessment | None = None
                    if request.execution_mode == ExecutionMode.MULTI_AGENT:
                        routes, risks = await request_assessments(
                            current,
                            board_map,
                        )
                    elif request.execution_mode == ExecutionMode.INLINE_ANALYSIS:
                        routes = plan_routes(current, board_map)
                        risks = assess_risk(current, board_map)

                    try:
                        decision = choose_action(
                            observation=current,
                            board_map=board_map,
                            execution_mode=request.execution_mode,
                            objective=request.objective,
                            routes=routes,
                            risks=risks,
                            max_acceptable_risk=request.max_acceptable_risk,
                        )
                    except RiskThresholdError as exc:
                        raise _MissionHalt(
                            MissionStopReason.RISK_THRESHOLD,
                            str(exc),
                        ) from exc
                    except NoRouteError as exc:
                        raise _MissionHalt(
                            MissionStopReason.NO_ROUTE,
                            str(exc),
                        ) from exc
                    except AssessmentError as exc:
                        raise _MissionHalt(
                            MissionStopReason.INVALID_ASSESSMENT,
                            str(exc),
                        ) from exc

                    command_id = str(uuid4())
                    action_arguments = {
                        "action": decision.action.value,
                        "expected_version": current.version,
                        "command_id": command_id,
                    }
                    try:
                        action_result = await call_mcp(
                            "apply_action",
                            action_arguments,
                        )
                    except _MissionHalt:
                        raise
                    except Exception as action_error:
                        try:
                            receipt = await lookup_receipt(
                                command_id,
                                action=decision.action,
                                previous=current,
                            )
                        except Exception as receipt_error:
                            decisions.append(
                                TurnDecision(
                                    turn=confirmed_turns + 1,
                                    observed_version=current.version,
                                    command_id=command_id,
                                    action=decision.action,
                                    committed=False,
                                    target_food=(
                                        decision.route.target_food
                                        if decision.route
                                        else None
                                    ),
                                    route_distance=(
                                        decision.route.distance
                                        if decision.route
                                        else None
                                    ),
                                    expected_food_reward=(
                                        decision.route.expected_food_reward
                                        if decision.route
                                        else None
                                    ),
                                    death_probability=(
                                        decision.risk.death_probability
                                        if decision.risk
                                        else None
                                    ),
                                    reason=decision.reason,
                                    decision_latency_ms=(
                                        time.monotonic() - decision_started
                                    )
                                    * 1000,
                                )
                            )
                            failures.append(
                                "Action call failed and receipt lookup could not "
                                f"reconcile it ({type(action_error).__name__}; "
                                f"{type(receipt_error).__name__})."
                            )
                            raise _MissionHalt(
                                MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                                "Action outcome is unknown; no new command was sent.",
                            ) from receipt_error

                    else:
                        if action_result.is_error:
                            error_text = str(action_result.content).lower()
                            if "stale game version" in error_text:
                                counters["stale_conflicts"] += 1
                                if stale_retries >= 1:
                                    raise _MissionHalt(
                                        MissionStopReason.STALE_CONFLICT,
                                        "MCP rejected a second stale action attempt.",
                                    )
                                stale_retries += 1
                                current = await read_observation()
                                if current.done:
                                    stop_reason = MissionStopReason.TERMINAL
                                    break
                                continue
                            if "illegal action" in error_text:
                                counters["invalid_actions"] += 1
                            raise _MissionHalt(
                                MissionStopReason.MCP_FAILURE,
                                "MCP rejected the selected action.",
                            )
                        if action_result.structured_content is None:
                            try:
                                receipt = await lookup_receipt(
                                    command_id,
                                    action=decision.action,
                                    previous=current,
                                )
                            except Exception as exc:
                                raise _MissionHalt(
                                    MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                                    "MCP returned no receipt and lookup failed.",
                                ) from exc
                        else:
                            try:
                                receipt = validate_receipt(
                                    action_result.structured_content,
                                    command_id=command_id,
                                    action=decision.action,
                                    previous=current,
                                )
                            except _MissionHalt:
                                try:
                                    receipt = await lookup_receipt(
                                        command_id,
                                        action=decision.action,
                                        previous=current,
                                    )
                                except Exception as exc:
                                    raise _MissionHalt(
                                        MissionStopReason.ACTION_OUTCOME_UNKNOWN,
                                        "Receipt validation failed and lookup "
                                        "could not reconcile the action.",
                                    ) from exc

                    decisions.append(
                        TurnDecision(
                            turn=confirmed_turns + 1,
                            observed_version=current.version,
                            command_id=command_id,
                            action=decision.action,
                            committed=True,
                            target_food=(
                                decision.route.target_food
                                if decision.route
                                else None
                            ),
                            route_distance=(
                                decision.route.distance
                                if decision.route
                                else None
                            ),
                            expected_food_reward=(
                                decision.route.expected_food_reward
                                if decision.route
                                else None
                            ),
                            death_probability=(
                                decision.risk.death_probability
                                if decision.risk
                                else None
                            ),
                            reason=decision.reason,
                            decision_latency_ms=(
                                time.monotonic() - decision_started
                            )
                            * 1000,
                        )
                    )
                    confirmed_turns += 1
                    current = receipt.observation
                    break

                if current.done or stop_reason == MissionStopReason.TERMINAL:
                    stop_reason = MissionStopReason.TERMINAL
                    break
            else:
                stop_reason = MissionStopReason.MAX_TURNS

    except _MissionHalt as halt:
        stop_reason = halt.reason
        if halt.reason in {
            MissionStopReason.SPECIALIST_FAILURE,
            MissionStopReason.INVALID_ASSESSMENT,
            MissionStopReason.MCP_FAILURE,
            MissionStopReason.STALE_CONFLICT,
            MissionStopReason.ACTION_OUTCOME_UNKNOWN,
        }:
            failures.append(str(halt))
    except TimeoutError as exc:
        stop_reason = MissionStopReason.DEADLINE
        failures.append(f"Mission call timed out ({type(exc).__name__}).")
    except Exception as exc:
        stop_reason = MissionStopReason.MCP_FAILURE
        failures.append(f"Mission failed ({type(exc).__name__}).")

    elapsed = time.monotonic() - started_at
    return MissionReport(
        mission_id=request.mission_id,
        game_id=request.game_id,
        objective=request.objective,
        execution_mode=request.execution_mode,
        stop_reason=stop_reason,
        outcome=_outcome(current),
        progress=MissionProgress(
            initial=(
                MissionSnapshot(
                    version=initial.version,
                    score=initial.score,
                    food_remaining=initial.items.food_remaining,
                )
                if initial is not None
                else None
            ),
            final=(
                MissionSnapshot(
                    version=current.version,
                    score=current.score,
                    food_remaining=current.items.food_remaining,
                )
                if current is not None
                else None
            ),
            turns_completed=confirmed_turns,
        ),
        metrics=MissionExecutionMetrics(
            calls=MissionCallMetrics(
                mcp_reads=counters["mcp_reads"],
                mcp_actions=counters["mcp_actions"],
                receipt_lookups=counters["receipt_lookups"],
                route_agent_calls=counters["route_agent_calls"],
                risk_agent_calls=counters["risk_agent_calls"],
            ),
            stale_conflicts=counters["stale_conflicts"],
            invalid_actions=counters["invalid_actions"],
            elapsed_seconds=elapsed,
        ),
        decisions=decisions,
        failures=failures,
    )


def _outcome(
    observation: GameObservation | None,
) -> Literal["win", "loss", "ongoing", "unknown"]:
    if observation is None:
        return "unknown"
    if observation.status == GameStatus.WIN:
        return "win"
    if observation.status == GameStatus.LOSS:
        return "loss"
    return "ongoing"
