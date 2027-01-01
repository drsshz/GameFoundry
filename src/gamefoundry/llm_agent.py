"""One local LLM player: MCP owns state, algorithms supply evidence."""
import argparse
import asyncio
import json
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from gamefoundry.contracts import (
    Action, ActionReceipt, BoardMap, GameObservation, RolloutAssessment,
)
from gamefoundry.ghost_chase import chase_targets
from gamefoundry.risk_analyzer import assess_risk
from gamefoundry.route_planner import ACTION_DELTAS, plan_routes


class MoveChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    reason: str = Field(min_length=1, max_length=240)


ToolCall = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
ChooseMove = Callable[[dict[str, Any]], Awaitable[MoveChoice]]


def build_evidence(
    observation: GameObservation,
    board: BoardMap,
    objective: str,
    recent_moves: list[dict[str, Any]],
    visits_since_food: Counter[tuple[int, int]] | None = None,
    stalled_turns: int = 0,
    rollout: RolloutAssessment | None = None,
) -> dict[str, Any]:
    """Compute facts and bounded guardrails; the model selects an allowed move."""
    routes = {
        candidate.first_action: candidate
        for candidate in plan_routes(observation, board).candidates
    }
    risks = {
        candidate.action: candidate.death_probability
        for candidate in assess_risk(observation, board).candidates
    }
    visits = visits_since_food if visits_since_food is not None else Counter()
    foods = set(observation.items.food_positions)
    player_x, player_y = map(int, observation.player.position)
    chase = chase_targets(
        (player_x, player_y), observation.player.legal_actions,
        tuple((ghost.position, ghost.scared_timer) for ghost in observation.ghosts),
        board.width, board.height, frozenset(board.wall_positions),
        observation.rules.collision_tolerance,
    )
    candidates = []
    for action in observation.player.legal_actions:
        dx, dy = ACTION_DELTAS.get(action, (0, 0))
        destination = (player_x + dx, player_y + dy)
        route = routes.get(action)
        candidates.append(
            {
                "action": action.value,
                "next_position": destination,
                "collects_food_now": destination in foods,
                "collects_capsule_now": destination in observation.items.capsule_positions,
                "wins_now": len(foods) == 1 and destination in foods,
                "visits_since_food": visits[destination],
                "nearest_food_distance": route.distance if route else None,
                "target_food": route.target_food if route else None,
                "route_preview": route.path[:5] if route else [],
                "one_turn_death_probability": risks[action],
            }
        )
        target = chase.get(action)
        if target is not None:
            candidates[-1]["scared_ghost_target"] = {
                "ghost_index": target.ghost_index,
                "distance_after_move": target.distance_after_move,
                "scared_timer": target.scared_timer,
                "capture_now": target.capture_now,
            }

    if rollout is not None:
        estimates = {candidate.action: candidate for candidate in rollout.candidates}
        if (
            rollout.game_id != observation.game_id
            or rollout.observed_version != observation.version
            or set(estimates) != set(observation.player.legal_actions)
        ):
            raise ValueError("Rollout assessment does not match the observed game.")
        for candidate in candidates:
            estimate = estimates[Action(candidate["action"])]
            candidate.update({
                "rollout_death_probability": estimate.deaths / rollout.samples_per_action,
                "rollout_deaths": estimate.deaths,
                "rollout_mean_food_collected": estimate.mean_food_collected,
                "rollout_wins": estimate.wins,
                "rollout_win_probability": estimate.wins / rollout.samples_per_action,
                "rollout_capture_probability": estimate.samples_with_ghost_capture / rollout.samples_per_action,
                "rollout_surviving_capture_probability": (
                    estimate.samples_with_surviving_capture / rollout.samples_per_action
                ),
                "rollout_mean_ghosts_eaten": estimate.mean_ghosts_eaten,
                "rollout_mean_score_delta": estimate.mean_score_delta,
            })

    # Survival guardrail: when modeled zero-risk moves exist, do not choose
    # positive-risk moves. If every move has risk, keep all choices available.
    zero_risk = [c for c in candidates if c["one_turn_death_probability"] == 0.0]
    allowed = zero_risk or candidates
    # Ghost pursuit is evidence, never an action filter or a new mission.
    # Anti-stall filtering must not force a riskier or less productive move.
    if stalled_turns >= 2 and zero_risk:
        if rollout is not None:
            def better_unvisited(alternative: dict[str, Any], current: dict[str, Any]) -> bool:
                return (
                    alternative["visits_since_food"] < current["visits_since_food"]
                    and alternative["rollout_deaths"] <= current["rollout_deaths"]
                    and alternative["rollout_wins"] >= current["rollout_wins"]
                    and alternative["rollout_mean_food_collected"] >= current["rollout_mean_food_collected"]
                    and alternative["collects_food_now"] >= current["collects_food_now"]
                    and alternative["collects_capsule_now"] >= current["collects_capsule_now"]
                    and alternative["wins_now"] >= current["wins_now"]
                    and alternative["rollout_surviving_capture_probability"]
                        >= current["rollout_surviving_capture_probability"]
                )

            allowed = [
                current for current in zero_risk
                if not any(better_unvisited(other, current) for other in zero_risk)
            ]
        else:
            min_visits = min(c["visits_since_food"] for c in zero_risk)
            allowed = [
                c for c in zero_risk
                if c["visits_since_food"] == min_visits
                or c["collects_food_now"] or c["collects_capsule_now"]
            ]

    evidence = {
        "objective": objective,
        "observation": {
            "version": observation.version,
            "player": observation.player.model_dump(mode="json"),
            "ghosts": [
                {
                    "position": ghost.position,
                    "direction": ghost.direction.value,
                    "scared_timer": ghost.scared_timer,
                    "is_scared": ghost.scared_timer > 0,
                }
                for ghost in observation.ghosts
            ],
            "food_remaining": observation.items.food_remaining,
            "capsule_positions": observation.items.capsule_positions,
            "score": observation.score,
        },
        "candidates": candidates,
        "allowed_actions": [c["action"] for c in allowed],
        "turns_without_food": stalled_turns,
        "recent_moves": recent_moves,
    }
    if rollout is not None:
        evidence["rollout"] = {
            "horizon_turns": rollout.horizon_turns,
            "samples_per_action": rollout.samples_per_action,
            "continuation_policy": rollout.continuation_policy,
        }
    return evidence


async def play_game(
    call_tool: ToolCall,
    choose_move: ChooseMove,
    *,
    objective: str,
    max_turns: int | None = None,
    lookahead_turns: int = 5,
    rollout_samples: int = 64,
) -> GameObservation:
    """Play until a terminal state, unless an explicit turn cap is requested."""
    if max_turns is not None and max_turns < 1:
        raise ValueError("max_turns must be positive.")
    if not 0 <= lookahead_turns <= 8 or not 1 <= rollout_samples <= 128:
        raise ValueError("Use 0–8 lookahead turns and 1–128 rollout samples.")

    observation = GameObservation.model_validate(
        await call_tool("get_game_state", {})
    )
    if observation.done:
        return observation

    board = BoardMap.model_validate(await call_tool("get_board_map", {}))
    recent_moves: deque[dict[str, Any]] = deque(maxlen=8)
    visits: Counter[tuple[int, int]] = Counter({tuple(map(int, observation.player.position)): 1})
    stalled_turns = 0
    turns_completed = 0

    while not observation.done and (
        max_turns is None or turns_completed < max_turns
    ):
        rollout = None
        if lookahead_turns:
            rollout = RolloutAssessment.model_validate(await call_tool(
                "evaluate_actions",
                {
                    "expected_game_id": observation.game_id,
                    "expected_version": observation.version,
                    "horizon_turns": lookahead_turns,
                    "samples_per_action": rollout_samples,
                },
            ))
            if (
                rollout.horizon_turns != lookahead_turns
                or rollout.samples_per_action != rollout_samples
            ):
                raise ValueError("Unexpected rollout horizon or sample count.")
        evidence = build_evidence(
            observation, board, objective, list(recent_moves), visits, stalled_turns,
            rollout,
        )
        choice = await choose_move(evidence)
        if choice.action not in observation.player.legal_actions:
            raise ValueError(f"LLM selected illegal action: {choice.action.value}")
        if choice.action.value not in evidence["allowed_actions"]:
            raise ValueError(f"LLM selected guardrail-blocked action: {choice.action.value}")

        command_id = str(uuid4())
        rollout_note = ""
        if rollout is not None:
            estimate = next(c for c in rollout.candidates if c.action == choice.action)
            rollout_note = (
                f" [rollout={rollout.horizon_turns}t "
                f"deaths={estimate.deaths}/{rollout.samples_per_action} "
                f"captures={estimate.samples_with_ghost_capture}/{rollout.samples_per_action} "
                f"surviving_captures={estimate.samples_with_surviving_capture}/{rollout.samples_per_action}]"
            )
        # Keep the ID visible even if the request times out after committing.
        selected = next(c for c in evidence["candidates"] if c["action"] == choice.action.value)
        mode_note = " [GHOST OPPORTUNITY]" if "scared_ghost_target" in selected else ""
        print(
            f"v{observation.version}: {choice.action.value} — {choice.reason} "
            f"[command_id={command_id}]{rollout_note}{mode_note}",
            flush=True,
        )
        try:
            receipt = ActionReceipt.model_validate(
                await call_tool(
                    "apply_action",
                    {
                        "action": choice.action.value,
                        "expected_version": observation.version,
                        "command_id": command_id,
                    },
                )
            )
            if (
                receipt.command_id != command_id
                or receipt.action != choice.action
                or receipt.game_id != observation.game_id
                or receipt.previous_version != observation.version
                or receipt.new_version != observation.version + 1
                or receipt.observation.game_id != observation.game_id
                or receipt.observation.version != receipt.new_version
            ):
                raise ValueError("Receipt does not match the submitted command.")
        except asyncio.CancelledError:
            print(f"Action outcome unconfirmed; inspect receipt {command_id}.", flush=True)
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Action outcome unconfirmed; inspect receipt {command_id}. "
                "No automatic retry was made."
            ) from exc

        food_collected = observation.items.food_remaining - receipt.observation.items.food_remaining
        capsule_collected = (
            len(observation.items.capsule_positions)
            > len(receipt.observation.items.capsule_positions)
        )
        if food_collected > 0 or capsule_collected:
            visits.clear()
            stalled_turns = 0
        else:
            stalled_turns += 1
        visits[tuple(map(int, receipt.observation.player.position))] += 1
        recent_moves.append(
            {
                "position": observation.player.position,
                "action": choice.action.value,
                "next_position": receipt.observation.player.position,
                "food_collected": food_collected,
                "capsule_collected": capsule_collected,
                "score_delta": receipt.observation.score - observation.score,
            }
        )
        observation = receipt.observation
        turns_completed += 1

    return observation


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _ollama_choice(model: str, evidence: dict[str, Any]) -> MoveChoice:
    """Use Ollama's local structured-output REST endpoint, no hosted API."""
    schema = MoveChoice.model_json_schema()
    schema["properties"]["action"] = {
        "type": "string",
        "enum": evidence.get(
            "allowed_actions", [candidate["action"] for candidate in evidence["candidates"]]
        ),
    }
    payload = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0, "num_predict": 256},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Choose exactly one action from allowed_actions to pursue the supplied objective. "
                    "For a win mission, clearing all food while staying alive is the goal. "
                    "If an allowed move wins_now, take it for a win mission. "
                    "Do not replace the objective with a ghost-chasing mission. "
                    "Use the supplied evidence; do not invent routes, food, or safety. "
                    + (
                        "Compare exact one-turn death risk and rollout death probabilities first. "
                        "These sampled estimates assume a heuristic future policy, not guaranteed safety. "
                        "Among similarly safe moves prefer rollout wins, food collected, immediate food, "
                        "and progress along short food routes. Consider helpful capsules. "
                        "Scared ghosts are optional bonus opportunities. A capture can be followed by death: "
                        "use rollout_surviving_capture_probability, not raw capture probability or score alone. "
                        "Never take extra death risk or sacrifice meaningful food progress merely for ghost points. "
                        "If capture probability is zero within the horizon, do not detour just to pursue a distant ghost. "
                        if "rollout" in evidence else
                        "Compare one-turn death risk, immediate food and routes toward food. "
                        "Without rollout evidence, consider a nearby scared ghost only if it does not "
                        "delay mission progress or add immediate risk. "
                    )
                    + "scared_timer=0 means an active ghost. A scared ghost can move and its timer expires; "
                    "an eaten ghost respawns active. ghost_index is one-based. "
                    "Re-evaluate every move; avoid unnecessary Stop and repeated cells without food progress. "
                    "Return JSON with action and a factual rationale of at most 120 characters."
                ),
            },
            {"role": "user", "content": json.dumps(evidence)},
        ],
    }
    # Qwen3 supports disabling thinking for a bounded structured response.
    if model.lower().split(":", 1)[0] == "qwen3":
        payload["think"] = False
    request = Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Do not use environment proxies or follow redirects away from loopback.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=120) as response:
        result = json.load(response)
    if result.get("done") is not True:
        raise ValueError("Ollama did not complete the response.")
    return MoveChoice.model_validate_json(result["message"]["content"])


async def run(
    model: str,
    objective: str,
    max_turns: int | None = None,
    deadline: float | None = None,
    lookahead_turns: int = 5,
    rollout_samples: int = 64,
) -> None:
    # Preserve the SDK API already used by the repository's MCP smoke scripts.
    from mcp import Client
    from gamefoundry.settings import settings

    async def choose_move(evidence: dict[str, Any]) -> MoveChoice:
        return await asyncio.to_thread(_ollama_choice, model, evidence)

    async with asyncio.timeout(deadline):
        async with Client(str(settings.mcp_server_url)) as client:
            async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
                # Bound each operation even when the overall game is uncapped.
                async with asyncio.timeout(30):
                    result = await client.call_tool(name, arguments)
                if result.is_error or not isinstance(result.structured_content, dict):
                    raise RuntimeError(f"MCP tool failed: {name}")
                return result.structured_content

            final = await play_game(
                call_tool, choose_move, objective=objective, max_turns=max_turns,
                lookahead_turns=lookahead_turns, rollout_samples=rollout_samples,
            )

    print(
        f"Status={final.status.value}, version={final.version}, "
        f"score={final.score}, food_remaining={final.items.food_remaining}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Name of an installed local Ollama model")
    parser.add_argument("--objective", default="Win the game by collecting food while surviving.")
    parser.add_argument(
        "--max-turns", type=int, default=None,
        help="Optional turn cap for experiments (default: play until win/loss)",
    )
    parser.add_argument(
        "--deadline-seconds", type=float, default=None,
        help="Optional total mission deadline (default: none)",
    )
    parser.add_argument("--lookahead-turns", type=int, default=5,
                        help="Monte Carlo horizon; 0 disables rollouts (baseline)")
    parser.add_argument("--rollout-samples", type=int, default=64,
                        help="Samples per legal action (1–128)")
    args = parser.parse_args()
    if not args.model.strip() or "cloud" in args.model.lower():
        parser.error("Use a locally installed, non-cloud Ollama model.")
    if args.max_turns is not None and not 1 <= args.max_turns <= 1000:
        parser.error("An explicit turn cap must be 1–1000.")
    if args.deadline_seconds is not None and not 0 < args.deadline_seconds <= 3600:
        parser.error("An explicit deadline must be greater than zero and at most 3600 seconds.")
    if not 0 <= args.lookahead_turns <= 8 or not 1 <= args.rollout_samples <= 128:
        parser.error("Use 0–8 lookahead turns and 1–128 rollout samples.")
    asyncio.run(run(
        args.model, args.objective, args.max_turns, args.deadline_seconds,
        args.lookahead_turns, args.rollout_samples,
    ))


if __name__ == "__main__":
    main()
