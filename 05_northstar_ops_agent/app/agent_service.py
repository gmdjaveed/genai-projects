"""Strands Agent orchestration: Bedrock Nova Lite, MCP Gateway, AgentCore Memory & Guardrails."""

from __future__ import annotations

import inspect
import json
import logging
import re
import time
import uuid
from contextlib import ExitStack
from typing import Any

import boto3
from strands import Agent, tool
from strands.hooks import (
    AfterToolCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
)
from strands.models import BedrockModel

from app.config import AppSettings, create_boto3_session
from app.dynamodb_store import DynamoDBStore
from app.models import (
    AgentMetrics,
    AgentResponse,
    ChatRequest,
    ConfirmRequest,
    TraceStep,
)
from app.observability import get_current_trace_context
from app.policy_search import PolicySearchService
from app.tools import TurnContext, build_local_tools

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are the Northstar Cloud HR & Expense Operations Agent.
You help Northstar Cloud employees answer handbook policy questions, check employee HR/expense balances, validate expense compliance, and stage PTO or expense submissions for Human-in-the-Loop (HITL) approval.

Mandatory operating rules:
1. Always ground handbook policy answers by calling `search_handbook_policy`, explicitly state all key policy figures from the retrieved passages (dollar caps, day windows, eligibility rules, and exclusions), and cite the source Markdown filename (e.g., `01_pto_and_leave.md`, `02_remote_and_hybrid_work.md`, `03_expenses_and_travel.md`).
2. Whenever you need an employee's PTO balance, hire date, tenure, or home office stipend eligibility, call `get_employee_record`.
3. Before staging any expense claim, call `check_expense_compliance` to deterministically verify all rules.
4. Never fabricate approvals or claim an expense/PTO request is finalized before human confirmation. When `submit_pto_request` or `submit_expense_claim` returns `PENDING_HUMAN_APPROVAL`, stop calling tools and clearly ask the user to click Approve or Reject.
5. Respect employee isolation: non-admin users may only view or submit actions for their own authenticated `employee_id`.
6. Keep responses concise, accurate, and directly grounded in tool outputs. Never wrap your answer in `<thinking>` or `<response>` XML tags—always write a visible plain-Markdown reply to the user.
"""

_LOCAL_TOOL_NAMES = {
    "search_handbook_policy",
    "check_expense_compliance",
    "submit_pto_request",
    "submit_expense_claim",
    "get_employee_record",
}


class GuardrailHookProvider(HookProvider):
    """Enforces ``max_steps`` loop protection, server-side actor isolation, and MCP tracing."""

    def __init__(self, ctx: TurnContext) -> None:
        self.ctx = ctx
        self._tool_start_times: dict[str, float] = {}

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self.on_before_tool_call)
        registry.add_callback(AfterToolCallEvent, self.on_after_tool_call)

    def on_before_tool_call(self, event: BeforeToolCallEvent) -> None:
        tool_use = event.tool_use or {}
        tool_name = str(tool_use.get("name", "unknown_tool"))
        tool_use_id = str(tool_use.get("toolUseId", tool_name))
        tool_input = tool_use.get("input") or {}

        # 1. Hard max_steps loop guardrail
        self.ctx.tool_calls_count += 1
        if self.ctx.tool_calls_count > self.ctx.max_steps:
            msg = (
                f"Loop guardrail triggered: reached maximum of {self.ctx.max_steps} tool calls "
                "for this turn. Stop calling tools and summarize what you found."
            )
            self.ctx.record_step(
                step_type="guardrail",
                name=tool_name,
                latency_ms=0,
                status="blocked_max_steps",
                detail=msg,
            )
            event.cancel_tool = msg
            return

        # 2. Server-side cross-employee authorization guardrail (BOLA / prompt-injection defense)
        requested_emp = str(tool_input.get("employee_id", "")).strip().upper()
        if requested_emp:
            denied = self.ctx.authorize_employee(requested_emp)
            if denied:
                self.ctx.record_step(
                    step_type="guardrail",
                    name=tool_name,
                    latency_ms=0,
                    status="blocked_unauthorized",
                    detail=denied,
                )
                event.cancel_tool = denied
                return

        self._tool_start_times[tool_use_id] = time.perf_counter()

    def on_after_tool_call(self, event: AfterToolCallEvent) -> None:
        tool_use = event.tool_use or {}
        tool_name = str(tool_use.get("name", "unknown_tool"))
        tool_use_id = str(tool_use.get("toolUseId", tool_name))
        started = self._tool_start_times.pop(tool_use_id, None)

        # Local @tools record their own detailed trace steps; record remote MCP tools here.
        if tool_name not in _LOCAL_TOOL_NAMES:
            elapsed_ms = int((time.perf_counter() - started) * 1000) if started else 0
            display_name = tool_name.split("___", 1)[-1] if "___" in tool_name else tool_name
            status = "error" if event.exception else "ok"
            self.ctx.record_step(
                step_type="mcp_tool",
                name=display_name,
                latency_ms=elapsed_ms,
                status=status,
                detail="AgentCore Gateway MCP -> Lambda",
            )


def _create_mcp_client(settings: AppSettings, session: boto3.Session) -> Any | None:
    """Create a Strands MCPClient authenticated to AgentCore Gateway via AWS SigV4."""
    if not settings.has_agentcore_gateway:
        return None
    try:
        from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
        from strands.tools.mcp import MCPClient
    except ImportError as exc:
        logger.warning("MCP dependencies not installed (%s); falling back to local lookup.", exc)
        return None

    sig = inspect.signature(aws_iam_streamablehttp_client)
    kwargs: dict[str, Any] = {
        "endpoint": settings.agentcore_gateway_url,
        "aws_region": settings.aws_region,
        "aws_service": "bedrock-agentcore",
    }
    if "boto_session" in sig.parameters:
        kwargs["boto_session"] = session
    elif "session" in sig.parameters:
        kwargs["session"] = session

    return MCPClient(lambda: aws_iam_streamablehttp_client(**kwargs))


def _create_memory_session_manager(
    settings: AppSettings,
    session: boto3.Session,
    *,
    session_id: str,
    employee_id: str,
) -> Any | None:
    """Create AgentCoreMemorySessionManager wired for STM + 2 LTM strategies."""
    if not settings.has_agentcore_memory:
        return None
    try:
        from bedrock_agentcore.memory.integrations.strands.config import (
            AgentCoreMemoryConfig,
            RetrievalConfig,
        )
        from bedrock_agentcore.memory.integrations.strands.session_manager import (
            AgentCoreMemorySessionManager,
        )
    except ImportError as exc:
        logger.warning("AgentCore Memory Strands integration unavailable: %s", exc)
        return None

    memory_cfg = AgentCoreMemoryConfig(
        memory_id=settings.agentcore_memory_id,
        session_id=session_id,
        actor_id=employee_id.strip().upper(),
        batch_size=1,
        retrieval_config={
            "/preferences/{actorId}/": RetrievalConfig(top_k=5, relevance_score=0.5),
            "/facts/{actorId}/": RetrievalConfig(top_k=5, relevance_score=0.5),
        },
    )
    sig = inspect.signature(AgentCoreMemorySessionManager.__init__)
    mgr_kwargs: dict[str, Any] = {
        "agentcore_memory_config": memory_cfg,
        "region_name": settings.aws_region,
    }
    if "boto_session" in sig.parameters:
        mgr_kwargs["boto_session"] = session

    return AgentCoreMemorySessionManager(**mgr_kwargs)


class OpsAgentService:
    """Unified service handling ``chat`` and ``confirm`` payloads locally and in AWS."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        *,
        session: boto3.Session | None = None,
        store: DynamoDBStore | None = None,
        policy_search: PolicySearchService | None = None,
        enable_mcp: bool = True,
        enable_memory: bool = True,
        model: Any | None = None,
    ) -> None:
        self.settings = settings or AppSettings.from_env()
        self.session = session or create_boto3_session(self.settings)
        self.store = store or DynamoDBStore(self.settings, session=self.session)
        self.policy_search = policy_search or PolicySearchService(
            self.settings, session=self.session
        )
        self.enable_mcp = enable_mcp
        self.enable_memory = enable_memory
        self._injected_model = model

    def _build_model(self) -> Any:
        if self._injected_model is not None:
            return self._injected_model
        return BedrockModel(
            model_id=self.settings.bedrock_model_id,
            boto_session=self.session,
            streaming=False,
            temperature=0.1,
            max_tokens=1024,
        )

    def handle_chat(self, req: ChatRequest) -> AgentResponse:
        """Execute a single chat turn through Strands + Bedrock + MCP + Memory."""
        started = time.perf_counter()
        emp_id = req.employee_id.strip().upper()
        ctx = TurnContext(
            session_id=req.session_id,
            authenticated_employee_id=emp_id,
            is_admin=req.is_admin,
            store=self.store,
            policy_search=self.policy_search,
            max_steps=self.settings.max_agent_steps,
        )
        guardrail_hooks = GuardrailHookProvider(ctx)

        session_manager = None
        if self.enable_memory and self.settings.has_agentcore_memory:
            try:
                session_manager = _create_memory_session_manager(
                    self.settings,
                    self.session,
                    session_id=req.session_id,
                    employee_id=emp_id,
                )
                if session_manager is not None:
                    ctx.record_step(
                        step_type="memory",
                        name="agentcore_memory_stm_ltm",
                        latency_ms=0,
                        status="ok",
                        detail=f"actor={emp_id}",
                    )
            except Exception as exc:
                logger.warning("AgentCore Memory initialization failed (continuing without memory): %s", exc)

        mcp_client = _create_mcp_client(self.settings, self.session) if self.enable_mcp else None

        with ExitStack() as stack:
            mcp_gateway_tools: list[Any] = []
            if mcp_client is not None:
                try:
                    stack.enter_context(mcp_client)
                    remote_tools = list(mcp_client.list_tools_sync())
                    emp_remote = next(
                        (
                            t
                            for t in remote_tools
                            if str(getattr(t, "tool_name", "")).endswith("get_employee_record")
                        ),
                        None,
                    )
                    if emp_remote is not None:
                        remote_name = str(emp_remote.tool_name)

                        @tool
                        def get_employee_record(employee_id: str) -> dict[str, Any]:
                            """Look up a Northstar Cloud employee profile, PTO balance, and stipend eligibility.

                            Args:
                                employee_id: Employee ID such as E-101, E-102, E-103, or E-104.
                            """
                            t0 = time.perf_counter()
                            mcp_result = mcp_client.call_tool_sync(
                                tool_use_id=f"mcp-{uuid.uuid4().hex[:8]}",
                                name=remote_name,
                                arguments={"employee_id": employee_id.strip().upper()},
                            )
                            elapsed_ms = int((time.perf_counter() - t0) * 1000)
                            ctx.record_step(
                                step_type="mcp_tool",
                                name="get_employee_record",
                                latency_ms=elapsed_ms,
                                status="ok" if mcp_result.get("status") != "error" else "error",
                                detail=f"AgentCore Gateway MCP ({remote_name}) -> Lambda",
                            )
                            content = mcp_result.get("content") or []
                            for block in content:
                                if isinstance(block, dict) and "text" in block:
                                    try:
                                        return json.loads(block["text"])
                                    except (ValueError, TypeError):
                                        return {"raw": block["text"]}
                            return dict(mcp_result)

                        mcp_gateway_tools = [get_employee_record]
                    else:
                        mcp_gateway_tools = remote_tools
                except Exception as exc:
                    logger.warning(
                        "MCP Gateway connection failed (%s); falling back to local employee lookup.",
                        exc,
                    )
                    mcp_gateway_tools = []

            local_tools = build_local_tools(
                ctx,
                include_local_employee_lookup=len(mcp_gateway_tools) == 0,
            )
            all_tools = [*mcp_gateway_tools, *local_tools]

            agent_kwargs: dict[str, Any] = {
                "model": self._build_model(),
                "system_prompt": SYSTEM_PROMPT,
                "tools": all_tools,
                "hooks": [guardrail_hooks],
            }
            if session_manager is not None:
                agent_kwargs["session_manager"] = session_manager

            agent = Agent(**agent_kwargs)
            enriched_prompt = (
                f"[Authenticated Context: employee_id={emp_id}, is_admin={req.is_admin}]\n"
                f"User request: {req.prompt}"
            )
            result = agent(enriched_prompt)
            raw_text = str(result).strip()
            reply_text = re.sub(r"<thinking>.*?</thinking>\s*", "", raw_text, flags=re.DOTALL)
            reply_text = re.sub(r"</?response>", "", reply_text).strip()
            if not reply_text:
                # Fallback if model placed its entire refusal/answer inside <thinking> tags
                reply_text = re.sub(r"</?thinking>", "", raw_text).strip()

        total_ms = int((time.perf_counter() - started) * 1000)
        trace_ctx = get_current_trace_context()
        status = "awaiting_confirmation" if ctx.pending_action is not None else "completed"
        return AgentResponse(
            status=status,
            reply=reply_text,
            pending_action=ctx.pending_action,
            trace=ctx.trace,
            metrics=AgentMetrics(
                model_id=self.settings.bedrock_model_id,
                total_latency_ms=total_ms,
                steps=len(ctx.trace),
                trace_id=trace_ctx["trace_id"],
                xray_trace_id=trace_ctx["xray_trace_id"],
            ),
        )

    def handle_confirm(self, req: ConfirmRequest) -> AgentResponse:
        """Finalize a staged HITL ``PendingAction`` via atomic DynamoDB transaction."""
        started = time.perf_counter()
        trace_ctx = get_current_trace_context()
        try:
            outcome = self.store.confirm_pending_action(
                action_id=req.action_id,
                decision=req.decision,
                authenticated_employee_id=req.employee_id,
                is_admin=req.is_admin,
                session_id=req.session_id,
                trace_id=trace_ctx["trace_id"],
            )
        except PermissionError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return AgentResponse(
                status="error",
                reply=str(exc),
                trace=[
                    TraceStep(
                        step=1,
                        type="guardrail",
                        name="confirm_action",
                        latency_ms=elapsed_ms,
                        status="blocked_unauthorized",
                        detail=str(exc),
                    )
                ],
                metrics=AgentMetrics(
                    model_id=self.settings.bedrock_model_id,
                    total_latency_ms=elapsed_ms,
                    steps=1,
                    trace_id=trace_ctx["trace_id"],
                    xray_trace_id=trace_ctx["xray_trace_id"],
                ),
            )
        except (KeyError, ValueError) as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return AgentResponse(
                status="error",
                reply=str(exc),
                trace=[
                    TraceStep(
                        step=1,
                        type="hitl_confirm",
                        name="confirm_action",
                        latency_ms=elapsed_ms,
                        status="error",
                        detail=str(exc),
                    )
                ],
                metrics=AgentMetrics(
                    model_id=self.settings.bedrock_model_id,
                    total_latency_ms=elapsed_ms,
                    steps=1,
                    trace_id=trace_ctx["trace_id"],
                    xray_trace_id=trace_ctx["xray_trace_id"],
                ),
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if outcome["decision"] == "APPROVE":
            reply = (
                f"Approved and committed atomically! Record ID: `{outcome['created_record_id']}` "
                f"(Audit ID: `{outcome['audit_id']}`). Summary: {outcome['summary']}"
            )
            status = "confirmed"
        else:
            reply = (
                f"Rejected action `{outcome['action_id']}` (Audit ID: `{outcome['audit_id']}`). "
                "No employee balances or HR/Expense business tables were modified."
            )
            status = "rejected"

        return AgentResponse(
            status=status,  # type: ignore[arg-type]
            reply=reply,
            pending_action=None,
            trace=[
                TraceStep(
                    step=1,
                    type="hitl_confirm",
                    name=f"hitl_{outcome['decision'].lower()}",
                    latency_ms=elapsed_ms,
                    status="ok",
                    detail=f"action={outcome['action_id']} audit={outcome['audit_id']}",
                )
            ],
            metrics=AgentMetrics(
                model_id=self.settings.bedrock_model_id,
                total_latency_ms=elapsed_ms,
                steps=1,
                trace_id=trace_ctx["trace_id"],
                xray_trace_id=trace_ctx["xray_trace_id"],
            ),
        )

    def handle_invocation(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dispatch unified ``/invocations`` JSON payloads for ``chat`` or ``confirm``."""
        action = str(payload.get("action", "chat")).strip().lower()
        try:
            if action == "confirm":
                req = ConfirmRequest.model_validate(payload)
                resp = self.handle_confirm(req)
            else:
                req = ChatRequest.model_validate(payload)
                resp = self.handle_chat(req)
            return resp.model_dump()
        except Exception as exc:
            logger.exception("Unhandled error during agent invocation")
            return AgentResponse(
                status="error",
                reply=f"Agent invocation failed: {exc}",
                metrics=AgentMetrics(model_id=self.settings.bedrock_model_id),
            ).model_dump()
