"""Finite-horizon Monte Carlo using the locally supplied engine transitions."""
from collections import deque
from copy import deepcopy
from math import inf
from random import Random
from typing import Any

from gamefoundry.contracts import Action, RolloutAssessment, RolloutCandidate
from gamefoundry.route_planner import ACTION_DELTAS
from gamefoundry.ghost_chase import chase_targets


Position = tuple[int, int]


class _DiscardExplored(set):
    """The vendor's explored set is search instrumentation, not game state."""

    def add(self, value: Any) -> None:
        # Rollouts need the transitions, not retained search nodes or hashing.
        pass


def _position_after(position, action: str) -> Position:
    dx, dy = ACTION_DELTAS.get(Action(action), (0, 0))
    return int(position[0]) + dx, int(position[1]) + dy


def _nearest_food(start: Position, foods: set[Position], walls: Any) -> float:
    if not foods:
        return 0
    queue = deque([(start, 0)])
    seen = {start}
    while queue:
        (x, y), distance = queue.popleft()
        if (x, y) in foods:
            return distance
        for dx, dy in ACTION_DELTAS.values():
            nx, ny = x + dx, y + dy
            if (
                0 <= nx < walls.width and 0 <= ny < walls.height
                and not walls[nx][ny] and (nx, ny) not in seen
            ):
                seen.add((nx, ny))
                queue.append(((nx, ny), distance + 1))
    return inf


def continuation_action(state: Any) -> str:
    """Cheap deterministic proxy for future player choices, not the live LLM."""
    position = state.getPacmanPosition()
    foods = set(state.getFood().asList())
    capsules = set(state.getCapsules())
    ghosts = state.getGhostStates()
    # A timer of one is dangerous after the ghost moves, unless the
    # player captures it first. Handle that distinction per destination.
    threats = [
        (ghost.getPosition(), ghost.scaredTimer) for ghost in ghosts
        if ghost.scaredTimer <= 1
    ]
    walls = state.getWalls()
    legal = state.getLegalActions(0)
    chase = (
        chase_targets(
            (int(position[0]), int(position[1])),
            tuple(Action(action) for action in legal),
            tuple((ghost.getPosition(), ghost.scaredTimer) for ghost in ghosts),
            walls.width, walls.height, frozenset(walls.asList()), 0.7,
        )
        if any(ghost.scaredTimer > 0 for ghost in ghosts) else {}
    )

    def key(action: str) -> tuple:
        destination = _position_after(position, action)
        ghost_distance = min(
            (
                distance for (x, y), timer in threats
                if (distance := abs(destination[0] - x) + abs(destination[1] - y)) > 0.7
                or timer == 0
            ),
            default=inf,
        )
        # A capsule scares ghosts before collision checks. Otherwise avoid
        # nearby active ghosts before greedily continuing toward food.
        danger = 0 if destination in capsules else (
            2 if ghost_distance <= 0.7 else 1 if ghost_distance <= 1.7 else 0
        )
        target = chase.get(Action(action))
        return (
            danger,
            -ghost_distance if danger else 0,
            not (len(foods) == 1 and destination in foods),
            # Food/win progress outranks optional ghost points. Only a
            # close pursuit breaks a tie between equally good food moves.
            _nearest_food(destination, foods, walls),
            target is None or target.distance_after_move > 1,
            target.distance_after_move if target and target.distance_after_move <= 1 else 0,
            action == "Stop",
            action,
        )

    return min(legal, key=key)


def _turn(state: Any, action: str, rng: Random) -> Any:
    state = state.generateSuccessor(0, action)
    for index in range(1, state.getNumAgents()):
        if state.isWin() or state.isLose():
            break
        # RandomGhost samples uniformly from this engine's legal actions.
        legal = sorted(state.getLegalActions(index))
        if not legal:
            raise RuntimeError("Non-terminal ghost has no legal action.")
        state = state.generateSuccessor(index, rng.choice(legal))
    return state


def estimate_rollouts(
    state: Any,
    *,
    game_id: str,
    version: int,
    horizon_turns: int,
    samples_per_action: int,
    seed: int,
) -> RolloutAssessment:
    """Estimate loss within H turns conditioned on the named continuation policy.

    Caller must serialize access to the engine, whose generateSuccessor records
    states in a class-wide explored set. Only private RNGs are used.
    """
    if not 1 <= horizon_turns <= 8 or not 1 <= samples_per_action <= 128:
        raise ValueError("Rollouts require 1–8 turns and 1–128 samples per action.")
    if state.isWin() or state.isLose():
        raise ValueError("Cannot simulate a terminal game.")

    seeds = Random(seed)
    sample_seeds = [seeds.getrandbits(64) for _ in range(samples_per_action)]
    baseline_food = state.getNumFood()
    baseline_score = state.getScore()
    state_type = type(state)
    explored_before = state_type.explored
    state_type.explored = _DiscardExplored()
    candidates = []
    try:
        # Never pass live state to generateSuccessor, including the first step.
        snapshot = deepcopy(state)
        for action in sorted(snapshot.getLegalActions(0)):
            deaths = wins = food_sum = capture_samples = surviving_captures = ghosts_sum = 0
            score_sum = 0.0
            for sample_seed in sample_seeds:
                simulated = deepcopy(snapshot)
                rng = Random(sample_seed)
                simulated = _turn(simulated, action, rng)
                # The engine resets _eaten at the player move and records
                # all captures through the end of that full turn.
                captures = sum(simulated.data._eaten[1:])
                for _ in range(1, horizon_turns):
                    if simulated.isWin() or simulated.isLose():
                        break
                    simulated = _turn(simulated, continuation_action(simulated), rng)
                    captures += sum(simulated.data._eaten[1:])
                capture_samples += int(captures > 0)
                surviving_captures += int(captures > 0 and not simulated.isLose())
                ghosts_sum += captures
                deaths += int(simulated.isLose())
                wins += int(simulated.isWin())
                food_sum += baseline_food - simulated.getNumFood()
                score_sum += simulated.getScore() - baseline_score
            candidates.append(RolloutCandidate(
                action=Action(action), deaths=deaths, wins=wins,
                mean_food_collected=food_sum / samples_per_action,
                mean_score_delta=score_sum / samples_per_action,
                samples_with_ghost_capture=capture_samples,
                samples_with_surviving_capture=surviving_captures,
                mean_ghosts_eaten=ghosts_sum / samples_per_action,
            ))
    finally:
        state_type.explored = explored_before

    return RolloutAssessment(
        game_id=game_id, observed_version=version, horizon_turns=horizon_turns,
        samples_per_action=samples_per_action, seed=seed, candidates=candidates,
    )
