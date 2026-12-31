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

from gamefoundry.contracts import Action, ActionReceipt, BoardMap, GameObservation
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
                "visits_since_food": visits[destination],
                "nearest_food_distance": route.distance if route else None,
                "target_food": route.target_food if route else None,
                "route_preview": route.path[:5] if route else [],
                "one_turn_death_probability": risks[action],
            }
        )

    # Survival guardrail: when modeled zero-risk moves exist, do not choose
    # positive-risk moves. If every move has risk, keep all choices available.
    zero_risk = [c for c in candidates if c["one_turn_death_probability"] == 0.0]
    allowed = zero_risk or candidates
    # After two consecutive turns without food, prefer least-visited cells
    # within the risk-eligible set. Never ban a necessary backtrack outright.
    if stalled_turns >= 2 and zero_risk:
        min_visits = min(c["visits_since_food"] for c in allowed)
        allowed = [c for c in allowed if c["visits_since_food"] == min_visits]

    return {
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


async def play_game(
    call_tool: ToolCall,
    choose_move: ChooseMove,
    *,
    objective: str,
    max_turns: int | None = None,
) -> GameObservation:
    """Play until a terminal state, unless an explicit turn cap is requested."""
    if max_turns is not None and max_turns < 1:
        raise ValueError("max_turns must be positive.")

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
        evidence = build_evidence(
            observation, board, objective, list(recent_moves), visits, stalled_turns
        )
        choice = await choose_move(evidence)
        if choice.action not in observation.player.legal_actions:
            raise ValueError(f"LLM selected illegal action: {choice.action.value}")
        if choice.action.value not in evidence["allowed_actions"]:
            raise ValueError(f"LLM selected guardrail-blocked action: {choice.action.value}")

        command_id = str(uuid4())
        # Keep the ID visible even if the request times out after committing.
        print(
            f"v{observation.version}: {choice.action.value} — {choice.reason} "
            f"[command_id={command_id}]",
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
        if food_collected > 0:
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
                    "Choose exactly one action from allowed_actions to pursue the objective. "
                    "Use the supplied candidate facts; do not infer alternate routes or invent food. "
                    "Prefer immediate food collection, then a short path to food, and consider ghosts "
                    "and capsules. scared_timer=0 means an active ghost, not a scared ghost. "
                    "Zero modeled death probability covers only this turn. "
                    "Avoid unnecessary Stop and revisiting cells without food. "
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
                call_tool, choose_move, objective=objective, max_turns=max_turns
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
    args = parser.parse_args()
    if not args.model.strip() or "cloud" in args.model.lower():
        parser.error("Use a locally installed, non-cloud Ollama model.")
    if args.max_turns is not None and not 1 <= args.max_turns <= 1000:
        parser.error("An explicit turn cap must be 1–1000.")
    if args.deadline_seconds is not None and not 0 < args.deadline_seconds <= 3600:
        parser.error("An explicit deadline must be greater than zero and at most 3600 seconds.")
    asyncio.run(run(args.model, args.objective, args.max_turns, args.deadline_seconds))


if __name__ == "__main__":
    main()
