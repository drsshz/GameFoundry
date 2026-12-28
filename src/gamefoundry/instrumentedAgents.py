import json
from time import perf_counter_ns

from game import Directions
from gamefoundryAgents import (
    GreedyScoreAgent,
    MobilityAwareAgent,
    GreedyNoStopAgent,
    MobilityNoStopAgent,
)


class InstrumentationMixin:

    def registerInitialState(self, state):
        self.initial_food = state.getNumFood()
        self.moves = 0
        self.stop_count = 0
        self.decision_time_ns = 0

    def getAction(self, state):
        start = perf_counter_ns()

        action = super().getAction(state)

        self.decision_time_ns += perf_counter_ns() - start
        self.moves += 1
        self.stop_count += int(action == Directions.STOP)

        return action

    def final(self, state):
        metrics = {
            "agent": type(self).__name__,
            "score": state.getScore(),
            "moves": self.moves,
            "stop_rate": self.stop_count / max(self.moves, 1),
            "food_consumed": self.initial_food - state.getNumFood(),
            "avg_decision_ms": (
                self.decision_time_ns / max(self.moves, 1) / 1e6
            ),
        }

        print("METRICS:", json.dumps(metrics))


class InstrumentedGreedyAgent(
    InstrumentationMixin, GreedyScoreAgent
):
    pass


class InstrumentedMobilityAgent(
    InstrumentationMixin, MobilityAwareAgent
):
    pass


class InstrumentedGreedyNoStopAgent(
    InstrumentationMixin, GreedyNoStopAgent
):
    pass


class InstrumentedMobilityNoStopAgent(
    InstrumentationMixin, MobilityNoStopAgent
):
    pass