# MCP, the AI agent, and the agent harness

**Implementation reference:** GameFoundry gameplay revision
[`de69e88`](https://github.com/drsshz/GameFoundry/commit/de69e88320c1799a059ac815fa7b1f606c3bff63),
2027-01-01. This guide describes the existing single-LLM player rather than
a proposed framework. See [risk analysis](risk-analysis.md) for the numerical
methods and [README](../README.md) for launch instructions.

## 1. Separate the three concepts

A language model by itself is a mapping from a context to a response. It
does not automatically have a game state, a reliable way to execute a move,
memory of committed actions, or a termination policy. An agent is a system
that repeatedly uses a model and tools to act toward a goal.

A useful engineering mental model is:

```text
AI agent = AI model + agent harness
```

This is a conceptual distinction, not a Python inheritance relationship.
In GameFoundry:

| Concept | Component | Responsibility |
|---|---|---|
| AI model | Installed local Ollama model, e.g. Qwen3 | Choose a move and produce a rationale from current evidence and the objective |
| Agent harness | [llm_agent.py](../src/gamefoundry/llm_agent.py) | Own the decision loop, assemble context, call tools, validate choices, track progress, bound calls, reconcile receipts |
| AI agent | The two above running together | Pursue the user-supplied game objective through repeated observe/decide/act cycles |
| MCP client | Harness's `Client` instance | Connect to the game server and invoke named tools |
| MCP server | [mcp_server.py](../src/gamefoundry/mcp_server.py) | Expose typed tools backed by authoritative game state |
| Environment | User's local CS188 engine | Enforce actual game rules and transition the state |
| Algorithmic analysis | [route_planner.py](../src/gamefoundry/route_planner.py), [risk_analyzer.py](../src/gamefoundry/risk_analyzer.py), [ghost_chase.py](../src/gamefoundry/ghost_chase.py), [rollout.py](../src/gamefoundry/rollout.py) | Supply deterministic or sampled decision evidence, not separate LLM agents |

The distinction is important: the BFS and risk algorithms are not agents
merely because they perform a useful computation. They have no independent
objective, LLM or autonomous decision loop.

## 2. Boundaries, data flow and ownership

```mermaid
flowchart TD
    O["User mission"] --> H["Agent harness"]
    H --> B["Context builder / memory"]
    B --> D["BFS, exact risk, ghost targets"]
    D --> B
    B --> L["Ollama model"]
    L -->|"Action + rationale"| V["Validate move"]
    H --> C["MCP client"]
    V -->|"Version + command ID"| C
    C -->|"Streamable HTTP"| S["MCP game server"]
    S --> T["Authoritative game state"]
    T --> R["Cloned Monte Carlo simulation"]
    R --> S
    S -->|"Snapshot / assessment / receipt"| C
    C --> H
    T -->|"Committed submove frames"| UI["Native GUI"]
```

| State or decision | Owner |
|---|---|
| Board walls, dimensions and live positions, food, capsules, score, terminal state | MCP server and engine |
| Episode identity, monotonic version, command receipts | MCP server |
| User mission, recent observations/actions, candidate evidence, allowed-action set | Agent harness |
| Final action among eligible moves and explanation | LLM |
| Actual next state and win/loss | Engine, never model text |
| Visualization | Native GUI or read-only spectator |

The MCP server exposes the **capability** to inspect and progress a local
game. The harness decides when to use a tool; the model decides which one of
the supplied moves to request. It does not get filesystem/shell access or
arbitrary engine mutation through the model response.

## 3. What MCP does in this project

Model Context Protocol provides a common client/server interface for tools
and structured results. Rather than import the game and mutate its objects
inside the model-facing process, GameFoundry keeps a tool boundary around
the engine. The client connects over Streamable HTTP (the documented local
endpoint defaults to `http://127.0.0.1:8000/mcp`). Python SDK code registers
tools with `@mcp.tool()`; the client invokes `call_tool(name, arguments)`
and reads `structured_content`.

This is **not** a model-native MCP tool-calling demonstration: the model is
called separately using Ollama's local `/api/chat` endpoint. The harness
makes all MCP calls with its own validated arguments. For tool discovery
use the read-only [smoke_mcp_http.py](../scripts/smoke_mcp_http.py), which
connects via the client and calls `list_tools()`. Normal gameplay already
knows the small tool list and does not repeat discovery every turn.

### Tool catalog

| MCP tool | Arguments | Structured result | Side effects |
|---|---|---|---|
| `get_game_state` | `{}` | `GameObservation` | Read current snapshot |
| `get_board_map` | `{}` | `BoardMap` | Read cached static topology |
| `evaluate_actions` | `expected_game_id`, `expected_version`, `horizon_turns=5`, `samples_per_action=64` | `RolloutAssessment` | Simulate cloned state; no live move |
| `apply_action` | `action`, `expected_version`, `command_id` | `ActionReceipt` | Commit one player move plus remaining ghost moves (until terminal) |
| `get_action_receipt` | `command_id` | `ActionReceipt` | Read a previously committed transaction |

`evaluate_actions` is read-only with respect to the game, but may be
computationally expensive and temporarily holds the same state lock as the
other tools. It rejects a stale game ID or version; terminal games cannot be
simulated. The server checks its 1–8-turn and 1–128-sample limits. A value of
zero for the agent's CLI lookahead means **do not call** the rollout tool.

### Game identity, version and cached topology

[contracts.py](../src/gamefoundry/contracts.py) defines Pydantic data
contracts. A server process starts one game with a generated `game_id` and
`version=0`. It does not multiplex many games. Restarting creates a new
identity and resets the version. Separate simultaneous games require
separate processes and different ports.

The version increments once per committed **full turn**, even for `Stop`
and a terminal move. It is an optimistic-concurrency token, not wall-clock
time. Example: two clients read version 7; the first successfully applies
a move and reaches version 8; a new command with expected version 7 is
rejected rather than executing on an unintended state. Use a single
controlling player in practice.

A board's dimensions and walls do not change during a game:

- `BoardMap`: layout ID, width/height, wall coordinates. The server's
  `@cache` function constructs it once; the agent also reads it once.
- `GameObservation`: identity/version, nested player (position,
  direction, legal actions), nested ghosts (position, start position,
  direction, scared timer), items (remaining food and capsule coordinates),
  rules (ghost policy, scared duration, collision tolerance), score and
  status (`ongoing`, `win`, `loss`).
- `ActionReceipt`: command ID, identity, previous/new versions, committed
  action and the observation after that action.

`food_remaining` and `done` are Python properties derived from items and
status, respectively; the wire observation contains the underlying fields.
Dynamic food and ghost states are not cached as static topology.

### Transaction and idempotency

Illustrative requests at observed version 7 (the harness generates a fresh
UUID in practice):

```json
{"action":"East","expected_version":7,"command_id":"demo-command"}
```

A successful receipt has the same command ID, game ID, action,
`previous_version=7`, `new_version=8` and a version-8 observation. The JSON
example is tool arguments, not a direct HTTP request body.

Under the server lock:

1. Normalize and reject an empty command ID.
2. If the ID is known, compare the action and expected version against the
   original payload. Same payload → return the original receipt without a
   second move. Conflicting payload → reject.
3. For a new ID, check expected version, terminal status and engine legal
   actions.
4. Run the player transition and then the ghost transitions in index order,
   stopping if the engine reports win/loss.
5. Commit state and version, create and retain the receipt, then publish
   committed display frames.

The ordering in step 2 matters: replaying a successful command after the
version advanced still returns its receipt. A **new** ID with the old
version is stale. Idempotency addresses duplicate effects; versioning
addresses lost updates. They solve different problems.

### Inspect a rollout without moving

With an idle server running and the matching environment URL, this uses the
same SDK contract as the agent (no model call):

```python
import asyncio
from mcp import Client
from gamefoundry.settings import settings


async def main():
    async with Client(str(settings.mcp_server_url)) as client:
        async def call(name, arguments):
            result = await client.call_tool(name, arguments)
            if result.is_error or not isinstance(result.structured_content, dict):
                raise RuntimeError(f"MCP tool failed: {name}")
            return result.structured_content

        before = await call("get_game_state", {})
        if before["status"] != "ongoing":
            raise RuntimeError("Start a fresh game.")
        report = await call("evaluate_actions", {
            "expected_game_id": before["game_id"],
            "expected_version": before["version"],
            "horizon_turns": 5,
            "samples_per_action": 64,
        })
        after = await call("get_game_state", {})
        assert before == after  # assuming no other controlling client
        print(report)


asyncio.run(main())
```

Save to a scratch file and run with `uv run python <file>`. This direct tool
example is illustrative; the current automated tests mock the agent's calls
and exercise the engine separately.

## 4. How the harness works

[llm_agent.py](../src/gamefoundry/llm_agent.py) deliberately separates
`play_game(call_tool, choose_move, ...)` from the transport/model adapters.
Both dependencies are injectable async callables, which lets the unit tests
supply a fake game and model rather than starting Ollama or the MCP service.

```mermaid
sequenceDiagram
    participant H as Agent harness
    participant M as MCP server
    participant A as Local analysis
    participant L as Ollama model
    H->>M: get_game_state
    M-->>H: Observation v0
    H->>M: get_board_map (once)
    M-->>H: Cached topology
    loop Until terminal or explicit limit
        opt Lookahead enabled
            H->>M: evaluate_actions(game_id, v, H, N)
            M-->>H: Versioned rollout assessment
        end
        H->>A: BFS, one-turn risk, chase targets
        A-->>H: Candidate evidence
        H->>L: Objective + evidence + action schema
        L-->>H: MoveChoice
        H->>H: Validate action; generate command UUID
        H->>M: apply_action(action, v, command_id)
        M-->>H: Receipt, observation v+1
        H->>H: Validate receipt; update history
    end
```

### Context and memory

The harness gets the initial observation, then reads the static board once.
After every successful move it uses the receipt's new observation instead of
performing a redundant state read.

`build_evidence()` supplies:

- Current objective, version, player/ghost positions and directions, ghost
  timers, food count, capsule coordinates and score.
- Every legal action's destination, immediate food/capsule/win indicators,
  visits since progress, nearest food route (including a five-position
  preview), exact one-turn death probability and optional scared target.
- Version-matched rollout statistics: death and win counts/probabilities,
  mean food and score, ghost capture probability, surviving capture
  probability, mean ghosts eaten.
- `allowed_actions`, up to eight recent committed moves and count of
  consecutive turns without food/capsule collection.

Memory is explicit Python state: a `deque(maxlen=8)` and a position visit
`Counter`. Food or capsule collection clears the counter and resets the
stall count. It is not a vector database, persistent checkpoint system or
model fine-tuning. The board remains client-side; the model receives
compact facts and route previews rather than the whole grid each turn.

### Model invocation and guardrails

`_ollama_choice()` posts a JSON payload to
`http://127.0.0.1:11434/api/chat` using the nominated model. It sets
`stream=false`, temperature 0, `num_predict=256`, and a JSON Schema derived
from `MoveChoice` with its action enum restricted to `allowed_actions`.
For a model named with the `qwen3` family prefix it sends `think=false`.
The HTTP call runs via `asyncio.to_thread`. The model response must report
completion and validate as:

```json
{"action":"North","reason":"Collect food along the safer route."}
```

The schema forbids extra fields, requires a valid action and a 1–240
character reason; the prompt asks for at most 120 characters. The harness
then independently validates membership in legal and allowed actions.
The UUID and expected version are server/harness-owned data, never taken
from model text. The model cannot declare a win or directly update the score.

`allowed_actions` is a **bounded guardrail**, not the entire policy:

1. If at least one action has zero *modeled exact one-turn* death
   probability, exclude all positive-risk actions. When every action has
   positive risk, keep all actions available for the model's trade-off.
2. After at least two no-progress moves, when lookahead is enabled, remove
   a visited safe move only if another safe move has fewer visits and is no
   worse on sampled deaths, wins, mean food, immediate food/capsule/win
   and surviving capture probability. With lookahead disabled, retain
   least-visited safe moves plus immediate food/capsule opportunities.
3. Ghost target evidence never forces a chase or overrides the objective.
   Multi-turn risk is an estimate, so the model compares it rather than
   treating every numerical difference as a hard safety condition.

The prompt tells the model to pursue the actual mission, take an available
immediate win for a win objective, compare risk first, and prefer food
progress among similarly safe moves. Optional ghost points must not
replace the mission. The reason is not independently verified as correct;
a syntactically valid move may still be a poor strategic decision.

### Agent harness responsibilities at a glance

| Harness responsibility | Implementation |
|---|---|
| Observation and agent loop | `play_game()`: observe → build context → choose → validate → act → update |
| Tool authorization boundary | Fixed tool names in the harness; model action enum; server's legal/version checks |
| Context management | `build_evidence()`, static board once, compact candidates |
| Short-term memory | Recent eight actions, visit counter, stall detection |
| Safety/reliability | Exact immediate-risk filter, receipt validation, no automatic mutation retry |
| Model adapter | `_ollama_choice()`, structured output, local endpoint |
| Evaluation/termination | Engine status, final version/score/food, optional turn/time limits; tests |

The agent does not use a general-purpose framework such as LangGraph for
this path. There is no separate planner LLM, verifier LLM or independently
autonomous A2A agent. The existing deterministic historical A2A path is
documented [separately](historical-a2a.md).

## 5. Reliability and limits

- The entire mission has no default deadline or turn cap. Each MCP call is
  bounded to 30 seconds; each local Ollama HTTP call has a 120-second
  timeout. Explicit CLI bounds are optional. Cancelling an asyncio task
  stops new moves; an in-flight inference running in a worker thread may
  finish before Python exits.
- Invalid responses, stale rollout version/identity/action set, unexpected
  horizon/sample count and illegal/blocked model actions stop before
  submitting a new mutation. The harness verifies receipt ID, game ID,
  action and both versions after commit.
- If an action times out or returns an inconsistent receipt, the outcome
  can be ambiguous. Inspect the printed command ID using
  `get_action_receipt`; do not blindly retry with a new UUID. The server
  supports same-ID/same-payload replay, but the normal agent does not
  automatically retry or reconcile mutations.
- `apply_action` currently accepts a version but **not** an expected game
  ID. Receipt identity checks detect a wrong episode afterward, and
  rollout calls check identity before decisions, but a restart between
  observation and mutation could still permit a coincidentally matching
  version in the new game. Restart the agent together with the server;
  this is not a durable multi-episode transaction protocol.
- Receipts and state live only in process memory; no persistent checkpoint,
  eviction policy, recovery across crashes, access control, tenant quotas
  or authentication. A very long episode grows receipt storage. Keep
  server endpoints on loopback and use one controlling agent.
- Rollouts serialize under the state lock; expensive requests can delay
  other calls. Private simulation randomness and cloned states prevent
  live RNG/state advancement, but the server is not a high-throughput
  scheduler.
- Local inference is intentionally configured with loopback URL, no
  environment proxy and no redirects. The operator must install and
  choose a truly local model; rejecting names containing `cloud` is not
  a general provider-attestation mechanism.
- The GUI animates committed frame batches on the main thread while MCP
  runs in a daemon thread. It may fall behind; frames are not new engine
  turns. The spectator is a polling, read-only view. Neither decides moves.

The system demonstrates a typed tool boundary, state ownership, idempotency,
version checks, bounded execution, testable model orchestration and
algorithm-grounded decisions. It does not demonstrate production-grade
security, distributed multi-agent autonomy or guaranteed planning success.

## 6. Source map and evaluation

| Source | Read next |
|---|---|
| [contracts.py](../src/gamefoundry/contracts.py) | Nested Pydantic contracts and validation |
| [mcp_server.py](../src/gamefoundry/mcp_server.py) | Stateful MCP read/simulate/act/lookup tools |
| [llm_agent.py](../src/gamefoundry/llm_agent.py) | Main agent loop and Ollama adapter |
| [route_planner.py](../src/gamefoundry/route_planner.py) | Food routing |
| [risk_analyzer.py](../src/gamefoundry/risk_analyzer.py) | Exact immediate death probability |
| [rollout.py](../src/gamefoundry/rollout.py) | Cloned engine Monte Carlo |
| [ghost_chase.py](../src/gamefoundry/ghost_chase.py) | Optional timer-aware tactical evidence |
| [native_gui.py](../src/gamefoundry/native_gui.py), [spectator.py](../src/gamefoundry/spectator.py) | Native and web read-only observation |
| [test_llm_agent.py](../tests/test_llm_agent.py) | Mocked agent loop, identity/version checks, guardrails and mission-first regressions |

Use the [risk analysis guide](risk-analysis.md) next to understand the
numbers that the harness puts into the prompt. Live gameplay evaluation and
the verified historical test results are recorded in [progress.md](progress.md).
