"""AWS Lambda MCP tool backend for ``get_employee_record``.

Invoked by Amazon Bedrock AgentCore Gateway (MCP + AWS_IAM) with a flat JSON
``event`` containing ``{"employee_id": "E-101"}``. Performs a read-only
DynamoDB ``GetItem`` on the ``employees`` table and enriches the record with
computed tenure, PTO tier entitlement, and home office stipend eligibility.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_DYNAMODB_RESOURCE = None


def _get_employees_table():
    global _DYNAMODB_RESOURCE
    table_name = os.environ.get("EMPLOYEES_TABLE", "").strip()
    if not table_name:
        raise RuntimeError("EMPLOYEES_TABLE environment variable is not configured.")
    if _DYNAMODB_RESOURCE is None:
        region = os.environ.get("AWS_REGION", "us-east-1")
        _DYNAMODB_RESOURCE = boto3.resource("dynamodb", region_name=region)
    return _DYNAMODB_RESOURCE.Table(table_name)


def _to_native(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values to JSON-serializable numbers."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_native(v) for v in value]
    return value


def _extract_tool_name(context: Any) -> str:
    """Extract the unprefixed MCP tool name from AgentCore Gateway client_context."""
    client_context = getattr(context, "client_context", None)
    custom = getattr(client_context, "custom", None) or {}
    full_name = str(custom.get("bedrockAgentCoreToolName", "")).strip()
    if "___" in full_name:
        return full_name.split("___", 1)[1]
    return full_name or "get_employee_record"


def _compute_derived_fields(item: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """Attach computed HR policy metrics derived from hire_date and stipend fields."""
    record = _to_native(item)
    reference_date = today or datetime.now(timezone.utc).date()

    hire_date_raw = str(record.get("hire_date", "")).strip()
    days_since_hire = 0
    tenure_years = 0.0
    if hire_date_raw:
        hire_dt = date.fromisoformat(hire_date_raw)
        days_since_hire = max(0, (reference_date - hire_dt).days)
        tenure_years = round(days_since_hire / 365.25, 2)

    # Northstar Cloud PTO Policy: 15 days during years 1-2; 20 days starting in year 3 (tenure >= 2.0 years)
    pto_annual_entitlement = 20 if tenure_years >= 2.0 else 15

    stipend_limit = float(record.get("home_office_stipend_limit", 500.0))
    stipend_used = float(record.get("home_office_stipend_used", 0.0))
    stipend_remaining = round(max(0.0, stipend_limit - stipend_used), 2)
    stipend_window_eligible = days_since_hire <= 90

    record["days_since_hire"] = days_since_hire
    record["tenure_years"] = tenure_years
    record["pto_annual_entitlement"] = pto_annual_entitlement
    record["home_office_stipend_limit"] = round(stipend_limit, 2)
    record["home_office_stipend_used"] = round(stipend_used, 2)
    record["home_office_stipend_remaining"] = stipend_remaining
    record["home_office_stipend_window_eligible"] = stipend_window_eligible
    return record


def lambda_handler(event: dict[str, Any] | None, context: Any) -> dict[str, Any]:
    """Handle AgentCore Gateway MCP invocations for ``get_employee_record``."""
    payload = event if isinstance(event, dict) else {}
    tool_name = _extract_tool_name(context)
    logger.info("Invoked MCP tool=%s payload_keys=%s", tool_name, sorted(payload.keys()))

    if tool_name != "get_employee_record":
        return {"found": False, "error": f"Unsupported MCP tool: {tool_name}"}

    employee_id = str(payload.get("employee_id", "")).strip().upper()
    if not employee_id:
        return {"found": False, "error": "Missing required parameter: employee_id"}

    try:
        table = _get_employees_table()
        response = table.get_item(Key={"employee_id": employee_id})
    except ClientError as exc:
        logger.exception("DynamoDB GetItem failed for employee_id=%s", employee_id)
        return {
            "found": False,
            "employee_id": employee_id,
            "error": f"DynamoDB read error: {exc.response['Error'].get('Code', 'Unknown')}",
        }

    item = response.get("Item")
    if not item:
        return {
            "found": False,
            "employee_id": employee_id,
            "error": f"Employee {employee_id} was not found in Northstar Cloud HR records.",
        }

    enriched = _compute_derived_fields(item)
    return {
        "found": True,
        "source": "agentcore_gateway_mcp_lambda",
        "employee": enriched,
    }
