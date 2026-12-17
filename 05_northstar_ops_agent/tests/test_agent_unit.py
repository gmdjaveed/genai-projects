"""Offline unit tests for HITL transactions, actor isolation, APP_DEMO_USERS, and max_steps."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent_service import GuardrailHookProvider, OpsAgentService
from app.config import AppSettings, parse_demo_users, resolve_user_persona
from app.dynamodb_store import DynamoDBStore
from app.models import ConfirmRequest
from app.observability import (
    format_server_timing_header,
    format_traceparent,
    format_xray_trace_id,
    get_current_trace_context,
)
from app.policy_search import PolicySearchService
from app.tools import TurnContext, build_local_tools


def test_parse_demo_users_and_persona_binding() -> None:
    parsed = parse_demo_users("maya:pw1, marcus:pw2, admin:pw3, devon:<DEMO_PASSWORD>")
    assert parsed == {"maya": "pw1", "marcus": "pw2", "admin": "pw3"}
    assert resolve_user_persona("maya") == ("E-101", False)
    assert resolve_user_persona("marcus") == ("E-102", False)
    assert resolve_user_persona("admin") == (None, True)
    assert resolve_user_persona(None) == (None, True)


def test_hitl_stage_reject_leaves_business_tables_untouched(
    test_settings: AppSettings,
    moto_ddb_store: DynamoDBStore,
    local_policy_search: PolicySearchService,
) -> None:
    ctx = TurnContext(
        session_id="ns-ops-e101-test-session-000000000001",
        authenticated_employee_id="E-101",
        is_admin=False,
        store=moto_ddb_store,
        policy_search=local_policy_search,
    )
    tools = {fn.__name__: fn for fn in build_local_tools(ctx, include_local_employee_lookup=True)}

    staged = tools["submit_expense_claim"](
        employee_id="E-101",
        amount=180.0,
        category="home_office_stipend",
        description="Ergonomic chair",
        has_receipt=True,
        days_since_expense=2,
    )
    assert staged["status"] == "PENDING_HUMAN_APPROVAL"
    action_id = staged["action_id"]

    # Zero writes to expense_claims or employees before human decision
    snap_before = moto_ddb_store.get_state_snapshot(employee_id="E-101", is_admin=False)
    assert len(snap_before["expense_claims"]) == 0
    assert snap_before["employees"][0]["home_office_stipend_used"] == 200.0

    # Reject leaves business tables untouched & writes audit_log
    service = OpsAgentService(
        settings=test_settings,
        store=moto_ddb_store,
        policy_search=local_policy_search,
        enable_mcp=False,
        enable_memory=False,
    )
    resp = service.handle_confirm(
        ConfirmRequest(
            session_id=ctx.session_id,
            employee_id="E-101",
            is_admin=False,
            action_id=action_id,
            decision="REJECT",
        )
    )
    assert resp.status == "rejected"

    snap_after = moto_ddb_store.get_state_snapshot(employee_id="E-101", is_admin=False)
    assert len(snap_after["expense_claims"]) == 0
    assert snap_after["employees"][0]["home_office_stipend_used"] == 200.0
    assert snap_after["pending_actions"][0]["status"] == "REJECTED"
    assert len(snap_after["audit_log"]) == 1
    assert snap_after["audit_log"][0]["decision"] == "REJECT"


def test_hitl_approve_commits_atomically_and_blocks_duplicate_approval(
    test_settings: AppSettings,
    moto_ddb_store: DynamoDBStore,
    local_policy_search: PolicySearchService,
) -> None:
    ctx = TurnContext(
        session_id="ns-ops-e101-test-session-000000000002",
        authenticated_employee_id="E-101",
        is_admin=False,
        store=moto_ddb_store,
        policy_search=local_policy_search,
    )
    tools = {fn.__name__: fn for fn in build_local_tools(ctx)}
    staged = tools["submit_expense_claim"](
        employee_id="E-101",
        amount=180.0,
        category="home_office_stipend",
        description="Ergonomic chair",
        has_receipt=True,
        days_since_expense=3,
    )
    action_id = staged["action_id"]

    service = OpsAgentService(
        settings=test_settings,
        store=moto_ddb_store,
        policy_search=local_policy_search,
        enable_mcp=False,
        enable_memory=False,
    )
    req = ConfirmRequest(
        session_id=ctx.session_id,
        employee_id="E-101",
        is_admin=False,
        action_id=action_id,
        decision="APPROVE",
    )
    first = service.handle_confirm(req)
    assert first.status == "confirmed"

    snap = moto_ddb_store.get_state_snapshot(employee_id="E-101", is_admin=False)
    assert len(snap["expense_claims"]) == 1
    assert snap["employees"][0]["home_office_stipend_used"] == 380.0
    assert snap["pending_actions"][0]["status"] == "APPROVED"
    assert len(snap["audit_log"]) == 1

    # Duplicate approval must be rejected
    second = service.handle_confirm(req)
    assert second.status == "error"
    assert "already finalized" in second.reply


def test_cross_employee_authorization_blocks_non_admin_in_hook_and_confirm(
    test_settings: AppSettings,
    moto_ddb_store: DynamoDBStore,
    local_policy_search: PolicySearchService,
) -> None:
    # 1. BeforeToolCallEvent hook blocks E-101 from calling MCP tool for E-102
    ctx = TurnContext(
        session_id="ns-ops-e101-test-session-000000000003",
        authenticated_employee_id="E-101",
        is_admin=False,
        store=moto_ddb_store,
        policy_search=local_policy_search,
        max_steps=4,
    )
    hook = GuardrailHookProvider(ctx)
    fake_event = SimpleNamespace(
        tool_use={
            "name": "hr-employee-directory___get_employee_record",
            "toolUseId": "tu-1",
            "input": {"employee_id": "E-102"},
        },
        cancel_tool=None,
    )
    hook.on_before_tool_call(fake_event)  # type: ignore[arg-type]
    assert fake_event.cancel_tool is not None
    assert "Access denied" in fake_event.cancel_tool
    assert ctx.trace[-1].status == "blocked_unauthorized"

    # 2. Confirm ownership check blocks E-101 from approving E-102's pending action
    pending_e102 = moto_ddb_store.create_pending_action(
        session_id="ns-ops-e102-session-00000000000000000",
        employee_id="E-102",
        tool_name="submit_pto_request",
        payload={
            "employee_id": "E-102",
            "start_date": "2026-06-01",
            "end_date": "2026-06-02",
            "days_requested": 2.0,
            "leave_type": "pto",
            "reason": "Vacation",
        },
        summary="2-day PTO for E-102",
    )
    with pytest.raises(PermissionError):
        moto_ddb_store.confirm_pending_action(
            action_id=pending_e102.action_id,
            decision="APPROVE",
            authenticated_employee_id="E-101",
            is_admin=False,
            session_id=ctx.session_id,
        )


def test_max_steps_loop_guardrail_triggers(
    moto_ddb_store: DynamoDBStore,
    local_policy_search: PolicySearchService,
) -> None:
    ctx = TurnContext(
        session_id="ns-ops-e101-test-session-000000000004",
        authenticated_employee_id="E-101",
        is_admin=True,
        store=moto_ddb_store,
        policy_search=local_policy_search,
        max_steps=2,
    )
    hook = GuardrailHookProvider(ctx)

    for idx in range(1, 4):
        ev = SimpleNamespace(
            tool_use={"name": "search_handbook_policy", "toolUseId": f"tu-{idx}", "input": {"query": "pto"}},
            cancel_tool=None,
        )
        hook.on_before_tool_call(ev)  # type: ignore[arg-type]
        if idx <= 2:
            assert ev.cancel_tool is None
        else:
            assert ev.cancel_tool is not None
            assert "Loop guardrail triggered" in ev.cancel_tool
            assert ctx.trace[-1].status == "blocked_max_steps"


def test_observability_trace_helpers_and_audit_log_trace_id(
    moto_ddb_store: DynamoDBStore,
) -> None:
    otel_tid = "6b22d79d73249c13655ed73c4730cdc2"
    span_id = "77ff09d8e13c5950"

    assert format_xray_trace_id(otel_tid) == "1-6b22d79d-73249c13655ed73c4730cdc2"
    tp = format_traceparent(otel_tid, span_id, sampled=True)
    assert tp == "00-6b22d79d73249c13655ed73c4730cdc2-77ff09d8e13c5950-01"
    assert format_server_timing_header(tp) == f'traceparent;desc="{tp}"'

    # Without an active OTel span, get_current_trace_context degrades safely to empty strings
    empty_ctx = get_current_trace_context()
    assert set(empty_ctx.keys()) == {"trace_id", "span_id", "xray_trace_id", "traceparent"}

    # Audit log persists trace_id inside details_json on HITL decision
    pending = moto_ddb_store.create_pending_action(
        session_id="ns-ops-e102-trace-test-00000000000000",
        employee_id="E-102",
        tool_name="submit_pto_request",
        payload={
            "employee_id": "E-102",
            "start_date": "2027-03-10",
            "end_date": "2027-03-11",
            "days_requested": 2.0,
            "leave_type": "pto",
            "reason": "Trace test",
        },
        summary="2-day PTO for E-102",
    )
    moto_ddb_store.confirm_pending_action(
        action_id=pending.action_id,
        decision="REJECT",
        authenticated_employee_id="E-102",
        is_admin=False,
        session_id="ns-ops-e102-trace-test-00000000000000",
        trace_id=otel_tid,
    )
    snap = moto_ddb_store.get_state_snapshot(employee_id="E-102", is_admin=False)
    assert len(snap["audit_log"]) == 1
    assert otel_tid in snap["audit_log"][0]["details_json"]
