"""Live AWS integration tests against us-east-1 Bedrock KB, Nova Lite, MCP Gateway & DynamoDB.

Run with:
    unset AWS_PROFILE
    ../.venv/Scripts/python.exe -m pytest -m integration -v
"""

from __future__ import annotations

import pytest

from app.agent_service import OpsAgentService
from app.client import generate_session_id
from app.config import AppSettings
from app.models import ChatRequest, ConfirmRequest


@pytest.mark.integration
def test_live_policy_rag_search_and_answer() -> None:
    settings = AppSettings.from_env()
    assert settings.has_bedrock_kb, "BEDROCK_KB_ID must be set in .env for integration tests."

    service = OpsAgentService(settings=settings, enable_memory=False)
    resp = service.handle_chat(
        ChatRequest(
            session_id=generate_session_id("E-101"),
            employee_id="E-101",
            is_admin=False,
            prompt="What is Northstar Cloud's home office stipend limit and eligibility window?",
        )
    )
    assert resp.status == "completed"
    assert "500" in resp.reply
    assert "90" in resp.reply
    assert any(s.type == "kb_tool" for s in resp.trace)


@pytest.mark.integration
def test_live_mcp_gateway_and_hitl_reject_flow() -> None:
    settings = AppSettings.from_env()
    service = OpsAgentService(settings=settings, enable_memory=False)
    sid = generate_session_id("E-101")

    chat_resp = service.handle_chat(
        ChatRequest(
            session_id=sid,
            employee_id="E-101",
            is_admin=False,
            prompt=(
                "Please submit a $180 ergonomic chair expense under home_office_stipend "
                "for E-101 with an itemized receipt from 2 days ago."
            ),
        )
    )
    assert chat_resp.status == "awaiting_confirmation"
    assert chat_resp.pending_action is not None

    # Clean up by rejecting so seeded balances stay intact
    reject_resp = service.handle_confirm(
        ConfirmRequest(
            session_id=sid,
            employee_id="E-101",
            is_admin=False,
            action_id=chat_resp.pending_action.action_id,
            decision="REJECT",
        )
    )
    assert reject_resp.status == "rejected"
