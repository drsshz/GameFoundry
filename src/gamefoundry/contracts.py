from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Action(StrEnum):
    NORTH = "North"
    SOUTH = "South"
    EAST = "East"
    WEST = "West"
    STOP = "Stop"


class MissionObjective(StrEnum):
    SURVIVAL_FIRST = "survival_first"
    SCORE_FIRST = "score_first"


class ExecutionMode(StrEnum):
    MULTI_AGENT = "multi_agent"
    INLINE_ANALYSIS = "inline_analysis"
    MCP_BASELINE = "mcp_baseline"


class MissionStopReason(StrEnum):
    TERMINAL = "terminal"
    MAX_TURNS = "max_turns"
    CALL_BUDGET = "call_budget"
    DEADLINE = "deadline"
    CANCELLED = "cancelled"
    RISK_THRESHOLD = "risk_threshold_exceeded"
    NO_ROUTE = "no_route_available"
    SPECIALIST_FAILURE = "specialist_failure"
    INVALID_ASSESSMENT = "invalid_assessment"
    MCP_FAILURE = "mcp_failure"
    STALE_CONFLICT = "stale_conflict"
    ACTION_OUTCOME_UNKNOWN = "action_outcome_unknown"


class GameObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    game_id: str
    version: int
    player_position: tuple[float, float]
    player_direction: Action
    ghost_positions: list[tuple[float, float]]
    ghost_start_positions: list[tuple[float, float]]
    ghost_directions: list[Action]
    ghost_scared_timers: list[int]
    ghost_policy: Literal["RandomGhost"]
    scared_time_duration: int
    collision_tolerance: float
    food_positions: list[tuple[int, int]]
    capsule_positions: list[tuple[int, int]]
    food_remaining: int
    score: float
    legal_actions: list[Action]
    done: bool
    won: bool = False
    lost: bool = False


class BoardMap(BaseModel):
    model_config = ConfigDict(frozen=True)

    layout_id: str
    width: int
    height: int
    wall_positions: list[tuple[int, int]]


class ActionReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    command_id: str
    game_id: str
    previous_version: int
    new_version: int
    action: Action
    observation: GameObservation


class RouteCandidate(BaseModel):
    first_action: Action
    target_food: tuple[int, int]
    distance: int = Field(ge=0)
    path: list[tuple[int, int]]
    expected_food_reward: int = Field(default=1, ge=0)


class RouteAssessment(BaseModel):
    game_id: str
    observed_version: int
    candidates: list[RouteCandidate]
    method: str = "breadth_first_search"
    method_version: str = "1"


class ActionRisk(BaseModel):
    action: Action
    death_probability: float = Field(ge=0.0, le=1.0)
    evaluated_sequences: int = Field(ge=1)
    lethal_sequences: int = Field(ge=0)


class RiskAssessment(BaseModel):
    game_id: str
    observed_version: int
    horizon_turns: int
    candidates: list[ActionRisk]
    ghost_policy: Literal["RandomGhost"]
    method: str = "exact_one_turn_enumeration"
    method_version: str = "1"
    assumptions: list[str]


class RiskAnalysisRequest(BaseModel):
    observation: GameObservation
    board_map: BoardMap


class MissionRequest(BaseModel):
    mission_id: str = Field(min_length=1, max_length=128)
    game_id: str = Field(min_length=1, max_length=128)
    objective: MissionObjective = MissionObjective.SURVIVAL_FIRST
    execution_mode: ExecutionMode = ExecutionMode.MULTI_AGENT
    max_turns: int = Field(default=25, ge=1, le=100)
    call_budget: int = Field(default=128, ge=3, le=1000)
    deadline_seconds: float = Field(default=120.0, gt=0.0, le=3600.0)
    max_acceptable_risk: float = Field(default=0.0, ge=0.0, le=1.0)


class TurnDecision(BaseModel):
    turn: int = Field(ge=1)
    observed_version: int = Field(ge=0)
    command_id: str
    action: Action
    committed: bool
    target_food: tuple[int, int] | None = None
    route_distance: int | None = Field(default=None, ge=0)
    expected_food_reward: int | None = Field(default=None, ge=0)
    death_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str
    decision_latency_ms: float = Field(ge=0.0)


class MissionReport(BaseModel):
    mission_id: str
    game_id: str
    objective: MissionObjective
    execution_mode: ExecutionMode
    stop_reason: MissionStopReason
    outcome: Literal["win", "loss", "ongoing", "unknown"]
    initial_version: int | None
    final_version: int | None
    initial_score: float | None
    final_score: float | None
    score_delta: float | None
    initial_food_remaining: int | None
    final_food_remaining: int | None
    food_collected: int | None
    turns_completed: int = Field(ge=0)
    call_count: int = Field(ge=0)
    mcp_reads: int = Field(ge=0)
    mcp_actions: int = Field(ge=0)
    receipt_lookups: int = Field(ge=0)
    stale_conflicts: int = Field(ge=0)
    invalid_actions: int = Field(ge=0)
    route_agent_calls: int = Field(ge=0)
    risk_agent_calls: int = Field(ge=0)
    elapsed_seconds: float = Field(ge=0.0)
    decisions: list[TurnDecision]
    failures: list[str]
