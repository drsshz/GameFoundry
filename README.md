# GameFoundry

A local maze-game engineering lab for understanding **Model Context Protocol
(MCP), LLM agents, agent harnesses, search, uncertainty, and reliable action
execution**. A local Ollama model plays the user's existing Berkeley CS188
game engine through MCP. GameFoundry supplies the adapter, decision evidence,
agent loop and verification, not the original game engine or assets.

The architecture is **one LLM agent + one MCP game server**. No hosted
inference, model training, or GPU is required for this workflow.

![GameFoundry gameplay demo](docs/assets/gameplay.gif)

*Actual engine gameplay rendered with GameFoundry's spectator: 24 turns on
`smallClassic` using a deterministic decision policy (ghost seed 42). This
is an illustrative playback, not a live LLM recording or a win-rate benchmark.*

## Architecture at a glance

```mermaid
flowchart LR
    U["User objective"] --> H["Agent harness<br/>llm_agent.py"]
    H -->|"Local JSON request"| L["Ollama LLM<br/>select action"]
    L -->|"MoveChoice"| H
    H -->|"Local functions"| A["BFS · exact risk<br/>ghost opportunity"]
    A -->|"Candidate evidence"| H
    H -->|"MCP read / simulate / act"| M["MCP server<br/>authoritative state"]
    M -->|"Versioned observations / receipts"| H
    M --> E["Local game engine"]
    E -->|"Committed transitions"| M
    M -->|"Committed frames"| G["Native viewer"]
```

- **AI model:** Qwen3 or another installed local Ollama model chooses an action
  using the user objective and structured evidence.
- **Agent harness:** the runtime owns the observe–decide–act loop, tool
  orchestration, context/memory, validity checks, timeouts and receipt handling.
- **AI agent:** the model plus that harness, working toward an objective.
- **MCP server:** the tool boundary to the authoritative game state and the
  actual engine transition. The LLM does not execute game code or issue MCP
  calls directly; the harness invokes the tools.
- **Risk analysis:** deterministic exact one-turn enumeration plus sampled
  multi-turn rollouts. Neither algorithm is another autonomous agent.

### Read the implementation

| Guide | What it explains |
|---|---|
| [MCP, AI agents and the agent harness](docs/architecture.md) | Architecture, contracts, complete decision lifecycle, tool examples, memory, idempotency, safeguards and failure handling |
| [Risk analysis and search](docs/risk-analysis.md) | Exact probability tree, ghost movement rules, BFS, Monte Carlo mathematics, capsule tactics, mission-first decisions and limitations |
| [Engineering progress](docs/progress.md) | Milestones, verification, decisions, failures and next steps |

## Run locally

### 1. Set up

Use Python 3.13 and `uv`. The only direct runtime dependencies are
MCP 2.4.1, Pydantic 2.14.4 and Pydantic Settings 2.16.4; use the repository's
`uv.lock`.

```bash
uv sync --locked
test -f .env || cp .env.example .env
```

Place the lawfully obtained Pac-Man source files from [UC Berkeley CS 188 — Project 1: Search](https://inst.eecs.berkeley.edu/~cs188/archive/fa25/projects/proj1/)
in `vendor/pacman`. The original engine was developed at UC Berkeley by
John DeNero and Dan Klein and other contributors; see the original attribution
and licensing notices and [ai.berkeley.edu](https://ai.berkeley.edu/).
A related course resource is [Stanford CS221 — Multi-Agent Pac-Man](https://web.stanford.edu/class/archive/cs/cs221/cs221.1192/assignments/pacman/index.html).
The engine is a local dependency excluded from Git. The layout files should
be in `vendor/pacman/layouts`. For the native viewer, confirm Tkinter works:

```bash
uv run python -m tkinter
ollama list
```

Use an exact model name already installed in local Ollama (for example
`qwen3:4b`). The agent does not pull models or require API keys. The inference
URL is the local Ollama endpoint at `127.0.0.1:11434`; do not select a cloud
model. Start Ollama locally if it is not already running.

### 2. Start the game server (terminal 1)

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp \
GAMEFOUNDRY_LAYOUT=originalClassic \
GAMEFOUNDRY_GHOST_SEED=42 \
uv run python -m gamefoundry.mcp_server --gui --zoom 1.0 --frame-time 0.4
```

`originalClassic` is the larger supplied-engine layout (28 × 27, 229 initial food,
four ghosts in the supplied engine). Use `smallClassic` for a quicker
experiment. Omit `--gui` to run headlessly. The native UI reuses the supplied
engine renderer; `--zoom` accepts 0.25–4 and `--frame-time` accepts 0–2
seconds (zero means instant player movement). A longer animation can lag
behind fast model decisions; it does not change game state.

Use the same MCP URL in both terminals. The code defaults to port 8000 and
`originalClassic.lay`; the supplied `.env.example` selects
`smallClassic.lay`. The explicit URL above avoids the common port-8000
conflict. If a port is already in use, stop the old server or choose a free
port. One server process owns one in-memory game. Local `.env` files may
contain unknown entries; settings ignore them. Review your file against
`.env.example` to avoid stale or misspelled keys.

### 3. Run the LLM agent (terminal 2)

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp \
uv run python -m gamefoundry.llm_agent \
  --model qwen3:4b \
  --objective "Win by collecting all food while surviving." \
  --lookahead-turns 5 \
  --rollout-samples 64
```

The normal agent runs until win/loss, user interruption, or a failure.
There is no default turn cap or entire-mission deadline. It still has
per-operation timeouts.

| Option | Default | Purpose |
|---|---|---|
| `--model` | Required | Installed local Ollama model |
| `--objective` | Win the game by collecting food while surviving. | Mission supplied to every decision |
| `--lookahead-turns` | `5` | 0 disables rollout; 1–8 simulated full turns |
| `--rollout-samples` | `64` | 1–128 trajectories per legal first action |
| `--max-turns` | None | Optional 1–1000 live turns for a bounded experiment |
| `--deadline-seconds` | None | Optional total deadline, >0 and ≤3600 seconds |

Use `--rollout-samples 32` to test a lower-cost estimate or
`--lookahead-turns 0` for a one-turn-only comparison. These are configuration
experiments, not guaranteed quality improvements.

The terminal prints the selected action, model rationale, command ID and
sample counts, then the final engine status, version, score and food left.
`[GHOST OPPORTUNITY]` means the selected move approaches an eligible scared
target; it is not a forced chase mode or a claim that the ghost was captured.

Stop the agent before closing the GUI. Restart the server for a fresh episode;
restart both processes when the rollout contract changes.

## How a single turn works

1. Read `GameObservation` and cache the immutable board topology at startup.
   Later observations normally come from committed action receipts.
2. Ask the MCP server to simulate each legal first action for up to five full
   turns, using 64 cloned trajectories per action by default.
3. Compute local BFS routes, exact one-turn death risk and optional
   scared-ghost opportunities. Assemble mission, candidate facts and recent
   movement history.
4. Send structured evidence and allowed-action schema to Ollama. A win mission
   prioritizes survival and clearing food, not ghost points. The model
   returns an action and short reason.
5. Validate the choice. The harness generates a command ID and supplies the
   current version to `apply_action`. The server validates and commits one
   full player/ghost turn, then returns the new observation.
6. Update short-term memory. Repeat until the engine reports win or loss.

The exact one-turn guardrail excludes positive-risk actions when a
zero-modeled-risk action exists. If all actions have immediate risk, all stay
available. After two no-progress turns the harness can filter dominated
revisits (details in the architecture guide). Sampled multi-turn risks remain
estimates for comparison, not a proof of safety or a forced action.

Capsule consumption does **not** change the mission. The LLM compares food,
wins, risk, distance, remaining scared timer and the estimated probability
of capturing a ghost **and surviving the simulated horizon**. Ghost capture
is an optional opportunity. The rollout proxy also prioritizes food.

## Inspect MCP and verify

Run local unit tests (no running Ollama, GUI or game server required):

```bash
uv run python -m unittest discover -s tests -v
```

On an otherwise idle game server at the matching URL:

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp \
uv run python scripts/smoke_mcp_http.py

GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp \
uv run python scripts/smoke_mcp_action.py
```

The first lists tools and reads state. The second **commits a move** and checks
duplicate-command receipts, lookup, stale-version and conflicting-payload
rejection. Use a disposable episode; restart it before the LLM plays.
See the [architecture guide](docs/architecture.md#inspect-a-rollout-without-moving)
for a read-only rollout smoke example.

### Terminal and illegal-action smoke fixture

Use a separate disposable server with the synthetic one-food fixture:

```bash
GAMEFOUNDRY_LAYOUT_DIR=tests/fixtures \
GAMEFOUNDRY_LAYOUT=one_food.lay \
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8001/mcp \
uv run python -m gamefoundry.mcp_server
```

In another terminal:

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8001/mcp \
uv run python scripts/smoke_mcp_terminal.py
```

This verifies invalid-action rejection and the final-food win, receipt replay
and terminal rejection. It commits a move on the disposable fixture.

## Optional read-only browser spectator

Keep the MCP server running and start the spectator in a third terminal:

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8002/mcp \
uv run python -m gamefoundry.spectator
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). The spectator polls
authoritative observations, reconnects after a server restart and never
calls write tools. Its default MCP polling interval is 0.5 seconds; use
`--port` or `--interval` to adjust. Rapid moves may skip visual snapshots.
The native viewer instead receives ordered committed submove frames.

## Verified status and honest limits

- Latest gameplay change: [`de69e88`](https://github.com/drsshz/GameFoundry/commit/de69e88320c1799a059ac815fa7b1f606c3bff63),
  mission-first capsule tactics and rollout continuation v3.
- **64 retained tests passed** in the Linux/Python 3.12.16 development check
  after cleanup on 2027-01-01. Obsolete tests for removed modules are no longer
  included. The target runtime is Python 3.13 with the repository's pinned
  MCP SDK; the local test environment used a different MCP SDK. The locked
  dependency graph was checked offline, but the pinned runtime was not
  installed in this verification environment.
- One user-reported `qwen3:4b` run on the small board won in 75 turns
  with score 1375 (food remaining 0; roughly 41 seconds total). This is
  a single historical episode, not a measured win rate.
- On the supplied original board, a deterministic mission-first proxy
  consumed a capsule at version 21, then collected ten food in ten turns.
  The default rollout evaluation at that snapshot took 0.480 seconds
  in an isolated engine check; this was not live Qwen3 inference or a full win.
- Latest native GUI + pinned MCP + live Qwen3 full-board evaluation remains
  pending. No claim of guaranteed victory, latency on the user's Mac, or
  improved win rate is made. See [progress](docs/progress.md) for provenance.

For a matched evaluation, use the same local model, layout, objective, ghost
seed and explicit experimental limits across runs. Compare multiple episodes
with lookahead off/on and, separately, different models. Record wins/losses,
unfinished runs, food collected, scores, turns, errors and total duration.
Do not conflate incomplete games with losses or use one success as a win rate.

The service is a local lab, not a production multi-tenant control plane.
It has no authentication or durable game/receipt store. Keep it on loopback.
See [reliability and limits](docs/architecture.md#5-reliability-and-limits).
