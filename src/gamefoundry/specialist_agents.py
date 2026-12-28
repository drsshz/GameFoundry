from a2a.helpers import new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import Role

from gamefoundry.contracts import RiskAnalysisRequest
from gamefoundry.risk_analyzer import assess_risk
from gamefoundry.route_planner import plan_routes


class RoutePlannerExecutor(AgentExecutor):
    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        request = RiskAnalysisRequest.model_validate_json(
            context.get_user_input()
        )
        assessment = plan_routes(request.observation, request.board_map)
        await event_queue.enqueue_event(
            new_text_message(
                assessment.model_dump_json(),
                media_type="application/json",
                role=Role.ROLE_AGENT,
            )
        )

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        if context.task_id is None or context.context_id is None:
            raise ValueError("Cancellation requires task and context IDs.")
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()


class RiskAnalystExecutor(AgentExecutor):
    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        request = RiskAnalysisRequest.model_validate_json(
            context.get_user_input()
        )
        assessment = assess_risk(request.observation, request.board_map)
        await event_queue.enqueue_event(
            new_text_message(
                assessment.model_dump_json(),
                media_type="application/json",
                role=Role.ROLE_AGENT,
            )
        )

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        if context.task_id is None or context.context_id is None:
            raise ValueError("Cancellation requires task and context IDs.")
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()
