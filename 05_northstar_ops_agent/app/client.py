"""Unified UI-to-Agent transport client (Local HTTP vs. AWS AgentCore Runtime)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import boto3
import httpx

from app.config import AppSettings, create_boto3_session
from app.models import AgentMetrics, AgentResponse
from app.observability import get_current_trace_context


def generate_session_id(employee_id: str) -> str:
    """Generate a session ID >= 33 chars (required by AgentCore ``runtimeSessionId``)."""
    clean_emp = employee_id.strip().lower().replace("_", "-") or "emp"
    return f"ns-ops-{clean_emp}-{uuid.uuid4().hex}"


class AgentClient:
    """Invokes ``app.agent_server`` over HTTP locally or via ``bedrock-agentcore`` in AWS."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        session: boto3.Session | None = None,
    ) -> None:
        self.settings = settings or AppSettings.from_env()
        self.session = session or create_boto3_session(self.settings)
        self._agentcore_client = None

    def _get_agentcore_client(self) -> Any:
        if self._agentcore_client is None:
            self._agentcore_client = self.session.client(
                "bedrock-agentcore",
                region_name=self.settings.aws_region,
            )
        return self._agentcore_client

    def _invoke(self, payload: dict[str, Any], session_id: str) -> AgentResponse:
        if self.settings.app_mode == "aws" and self.settings.agent_runtime_arn:
            return self._invoke_aws_runtime(payload, session_id)
        return self._invoke_local_http(payload)

    def _invoke_local_http(self, payload: dict[str, Any]) -> AgentResponse:
        trace_ctx = get_current_trace_context()
        headers: dict[str, str] = {}
        if trace_ctx["traceparent"]:
            headers["traceparent"] = trace_ctx["traceparent"]
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(
                    self.settings.local_agent_url,
                    json=payload,
                    headers=headers or None,
                )
                resp.raise_for_status()
                parsed = AgentResponse.model_validate(resp.json())
                if not parsed.metrics.trace_id and trace_ctx["trace_id"]:
                    parsed.metrics.trace_id = trace_ctx["trace_id"]
                    parsed.metrics.xray_trace_id = trace_ctx["xray_trace_id"]
                return parsed
        except Exception as exc:
            return AgentResponse(
                status="error",
                reply=(
                    f"Could not reach local Agent Server at {self.settings.local_agent_url}: {exc}\n"
                    "Ensure `python -m app.agent_server` is running on port 8080."
                ),
                metrics=AgentMetrics(
                    model_id=self.settings.bedrock_model_id,
                    trace_id=trace_ctx["trace_id"],
                    xray_trace_id=trace_ctx["xray_trace_id"],
                ),
            )

    def _invoke_aws_runtime(self, payload: dict[str, Any], session_id: str) -> AgentResponse:
        trace_ctx = get_current_trace_context()
        try:
            client = self._get_agentcore_client()
            invoke_kwargs: dict[str, Any] = {
                "agentRuntimeArn": self.settings.agent_runtime_arn,
                "runtimeSessionId": session_id,
                "payload": json.dumps(payload).encode("utf-8"),
            }
            if self.settings.agent_endpoint_name:
                invoke_kwargs["qualifier"] = self.settings.agent_endpoint_name
            employee_id = str(payload.get("employee_id", "")).strip()
            if employee_id:
                invoke_kwargs["runtimeUserId"] = employee_id
            if trace_ctx["traceparent"]:
                invoke_kwargs["traceParent"] = trace_ctx["traceparent"]
            if trace_ctx["xray_trace_id"]:
                invoke_kwargs["traceId"] = trace_ctx["xray_trace_id"]

            resp = client.invoke_agent_runtime(**invoke_kwargs)
            body = resp.get("response")
            raw_bytes = body.read() if hasattr(body, "read") else bytes(body or b"{}")
            data = json.loads(raw_bytes.decode("utf-8"))
            parsed = AgentResponse.model_validate(data)
            if not parsed.metrics.trace_id and trace_ctx["trace_id"]:
                parsed.metrics.trace_id = trace_ctx["trace_id"]
                parsed.metrics.xray_trace_id = trace_ctx["xray_trace_id"]
            return parsed
        except Exception as exc:
            return AgentResponse(
                status="error",
                reply=f"AgentCore Runtime invocation failed: {exc}",
                metrics=AgentMetrics(
                    model_id=self.settings.bedrock_model_id,
                    trace_id=trace_ctx["trace_id"],
                    xray_trace_id=trace_ctx["xray_trace_id"],
                ),
            )

    def send_chat(
        self,
        *,
        session_id: str,
        employee_id: str,
        prompt: str,
        is_admin: bool = False,
    ) -> AgentResponse:
        """Send a chat turn to the Operations Agent."""
        payload = {
            "action": "chat",
            "session_id": session_id,
            "employee_id": employee_id,
            "is_admin": is_admin,
            "prompt": prompt,
        }
        return self._invoke(payload, session_id)

    def send_confirm(
        self,
        *,
        session_id: str,
        employee_id: str,
        action_id: str,
        decision: str,
        is_admin: bool = False,
    ) -> AgentResponse:
        """Send a HITL Approve or Reject decision to the Operations Agent."""
        payload = {
            "action": "confirm",
            "session_id": session_id,
            "employee_id": employee_id,
            "is_admin": is_admin,
            "action_id": action_id,
            "decision": decision.upper(),
        }
        return self._invoke(payload, session_id)
