# GameFoundry engineering progress

This file records the current single-agent workflow and its verification
history. The repository has one MCP game server, a local Ollama decision
loop, pure Python route/risk analysis, engine-backed sampled lookahead
and optional viewers. Earlier experiments and superseded contracts are
not part of the current code tree; their original records remain in Git
history. Test counts at earlier milestones apply to those revisions.

## 2026-12-30 — Nested game observation contract

Status: Implemented and pure-unit-tested; target integration pending.

- Composed `PlayerObservation`, per-ghost `GhostObservation`, `BoardItems`,
  and `GameRules` inside the immutable `GameObservation` contract.
- Replaced parallel ghost arrays with ordered ghost records; incomplete records
  are rejected by Pydantic. Derived food count from positions, replaced three
  terminal booleans with `GameStatus`, and kept `done` as a derived Python
  property. The MCP observation JSON shape changes intentionally.
- Migrated all known producers/consumers, direct benchmark, and smoke scripts.
  The route/risk decision algorithms retain their existing semantics.
- 25/25 pure tests passed with Python 3.12.16 and Pydantic 2.13.4; source
  compilation passed. The refactor adds four observation tests and replaces
  the parallel-array alignment fixture with an incomplete-record validation
  fixture. No HTTP runtime verification or benchmark measurement yet.
- Next: restart the MCP server and clients with matching contracts, then
  rerun the locked Python 3.13 tests and integration smoke scripts. Static
  rule/topology cache references and cross-lifecycle action checks remain deferred.
  Base commit: `2fd7850`.

## 2026-12-31 — Simplified final workflow: single local LLM player

Status: Implemented and mock-tested; live model and locked MCP runtime
acceptance pending. Base: `1793564cbf0469218f3710e152604b5c688a50c0`.
Tracked by the commit containing this progress entry.

**Architecture decision:** use one LLM decision loop, with deterministic
route and risk functions providing evidence. MCP owns observation,
topology, versioned actions and receipts. No new packages or contract changes.

- Added `gamefoundry.llm_agent`: reads game state and topology, computes local
  route/risk evidence, sends the objective, observation, board and eight recent
  committed moves to a local Ollama model, validates structured move JSON,
  executes the chosen legal action through MCP and consumes the receipt.
- One inference per turn, limited by max turns and an async mission deadline.
  Illegal/invalid model output stops without mutation. Ambiguous actions stop
  without replay and print a command ID for manual reconciliation. The model
  cannot generate arbitrary tool names or overwrite command IDs/versions.
- Evidence includes all legal moves; the LLM is not forced to choose the
  shortest route. No automatic deterministic fallback, no hosted provider.
- The previous reverse-BFS proposal is compatible with this interface but is
  not present at the GitHub base; this change does not replace the planner.
- Verification: 35/35 pure unit tests passed (25 existing, 10 new), including
  fake MCP receipt-driven turns, legal-move enforcement, model failure,
  ambiguous receipt, terminal state, turn limit, and mocked Ollama HTTP schema
  and response validation. No real gameplay/model inference was measured.
- Environment: Linux x86_64, Python 3.12.16, Pydantic 2.13.4, MCP 1.29.0
  (incompatible with repository's pinned 2.4.1 Client API), 9 reported CPUs,
  approximately 9.7 GiB reported RAM, no local Ollama executable. Python 3.13.5
  is installed without project dependencies. No GPU or paid API required.
- User-reported Mac preflight (2026-12-31): Python 3.13.18, 25/25
  pre-existing tests passed before installing the new module. Ollama
  `/api/tags` responded successfully. Installed completion models:
  `mistral:latest` (7.2B, Q4_K_M, digest
  `6577803aa9a036369e481d648a2baebb381ebc6e897f2bb9a766a2aa7bfbc1cf`)
  and `qwen3:4b` (4B, Q4_K_M, digest
  `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`).
  The first smoke test will use Mistral to avoid thinking-token overhead.
- Remaining gate: in the user's locked Python 3.13 environment, start MCP
  and local Ollama, select an installed model name/revision, run one legal turn,
  then one fresh bounded episode. Record model revision, actual outcomes,
  score, food, action failures and latency. Do not claim game-playing quality
  or full acceptance until this evidence exists.
- Known limits: no general native LLM MCP tool-selection loop; Python owns the
  fixed observe/act orchestration. Risk evidence is only one turn. No durable
  receipts across restart, no concurrent writers, and an in-flight HTTP call
  may remain until its thread/timeout completes after cancellation.

## 2026-12-31 — Live gameplay evidence and read-only spectator

Status: Live LLM action loop verified by user; spectator implemented and
unit/HTTP-tested with synthetic snapshots. Real spectator integration on Mac
still pending. Base: `caab6fbf57a17e26b3dfa41334b6cf03a49749ad`.

- User-reported Mac verification (Python 3.13.18): 35/35 tests passed.
  Mistral completed one real LLM-controlled action: East, version 0 → 1,
  score 9, food remaining 54, ongoing. This validates the action loop, not
  the quality of the model's rationale (it incorrectly treated scared_timer=0
  as scared).
- The user then reported 25 committed Mistral turns, version 25, score 65,
  food remaining 46, ongoing, 34.260 seconds total wall time (~1.37 s/turn).
  The model alternated West/East from version 9 through 24 and made no
  meaningful navigation progress during those turns. The attempt to start a
  seed-42 MCP instance failed because port 8000 was occupied; the seed of the
  actual responding server is therefore not verified. Do not treat this as
  a paired benchmark or a win.
- Added `gamefoundry.spectator`, a loopback-only browser visualization of real
  MCP snapshots. It fetches the topology once per game/session, reads dynamic
  state every 0.5 s, and labels disconnected/stale snapshots. The spectator
  exposes only GET page/state endpoints and calls only MCP get_board_map and
  get_game_state. The existing game engine, model selection, mutation and
  policy logic are unchanged. No new dependencies, no external service.
- 40/40 pure unit/local HTTP tests passed on Linux Python 3.12.16 (35 existing,
  5 added). Synthetic tests cover topology reuse, game lifecycle, read-only
  enforcement, disconnected state, and HTTP page/state endpoints. Live
  pinned MCP SDK and browser playback require the user's Mac.
- Next: open the spectator at http://127.0.0.1:8765 and run a fresh bounded
  episode. Inspect the oscillation visually; route/risk goal improvements
  and a reproducible comparative benchmark remain separate pending work.

## 2026-12-31 — Native graphics adapter and bounded anti-oscillation guardrail

Status: Implemented and unit-tested; actual Mac native display and new live
LLM gameplay still pending. Base: `2d7cae79983871872bad76349b5573731dcc091e`.

- Reuse the locally supplied UC Berkeley CS188 graphics display (no vendor
  files are redistributed). `mcp_server --gui` initializes Tk on the main
  thread and runs the existing blocking MCP server in a daemon thread.
  Capture independent state-data frames after each engine submove; enqueue
  them only after the turn receipt is committed. Duplicate commands do not
  produce duplicate frames. Headless behavior remains the default. Closing
  the native window exits the in-memory server; no graceful SDK shutdown
  handle or durable game receipts are implemented. The queue retains every
  frame and is intended for bounded local LLM gameplay, not high-rate clients.
- Address observed Mistral oscillation: pass compact computed candidate
  evidence (next position, immediate food, route preview, visits since food,
  exact one-turn risk) instead of the full wall/food arrays. Supply an explicit
  ghost is_scared flag. When zero-modeled-risk moves exist, restrict selection
  to those; after two no-food turns, restrict to lowest-visit eligible cells.
  If all moves carry risk, preserve all choices. Keep necessary backtracking
  possible. The constrained schema and post-model guardrail both enforce the
  allowed set. Invalid/blocked actions stop without automatic fallback.
  This changes agent policy and is not LLM-only gameplay. It cannot guarantee
  a win, global optimality, or long-term avoidance of ghosts.
- Qwen3 receives `think=false` for bounded structured replies; use the
  already-installed qwen3:4b as the next live smoke model. Do not claim
  superiority to Mistral without matched evaluation. Reverse BFS remains
  separate; the existing planner is reused unchanged.
- 47/47 unit/local HTTP tests passed on Linux Python 3.12.16; source
  compilation and diff checks passed. Added 7 tests for frame fidelity/order,
  main-thread rendering with a fake display, blocked risk mutation, stall
  handling, necessary backtracking, all-risk alternatives, and Qwen3 schema.
- Additional direct engine checks used the user's local CS188 engine with
  MCP registration stubbed (the installed SDK is not the project's pinned
  version). One real engine action forwarded frames with agent indices
  [0, 1, 2], score 9, version 1; replaying the command added no frames.
  In a separate seed-42 headless regression, nine East moves then West/East
  produced position (18, 1) and two no-food moves. North reached food at
  (18, 2) with modeled risk 0 and zero visits; the guardrail allowed North
  only instead of repeating West or Stop. This is a deterministic engine
  fixture, not a measured live model result.
- Next: verify Tkinter and the actual pinned MCP server on the user's Mac.
  Run a fresh seed-42 episode with Qwen3, inspect the native UI, and compare
  food/score/turns/latency against matched Mistral and deterministic baselines.

## 2026-12-31 — First live win and native animation controls

Status: User-reported win and native GUI observed; adjustable zoom and
interpolation implemented and unit-tested. New animated GUI verification
on the target Mac remains pending. Base: `e0d5de0272fddc6da10108c7969aac3e5e5306b6`.

- User-provided `qwen3:4b` run on MCP port 8002 ended `Status=win`,
  version 75, score 1375.0, food remaining 0; shell reported ~41 seconds
  (~0.55 seconds/turn, rounded total, not isolated inference latency). User
  reported visually observing the game; the pasted log does not independently
  establish the server seed for this episode. This is one successful run,
  not a measured win rate or a matched model comparison.
- Added native `--zoom` (0.25–4, default 1.0) and `--frame-time` (0–2
  seconds, default 0.4). Reuse the bundled player drawing method with
  approximately 30 interpolation samples per second. No new game state
  or action is generated for animation, and stationary/non-adjacent moves
  snap to their final position. Ghost rendering remains the original
  implementation. GUI and engine thread ownership are unchanged.
- Smooth movement is a presentation improvement only. Every action still
  requires a fresh LLM inference and committed MCP receipt; gaps remain
  possible, and animation longer than inference cadence can cause a
  display backlog. No frames are intentionally dropped.
- 50/50 unit/local HTTP tests passed (47 existing, 3 new animation tests)
  on Linux Python 3.12.16; source compilation and diff checks passed.
  Tests verify sample count, exact final coordinate, zoom, total scheduled
  delay and no state mutation. Actual Tk rendering was not run here.
- Direct headless engine check (user's local vendor files, MCP registration
  stub because installed SDK differs): `originalClassic` is 28 x 27,
  starts with 229 food/4 ghosts, valid action East advanced version 0 → 1,
  score 9, and produced five ordered display frames. The original board
  needs a higher turn budget; this was not a full gameplay evaluation.
- Next: verify native animation and window size on Mac, then run
  originalClassic with a bounded 600-turn/1200-second mission if desired.
  Reproducible matched evaluation and latency breakdown remain pending.

## 2026-12-31 — Uncapped normal gameplay

Status: Implemented and unit-tested; next live full-board episode pending.
Base: `980961b06ef4dfb2fd4399637f2fe25bfd86562d`.

- Normal LLM gameplay no longer imposes a default turn cap or mission
  deadline; loop until the engine reports win/loss. User interruption,
  invalid output, communication failure and ambiguous actions still stop
  rather than silently retrying. Explicit --max-turns and
  --deadline-seconds remain available for bounded experiments.
- Each MCP call has a separate 30-second timeout; the local Ollama HTTP
  timeout stays 120 seconds. Unlimited turns do not mean unlimited
  individual network wait or guaranteed termination. If the agent does not
  reach a terminal state, interrupt manually. The server still retains
  in-memory action receipts for the entire game, so very long runs use
  increasing receipt storage; no change to receipt retention semantics.
- 53/53 unit/local HTTP tests passed on Linux Python 3.12.16; source
  compilation and diff checks passed. Added a 30-turn fixture that exceeds
  the former 25-turn default, loss termination, and CLI defaults test.
  The explicit one-turn limit test continues to pass. No new live inference
  or full-board outcome was measured.

## 2027-01-01 — Five-turn Monte Carlo lookahead

Status: Implemented, unit-tested and directly checked against the locally
supplied engine. Live pinned-MCP/Ollama/GUI and matched win-rate evaluation
pending. Base: `2eff2a7f2c1021aba1ddeb42e31e387c14e7094c`.

- Added read-only, game/version-checked `evaluate_actions` MCP tool.
  Default: five full turns, 64 samples per legal first action. Bounds:
  1–8 turns and 1–128 samples; 0 lookahead disables the tool in the agent.
  Cloned state transitions use the actual engine, including terminal outcomes,
  capsule effects, ghost movement, collision and score changes.
- Future ghost actions are uniformly sampled from legal moves with private,
  paired sample seeds derived from the observed version. Future player
  decisions use a cheap deterministic proximity/food policy. The resulting
  probabilities are conditional estimates under that proxy, not the LLM's
  exact future policy or guaranteed safety.
- The LLM receives per-action death counts/probability, wins and mean food
  collected. It chooses the action; exact one-turn guardrail and anti-stall
  filtering are unchanged. The disabled-lookahead baseline retains its
  original evidence and prompt. No model or dependency upgrade.
- 60/60 unit/local HTTP tests passed on Linux Python 3.12.16 (7 new).
  New tests cover later-turn loss, early win, repeatability, no state/RNG
  mutation, exception cleanup, invalid budget/contract, versioned MCP
  evidence flow and stale evidence rejection. The target Mac uses Python
  3.13; the installed MCP SDK here differs from the project pin.
- Direct originalClassic engine check (MCP registration stub, seed 42):
  v0 three default evaluations 0.417/0.444/0.391 seconds (median 0.417);
  v53 close-ghost snapshot 0.374 seconds. All three initial estimates
  matched. Observation, RNG, explored-state set, receipts and GUI queue
  were unchanged; the next real action matched the no-simulation reference.
  Wrong game ID and stale version were rejected. These are isolated engine
  timings, not end-to-end inference or Mac measurements.
- Next: restart native MCP on Mac, compare Qwen3 with lookahead off/on
  over matched seeds. Record outcome, turns, score, food remaining and total
  duration; no win-rate improvement or victory is claimed yet.

## 2027-01-01 — Capsule-aware scared-ghost pursuit

Status: Implemented, unit-tested and directly exercised on the supplied
engine. Live Qwen3/MCP on Mac remains pending.
Base: `e3df40439e76dcefc5837977d4b640a91fe1b813`.

- Added wall-aware reverse-BFS target distances with half-grid collision
  cells, bounded topology/target cache and two-turn expiry buffer. Prefer
  improving scared-ghost approaches, including immediate capture on the
  last scared turn. Ghosts move; this is a stationary-target proxy.
- New `chase_scared_ghosts` strategy mode bypasses food-only stall filtering
  only for zero-one-turn-risk pursuit candidates tied for best sampled
  survival. Immediate safe game victory wins over optional capture.
  The local LLM selects within the eligible moves; ordinary food mode resumes
  when no qualifying chase exists. Capsule consumption resets stall tracking.
- Rollout continuation policy v2 also chases while avoiding active threats.
  Actual engine per-turn capture flags yield capture-sample frequency and
  mean ghosts eaten. The LLM sees these plus mean score. A capture trajectory
  can still end in death. Old rollout policy responses fail validation;
  restart both processes. No dependencies or model changes.
- 70/70 unit/local HTTP tests passed on Linux Python 3.12.16; source
  compilation and diff checks passed. New tests cover wall detours,
  half-grid contact, timers, chase-vs-food continuation, stall bypass,
  immediate capture, higher rollout risk, active ghost and immediate win.
- Direct originalClassic seed-42 engine check (MCP registration stub,
  deterministic selection using risk/capture/distance evidence): capsule
  consumed v21 with all timers 39; 37 chase turns, actual ghost capture
  at v58 (score 712). Default 5x64 simulations during these chase turns:
  median 0.472 s, maximum 0.806 s; at least one candidate had 64/64
  trajectories with capture. Observation/RNG/receipt count unchanged after
  each evaluation. This was not a live model run or evidence of win rate.
- A separate close-ghost synthetic engine probe showed capture available
  in rollouts but did not activate chase mode under the conservative
  risk rule. Do not equate capture likelihood with safety.
- Next: target Mac native UI + Qwen3 verify post-capsule chase and measure
  win rate and latency over matched seeds. No guaranteed victory or capture.

## 2027-01-01 — Mission-first capsule tactics (corrective change)

Status: Implemented, regression-tested and checked against the supplied
headless engine. User reported that v2 pursued ghosts blindly after a
capsule, ignoring the mission. Live model verification remains pending.
Base: `6bc6c100568511200c43049074cd302f49179ddd`.

- Removed the mandatory chase strategy mode and pursuit-only action filter.
  Keep ghost distance/timer evidence alongside immediate win, food, capsule,
  one-turn and rollout risk, and simulated win/food/score evidence. Prompt
  prioritizes the supplied mission: for a win objective, survive and clear
  food; ghost points only when there is a justified opportunity without
  extra risk or meaningful detour. The local LLM selects eligible moves.
- Exact one-turn safety guardrail retained. The anti-stall filter with
  rollouts only removes revisits when a less-visited safe alternative is no
  worse on sampled death, win/food progress, immediate food/capsule/win, and
  surviving capture evidence. With lookahead disabled, retain immediate
  food/capsule opportunities in addition to least-visited eligible moves.
  Multi-turn estimates remain advisory, not an exact safety bound.
- Continuation policy v3 puts nearby ghost capture behind food progress;
  only a close capture opportunity breaks an otherwise equal food choice.
  Added count/probability of captures in trajectories alive at the horizon
  (including terminal wins). A capture followed by a loss is not counted
  as a surviving capture. Old rollout payloads are incompatible; restart
  both processes. No dependencies/model changes.
- 72/72 unit/local HTTP tests passed on Linux Python 3.12.16; source
  compilation and diff checks passed. Regression tests include distant
  chase versus food in mock agent loop, immediate capture without forced
  pursuit, avoiding a riskier anti-stall alternative, expired timer,
  capture followed by death, and food-first continuation.
- Direct originalClassic seed-42 engine check (MCP registration stub):
  capsule v21, timers 39. All three safe actions North/West/Stop available.
  Five-turn 64-sample estimates: death counts all 0, mean food 5/3/4,
  capture counts all 0; North's stationary ghost target was still 24
  steps away after moving. Evaluation took 0.480 s, with observation,
  live RNG and receipts unchanged. Deterministic mission-first proxy
  collected ten food over the next ten turns (209 -> 199), game
  ongoing at v31. This is not a live LLM result or a win-rate estimate.
- Next: restart both processes on Mac and observe Qwen3 under the same
  objective, model, layout and seed. Collect matched full-episode outcomes;
  the new prompt does not guarantee sound model decisions.

## 2027-01-01 — Documentation refresh (current single-agent architecture)

Status: Documentation updated and checked against the current source.
Base: `de69e88320c1799a059ac815fa7b1f606c3bff63`.
No source, dependency, model or game behavior changes.

- Reworked README around the current single-LLM/MCP workflow with setup,
  native viewer/headless launch, CLI defaults, smoke checks, architecture,
  evaluation provenance and honest limitations.
- Added [architecture.md](architecture.md): AI model versus agent versus
  agent harness; tool boundaries and five actual MCP tools; state ownership,
  game ID/version, static map caching, transaction and receipt semantics,
  context/memory, structured model output, loop and failure handling.
- Added [risk-analysis.md](risk-analysis.md): exact one-turn probability
  tree, weighted branch mathematics versus naive leaf counting, actual
  ghost movement/collision/timer/capsule rules, per-first-action BFS,
  finite-horizon Monte Carlo, capture-and-survival metric and optional
  mission-first ghost tactics. Distinguishes reverse-BFS ghost targeting
  from the existing per-first-action food planner.
- Verified current implementation file hashes against the GitHub base,
  ran the risk guide's pure-Python example (death probability 1/3;
  three evaluated branches, one lethal), checked relative links and
  Markdown fences, and reran 72/72 unit/local HTTP tests on Linux Python
  3.12.16 (MCP 1.29.0, Pydantic 2.13.4 installed here, different from
  repository pins). The read-only MCP guide example and latest native
  GUI/Qwen3/pinned-SDK target run were not run in this documentation step.
- Documented known limitations: no persistent command receipts or
  authentication, version-only mutation precondition and restart race,
  conditional sampled risk, no independent model quality verifier, and
  absence of matched live-model win-rate claims.
- Next: target Mac live verification and matched full-episode evaluation;
  do not infer quality improvement from the documentation or unit tests.

## 2027-01-01 — Minimal single-agent product tree

Status: Cleanup implemented, tested and dependency lock checked.
Base: `6b449798de4c161467cef7209e9a2d28cc794da5`.

- Removed the obsolete coordinator, separate analysis servers, service
  adapters, mission/report DTOs, deterministic policy experiments,
  benchmark artifacts, old smoke scripts and tests dedicated to removed
  modules. The current LLM harness, pure route/risk/ghost analysis,
  Monte Carlo rollouts, all five MCP tools, native viewer and spectator
  remain. Earlier revisions remain available in Git history.
- Removed unused direct dependencies and settings, plus the nonfunctional
  hello-world console entry. Retained the local engine launcher and
  unchanged MCP/Pydantic/Pydantic Settings version pins. Settings now ignore
  unknown dotenv entries so an existing local config does not fail startup;
  compare its known keys against the updated example.
- The package resolver could not fetch the pinned release metadata in
  the offline environment. Pruned the existing lock dependency graph
  (including required extras and platform-marked dependencies) from
  53 to 33 packages, preserving every retained package's version, source,
  dependency metadata and wheel hashes. `uv lock --check --offline` and
  `uv export --locked --offline` passed using Python 3.13.5. No pinned
  package installation was possible here.
- 64/64 retained tests passed on Linux Python 3.12.16; source compilation
  and diff checks passed. The previous total of 72 included nine tests
  for removed modules; a new dotenv compatibility test was added and the
  nested observation test now covers the retained receipt contract.
- Direct supplied-engine checks (MCP tool registration stub due to SDK
  mismatch): verified the five registered tools, originalClassic seed 42
  5x64 rollouts with unchanged observation/RNG/receipts, real versioned
  East action to v1 (score 9, food 228), idempotent replay/lookup and stale
  version rejection. Separate one-food fixture rejected an illegal move
  without mutation, won on the last food, preserved receipt replay and
  rejected post-terminal actions. No live pinned-MCP/Ollama/GUI run.
- Updated README, architecture and progress to describe the retained
  product only; kept the detailed risk analysis guide. Active tree
  contains no retired service artifacts or dependencies. This cleanup
  does not alter the game policy or model and is not a new win-rate claim.
- Next: `git pull --ff-only`, `uv sync --locked`, run the retained tests
  on the user's Python 3.13 target and restart the game server/agent for
  native full-board play. Continue matched live evaluation.

## 2027-01-01 — README gameplay animation

Status: Demo recorded and GIF validated (documentation only).

- Captured 25 real committed engine observations (initial state plus 24
  version-checked actions), using the locally supplied `smallClassic`
  engine and ghost seed 42. A deterministic selector ranked the existing
  harness's allowed candidates using exact risk, 5-turn/64-sample rollouts,
  food progress and visit history; no model was invoked.
- Food remaining decreased from 55 to 32; score reached 206 at version 24
  and status was ongoing. The clip is not a full episode or win-rate result.
- Executed the existing spectator's Canvas render function on the recorded
  snapshots to produce a looping 760 × 422 GIF (31 frames, 6.2 seconds).
  Verified the generated file and inspected a rendered frame.
- Linux Python 3.12.16; pinned MCP SDK, native display and Ollama unavailable.
  The game server's tool registration was stubbed; actual engine transitions
  and action receipts ran directly. No game code or dependencies changed.
- Next: optionally replace with a live local-model native-GUI recording
  after target Mac verification.

## 2027-01-01 — Native GUI only

Status: Redundant browser viewer removed; retained unit tests passed.

- Removed `src/gamefoundry/spectator.py` and its five dedicated unit/HTTP
  tests. Retained the original engine graphics integration in
  `native_gui.py` and its tests. No changes to the MCP tools, model harness,
  risk analysis, route planner, rollout logic or dependency lock.
- Updated the README and architecture guide. Older progress entries describe
  historical revisions. Retained the existing README GIF temporarily with
  explicit historical labeling; replace it with a real native-GUI LLM
  recording from the target Mac when available.
- 59/59 retained unit tests passed on Linux Python 3.12.16 (Pydantic 2.13.4);
  source compilation passed. Pinned MCP/Ollama/native display execution was
  not verified in this environment.
- Next: pull on the target Mac, verify the pinned runtime and record a short
  native-GUI gameplay clip.

## 2027-01-01 — Native gameplay GIF

Status: User-provided macOS recording converted and README asset replaced.

- Selected a clean 32-second excerpt showing food collection and a capsule
  activation; excluded desktop transitions and other windows. Cropped to
  gameplay and score, scaled to 760 × 318, encoded at 12 fps and 2.5×
  playback speed. The 154-frame looping GIF lasts 12.83 seconds (357499 bytes).
- Inspected representative frames and validated the GIF. Source recording
  does not establish a terminal result or independently identify the model;
  the clip is not a matched benchmark. Original recording not committed.
- No runtime or dependency changes. Full-board live evaluation remains pending.

## 2027-01-01 — Public repository preparation

Status: README quickstart and source attribution reviewed; release preparation.

- Added a standalone clone/install/model/engine setup guide, small-board
  first run, two-terminal workflow, and troubleshooting. Retained the
  architecture, risk guide, native gameplay GIF and honest test limitations.
- Reviewed all 23 reachable commits on master before this documentation change:
  no tracked vendor directory or .env file, and a pattern scan of 166 unique
  text blobs (excluding lockfile and GIFs) found no obvious credentials or
  personal local paths. This is a limited review, not a formal security audit.
- No runtime changes; prior 59-test result remains historical. Clean install
  on a new external machine has not been executed here.
