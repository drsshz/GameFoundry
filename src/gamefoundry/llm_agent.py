"""One local LLM player: MCP owns state, algorithms supply evidence."""
import argparse
import asyncio
import json
from collections import deque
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
from gamefoundry.route_planner import plan_routes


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
) -> dict[str, Any]:
    """Compute facts, not the action. The LLM makes the selection."""
    routes = {
        candidate.first_action: candidate
        for candidate in plan_routes(observation, board).candidates
    }
    risks = {
        candidate.action: candidate.death_probability
        for candidate in assess_risk(observation, board).candidates
    }

    return {
        "objective": objective,
        "observation": observation.model_dump(mode="json"),
        "board": board.model_dump(mode="json"),
        "candidates": [
            {
                "action": action.value,
                "nearest_food_distance": (
                    routes[action].distance if action in routes else None
                ),
                "target_food": (
                    routes[action].target_food if action in routes else None
                ),
                "one_turn_death_probability": risks[action],
            }
            for action in observation.player.legal_actions
        ],
        "recent_moves": recent_moves,
    }


async def play_game(
    call_tool: ToolCall,
    choose_move: ChooseMove,
    *,
    objective: str,
    max_turns: int = 25,
) -> GameObservation:
    """Observe, decide, act, observe. Never retry an uncertain mutation."""
    if max_turns < 1:
        raise ValueError("max_turns must be positive.")

    observation = GameObservation.model_validate(
        await call_tool("get_game_state", {})
    )
    if observation.done:
        return observation

    board = BoardMap.model_validate(await call_tool("get_board_map", {}))
    recent_moves: deque[dict[str, Any]] = deque(maxlen=8)

    for _ in range(max_turns):
        if observation.done:
            break

        evidence = build_evidence(observation, board, objective, list(recent_moves))
        choice = await choose_move(evidence)
        if choice.action not in observation.player.legal_actions:
            raise ValueError(f"LLM selected illegal action: {choice.action.value}")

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

        recent_moves.append(
            {
                "position": observation.player.position,
                "action": choice.action.value,
                "score_delta": receipt.observation.score - observation.score,
            }
        )
        observation = receipt.observation

    return observation


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _ollama_choice(model: str, evidence: dict[str, Any]) -> MoveChoice:
    """Use Ollama's local structured-output REST endpoint, no hosted API."""
    schema = MoveChoice.model_json_schema()
    schema["properties"]["action"] = {
        "type": "string",
        "enum": [candidate["action"] for candidate in evidence["candidates"]],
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
                    "You are a maze-game player. Choose exactly one legal move "
                    "to pursue the given objective. Use food distance, one-turn "
                    "risk, ghost/capsule state, and recent moves as evidence. "
                    "Avoid oscillation and unnecessary Stop. Risk is only for "
                    "the next turn, not a long-term guarantee. Return JSON with "
                    "action and a short decision rationale, no other text."
                ),
            },
            {"role": "user", "content": json.dumps(evidence)},
        ],
    }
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


async def run(model: str, objective: str, max_turns: int, deadline: float) -> None:
    # Preserve the SDK API already used by the repository's MCP smoke scripts.
    from mcp import Client
    from gamefoundry.settings import settings

    async def choose_move(evidence: dict[str, Any]) -> MoveChoice:
        return await asyncio.to_thread(_ollama_choice, model, evidence)

    async with asyncio.timeout(deadline):
        async with Client(str(settings.mcp_server_url)) as client:
            async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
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
    parser.add_argument("--max-turns", type=int, default=25)
    parser.add_argument("--deadline-seconds", type=float, default=600)
    args = parser.parse_args()
    if not args.model.strip() or "cloud" in args.model.lower():
        parser.error("Use a locally installed, non-cloud Ollama model.")
    if not 1 <= args.max_turns <= 1000 or not 0 < args.deadline_seconds <= 3600:
        parser.error("Use 1–1000 turns and a deadline of 0–3600 seconds.")
    asyncio.run(run(args.model, args.objective, args.max_turns, args.deadline_seconds))


if __name__ == "__main__":
    main()
