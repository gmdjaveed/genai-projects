"""Idempotent DynamoDB seeder for Northstar Cloud demo personas (E-101..E-104).

Run from ``05_northstar_ops_agent/``:
    ../.venv/Scripts/python.exe scripts/seed_dynamodb.py          # upsert E-101..E-104
    ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset  # clear operational tables + re-seed
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure `05_northstar_ops_agent/` is importable when invoked as a script.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import AppSettings, create_boto3_session


def build_seed_employees(today: date | None = None) -> list[dict[str, Any]]:
    """Return the 4 deterministic Northstar Cloud employee personas."""
    ref = today or date.today()
    return [
        {
            "employee_id": "E-101",
            "name": "Maya Lin",
            "role": "Software Engineer",
            "department": "Platform Engineering",
            "manager_name": "Elena Rostova",
            "hire_date": (ref - timedelta(days=45)).isoformat(),
            "pto_balance_days": Decimal("10.5"),
            "pto_carryover_days": Decimal("0.0"),
            "home_office_stipend_limit": Decimal("500.0"),
            "home_office_stipend_used": Decimal("200.0"),
        },
        {
            "employee_id": "E-102",
            "name": "Marcus Vance",
            "role": "Staff Engineer",
            "department": "Cloud Infrastructure",
            "manager_name": "Elena Rostova",
            "hire_date": (ref - timedelta(days=int(3.5 * 365))).isoformat(),
            "pto_balance_days": Decimal("14.0"),
            "pto_carryover_days": Decimal("3.0"),
            "home_office_stipend_limit": Decimal("500.0"),
            "home_office_stipend_used": Decimal("500.0"),
        },
        {
            "employee_id": "E-103",
            "name": "Priya Patel",
            "role": "Product Manager",
            "department": "Core Product",
            "manager_name": "David Kim",
            "hire_date": (ref - timedelta(days=int(1.5 * 365))).isoformat(),
            "pto_balance_days": Decimal("2.0"),
            "pto_carryover_days": Decimal("0.0"),
            "home_office_stipend_limit": Decimal("500.0"),
            "home_office_stipend_used": Decimal("450.0"),
        },
        {
            "employee_id": "E-104",
            "name": "Devon Brooks",
            "role": "Account Executive",
            "department": "Enterprise Sales",
            "manager_name": "Sarah Chen",
            "hire_date": (ref - timedelta(days=int(2.2 * 365))).isoformat(),
            "pto_balance_days": Decimal("12.0"),
            "pto_carryover_days": Decimal("2.0"),
            "home_office_stipend_limit": Decimal("500.0"),
            "home_office_stipend_used": Decimal("500.0"),
        },
    ]


def _clear_table(table: Any, pk_name: str) -> int:
    """Delete all items from a DynamoDB table using DeleteItem (least-privilege IAM)."""
    deleted = 0
    scan_kwargs: dict[str, Any] = {"ProjectionExpression": pk_name}
    while True:
        resp = table.scan(**scan_kwargs)
        items = resp.get("Items", [])
        for item in items:
            table.delete_item(Key={pk_name: item[pk_name]})
            deleted += 1
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return deleted


def reset_operational_tables(settings: AppSettings | None = None) -> dict[str, int]:
    """Clear pto_requests, expense_claims, pending_actions, and audit_log."""
    cfg = settings or AppSettings.from_env()
    session = create_boto3_session(cfg)
    dynamodb = session.resource("dynamodb", region_name=cfg.aws_region)

    targets = [
        (cfg.ddb_pto_requests_table, "request_id"),
        (cfg.ddb_expense_claims_table, "claim_id"),
        (cfg.ddb_pending_actions_table, "action_id"),
        (cfg.ddb_audit_log_table, "audit_id"),
    ]
    counts: dict[str, int] = {}
    for table_name, pk_name in targets:
        counts[table_name] = _clear_table(dynamodb.Table(table_name), pk_name)
    return counts


def seed_employees(settings: AppSettings | None = None) -> list[dict[str, Any]]:
    """Upsert all 4 Northstar Cloud demo personas into DynamoDB."""
    cfg = settings or AppSettings.from_env()
    session = create_boto3_session(cfg)
    dynamodb = session.resource("dynamodb", region_name=cfg.aws_region)
    table = dynamodb.Table(cfg.ddb_employees_table)

    employees = build_seed_employees()
    for emp in employees:
        table.put_item(Item=emp)
    return employees


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed Northstar Cloud demo personas into DynamoDB."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear pto_requests, expense_claims, pending_actions, and audit_log before re-seeding.",
    )
    args = parser.parse_args()

    cfg = AppSettings.from_env()
    if args.reset:
        cleared = reset_operational_tables(cfg)
        print("Cleared operational DynamoDB tables:")
        for tbl, count in cleared.items():
            print(f"  - {tbl}: deleted {count} item(s)")

    seeded = seed_employees(cfg)
    print(
        f"Seeded {len(seeded)} employees into '{cfg.ddb_employees_table}' "
        f"(region={cfg.aws_region}, mode={cfg.app_mode}):"
    )
    for emp in seeded:
        print(
            f"  - {emp['employee_id']} | {emp['name']} ({emp['role']}) | "
            f"hire_date={emp['hire_date']} | PTO={emp['pto_balance_days']}d | "
            f"stipend_used=${emp['home_office_stipend_used']}/${emp['home_office_stipend_limit']}"
        )


if __name__ == "__main__":
    main()
