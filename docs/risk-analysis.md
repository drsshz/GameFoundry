# Risk analysis and search: from exact probabilities to multi-turn rollouts

This guide follows the current GameFoundry implementation at
[`de69e88`](https://github.com/drsshz/GameFoundry/commit/de69e88320c1799a059ac815fa7b1f606c3bff63).
The algorithms produce evidence for the LLM; none chooses the actual live
move in isolation. See [architecture](architecture.md) for the MCP and
agent-harness lifecycle.

## 1. Why the agent needs more than an LLM

A wall-aware shortest path may lead directly into a ghost. A nearby scared
ghost may be an attractive bonus but become dangerous before the player
arrives. A locally safe move can lead into a dead end several turns later.
The mission is to win by surviving and clearing all food; maximizing an
individual reward is not the same objective.

GameFoundry therefore separates three questions:

| Question | Algorithm | Where it runs |
|---|---|---|
| Where can I move toward food? | BFS on the maze topology | Local harness |
| Can I die during this specific move and its ghost cycle? | Exact finite probability tree | Local harness |
| What might happen over several turns? | Monte Carlo trajectories using the supplied engine | MCP server |
| Is a scared ghost an optional opportunity? | Reverse BFS to its current collision cells plus capture evidence | Local harness and rollout continuation |

A **full turn** means one player action, then each ghost's legal action in
index order, unless a terminal outcome stops the cycle. Five future turns
do not mean five individual ghost moves.

## 2. Exact one-turn risk analyzer

Source: [risk_analyzer.py](../src/gamefoundry/risk_analyzer.py).

### Inputs and outputs

`assess_risk(observation: GameObservation, board_map: BoardMap) -> RiskAssessment`
takes a current, grid-aligned player snapshot and the immutable maze.
It needs each ghost's current position, direction, scared timer and spawn
position because all four influence the transition. It also needs food,
capsules, the exposed collision tolerance and scared duration.

The analysis supports the modeled `RandomGhost` policy, whose choices
are uniform over **legal** actions, not over all compass directions.
An unsupported rule set is not interchangeable with this analyzer.
A terminal observation yields no candidates.

For each legal player action (including `Stop`) it returns:

- `death_probability`: probability mass of losing within this full turn.
- `evaluated_sequences`: number of terminal leaves examined in the
  enumeration, including early stops after a death.
- `lethal_sequences`: number of those leaves that are lethal.

The report also carries the game ID, observed version, horizon of one,
method/method version and assumptions. It does not choose the move, alter
food or mutate the live engine. Probability is exact **under the modeled
transition and uniform ghost assumptions**, subject to floating-point
arithmetic. It is not a guarantee about later turns.

### The transition order matters

The implementation follows the relevant supplied-engine rules rather
than treating every ghost as a static obstacle:

1. Apply the candidate player displacement and check the destination
   is an open grid cell.
2. If the destination contains a capsule, set all ghost scared timers to
   the rule's scared duration before checking player contact.
3. If this is the last food, return zero loss probability: the supplied
   engine gives the terminal win precedence over a lethal collision/ghost
   cycle.
4. Resolve player contact with each ghost. If Manhattan distance is within
   collision tolerance and the ghost is active (`scared_timer=0`), this
   branch is a certain loss. If scared, the ghost is captured, resets to
   its spawn point with direction `Stop` and timer zero.
5. For each ghost in order, determine its legal choices, move it according
   to its speed, decrement its timer, apply expiry snapping, and resolve
   contact with the player. A lethal branch stops immediately; a scared
   capture updates the ghost to its active spawn state.
6. Continue the recursion until every ghost has moved; that surviving leaf
   contributes zero death probability.

The supplied engine reports a collision tolerance of 0.7 Manhattan units
and a capsule scared duration of 40 turns. The exact analyzer uses these
values from the observation rather than substituting Euclidean distance.

### How legal ghost actions are calculated

`_legal_ghost_actions()` reconstructs the legal moves from position,
direction and walls:

- At an integer cell, consider adjacent accessible cells.
- Ghosts cannot choose `Stop`. Remove the reverse of the current
  direction when another legal move exists; a forced reversal at a dead
  end remains possible.
- A ghost between grid cells continues its existing direction rather than
  turning in the middle of an edge.
- Active speed is one grid unit per ghost move; scared speed is half a
  grid unit.
- The timer decrements **after** the ghost moves and before its collision
  test. If the old timer is 1, the engine snaps to the nearest grid point
  (the analyzer uses `floor(value + 0.5)`) and the ghost is now active.

That last detail prevents a common reasoning error: a ghost with
`scared_timer=1` may be edible when the player moves, but can become
lethal during its own move. For example, an uncollected ghost at (2,1)
with timer 1 moving East goes to (2.5,1), snaps to (3,1), and is active
when contact at (3,1) is tested. A timer value of zero never means scared.

### Worked example: one ghost, three legal moves

A synthetic open board, not a particular game layout:

- Player starts at (1,1) and selects East, reaching (2,1).
- Ghost starts at (3,1), currently faces North, timer zero.
- Its reversal South is disallowed because alternatives exist. Its legal
  moves are North, East and West. Stop is not a ghost choice.
- Each has probability 1/3. Only West reaches (2,1).

```mermaid
flowchart TD
    P["Player East: (2,1)"] --> G["Ghost: (3,1), facing North"]
    G -->|"1/3 North"| S1["Survive"]
    G -->|"1/3 East"| S2["Survive"]
    G -->|"1/3 West"| D["Loss"]
```

Therefore `P(loss | East, state) = 1/3 ≈ 0.3333`.

This example is exercised by
[test_risk_analyzer.py](../tests/test_risk_analyzer.py). A minimal runnable
version uses only the contracts and pure Python analyzer, not MCP,
Ollama or the vendor engine:

```python
from gamefoundry.contracts import (
    Action, BoardItems, BoardMap, GameObservation, GameRules,
    GameStatus, GhostObservation, PlayerObservation,
)
from gamefoundry.risk_analyzer import assess_risk

board = BoardMap(
    layout_id="risk-fixture", width=5, height=5, wall_positions=(),
)
observation = GameObservation(
    game_id="risk-fixture",
    version=3,
    player=PlayerObservation(
        position=(1, 1),
        direction=Action.STOP,
        legal_actions=(Action.EAST,),
    ),
    ghosts=(GhostObservation(
        position=(3, 1),
        start_position=(4, 4),
        direction=Action.NORTH,
        scared_timer=0,
    ),),
    items=BoardItems(food_positions=((0, 0), (4, 4)), capsule_positions=()),
    rules=GameRules(
        ghost_policy="RandomGhost",
        scared_time_duration=40,
        collision_tolerance=0.7,
    ),
    score=0,
    status=GameStatus.ONGOING,
)

candidate = assess_risk(observation, board).candidates[0]
print(candidate.death_probability)     # 0.3333333333333333
assert candidate.evaluated_sequences == 3
assert candidate.lethal_sequences == 1
```

### Multiple ghosts: multiply along branches, sum lethal mass

The algorithm recursively evaluates ghost 1, then ghost 2, and so on.
A branch with $k$ legal actions has conditional weight $1/k$ for each
action. For a terminal sequence $s$, multiply the conditional weights
along its path. Sum only the lethal sequence probabilities:

$$
P(\text{loss}\mid a,S)=
\sum_{s\,\text{lethal}}\prod_{i\,\text{visited in }s}
\frac{1}{|A_i(S_i)|}
$$

Here $S_i$ is the state at ghost $i$'s move, and $A_i(S_i)$ its legal
action set. An early loss has no later ghost transitions.

For example, suppose ghost 1 has two equally likely moves. One is
immediately lethal; the other survives and ghost 2 has three equally likely
moves, one lethal:

```text
Ghost 1: lethal (1/2)                           -> loss
             safe (1/2)
                  Ghost 2: lethal (1/3)         -> loss (1/6)
                           safe   (1/3)         -> survive (1/6)
                           safe   (1/3)         -> survive (1/6)
```

$$
P(\text{loss})=\tfrac12+\tfrac12\cdot\tfrac13=\tfrac23
$$

Two of four terminal leaves are lethal, but `2/4 = 0.5` is **wrong**:
the leaves have different probabilities. `evaluated_sequences` and
`lethal_sequences` are diagnostic counts, not a generally valid
denominator/numerator for exact risk.

Internally `_enumerate_ghost_turns()` accumulates
`branch_probability * child.death_probability`; a lethal child
contributes the branch's whole probability. Base case: all ghosts have
moved without death, probability zero.

With $A$ candidate player moves, $G$ ghosts and up to $b$ choices per
ghost, the worst-case number of branches grows on the order of
$A b^G$, excluding per-branch bookkeeping. This is feasible for a single
cycle on the supplied board. Extending exact enumeration over many future
player decisions and ghost cycles creates a much larger tree and requires
a future player policy. Hence the separate Monte Carlo method.

## 3. Food routes: what BFS does and does not do

Source: [route_planner.py](../src/gamefoundry/route_planner.py).

Represent the open maze cells as graph vertices and each legal adjacent
step as a unit-cost edge. Breadth-first search uses a FIFO queue. The first
visited food is at minimum graph distance among reachable targets for
that search.

```text
start -> first_position (candidate first action)
queue = [first_position]
parents = {start: None, first_position: start}

while queue is not empty:
    position = queue.popleft()
    if position contains food:
        reconstruct path by following parents back to start
        return path
    for each open, previously unvisited neighbor:
        parents[neighbor] = position
        queue.append(neighbor)
```

The current implementation evaluates each legal moving first action
separately. It returns one shortest route to reachable food **conditioned
on that initial step**, including the initial cell and destination in the
path. The distance is `len(path) - 1`. Neighbor order is North, South,
East, West; candidates are sorted by distance, action value and target.
There is no food-route candidate for `Stop` or unreachable food.

This is not a search over all future action sequences. The parent map marks
the start as visited, so a candidate route cannot immediately backtrack
through that start cell; a route can be absent even if food would be
reachable by such a reversal. BFS also does not model ghost danger,
capsule timing or future food collection beyond its nearest target.
The harness supplies these separate facts. It replans every turn as food
and the player position change.

With $V$ open cells, $E$ edges and $A$ moving first actions the route
search costs up to $O(A(V+E))$, with $O(V)$ working memory per search.
An all-food multi-source reverse BFS is a possible future optimization;
it is **not** what this food planner implements today. The ghost-target
planner below does use reverse BFS.

## 4. Monte Carlo: risk beyond one turn

Source: [rollout.py](../src/gamefoundry/rollout.py) and the MCP
[`evaluate_actions`](../src/gamefoundry/mcp_server.py) tool.

### Why sample instead of enumerate?

A move can be safe over one full turn and dangerous on the next. Exact
enumeration asks a precise, short-horizon question. Monte Carlo estimates
a different conditional quantity: loss by a finite horizon when the
first action is fixed and **subsequent player moves follow a named policy**.

For each legal first action, start $N$ independent pseudorandom trajectories
from cloned states. The server defaults to $H=5$ full turns and $N=64$
trajectories per action. Ghost actions are drawn uniformly from their actual
engine legal actions, and the engine generates every actual transition
inside the simulated trajectory. Terminate a trajectory immediately at
win/loss or the chosen horizon.

```mermaid
flowchart TD
    S["Observed state S at version v"] --> A["For each legal first action a"]
    A --> N["For each of N sample seeds"]
    N --> C["Clone state"]
    C --> T["Play a, sample ghost moves, apply engine rules"]
    T --> Q{"Terminal or H turns?"}
    Q -->|"No"| P["Choose next move using continuation policy"]
    P --> T2["Play next move; sample ghosts"]
    T2 --> Q
    Q -->|"Yes"| M["Record loss, win, food, score, captures"]
    M --> R["Aggregate per-action statistics"]
```

`_turn()` calls the supplied engine for the player and each ghost. The
first move is the candidate being evaluated; later player actions use
`continuation_action()`. The current policy version is
`survive_food_then_opportunistic_capture_v3`.

The continuation policy is intentionally inexpensive: penalize proximity
to active or expiring ghosts (capsule contact changes the danger);
then prefer an immediate win and short food distance; only a nearby scared
target (at most one remaining step after the candidate move) breaks
otherwise equal food choices. Finally prefer non-Stop and deterministic
ordering. This is a conservative heuristic, not a perfect policy and
not a call to the LLM at every simulated node. It can miss safer long-term
routes. The live LLM may choose a different future action.

### The estimators

Let $D$ be the number of trajectories ending in loss by the horizon,
$W$ the wins, $C$ the trajectories with at least one ghost capture,
and $C_s$ those with a capture and **no loss by the horizon** (including
wins). Divide by the total number of samples $N$:

| Metric in LLM evidence | Calculation | Interpretation |
|---|---|---|
| `rollout_death_probability` | $D/N$ | Estimated loss within the horizon |
| `rollout_win_probability` | $W/N$ | Estimated terminal win within the horizon |
| `rollout_capture_probability` | $C/N$ | At least one capture, even if the player later dies |
| `rollout_surviving_capture_probability` | $C_s/N$ | At least one capture and alive/won at the horizon |
| `rollout_mean_food_collected` | Mean of initial food count minus final food count | Food progress across all samples |
| `rollout_mean_ghosts_eaten` | Mean capture count per trajectory | May exceed one with multiple captures |
| `rollout_mean_score_delta` | Mean of final minus initial engine score | Includes actual game scoring, time penalties and terminal bonuses/penalties |

A trajectory that ate a ghost and died afterward counts in $C$ and
$D$, **not** $C_s$. Capture probability and capture-and-survival
probability are joint event frequencies with the same denominator, not
a conditional probability given survival. `samples_with_ghost_capture`
and `samples_with_surviving_capture` are raw counts in the MCP contract.
The engine's per-turn capture flags are used directly; score changes
alone are not reliable capture counters. Wins and deaths are mutually
exclusive, but ongoing trajectories at the horizon are neither.

Example: 64 trajectories, 20 capture a ghost, six of those subsequently die.
Raw capture probability is 20/64 = 31.25%; surviving capture probability
is 14/64 = 21.875%. Even the latter is not a probability of eventual victory.

### What zero means, and what it does not mean

If 0 out of 64 trajectories die, the point estimate is zero. It does not
prove the true conditional loss probability is zero. A rare death may not
appear in a finite sample. For illustration, under independent Bernoulli
sampling of a fixed state/action/policy, a one-sided 95% upper bound after
zero observed losses is $1-0.05^{1/N}$, approximately 4.57% for $N=64$.
This bound is an educational example, **not** a confidence interval
produced by the implementation. It also does not account for policy
mismatch or extend the horizon.

The exact one-turn result is different: zero probability means the modeled
one-turn tree has no lethal branch, under its rule assumptions. It says
nothing about the second turn. Do not mix the two zero values.

### Isolation, determinism and performance

The MCP server evaluates the exact requested game ID and version under
the state lock, with seed equal to the observed version. The rollout
function generates a list of private sample seeds and reuses the same
seed list across first actions to make comparisons more reproducible.
Each trajectory gets its own `Random` instance and deep-copied initial
state. Ghost legal actions are sorted before random choice. This random
stream is separate from the live ghost RNG; it does not predict the
actual future random sequence.

The engine's `generateSuccessor()` also records explored states in a
class-wide instrumentation set. Rollouts temporarily substitute a sink for
that set and restore the original in `finally`, under the server lock.
Live game version, score, receipts, GUI frames and ghost RNG must remain
unchanged by an evaluation.

At most $ANH(G+1)$ engine sub-transitions occur, before early terminal
stops, where $A$ is the number of legal player moves and $G$ the number
of ghosts. With five possible player moves, four ghosts, 64 samples and
five turns, the upper bound is 8,000 transitions, plus copying and
continuation analysis. Larger horizons/sample budgets cost more CPU and
may delay subsequent server calls. On a headless original-board snapshot
at version 21, the isolated default evaluation took 0.480 seconds in the
development environment; that is not model latency, GPU performance or
a promise for another machine. Benchmark using matched state/layout/seed
and budget rather than assuming more samples improve the win rate.

## 5. Scared-ghost opportunities: reverse BFS and the timer

Source: [ghost_chase.py](../src/gamefoundry/ghost_chase.py).

A scared ghost moves at half speed and may be located between two grid
cells. The helper builds all open integer **collision cells** within the
collision tolerance of its current position; for instance at (2.5,1)
both (2,1) and (3,1) are possible contact cells at tolerance 0.7. It
runs reverse, multi-source BFS from those cells, obtaining the minimum
maze distance from each reachable open cell to any of them, including
wall detours. The private distance-map cache is bounded at 256 entries
and keyed by board topology and target cells.

For each candidate action:

- Ignore active ghosts (timer zero).
- Evaluate the distance from the candidate destination to the current
  ghost's collision cells and compare it with the current player's
  distance. Require progress unless the destination makes contact.
- For non-immediate pursuit, require
  `scared_timer >= 1 + distance_after_move + 2` (current move,
  remaining distance, two-turn expiry buffer).
- Immediate contact can be eligible even with timer one because player
  contact happens before the ghost's own decrement. The risk analyzer
  and rollouts still account for the rest of the turn, including respawn.
- Select the closest eligible target for that action, breaking ties by
  larger timer then one-based ghost index.

The result (`ghost_index`, `distance_after_move`, `scared_timer`,
`capture_now`) is tactical **evidence**. The target is assumed stationary
for this distance estimate; ghosts actually move. A reachable target
with a large timer is not automatically a good option. The horizon may
show no captures, and the route may delay food or endanger survival.
The post-capsule mission is still the user-supplied objective.

## 6. Combining the evidence without replacing the objective

Consider these illustrative candidate statistics for the same state and
64-sample, five-turn horizon (not a measured experiment):

| Action | Exact one-turn death risk | Rollout deaths | Mean food | Captures | Surviving captures |
|---|---:|---:|---:|---:|---:|
| North | 0 | 8/64 | 3.0 | 12/64 | 8/64 |
| East | 0 | 0/64 | 4.5 | 0/64 | 0/64 |
| West | 1/3 | 24/64 | 5.0 | 0/64 | 0/64 |

West is excluded by the exact one-turn guardrail because modeled zero-risk
options exist. A win-oriented model should normally prefer East over a
riskier, lower-food North despite North's ghost reward. If the North
candidate instead had similarly low risk and comparable food progress,
a nearby surviving capture could be a useful optional advantage.

This is exactly why the earlier mandatory chase mode was removed: a
stationary ghost-distance reduction and zero immediate risk are not
sufficient justification to spend dozens of turns pursuing ghost points.
The harness supplies the comparison facts and prompt and validates the
eligible action. It does not force the model to maximize a fixed reward
formula. Longer-horizon risk is advisory and the model may still make
strategic mistakes. See [architecture](architecture.md#model-invocation-and-guardrails)
for the exact filtering and memory rules.

## 7. Verification and limitations

Run from the repository root:

```bash
uv run python -m unittest discover -s tests -p 'test_risk_analyzer.py' -v
uv run python -m unittest discover -s tests -p 'test_rollout.py' -v
uv run python -m unittest discover -s tests -p 'test_ghost_chase.py' -v
uv run python -m unittest discover -s tests -p 'test_llm_agent.py' -v
```

The unit fixtures cover the one-in-three example, certain immediate loss,
capsule-before-collision, last-food victory, half-step scared behavior,
later-turn loss despite zero initial risk, terminal stopping, deterministic
sampling, restoration after exceptions, impossible capture counts,
capture followed by death, wall detours, timer expiry, and preserving food
choices instead of forcing a distant ghost chase. Direct supplied-engine
regressions additionally checked state/RNG/receipt isolation and
post-capsule mission progress. See the [README](../README.md#verification-and-limitations)
for test counts and evaluation limitations.

Remaining limitations:

- Exact enumeration is exact only for the modeled one-turn rules and
  uniform random ghosts, not arbitrary ghost AI, changed engine rules or
  all future trajectories. Float comparison follows the modeled tolerance.
- Monte Carlo is conditional on the continuation heuristic, current
  state, horizon and finite sampling; it cannot guarantee optimal play or
  anticipate the actual random stream.
- BFS is a static path estimate, not pursuit/interception or a global
  food-collection solution. Ghost reachability and risk change each turn.
- Prompt compliance and rationales are imperfect; the agent has no
  independent semantic quality verifier or learned value function.
- A fair performance/quality comparison needs repeated full episodes with
  the same model, mission, layout, seed set and experimental bounds.
  The recorded deterministic checks are not a measured live-model win rate.
