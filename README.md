# GameFoundry

GameFoundry is a local maze-game lab for learning the MCP tool boundary and
LLM-driven gameplay. The primary workflow is now a **single local LLM player**:
MCP owns the game state and action execution; route and risk algorithms supply
local evidence; the model chooses the move. No A2A services are required.

## Final workflow: one LLM agent + MCP

Use the setup below, and start the MCP server in one terminal:

```bash
uv run python -m gamefoundry.mcp_server
```

In a second terminal, ensure local Ollama is running and select the exact name
of a locally installed, non-cloud model from `ollama list`:

```bash
ollama list
uv run python -m gamefoundry.llm_agent \
  --model YOUR_LOCAL_MODEL \
  --objective "Win by collecting food while surviving."
```

Replace `YOUR_LOCAL_MODEL` with that exact model name. The agent does not pull
a model or call a hosted provider. Use only a local model (not a cloud alias).
The model chooses one legal action per turn with schema-constrained JSON; the
program validates it and supplies the authoritative version and command ID.
It then uses the committed receipt as the next observation. The board is read
once; the last eight committed moves are included to help avoid oscillation.
The existing route and one-turn risk algorithms are called locally.

Only one player should control the MCP process during a run; restart the game
server for a fresh episode. By default the loop runs until win/loss, user
interrupt or an error. Optional `--max-turns` and `--deadline-seconds` are
only for explicitly bounded experiments. Each MCP tool call still has a
30-second timeout, and Ollama requests retain their 120-second HTTP timeout.
On an unconfirmed action, inspect its printed command
ID with MCP `get_action_receipt`; there is no automatic mutation retry.
Cancelling the loop stops new actions, but an in-flight local HTTP model call
may finish in the background before Python exits. No win-rate improvement is
assumed or measured yet.

## Watch using the bundled CS188 graphics UI (recommended)

The existing UC Berkeley CS188 graphics display is reused directly from the
user's local `vendor/pacman` installation; no game assets are bundled or
redistributed by GameFoundry. Start a fresh MCP process with its native UI:

```bash
GAMEFOUNDRY_LAYOUT=smallClassic GAMEFOUNDRY_GHOST_SEED=42 \
  uv run python -m gamefoundry.mcp_server --gui
```

The Tk window runs on the main thread; MCP serves requests in a daemon thread.
Committed player and individual ghost transitions are forwarded to the existing
display in order. With the window open, run an agent in a second terminal:

```bash
uv run python -m gamefoundry.llm_agent \
  --model qwen3:4b --objective "Collect food while avoiding ghosts"
```

Use a model already installed in local Ollama. In the Qwen3 request, thinking
is disabled to keep structured responses bounded. The native UI requires a
working local Tkinter installation (check with `uv run python -m tkinter`).
Stop the agent before closing the GUI; closing the window terminates the
in-memory game and its background server. Omit `--gui` for headless operation.
If using a non-default MCP port, set the same `GAMEFOUNDRY_MCP_SERVER_URL` in
both terminals.

For the full-size bundled board, a new episode can use:

```bash
GAMEFOUNDRY_LAYOUT=originalClassic GAMEFOUNDRY_GHOST_SEED=42 \
  uv run python -m gamefoundry.mcp_server --gui --zoom 1.0 --frame-time 0.4
```

The original board is 28 x 27 with 229 food pellets and four ghosts. The agent
runs without a default turn cap or total deadline, so it can play until
win/loss even on the full board. This does not guarantee eventual victory.
Use explicit limits when collecting comparable benchmark samples. To keep the
small layout but enlarge the window, use `--zoom 2` instead. Reduce zoom if
the window does not fit the screen. The default 0.4-second player animation
uses approximately 30 interpolation samples per second on the existing
renderer; `--frame-time 0` restores instant movement. Ghost updates retain
the bundled renderer's behavior. Changing animation or zoom affects display
only: one model inference and MCP action per turn still set the game cadence.
Longer animation can lag behind a faster agent; no moves are fabricated or
dropped to hide inference latency.

The agent now supplies compact candidate facts, including next position,
immediate food, short route preview, one-turn risk and visits since the last
food. If any zero-modeled-risk moves exist, only those are eligible. After
two turns without progress, the anti-stall filter removes a visited move
only when a less-visited eligible alternative is no worse on sampled risk,
win/food progress, immediate food/capsule/win and surviving capture evidence.
With lookahead disabled it uses visit counts while retaining immediate
food/capsule opportunities. If all moves are immediately risky, all remain
available. This is a bounded action guardrail,
not a proof of safety or of eventual victory. The model still selects an
allowed move; invalid or blocked choices stop before mutation. The old
unrestricted Mistral run is not a matched baseline for a new model plus
guardrail combination.

## Multi-turn Monte Carlo risk (default)

The MCP server exposes a read-only `evaluate_actions` tool. For each legal
first action it runs 64 sampled trajectories of up to five full player/ghost
turns against cloned engine states. Ghost moves are sampled uniformly from
the engine's legal moves using private RNGs. Future player moves use a
deterministic continuation policy that avoids nearby active ghosts, seeks
winning/food progress, and considers nearby scared ghosts only as a
tie-breaker between equally good food moves. This is a proxy for future LLM
decisions, not a prediction of what the LLM will actually do.

The response includes observed game ID/version, seed, horizon, sample count,
continuation policy, deaths, wins, mean food collected, mean score delta,
samples with a ghost capture, samples with a capture and no death by the
horizon, and mean ghosts eaten per action. The agent gets the corresponding
probabilities (event count / samples), food, score and win evidence. The
exact one-turn survival guardrail remains unchanged; multi-turn estimates
are advisory, not a hard action restriction. The model still chooses the live
move from eligible actions according to the mission. Zero sampled deaths
is not proof of safety. Rollouts do not advance the game, consume the live
ghost RNG, publish GUI frames or create action receipts.

Restart the MCP server after updating. Default parameters are equivalent to:

```bash
uv run python -m gamefoundry.llm_agent --model qwen3:4b \
  --lookahead-turns 5 --rollout-samples 64
```

Use `--rollout-samples 32` to trade precision for speed, or
`--lookahead-turns 0` to compare the current agent without rollouts. Compare
fresh episodes with the same model, layout and ghost seed; multiple matched
seeds are needed to measure win-rate improvement. The horizon is limited to
eight turns and the sample count to 128 per action.

## Capsule tactics: optional ghost-capture opportunities

For a win mission, clearing food while surviving is the objective; ghost
points are optional. A capsule does not switch the agent to a different
mission or force a chase. The shared chase planner provides reverse-BFS
distance to the ghost's current collision cells, handling half-cell
positions and walls. An approach must make progress and leave a two-turn
expiry buffer (immediate contact can use the last scared turn). This is
a stationary-target distance estimate, not an intercept guarantee.

The LLM compares the actual objective, exact immediate risk, sampled
longer-horizon risk, win/food progress, capsule opportunities and ghost
capture evidence. It is instructed not to detour for an unsupported distant
capture, sacrifice meaningful food progress or accept extra risk merely for
ghost points. A ghost target is never a mandatory action filter. The
continuation policy also prioritizes food before nearby capture. Engine
capture flags distinguish raw captures from captures in trajectories that
remain alive through the horizon (including wins); neither probability
guarantees eventual victory. Logs show `captures=N/64`,
`surviving_captures=M/64`, and `[GHOST OPPORTUNITY]` only when the selected
move approaches an eligible scared target. This marker is evidence about
the move, not a strategy mode or a claim that a live ghost was eaten.

Restart both the MCP server and agent after this change; the rollout schema
and policy version changed. Ghosts move, timers expire and an eaten ghost
respawns active. The actual engine remains authoritative. Model judgments
may still be wrong; matched live evaluation is required.

## Optional browser spectator

Keep the MCP server running and start the read-only local spectator in another
terminal:

```bash
uv run python -m gamefoundry.spectator
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in a browser, then run
the LLM agent in a third terminal. The spectator displays the actual board,
player, ghosts, remaining food, score, status, direction and observation
version; it does not operate the game or run a model. Decision explanations
remain in the LLM agent's terminal. The browser polls live snapshots; very
fast moves may skip intermediate frames. The spectator reconnects after MCP
restarts. Use `--port` or `--interval` to change the viewer's local port
or MCP polling period (default 0.5 seconds).

Only one MCP game server should bind port 8000. If the port is occupied, stop
the previous server in its own terminal before restarting for a fresh game.

## Historical implementation (A2A experiment)

The Strategy Coordinator previously delegated route and risk analyses over A2A.
Those services and benchmarks remain available for the architecture comparison,
but they are not required for the single-agent workflow. Neither deterministic
specialist is an independent LLM agent.

## Set up

Use Python 3.13 and `uv`:

```bash
uv sync
cp .env.example .env
```

Place the Berkeley CS188 Pac-Man files from the
[official Project 1 page](https://inst.eecs.berkeley.edu/~cs188/fa26/projects/proj1/)
in `vendor/pacman`. The folder is ignored by Git because the course files are a
local dependency.

Set `.env` to the layout and endpoint URLs you want. The defaults use
`smallClassic.lay`, MCP on port 8000, Strategy on 9997, Risk Analyst on 9998,
and Route Planner on 9999. Set `GAMEFOUNDRY_GHOST_SEED` to a non-negative
integer when you need repeatable local ghost behavior.

## Optional: start the historical A2A services

Run each service in its own terminal from the project root:

```bash
uv run python -m gamefoundry.mcp_server
```

```bash
uv run python -m gamefoundry.route_planner_server
```

```bash
uv run python -m gamefoundry.risk_analyst_server
```

```bash
uv run python -m gamefoundry.strategy_server
```

The route and risk processes expose separate A2A Agent Cards. A normal mission
uses `execution_mode="multi_agent"`; `inline_analysis` is an explicit no-A2A
comparison mode, and `mcp_baseline` is the simple Manhattan-distance policy.
Neither mode is an automatic fallback when a specialist is unavailable.

## Check the implementation

The pure planner, risk and policy tests do not need running services:

```bash
uv run python -m unittest discover -s tests -v
```

With all four services running, check MCP receipts, specialist A2A calls, and a
one-turn Strategy mission:

```bash
uv run python scripts/smoke_mcp_action.py
uv run python scripts/smoke_specialists.py
uv run python scripts/smoke_a2a.py
```

For invalid-action and terminal-win checks, start a separate MCP process with
the tiny one-food fixture on port 8001, then run its smoke script:

```bash
GAMEFOUNDRY_LAYOUT_DIR=tests/fixtures \
GAMEFOUNDRY_LAYOUT=one_food.lay \
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8001/mcp \
uv run python -m gamefoundry.mcp_server
```

```bash
GAMEFOUNDRY_MCP_SERVER_URL=http://127.0.0.1:8001/mcp \
uv run python scripts/smoke_mcp_terminal.py
```

## Benchmark

The harness starts the needed local services and runs matched seeds. Architecture
comparison uses the same route/risk policy for all three variants:

- **B0** runs analysis and the game adapter in one process.
- **B1** uses MCP for reads/actions and runs route/risk analysis inline.
- **B2** uses MCP for reads/actions and A2A for both specialist analyses.

The separate policy comparison contrasts the Manhattan MCP baseline, inline
route/risk analysis, and A2A route/risk analysis. Results include score, food,
outcome, p50/p95/p99 mission and decision latency, throughput, call counts,
stale conflicts, invalid actions, timeouts, child-service CPU time, per-process
RSS high-water marks, and paired bootstrap intervals for the requested sample.

```bash
uv run python scripts/benchmark_architecture.py \
  --experiment both \
  --seeds 0,1,2 \
  --layout smallClassic \
  --max-turns 25 \
  --output benchmarks/results/architecture-report.json
```

The script requires its configured ports to be free. It records sample size and
the limits of paired random seeds; it does not treat B2 as better by default.

## State and risk limits

One MCP process owns one in-memory game. Action receipts and command payloads
support duplicate-safe retry and lookup while that process is alive; they are
not durable across a restart. Separate games require separate MCP processes and
configured ports.

Risk is an exact enumeration for the candidate Pac-Man move and the following
ghost turn, using the exposed ghost positions, directions, scared timers,
capsules, `RandomGhost` legal-action rules, and collision tolerance. It is not a
long-horizon forecast or a safety guarantee. The separate Monte Carlo tool
provides a conditional finite-horizon estimate, not exact future risk. The engine's actual transition is
always authoritative.

The historical A2A workflow uses deterministic algorithms. The single-player
workflow uses an installed local Ollama model for move selection; the model is
not trained or fine-tuned by this project.
