# Historical A2A experiment

This is context for the earlier GameFoundry implementation, not the current
LLM player. The [primary workflow](../README.md) is a single local
LLM agent, MCP server and local deterministic analysis functions. The
earlier route/risk specialists are deterministic services, not independent
LLM agents. The A2A experiment is retained to illustrate service boundaries
and comparison overhead; it is not required for gameplay.

## Architecture comparison

The Strategy Coordinator previously delegated route and risk assessments
over A2A while coordinating versioned MCP observation/action. Repository
source and old benchmark artifacts remain in place. The normal historical
mission mode uses `execution_mode="multi_agent"`; `inline_analysis`
is an explicit no-A2A comparison and `mcp_baseline` is the simple
Manhattan-distance policy. Neither is an automatic fallback for an
unavailable specialist.

After completing the [local setup](../README.md#1-set-up), start each
historical service in a separate terminal:

```bash
uv run python -m gamefoundry.mcp_server
uv run python -m gamefoundry.route_planner_server
uv run python -m gamefoundry.risk_analyst_server
uv run python -m gamefoundry.strategy_server
```

The .env example sets route planner 9999, risk analyst 9998, strategy 9997,
and MCP 8000. Separate route/risk A2A services expose Agent Cards.
The historical smoke scripts are:

```bash
uv run python scripts/smoke_specialists.py
uv run python scripts/smoke_a2a.py
```

These are the preserved historical commands; the latest single-agent
implementation and documentation audit did not rerun the A2A network
workflow or benchmark. Do not use the historical results as measurements
of Qwen3 or the new multi-turn rollout policy.

## Historical benchmarks

[`benchmark_architecture.py`](../scripts/benchmark_architecture.py)
compares variants with matched seeds and the same deterministic route/risk
policy for architecture comparisons:

- **B0:** analysis and game adapter in one process.
- **B1:** MCP reads/actions and inline route/risk analysis.
- **B2:** MCP reads/actions, A2A for both specialist analyses.

A separate policy comparison contrasts the Manhattan MCP baseline,
inline route/risk analysis and A2A route/risk analysis. The harness
records food, outcome, score, latency percentiles, throughput, calls,
stale conflicts, invalid actions, timeouts, child CPU time, per-process
RSS high-water marks and paired bootstrap intervals where requested.

```bash
uv run python scripts/benchmark_architecture.py \
  --experiment both \
  --seeds 0,1,2 \
  --layout smallClassic \
  --max-turns 25 \
  --output benchmarks/results/architecture-report.json
```

The required ports must be free. The earlier bounded experiment does not
replace the new default uncapped LLM gameplay. Additional current model and
lookahead comparisons are still pending; see [progress.md](progress.md).

## Terminal MCP fixture (still useful)

The existing one-food fixture checks invalid-action rejection and terminal
win handling independently of the A2A services. Start a disposable server:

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

This runs a mutation on a disposable fixture. Restart the server to play a
new episode. For the current single-agent workflow refer to the
[MCP and harness guide](architecture.md).
