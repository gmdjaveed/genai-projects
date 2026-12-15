"""Idempotent DynamoDB seeder for Northstar Cloud demo personas (E-101..E-104).

Run from ``05_northstar_ops_agent/``:
    ../.venv/Scripts/python.exe scripts/seed_dynamodb.py
"""

from __future__ import annotations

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
    cfg = AppSettings.from_env()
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
