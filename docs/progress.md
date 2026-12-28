# Current Work — Proposal v0.3 Phase 1, Read Contract Substep

Updated: 2026-12-28

- Source: `GameFoundry-current.tar.gz`; the source archive does not contain `.git`, so no commit or pre-existing checkout changes were available to inspect. Work is in a separate `GameFoundry/` directory and the source archive remains untouched.
- Proposal: `GameFoundry_A2A_MCP_Proposal.md`, v0.3. Current implementation follows Phase 1; this is only its first runnable-sized substep.
- Implemented: `GameObservation` now carries a process-stable `game_id`, monotonic `version`, and remaining `food_positions`.
- Implemented: new read-only MCP tool `get_board_map` returns layout ID, dimensions, and wall coordinates in a typed `BoardMap` contract.
- Pylance typing: Berkeley `getFood()` result is explicitly cast to its documented `Grid` type; layout loading is wrapped in a `Layout`-returning helper that raises if `tryToLoad()` returns `None`.
- Implemented: successful `apply_action` increments the game version and uses `expected_version` plus `command_id`; duplicate-safe receipts and receipt lookup are available.
- Smoke script: `scripts/smoke_mcp_action.py` checks the versioned observation, board map, duplicate replay, receipt lookup, command-ID payload conflict, and stale-version rejection.
- Static check: Python 3.13.5 `py_compile` passed for the changed contracts, server, and smoke script.
- Runtime smoke: user supplied the updated smoke output from macOS/Python 3.13.18; it ended with `PASS: versioned observation, food coordinates and board map verified.`
- Execution environment: Linux x86_64, 9 reported CPUs, about 9.7 GiB RAM. GPU/VRAM not queried. These are executor details, not the user's Mac environment.
- Implementation commit: `af2040e1df5bc61bf9ec22e227198bdc529024fc`, pushed to `master`. The supplied source archive had no `.git`; the commit was created on the remote branch from its verified parent.
- Next action: finish the Risk Analyst input contract and deterministic fixtures before exposing specialists as A2A services.

## Phase 1 — Mutation Receipt Substep

Status: Implemented; runtime smoke pending

- `apply_action` now requires `expected_version` and `command_id` and returns an `ActionReceipt`.
- Matching repeated command IDs return the original receipt without a second transition. Reusing an ID with a different action/version is rejected.
- Stale expected versions are rejected before transition. `get_action_receipt` supports reconciliation after a lost response.
- Updated `strategy_agent.py` to send the expected version and a fresh command ID, and to read the observation from the receipt.
- Expanded `scripts/smoke_mcp_action.py` to check duplicate replay, receipt lookup, command-ID payload conflict, and stale-version rejection.
- Static check: Python 3.13.5 `py_compile` passed for the receipt contracts, MCP server, strategy demo, and expanded smoke script.
- Runtime smoke: user supplied the expanded smoke output ending with `PASS: versioned map/observation, duplicate-safe action, receipt lookup, conflicting command and stale version verified.`
- Receipt storage is process-local and in-memory; it does not survive process restart, as documented in proposal v0.3.

## Phase 2 — Food Route Planner BFS Slice

Status: Tested

- Added `route_planner.py`: for each legal non-Stop first move, breadth-first search finds a shortest route to the nearest reachable food.
- Output carries game ID/version, first action, target food, path, distance, and algorithm version through Pydantic contracts.
- Deterministic tie handling uses fixed neighbor order and stable candidate sorting. Unreachable first moves are omitted; non-grid-aligned Pac-Man positions are rejected explicitly.
- Added hand-built `unittest` fixtures for direct ranking, wall detour, unreachable food, and fractional-position rejection.
- First user runtime attempt exposed a parent-chain cycle because BFS had not marked the start tile visited. Fixed by seeding the parent map with the start tile; rerun the fixtures before considering this slice accepted.
- Static check: Python 3.13.5 `py_compile` passed for the route module and test module.
- Runtime unit tests: user supplied macOS/Python 3.13.18 output; all 4 tests passed in 0.000s after fixing the parent-chain cycle.
- Next action: complete the Ghost Risk Analyst algorithm; A2A specialist exposure follows after both deterministic analyses pass.

## Phase 3 — Ghost Risk Analyst Input Contract

Status: Implemented; MCP smoke pending

- `GameObservation` now includes Pac-Man direction, each ghost's direction and scared timer, remaining capsule coordinates, and the active `RandomGhost` policy label.
- MCP observation reads these values from Berkeley `GameState`; it does not infer ghost state from positions.
- Expanded the MCP smoke assertions and updated route-planner fixtures for the richer observation contract.
- Static check: Python 3.13.5 `py_compile` passed for the changed contracts, server, smoke, and route test files.
- Runtime MCP smoke for the added fields: pending.
- Next action: run MCP smoke; then implement a one-turn exact RandomGhost risk calculation with deterministic fixtures.

## Phase 02 — Random Policy Baseline

Status: Benchmarked

- Agent: RandomPolicyAgent
- Engine: Berkeley Pac-Man v1.004
- Python: 3.13.18
- Platform: macOS
- Layout: smallClassic
- Episodes: 100
- Fixed random seed: Yes
- Completed episodes: 100/100
- Average score: -447.52
- Win rate: 0%
- Wall-clock time: 0.592s
- Throughput: 168.92 games/s
- Execution failures: 0
- Git commit: Not recorded

## Phase 02 — Random Policy Baseline

Status: Benchmarked

- Agent: RandomPolicyAgent
- Engine: Berkeley Pac-Man v1.004
- Python: 3.13.18
- Platform: macOS
- Layout: smallClassic
- Episodes: 100
- Fixed random seed: Yes
- Completed episodes: 100/100
- Average score: -447.52
- Win rate: 0%
- Wall-clock time: 0.592s
- Throughput: 168.92 games/s
- Execution failures: 0
- Git commit: Not recorded

## Agent Benchmarks

Status: Benchmarked

- Layout: smallClassic
- Episodes: 100 per agent
- InstrumentedGreedyAgent average score: -274.72
- InstrumentedGreedyNoStopAgent average score: -136.61
- InstrumentedMobilityAgent average score: -310.58
- InstrumentedMobilityNoStopAgent average score: -204.70
- Results: benchmarks/results/

## MCP Integration

Status: Implemented and smoke-tested

- Tool discovery and observation tested over stdio and Streamable HTTP.
- HTTP apply_action tested with a Pac-Man move and ghost turns.
- Subsequent observation matched the returned state.
- Ghost policy: Berkeley RandomGhost.
- Current design: one shared in-memory game per server process.
- Changes after commit 9aabbda: not yet committed.

### Limitations

- Invalid-action, terminal-state and concurrency tests pending.
- No reset tool or multi-game session isolation.
- HTTP setup is local-only; production authentication is pending.

## A2A Integration

Status: Planned

- Goal: Strategy Agent communicates with MCP game tools.
- Goal: A2A client sends requests to the Strategy Agent.
- SDK installation and compatibility: pending verification.
- Next: implement and test the A2A agent endpoint and client.
