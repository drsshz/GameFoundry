# GameFoundry

GameFoundry is a local Pac-Man lab for learning the MCP tool boundary and the
A2A specialist-agent pattern. The Strategy Coordinator owns a bounded mission,
reads and changes game state through MCP, and delegates two independent analyses
over A2A:

- **Food Route Planner** runs BFS over the supplied wall map and remaining food.
- **Ghost Risk Analyst** enumerates one-turn lethal outcomes under Berkeley's
  `RandomGhost` policy.

There is no Observer or Action forwarding agent. Specialists receive an
immutable observation and board map, return typed evidence, and never call MCP.
The environment remains authoritative for legality, version checks, transitions,
and action receipts.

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

## Start the services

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
long-horizon forecast or a safety guarantee. The engine's actual transition is
always authoritative.

The local implementation uses deterministic algorithms. It does not call a
hosted model or use a learned strategy.
