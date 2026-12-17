"""Pydantic data models for agent requests, responses, traces, and guardrails."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class PolicyChunk(BaseModel):
    """Single retrieved policy passage from Bedrock KB or offline Markdown fallback."""

    source_uri: str
    source_file: str
    snippet: str
    score: float = 0.0


class ComplianceResult(BaseModel):
    """Deterministic Python compliance validation outcome."""

    compliant: bool
    violations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    policy_references: list[str] = Field(default_factory=list)
    summary: str = ""


class TraceStep(BaseModel):
    """Structured execution step shown in the Gradio Live Agent Execution Trace."""

    step: int
    type: Literal["kb_tool", "mcp_tool", "tool", "hitl_gate", "hitl_confirm", "guardrail", "memory"]
    name: str
    latency_ms: int = 0
    status: str = "ok"
    detail: str = ""


class PendingAction(BaseModel):
    """Staged HITL write action awaiting explicit human Approve or Reject."""

    action_id: str
    tool_name: str
    summary: str
    employee_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str = "PENDING"


class AgentMetrics(BaseModel):
    """Per-turn execution telemetry."""

    model_id: str = "amazon.nova-lite-v1:0"
    total_latency_ms: int = 0
    steps: int = 0
    trace_id: str = ""
    xray_trace_id: str = ""


class AgentResponse(BaseModel):
    """Unified response contract for both local HTTP and AWS AgentCore Runtime."""

    status: Literal["completed", "awaiting_confirmation", "confirmed", "rejected", "error"]
    reply: str
    pending_action: PendingAction | None = None
    trace: list[TraceStep] = Field(default_factory=list)
    metrics: AgentMetrics = Field(default_factory=AgentMetrics)


class ChatRequest(BaseModel):
    """Chat turn payload sent to ``/invocations`` or ``invoke_agent_runtime``."""

    action: Literal["chat"] = "chat"
    session_id: str
    employee_id: str
    is_admin: bool = False
    prompt: str


class ConfirmRequest(BaseModel):
    """HITL confirmation payload sent when clicking Approve or Reject."""

    action: Literal["confirm"] = "confirm"
    session_id: str
    employee_id: str
    is_admin: bool = False
    action_id: str
    decision: Literal["APPROVE", "REJECT"]
