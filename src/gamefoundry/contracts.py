from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Action(StrEnum):
    NORTH = "North"
    SOUTH = "South"
    EAST = "East"
    WEST = "West"
    STOP = "Stop"


class GameObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    game_id: str
    version: int
    player_position: tuple[float, float]
    player_direction: Action
    ghost_positions: list[tuple[float, float]]
    ghost_directions: list[Action]
    ghost_scared_timers: list[int]
    ghost_policy: Literal["RandomGhost"]
    food_positions: list[tuple[int, int]]
    capsule_positions: list[tuple[int, int]]
    food_remaining: int
    score: float
    legal_actions: list[Action]
    done: bool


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
    distance: int
    path: list[tuple[int, int]]
    expected_food_reward: int = 1


class RouteAssessment(BaseModel):
    game_id: str
    observed_version: int
    candidates: list[RouteCandidate]
    method: str = "breadth_first_search"
    method_version: str = "1"
