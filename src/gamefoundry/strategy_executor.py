import asyncio

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import Part, Task, TaskState, TaskStatus

from gamefoundry.contracts import (
    MissionReport,
    MissionRequest,
    MissionStopReason,
)
from gamefoundry.strategy_agent import run_mission


FAILED_REASONS = {
    MissionStopReason.SPECIALIST_FAILURE,
    MissionStopReason.INVALID_ASSESSMENT,
    MissionStopReason.MCP_FAILURE,
    MissionStopReason.STALE_CONFLICT,
    MissionStopReason.ACTION_OUTCOME_UNKNOWN,
}


class StrategyCoordinatorExecutor(AgentExecutor):
    def __init__(self) -> None:
        self.running_tasks: dict[str, asyncio.Event] = {}

    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        message = context.message
        task_id = context.task_id
        context_id = context.context_id
        if message is None or task_id is None or context_id is None:
            raise ValueError("A2A mission requires a message, task ID, and context ID.")

        cancellation = asyncio.Event()
        self.running_tasks[task_id] = cancellation
        updater = TaskUpdater(event_queue, task_id, context_id)
        mission_task: asyncio.Task[MissionReport] | None = None
        try:
            await event_queue.enqueue_event(
                Task(
                    id=task_id,
                    context_id=context_id,
                    status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                    history=[message],
                )
            )
            await updater.start_work()

            try:
                request = MissionRequest.model_validate_json(
                    context.get_user_input()
                )
            except Exception:
                await updater.failed(
                    updater.new_agent_message(
                        [Part(text="Mission request failed schema validation.")]
                    )
                )
                return

            mission_task = asyncio.create_task(
                run_mission(request, cancellation),
                name=f"gamefoundry-mission-{task_id}",
            )
            try:
                report = await asyncio.shield(mission_task)
            except asyncio.CancelledError:
                cancellation.set()
                report = await asyncio.shield(mission_task)

            finishing = asyncio.create_task(
                self._publish_report_and_finish(
                    updater,
                    report,
                    cancellation,
                ),
                name=f"gamefoundry-report-{task_id}",
            )
            try:
                await asyncio.shield(finishing)
            except asyncio.CancelledError:
                cancellation.set()
                await asyncio.shield(finishing)
        except asyncio.CancelledError:
            cancellation.set()
            if mission_task is not None:
                try:
                    report = await asyncio.shield(mission_task)
                    await self._publish_report_and_finish(
                        updater,
                        report,
                        cancellation,
                    )
                    return
                except Exception:
                    pass
            await updater.cancel()
        except Exception:
            await updater.failed(
                updater.new_agent_message(
                    [Part(text="Mission execution failed unexpectedly.")]
                )
            )
        finally:
            self.running_tasks.pop(task_id, None)

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        task_id = context.task_id
        cancellation = self.running_tasks.get(task_id or "")
        if cancellation is not None:
            cancellation.set()
            return

        if task_id and context.context_id:
            updater = TaskUpdater(event_queue, task_id, context.context_id)
            await updater.cancel()

    async def _publish_report_and_finish(
        self,
        updater: TaskUpdater,
        report: MissionReport,
        cancellation: asyncio.Event,
    ) -> None:
        if cancellation.is_set() and report.outcome == "ongoing":
            report = report.model_copy(
                update={"stop_reason": MissionStopReason.CANCELLED}
            )

        await updater.add_artifact(
            parts=[Part(text=report.model_dump_json(indent=2))],
            name="mission-report.json",
            last_chunk=True,
        )
        if report.stop_reason == MissionStopReason.CANCELLED:
            await updater.cancel()
        elif report.stop_reason in FAILED_REASONS:
            await updater.failed(
                updater.new_agent_message(
                    [Part(text=f"Mission stopped: {report.stop_reason.value}.")]
                )
            )
        else:
            await updater.complete()
