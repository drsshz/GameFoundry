import random

from game import Agent, Directions


class RandomPolicyAgent(Agent):

    def getAction(self, state):
        return random.choice(
            state.getLegalActions(self.index)
        )


class GreedyScoreAgent(Agent):

    allow_stop = True

    def evaluate(self, state):
        return state.getScore()

    def candidate_actions(self, state):
        actions = state.getLegalActions(self.index)

        if not self.allow_stop:
            moving_actions = [
                action for action in actions
                if action != Directions.STOP
            ]
            return moving_actions or actions

        return actions

    def getAction(self, state):
        actions = self.candidate_actions(state)

        scores = [
            self.evaluate(
                state.generateSuccessor(self.index, action)
            )
            for action in actions
        ]

        best_score = max(scores)

        return random.choice([
            action
            for action, score in zip(actions, scores)
            if score == best_score
        ])


class MobilityAwareAgent(GreedyScoreAgent):

    mobility_weight = 2.0

    def evaluate(self, state):
        score = super().evaluate(state)

        mobility = sum(
            action != Directions.STOP
            for action in state.getLegalActions(self.index)
        )

        return score + self.mobility_weight * mobility


class GreedyNoStopAgent(GreedyScoreAgent):

    allow_stop = False


class MobilityNoStopAgent(MobilityAwareAgent):

    allow_stop = False