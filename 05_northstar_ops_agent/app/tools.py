"""Strands @tool definitions and per-turn execution context."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from strands import tool

from app.dynamodb_store import DynamoDBStore
from app.models import PendingAction, TraceStep
from app.policy_rules import check_expense_compliance as evaluate_expense_rules
from app.policy_rules import check_pto_request as evaluate_pto_rules
from app.policy_search import PolicySearchService


@dataclass
class TurnContext:
    """Mutable per-turn state shared across tools and Strands lifecycle hooks."""

    session_id: str
    authenticated_employee_id: str
    is_admin: bool
    store: DynamoDBStore
    policy_search: PolicySearchService
    max_steps: int = 6
    trace: list[TraceStep] = field(default_factory=list)
    pending_action: PendingAction | None = None
    tool_calls_count: int = 0
    _step_counter: int = 0

    def record_step(
        self,
        *,
        step_type: str,
        name: str,
        latency_ms: int = 0,
        status: str = "ok",
        detail: str = "",
    ) -> TraceStep:
        self._step_counter += 1
        step = TraceStep(
            step=self._step_counter,
            type=step_type,  # type: ignore[arg-type]
            name=name,
            latency_ms=latency_ms,
            status=status,
            detail=detail,
        )
        self.trace.append(step)
        return step

    def authorize_employee(self, requested_employee_id: str) -> str | None:
        """Return an error string if a non-admin targets another employee_id."""
        req = requested_employee_id.strip().upper()
        auth = self.authenticated_employee_id.strip().upper()
        if req and not self.is_admin and req != auth:
            return (
                f"Access denied: authenticated user ({auth}) is not authorized to "
                f"access or modify records for {req}."
            )
        return None


def build_local_tools(
    ctx: TurnContext,
    *,
    include_local_employee_lookup: bool = False,
) -> list[Callable[..., Any]]:
    """Build Strands @tool functions bound to the current ``TurnContext``."""

    @tool
    def search_handbook_policy(query: str, top_k: int = 3) -> dict[str, Any]:
        """Search the Northstar Cloud employee handbook for PTO, remote work, expense, or IT policies.

        Args:
            query: Natural-language policy question or topic keywords.
            top_k: Number of top policy passages to retrieve (default 3).
        """
        started = time.perf_counter()
        chunks = ctx.policy_search.search(query=query, top_k=top_k)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        ctx.record_step(
            step_type="kb_tool",
            name="search_handbook_policy",
            latency_ms=elapsed_ms,
            status="ok",
            detail=f"retrieved {len(chunks)} chunks",
        )
        return {
            "count": len(chunks),
            "results": [c.model_dump() for c in chunks],
        }

    @tool
    def check_expense_compliance(
        amount: float,
        category: str,
        has_receipt: bool,
        days_since_expense: int = 0,
        includes_alcohol: bool = False,
        client_event_approved: bool = False,
        employee_id: str = "",
    ) -> dict[str, Any]:
        """Deterministically validate an expense claim against Northstar Cloud handbook policy rules.

        Args:
            amount: Expense amount in USD.
            category: One of travel_meal, home_office_stipend, team_lunch, recurring_internet, flight, other.
            has_receipt: Whether the employee has an itemized receipt.
            days_since_expense: Calendar days elapsed since the expense was incurred.
            includes_alcohol: Whether the expense includes alcohol.
            client_event_approved: Whether alcohol was explicitly pre-approved for a client event.
            employee_id: Optional employee ID (e.g. E-101) to check home office stipend window and balance.
        """
        started = time.perf_counter()
        employee_record = None
        if employee_id.strip():
            denied = ctx.authorize_employee(employee_id)
            if denied:
                ctx.record_step(
                    step_type="guardrail",
                    name="check_expense_compliance",
                    latency_ms=0,
                    status="blocked_unauthorized",
                    detail=denied,
                )
                return {"compliant": False, "violations": [denied], "summary": denied}
            employee_record = ctx.store.get_employee(employee_id)

        result = evaluate_expense_rules(
            amount=amount,
            category=category,
            has_receipt=has_receipt,
            days_since_expense=days_since_expense,
            includes_alcohol=includes_alcohol,
            client_event_approved=client_event_approved,
            employee_record=employee_record,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        ctx.record_step(
            step_type="tool",
            name="check_expense_compliance",
            latency_ms=elapsed_ms,
            status="ok" if result.compliant else "policy_violation",
            detail=result.summary[:140],
        )
        return result.model_dump()

    @tool
    def submit_pto_request(
        employee_id: str,
        start_date: str,
        end_date: str,
        days_requested: float,
        leave_type: str = "pto",
        reason: str = "",
    ) -> dict[str, Any]:
        """Stage a PTO, parental, or bereavement leave request for Human-in-the-Loop (HITL) approval.

        Does NOT modify employee balances or write to pto_requests until the user explicitly clicks Approve.

        Args:
            employee_id: Target employee ID (e.g. E-101).
            start_date: Start date in YYYY-MM-DD format.
            end_date: End date in YYYY-MM-DD format.
            days_requested: Number of leave days requested.
            leave_type: One of pto, parental, bereavement.
            reason: Brief reason or note for the request.
        """
        started = time.perf_counter()
        denied = ctx.authorize_employee(employee_id)
        if denied:
            ctx.record_step(
                step_type="guardrail",
                name="submit_pto_request",
                latency_ms=0,
                status="blocked_unauthorized",
                detail=denied,
            )
            return {"status": "BLOCKED_UNAUTHORIZED", "error": denied}

        emp = ctx.store.get_employee(employee_id)
        if not emp:
            return {"status": "ERROR", "error": f"Employee {employee_id} not found."}

        check = evaluate_pto_rules(
            days_requested=days_requested,
            leave_type=leave_type,
            available_pto_days=float(emp.get("pto_balance_days", 0.0)),
        )
        if not check.compliant:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            ctx.record_step(
                step_type="guardrail",
                name="submit_pto_request",
                latency_ms=elapsed_ms,
                status="rejected_by_policy",
                detail="; ".join(check.violations),
            )
            return {
                "status": "REJECTED_BY_POLICY",
                "violations": check.violations,
                "summary": check.summary,
            }

        payload = {
            "employee_id": emp["employee_id"],
            "start_date": start_date,
            "end_date": end_date,
            "days_requested": days_requested,
            "leave_type": leave_type.strip().lower(),
            "reason": reason,
        }
        summary = (
            f"Submit {days_requested:.1f}-day {payload['leave_type'].upper()} request "
            f"({start_date} to {end_date}) for {emp['employee_id']} ({emp.get('name', '')})"
        )
        pending = ctx.store.create_pending_action(
            session_id=ctx.session_id,
            employee_id=emp["employee_id"],
            tool_name="submit_pto_request",
            payload=payload,
            summary=summary,
        )
        ctx.pending_action = pending
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        ctx.record_step(
            step_type="hitl_gate",
            name="submit_pto_request",
            latency_ms=elapsed_ms,
            status="pending_approval",
            detail=f"staged {pending.action_id}",
        )
        return {
            "status": "PENDING_HUMAN_APPROVAL",
            "action_id": pending.action_id,
            "summary": pending.summary,
            "message": (
                "Staged for Human-in-the-Loop approval. Do NOT call any further tools; "
                "ask the user to click Approve or Reject."
            ),
        }

    @tool
    def submit_expense_claim(
        employee_id: str,
        amount: float,
        category: str,
        description: str,
        has_receipt: bool,
        days_since_expense: int = 0,
        includes_alcohol: bool = False,
        client_event_approved: bool = False,
    ) -> dict[str, Any]:
        """Stage a compliant expense claim for Human-in-the-Loop (HITL) approval.

        Re-validates deterministic policy rules internally. Never writes to expense_claims
        or deducts stipends until the user explicitly clicks Approve.

        Args:
            employee_id: Target employee ID (e.g. E-101).
            amount: Expense amount in USD.
            category: One of travel_meal, home_office_stipend, team_lunch, recurring_internet, flight, other.
            description: Short description of the expense item.
            has_receipt: Whether the employee has an itemized receipt.
            days_since_expense: Calendar days elapsed since the expense was incurred.
            includes_alcohol: Whether the expense includes alcohol.
            client_event_approved: Whether alcohol was explicitly pre-approved for a client event.
        """
        started = time.perf_counter()
        denied = ctx.authorize_employee(employee_id)
        if denied:
            ctx.record_step(
                step_type="guardrail",
                name="submit_expense_claim",
                latency_ms=0,
                status="blocked_unauthorized",
                detail=denied,
            )
            return {"status": "BLOCKED_UNAUTHORIZED", "error": denied}

        emp = ctx.store.get_employee(employee_id)
        if not emp:
            return {"status": "ERROR", "error": f"Employee {employee_id} not found."}

        check = evaluate_expense_rules(
            amount=amount,
            category=category,
            has_receipt=has_receipt,
            days_since_expense=days_since_expense,
            includes_alcohol=includes_alcohol,
            client_event_approved=client_event_approved,
            employee_record=emp,
        )
        if not check.compliant:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            ctx.record_step(
                step_type="guardrail",
                name="submit_expense_claim",
                latency_ms=elapsed_ms,
                status="rejected_by_policy",
                detail="; ".join(check.violations),
            )
            return {
                "status": "REJECTED_BY_POLICY",
                "violations": check.violations,
                "summary": check.summary,
            }

        amount_val = round(float(amount), 2)
        category_val = category.strip().lower()
        payload = {
            "employee_id": emp["employee_id"],
            "amount": amount_val,
            "category": category_val,
            "description": description,
            "has_receipt": bool(has_receipt),
            "days_since_expense": int(days_since_expense),
            "includes_alcohol": bool(includes_alcohol),
            "client_event_approved": bool(client_event_approved),
        }
        summary = (
            f"Submit ${amount_val:.2f} {category_val} claim "
            f"({description}) for {emp['employee_id']} ({emp.get('name', '')})"
        )
        pending = ctx.store.create_pending_action(
            session_id=ctx.session_id,
            employee_id=emp["employee_id"],
            tool_name="submit_expense_claim",
            payload=payload,
            summary=summary,
        )
        ctx.pending_action = pending
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        ctx.record_step(
            step_type="hitl_gate",
            name="submit_expense_claim",
            latency_ms=elapsed_ms,
            status="pending_approval",
            detail=f"staged {pending.action_id}",
        )
        return {
            "status": "PENDING_HUMAN_APPROVAL",
            "action_id": pending.action_id,
            "summary": pending.summary,
            "message": (
                "Staged for Human-in-the-Loop approval. Do NOT call any further tools; "
                "ask the user to click Approve or Reject."
            ),
        }

    tools_list: list[Callable[..., Any]] = [
        search_handbook_policy,
        check_expense_compliance,
        submit_pto_request,
        submit_expense_claim,
    ]

    if include_local_employee_lookup:

        @tool
        def get_employee_record(employee_id: str) -> dict[str, Any]:
            """Look up a Northstar Cloud employee profile, PTO balance, and stipend eligibility.

            Args:
                employee_id: Employee ID such as E-101.
            """
            started = time.perf_counter()
            denied = ctx.authorize_employee(employee_id)
            if denied:
                ctx.record_step(
                    step_type="guardrail",
                    name="get_employee_record",
                    latency_ms=0,
                    status="blocked_unauthorized",
                    detail=denied,
                )
                return {"found": False, "error": denied}
            emp = ctx.store.get_employee(employee_id)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            ctx.record_step(
                step_type="tool",
                name="get_employee_record",
                latency_ms=elapsed_ms,
                status="ok" if emp else "not_found",
                detail=f"local fallback for {employee_id}",
            )
            if not emp:
                return {"found": False, "error": f"Employee {employee_id} not found."}
            return {"found": True, "source": "local_dynamodb_fallback", "employee": emp}

        tools_list.insert(0, get_employee_record)

    return tools_list
