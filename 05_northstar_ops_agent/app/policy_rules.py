"""Deterministic pure-Python Northstar Cloud HR & Expense compliance rules.

Hard numeric thresholds from ``data/northstar_handbook/*.md`` are enforced here
so policy compliance never relies on LLM arithmetic.
"""

from __future__ import annotations

from typing import Any

from app.models import ComplianceResult

RECEIPT_THRESHOLD_USD = 25.0
MAX_EXPENSE_AGE_DAYS = 30
TRAVEL_MEAL_DAILY_CAP_USD = 75.0
HOME_OFFICE_STIPEND_CAP_USD = 500.0
HOME_OFFICE_WINDOW_DAYS = 90

VALID_EXPENSE_CATEGORIES = {
    "travel_meal",
    "home_office_stipend",
    "team_lunch",
    "recurring_internet",
    "flight",
    "other",
}

VALID_LEAVE_TYPES = {"pto", "parental", "bereavement"}


def calculate_pto_entitlement(tenure_years: float) -> int:
    """Return annual full-time PTO entitlement (15 days yrs 1-2, 20 days yr 3+)."""
    return 20 if tenure_years >= 2.0 else 15


def check_pto_request(
    *,
    days_requested: float,
    leave_type: str = "pto",
    available_pto_days: float | None = None,
) -> ComplianceResult:
    """Validate a PTO / parental / bereavement leave request against handbook rules."""
    violations: list[str] = []
    refs: list[str] = ["01_pto_and_leave.md"]
    lt = leave_type.strip().lower()

    if days_requested <= 0:
        violations.append("days_requested must be greater than 0.")

    if lt not in VALID_LEAVE_TYPES:
        violations.append(
            f"Unsupported leave_type '{leave_type}'. Valid types: {sorted(VALID_LEAVE_TYPES)}."
        )
    elif lt == "pto":
        if available_pto_days is not None and days_requested > available_pto_days:
            violations.append(
                f"Insufficient PTO balance: requested {days_requested:.1f} days, "
                f"but only {available_pto_days:.1f} days are available."
            )
    elif lt == "parental" and days_requested > 60:
        violations.append(
            "Paid parental leave is capped at 12 weeks (60 business days) per placement."
        )
    elif lt == "bereavement" and days_requested > 5:
        violations.append(
            "Paid bereavement leave is capped at 5 days for immediate family (2 days extended family)."
        )

    compliant = len(violations) == 0
    summary = (
        f"Leave request ({days_requested:.1f} days, {lt}) passed policy checks."
        if compliant
        else "Leave request failed policy checks: " + " ".join(violations)
    )
    return ComplianceResult(
        compliant=compliant,
        violations=violations,
        policy_references=refs,
        summary=summary,
    )


def check_expense_compliance(
    *,
    amount: float,
    category: str,
    has_receipt: bool,
    days_since_expense: int = 0,
    includes_alcohol: bool = False,
    client_event_approved: bool = False,
    employee_record: dict[str, Any] | None = None,
) -> ComplianceResult:
    """Deterministically validate an expense claim against Northstar Cloud policy."""
    violations: list[str] = []
    warnings: list[str] = []
    refs: list[str] = ["03_expenses_and_travel.md"]

    cat = category.strip().lower()
    if cat not in VALID_EXPENSE_CATEGORIES:
        violations.append(
            f"Unsupported expense category '{category}'. "
            f"Valid categories: {sorted(VALID_EXPENSE_CATEGORIES)}."
        )

    if amount <= 0:
        violations.append("Expense amount must be greater than $0.00.")

    if days_since_expense < 0:
        violations.append("days_since_expense cannot be negative.")
    elif days_since_expense > MAX_EXPENSE_AGE_DAYS:
        violations.append(
            f"Expense is {days_since_expense} days old, exceeding the "
            f"{MAX_EXPENSE_AGE_DAYS}-day submission window."
        )

    if amount >= RECEIPT_THRESHOLD_USD and not has_receipt:
        violations.append(
            f"Itemized receipt is required for any expense of ${RECEIPT_THRESHOLD_USD:.2f} or more "
            f"(submitted: ${amount:.2f} without receipt)."
        )

    if includes_alcohol and not client_event_approved:
        violations.append(
            "Alcohol is not reimbursable unless explicitly approved for a client event."
        )

    if cat == "recurring_internet":
        refs.append("02_remote_and_hybrid_work.md")
        violations.append(
            "General recurring monthly internet bills are not covered under the home office stipend."
        )

    if cat == "travel_meal" and amount > TRAVEL_MEAL_DAILY_CAP_USD:
        violations.append(
            f"Travel meal expense of ${amount:.2f} exceeds the daily meal allowance of "
            f"${TRAVEL_MEAL_DAILY_CAP_USD:.2f} per day (including tax and tip)."
        )

    if cat == "home_office_stipend":
        refs.append("02_remote_and_hybrid_work.md")
        if employee_record is not None:
            window_eligible = bool(employee_record.get("home_office_stipend_window_eligible", False))
            days_since_hire = int(employee_record.get("days_since_hire", 999))
            remaining = float(employee_record.get("home_office_stipend_remaining", 0.0))
            if not window_eligible:
                violations.append(
                    f"Home office stipend is only available during the first "
                    f"{HOME_OFFICE_WINDOW_DAYS} days of employment (employee tenure: {days_since_hire} days)."
                )
            if amount > remaining:
                violations.append(
                    f"Home office stipend claim of ${amount:.2f} exceeds remaining stipend balance "
                    f"of ${remaining:.2f} (limit: ${HOME_OFFICE_STIPEND_CAP_USD:.2f})."
                )
        elif amount > HOME_OFFICE_STIPEND_CAP_USD:
            violations.append(
                f"Home office stipend claim of ${amount:.2f} exceeds the "
                f"${HOME_OFFICE_STIPEND_CAP_USD:.2f} one-time limit."
            )

    if cat == "team_lunch":
        warnings.append(
            "Ensure a business purpose and attendee list are attached to the team lunch claim."
        )

    compliant = len(violations) == 0
    summary = (
        f"Expense (${amount:.2f}, {cat}) passed all Northstar Cloud compliance checks."
        if compliant
        else "Expense failed compliance checks: " + " ".join(violations)
    )
    return ComplianceResult(
        compliant=compliant,
        violations=violations,
        warnings=warnings,
        policy_references=sorted(set(refs)),
        summary=summary,
    )
