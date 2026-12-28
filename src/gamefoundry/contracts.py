from enum import StrEnum
from pydantic import BaseModel

class Action(StrEnum):
    NORTH = "North"
    SOUTH = "South"
    EAST = "East"
    WEST = "West"
    STOP = "Stop"

class GameObservation(BaseModel):
    player_position: tuple[float, float]
    ghost_positions: list[tuple[float, float]]
    food_remaining: int
    score: float
    legal_actions: list[Action]
    done: bool
