"""DynamoDB persistence, atomic HITL transactions, and Live DB Inspector."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from app.config import AppSettings, create_boto3_session
from app.models import PendingAction
from app.policy_rules import check_expense_compliance, check_pto_request

_SERIALIZER = TypeSerializer()


def _to_native(value: Any) -> Any:
    """Recursively convert DynamoDB Decimals to JSON-friendly int/float values."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_native(v) for v in value]
    return value


def _to_decimal(value: Any) -> Any:
    """Recursively convert floats to Decimal for DynamoDB compatibility."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(round(value, 2)))
    if isinstance(value, dict):
        return {k: _to_decimal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_decimal(v) for v in value]
    return value


def _ddb_serialize_item(item: dict[str, Any]) -> dict[str, Any]:
    """Serialize a Python dict into low-level DynamoDB AttributeValue format."""
    converted = _to_decimal(item)
    return {k: _SERIALIZER.serialize(v) for k, v in converted.items()}


def _enrich_employee(item: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """Compute tenure, PTO tier, and home-office stipend eligibility fields."""
    record = _to_native(item)
    ref = today or datetime.now(UTC).date()

    hire_date_raw = str(record.get("hire_date", "")).strip()
    days_since_hire = 0
    tenure_years = 0.0
    if hire_date_raw:
        hire_dt = date.fromisoformat(hire_date_raw)
        days_since_hire = max(0, (ref - hire_dt).days)
        tenure_years = round(days_since_hire / 365.25, 2)

    stipend_limit = float(record.get("home_office_stipend_limit", 500.0))
    stipend_used = float(record.get("home_office_stipend_used", 0.0))
    record["days_since_hire"] = days_since_hire
    record["tenure_years"] = tenure_years
    record["pto_annual_entitlement"] = 20 if tenure_years >= 2.0 else 15
    record["home_office_stipend_limit"] = round(stipend_limit, 2)
    record["home_office_stipend_used"] = round(stipend_used, 2)
    record["home_office_stipend_remaining"] = round(max(0.0, stipend_limit - stipend_used), 2)
    record["home_office_stipend_window_eligible"] = days_since_hire <= 90
    return record


class DynamoDBStore:
    """Handles all 5 Northstar Cloud DynamoDB tables and atomic HITL commits."""

    def __init__(
        self,
        settings: AppSettings,
        session: boto3.Session | None = None,
    ) -> None:
        self.settings = settings
        self.session = session or create_boto3_session(settings)
        self.resource = self.session.resource("dynamodb", region_name=settings.aws_region)
        self.client = self.session.client("dynamodb", region_name=settings.aws_region)

        self.employees_table = self.resource.Table(settings.ddb_employees_table)
        self.pto_table = self.resource.Table(settings.ddb_pto_requests_table)
        self.expenses_table = self.resource.Table(settings.ddb_expense_claims_table)
        self.pending_table = self.resource.Table(settings.ddb_pending_actions_table)
        self.audit_table = self.resource.Table(settings.ddb_audit_log_table)

    def get_employee(self, employee_id: str) -> dict[str, Any] | None:
        """Fetch and enrich a single employee record by ``employee_id``."""
        emp_id = employee_id.strip().upper()
        resp = self.employees_table.get_item(Key={"employee_id": emp_id})
        item = resp.get("Item")
        if not item:
            return None
        return _enrich_employee(item)

    def create_pending_action(
        self,
        *,
        session_id: str,
        employee_id: str,
        tool_name: str,
        payload: dict[str, Any],
        summary: str,
        ttl_seconds: int = 86400,
    ) -> PendingAction:
        """Stage a write tool in ``pending_actions`` without touching business tables."""
        action_id = f"ACT-{uuid.uuid4().hex[:8]}"
        now_iso = datetime.now(UTC).isoformat()
        ttl_epoch = int(time.time()) + ttl_seconds

        item = {
            "action_id": action_id,
            "session_id": session_id,
            "employee_id": employee_id.strip().upper(),
            "tool_name": tool_name,
            "payload_json": json.dumps(payload, sort_keys=True),
            "summary": summary,
            "status": "PENDING",
            "created_at": now_iso,
            "ttl_epoch": ttl_epoch,
        }
        self.pending_table.put_item(Item=item)
        return PendingAction(
            action_id=action_id,
            tool_name=tool_name,
            summary=summary,
            employee_id=item["employee_id"],
            payload=payload,
            status="PENDING",
        )

    def get_pending_action(self, action_id: str) -> dict[str, Any] | None:
        """Retrieve a pending action record by ``action_id``."""
        resp = self.pending_table.get_item(Key={"action_id": action_id})
        item = resp.get("Item")
        return _to_native(item) if item else None

    def confirm_pending_action(
        self,
        *,
        action_id: str,
        decision: str,
        authenticated_employee_id: str,
        is_admin: bool,
        session_id: str,
        trace_id: str = "",
    ) -> dict[str, Any]:
        """Atomically Approve or Reject a staged ``PendingAction``.

        Enforces:
        1. Server-side ownership check (non-admin cannot confirm another employee's action).
        2. Conditional transition from ``PENDING`` (prevents duplicate approval/commit).
        3. Single ``TransactWriteItems`` across ``pending_actions``, business table,
           ``employees``, and ``audit_log``.
        """
        decision_norm = decision.strip().upper()
        if decision_norm not in {"APPROVE", "REJECT"}:
            raise ValueError(f"Unsupported HITL decision: {decision}")

        pending = self.get_pending_action(action_id)
        if not pending:
            raise KeyError(f"Pending action '{action_id}' was not found.")

        target_emp_id = str(pending["employee_id"]).strip().upper()
        auth_emp_id = authenticated_employee_id.strip().upper()
        if not is_admin and target_emp_id != auth_emp_id:
            raise PermissionError(
                f"Access denied: authenticated user ({auth_emp_id}) cannot confirm "
                f"action '{action_id}' belonging to {target_emp_id}."
            )

        if pending.get("status") != "PENDING":
            raise ValueError(
                f"Action '{action_id}' is already finalized with status '{pending.get('status')}'."
            )

        payload = json.loads(pending["payload_json"])
        tool_name = str(pending["tool_name"])
        now_iso = datetime.now(UTC).isoformat()
        audit_id = f"AUD-{uuid.uuid4().hex[:8]}"

        if decision_norm == "REJECT":
            audit_item = {
                "audit_id": audit_id,
                "timestamp": now_iso,
                "session_id": session_id,
                "action_id": action_id,
                "employee_id": target_emp_id,
                "event_type": "HITL_DECISION",
                "decision": "REJECT",
                "details_json": json.dumps(
                    {
                        "tool_name": tool_name,
                        "summary": pending.get("summary", ""),
                        "trace_id": trace_id,
                    },
                    sort_keys=True,
                ),
            }
            transact_items = [
                {
                    "Update": {
                        "TableName": self.settings.ddb_pending_actions_table,
                        "Key": _ddb_serialize_item({"action_id": action_id}),
                        "UpdateExpression": "SET #st = :rejected, resolved_at = :ts",
                        "ConditionExpression": "attribute_exists(action_id) AND #st = :pending",
                        "ExpressionAttributeNames": {"#st": "status"},
                        "ExpressionAttributeValues": _ddb_serialize_item(
                            {":rejected": "REJECTED", ":pending": "PENDING", ":ts": now_iso}
                        ),
                    }
                },
                {
                    "Put": {
                        "TableName": self.settings.ddb_audit_log_table,
                        "Item": _ddb_serialize_item(audit_item),
                    }
                },
            ]
            self._execute_transaction(transact_items, action_id)
            return {
                "action_id": action_id,
                "decision": "REJECT",
                "audit_id": audit_id,
                "employee_id": target_emp_id,
                "tool_name": tool_name,
                "summary": pending.get("summary", ""),
            }

        # APPROVE path: re-fetch employee & re-validate before atomic commit
        employee = self.get_employee(target_emp_id)
        if not employee:
            raise ValueError(f"Employee '{target_emp_id}' not found during approval commit.")

        transact_items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.settings.ddb_pending_actions_table,
                    "Key": _ddb_serialize_item({"action_id": action_id}),
                    "UpdateExpression": "SET #st = :approved, resolved_at = :ts",
                    "ConditionExpression": "attribute_exists(action_id) AND #st = :pending",
                    "ExpressionAttributeNames": {"#st": "status"},
                    "ExpressionAttributeValues": _ddb_serialize_item(
                        {":approved": "APPROVED", ":pending": "PENDING", ":ts": now_iso}
                    ),
                }
            }
        ]

        created_record_id = ""
        if tool_name == "submit_pto_request":
            days_requested = float(payload["days_requested"])
            leave_type = str(payload.get("leave_type", "pto")).lower()
            check = check_pto_request(
                days_requested=days_requested,
                leave_type=leave_type,
                available_pto_days=float(employee.get("pto_balance_days", 0.0)),
            )
            if not check.compliant:
                raise ValueError("; ".join(check.violations))

            created_record_id = f"PTO-{uuid.uuid4().hex[:8]}"
            pto_item = {
                "request_id": created_record_id,
                "employee_id": target_emp_id,
                "start_date": str(payload["start_date"]),
                "end_date": str(payload["end_date"]),
                "days_requested": days_requested,
                "leave_type": leave_type,
                "reason": str(payload.get("reason", "")),
                "status": "APPROVED",
                "created_at": now_iso,
            }
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.settings.ddb_pto_requests_table,
                        "Item": _ddb_serialize_item(pto_item),
                    }
                }
            )
            if leave_type == "pto":
                transact_items.append(
                    {
                        "Update": {
                            "TableName": self.settings.ddb_employees_table,
                            "Key": _ddb_serialize_item({"employee_id": target_emp_id}),
                            "UpdateExpression": "SET pto_balance_days = pto_balance_days - :days",
                            "ConditionExpression": "pto_balance_days >= :days",
                            "ExpressionAttributeValues": _ddb_serialize_item({":days": days_requested}),
                        }
                    }
                )

        elif tool_name == "submit_expense_claim":
            amount = float(payload["amount"])
            category = str(payload["category"]).lower()
            check = check_expense_compliance(
                amount=amount,
                category=category,
                has_receipt=bool(payload.get("has_receipt", False)),
                days_since_expense=int(payload.get("days_since_expense", 0)),
                includes_alcohol=bool(payload.get("includes_alcohol", False)),
                client_event_approved=bool(payload.get("client_event_approved", False)),
                employee_record=employee,
            )
            if not check.compliant:
                raise ValueError("; ".join(check.violations))

            created_record_id = f"EXP-{uuid.uuid4().hex[:8]}"
            expense_item = {
                "claim_id": created_record_id,
                "employee_id": target_emp_id,
                "amount": amount,
                "category": category,
                "description": str(payload.get("description", "")),
                "has_receipt": bool(payload.get("has_receipt", False)),
                "status": "APPROVED",
                "created_at": now_iso,
            }
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.settings.ddb_expense_claims_table,
                        "Item": _ddb_serialize_item(expense_item),
                    }
                }
            )
            if category == "home_office_stipend":
                transact_items.append(
                    {
                        "Update": {
                            "TableName": self.settings.ddb_employees_table,
                            "Key": _ddb_serialize_item({"employee_id": target_emp_id}),
                            "UpdateExpression": (
                                "SET home_office_stipend_used = home_office_stipend_used + :amt"
                            ),
                            "ConditionExpression": "attribute_exists(employee_id)",
                            "ExpressionAttributeValues": _ddb_serialize_item({":amt": amount}),
                        }
                    }
                )
        else:
            raise ValueError(f"Unsupported staged tool_name: {tool_name}")

        audit_item = {
            "audit_id": audit_id,
            "timestamp": now_iso,
            "session_id": session_id,
            "action_id": action_id,
            "employee_id": target_emp_id,
            "event_type": "HITL_DECISION",
            "decision": "APPROVE",
            "details_json": json.dumps(
                {
                    "tool_name": tool_name,
                    "created_record_id": created_record_id,
                    "summary": pending.get("summary", ""),
                    "trace_id": trace_id,
                },
                sort_keys=True,
            ),
        }
        transact_items.append(
            {
                "Put": {
                    "TableName": self.settings.ddb_audit_log_table,
                    "Item": _ddb_serialize_item(audit_item),
                }
            }
        )

        self._execute_transaction(transact_items, action_id)
        return {
            "action_id": action_id,
            "decision": "APPROVE",
            "created_record_id": created_record_id,
            "audit_id": audit_id,
            "employee_id": target_emp_id,
            "tool_name": tool_name,
            "summary": pending.get("summary", ""),
        }

    def _execute_transaction(self, transact_items: list[dict[str, Any]], action_id: str) -> None:
        try:
            self.client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "Unknown")
            if code == "TransactionCanceledException":
                raise ValueError(
                    f"Atomic transaction rejected for action '{action_id}' "
                    "(already processed or insufficient balance)."
                ) from exc
            raise

    def get_state_snapshot(
        self,
        *,
        employee_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, list[dict[str, Any]]]:
        """Return a Live DynamoDB State Inspector snapshot (scoped for non-admin)."""

        def _scan(table: Any, sort_key: str) -> list[dict[str, Any]]:
            items = [_to_native(i) for i in table.scan().get("Items", [])]
            if not is_admin and employee_id:
                target = employee_id.strip().upper()
                items = [i for i in items if str(i.get("employee_id", "")).upper() == target]
            return sorted(items, key=lambda row: str(row.get(sort_key, "")), reverse=True)

        employees = _scan(self.employees_table, "employee_id")
        employees.sort(key=lambda row: str(row.get("employee_id", "")))

        return {
            "employees": employees,
            "pending_actions": _scan(self.pending_table, "created_at"),
            "pto_requests": _scan(self.pto_table, "created_at"),
            "expense_claims": _scan(self.expenses_table, "created_at"),
            "audit_log": _scan(self.audit_table, "timestamp"),
        }
