from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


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


class PlayerObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    position: tuple[float, float]
    direction: Action
    legal_actions: tuple[Action, ...]


class GhostObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    position: tuple[float, float]
    start_position: tuple[float, float]
    direction: Action
    scared_timer: int = Field(ge=0)


class BoardItems(BaseModel):
    model_config = ConfigDict(frozen=True)

    food_positions: tuple[tuple[int, int], ...]
    capsule_positions: tuple[tuple[int, int], ...]

    @property
    def food_remaining(self) -> int:
        return len(self.food_positions)


class GameRules(BaseModel):
    model_config = ConfigDict(frozen=True)

    ghost_policy: Literal["RandomGhost"]
    scared_time_duration: int = Field(gt=0)
    collision_tolerance: float = Field(ge=0)


class GameStatus(StrEnum):
    ONGOING = "ongoing"
    WIN = "win"
    LOSS = "loss"

    @classmethod
    def from_flags(cls, *, won: bool, lost: bool) -> "GameStatus":
        if won and lost:
            raise ValueError("Game cannot be both won and lost.")
        if won:
            return cls.WIN
        if lost:
            return cls.LOSS
        return cls.ONGOING


class GameObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    game_id: str
    version: int = Field(ge=0)
    player: PlayerObservation
    ghosts: tuple[GhostObservation, ...]
    items: BoardItems
    rules: GameRules
    score: float
    status: GameStatus

    @property
    def done(self) -> bool:
        return self.status != GameStatus.ONGOING


class BoardMap(BaseModel):
    model_config = ConfigDict(frozen=True)

    layout_id: str
    width: int
    height: int
    wall_positions: tuple[tuple[int, int], ...]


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


class RolloutCandidate(BaseModel):
    action: Action
    deaths: int = Field(ge=0)
    wins: int = Field(ge=0)
    mean_food_collected: float = Field(ge=0)
    mean_score_delta: float
    samples_with_ghost_capture: int = Field(ge=0)
    samples_with_surviving_capture: int = Field(ge=0)
    mean_ghosts_eaten: float = Field(ge=0)


class RolloutAssessment(BaseModel):
    game_id: str
    observed_version: int = Field(ge=0)
    horizon_turns: int = Field(ge=1, le=8)
    samples_per_action: int = Field(ge=1, le=128)
    seed: int
    continuation_policy: Literal["survive_food_then_opportunistic_capture_v3"] = "survive_food_then_opportunistic_capture_v3"
    candidates: list[RolloutCandidate]

    @model_validator(mode="after")
    def validate_counts(self) -> "RolloutAssessment":
        if len({c.action for c in self.candidates}) != len(self.candidates):
            raise ValueError("Duplicate rollout action.")
        if any(c.deaths + c.wins > self.samples_per_action for c in self.candidates):
            raise ValueError("Rollout terminal counts exceed sample count.")
        if any(c.samples_with_ghost_capture > self.samples_per_action
               for c in self.candidates):
            raise ValueError("Ghost-capture count exceeds sample count.")
        if any(not (
            max(0, c.samples_with_ghost_capture - c.deaths)
            <= c.samples_with_surviving_capture
            <= min(c.samples_with_ghost_capture, self.samples_per_action - c.deaths)
        ) for c in self.candidates):
            raise ValueError("Surviving-capture count conflicts with capture or death count.")
        return self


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


class MissionSnapshot(BaseModel):
    version: int = Field(ge=0)
    score: float
    food_remaining: int = Field(ge=0)


class MissionProgress(BaseModel):
    initial: MissionSnapshot | None
    final: MissionSnapshot | None
    turns_completed: int = Field(ge=0)

    @computed_field
    @property
    def score_delta(self) -> float | None:
        if self.initial is None or self.final is None:
            return None
        return self.final.score - self.initial.score

    @computed_field
    @property
    def food_collected(self) -> int | None:
        if self.initial is None or self.final is None:
            return None
        return self.initial.food_remaining - self.final.food_remaining


class MissionCallMetrics(BaseModel):
    mcp_reads: int = Field(ge=0)
    mcp_actions: int = Field(ge=0)
    receipt_lookups: int = Field(ge=0)
    route_agent_calls: int = Field(ge=0)
    risk_agent_calls: int = Field(ge=0)

    @computed_field
    @property
    def call_count(self) -> int:
        # Receipt lookups are already included in MCP reads.
        return (
            self.mcp_reads
            + self.mcp_actions
            + self.route_agent_calls
            + self.risk_agent_calls
        )


class MissionExecutionMetrics(BaseModel):
    calls: MissionCallMetrics
    stale_conflicts: int = Field(ge=0)
    invalid_actions: int = Field(ge=0)
    elapsed_seconds: float = Field(ge=0.0)


class MissionReport(BaseModel):
    mission_id: str
    game_id: str
    objective: MissionObjective
    execution_mode: ExecutionMode
    stop_reason: MissionStopReason
    outcome: Literal["win", "loss", "ongoing", "unknown"]
    progress: MissionProgress
    metrics: MissionExecutionMetrics
    decisions: list[TurnDecision]
    failures: list[str]
