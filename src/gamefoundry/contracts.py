from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Action(StrEnum):
    NORTH = "North"
    SOUTH = "South"
    EAST = "East"
    WEST = "West"
    STOP = "Stop"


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
