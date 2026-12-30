import unittest

from gamefoundry.contracts import (
    ExecutionMode, MissionCallMetrics, MissionExecutionMetrics,
    MissionObjective, MissionProgress, MissionReport, MissionSnapshot,
    MissionStopReason,
)


class MissionReportTests(unittest.TestCase):
    def make_report(self) -> MissionReport:
        return MissionReport(
            mission_id="mission-1", game_id="game-1",
            objective=MissionObjective.SURVIVAL_FIRST,
            execution_mode=ExecutionMode.MULTI_AGENT,
            stop_reason=MissionStopReason.MAX_TURNS,
            outcome="ongoing",
            progress=MissionProgress(
                initial=MissionSnapshot(version=0, score=0, food_remaining=10),
                final=MissionSnapshot(version=2, score=18, food_remaining=8),
                turns_completed=2,
            ),
            metrics=MissionExecutionMetrics(
                calls=MissionCallMetrics(
                    mcp_reads=3, mcp_actions=2, receipt_lookups=1,
                    route_agent_calls=2, risk_agent_calls=2,
                ),
                stale_conflicts=0, invalid_actions=0, elapsed_seconds=1.5,
            ),
            decisions=[], failures=[],
        )

    def test_derived_progress(self) -> None:
        report = self.make_report()
        self.assertEqual(report.progress.score_delta, 18)
        self.assertEqual(report.progress.food_collected, 2)

    def test_missing_snapshots_preserve_unknown_deltas(self) -> None:
        progress = MissionProgress(initial=None, final=None, turns_completed=0)
        self.assertIsNone(progress.score_delta)
        self.assertIsNone(progress.food_collected)

    def test_call_count_does_not_double_count_receipts(self) -> None:
        self.assertEqual(self.make_report().metrics.calls.call_count, 9)

    def test_json_roundtrip(self) -> None:
        report = self.make_report()
        payload = report.model_dump(mode="json")
        self.assertEqual(payload["progress"]["score_delta"], 18)
        self.assertEqual(payload["metrics"]["calls"]["call_count"], 9)
        self.assertEqual(
            MissionReport.model_validate_json(report.model_dump_json()), report
        )


if __name__ == "__main__":
    unittest.main()
