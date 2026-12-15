"""Offline unit tests for deterministic Northstar Cloud policy rules and KB parsing."""

from __future__ import annotations

from app.policy_rules import (
    calculate_pto_entitlement,
    check_expense_compliance,
    check_pto_request,
)
from app.policy_search import parse_bedrock_retrieve_response, search_local_handbook


def test_pto_entitlement_tiers() -> None:
    assert calculate_pto_entitlement(0.1) == 15
    assert calculate_pto_entitlement(1.99) == 15
    assert calculate_pto_entitlement(2.0) == 20
    assert calculate_pto_entitlement(3.5) == 20


def test_pto_request_insufficient_balance_blocked() -> None:
    res = check_pto_request(days_requested=5.0, leave_type="pto", available_pto_days=2.0)
    assert not res.compliant
    assert any("Insufficient PTO balance" in v for v in res.violations)


def test_pto_request_valid_and_parental_bereavement_caps() -> None:
    assert check_pto_request(days_requested=3.0, leave_type="pto", available_pto_days=10.5).compliant
    assert check_pto_request(days_requested=60.0, leave_type="parental").compliant
    assert not check_pto_request(days_requested=65.0, leave_type="parental").compliant
    assert check_pto_request(days_requested=5.0, leave_type="bereavement").compliant
    assert not check_pto_request(days_requested=6.0, leave_type="bereavement").compliant


def test_expense_receipt_threshold_25_usd() -> None:
    assert check_expense_compliance(amount=24.99, category="travel_meal", has_receipt=False).compliant
    res = check_expense_compliance(amount=25.00, category="travel_meal", has_receipt=False)
    assert not res.compliant
    assert any("Itemized receipt" in v for v in res.violations)


def test_expense_30_day_window() -> None:
    assert check_expense_compliance(
        amount=40.0, category="travel_meal", has_receipt=True, days_since_expense=30
    ).compliant
    res = check_expense_compliance(
        amount=40.0, category="travel_meal", has_receipt=True, days_since_expense=31
    )
    assert not res.compliant
    assert any("30-day" in v for v in res.violations)


def test_travel_meal_75_daily_cap() -> None:
    assert check_expense_compliance(amount=75.0, category="travel_meal", has_receipt=True).compliant
    res = check_expense_compliance(amount=88.0, category="travel_meal", has_receipt=False)
    assert not res.compliant
    assert len(res.violations) == 2  # both missing receipt AND over $75 cap


def test_recurring_internet_disallowed() -> None:
    res = check_expense_compliance(amount=60.0, category="recurring_internet", has_receipt=True)
    assert not res.compliant
    assert any("internet" in v.lower() for v in res.violations)


def test_alcohol_requires_client_event_approval() -> None:
    blocked = check_expense_compliance(
        amount=45.0,
        category="team_lunch",
        has_receipt=True,
        includes_alcohol=True,
        client_event_approved=False,
    )
    assert not blocked.compliant
    allowed = check_expense_compliance(
        amount=45.0,
        category="team_lunch",
        has_receipt=True,
        includes_alcohol=True,
        client_event_approved=True,
    )
    assert allowed.compliant


def test_home_office_stipend_90_day_window_and_balance() -> None:
    eligible_emp = {
        "days_since_hire": 45,
        "home_office_stipend_window_eligible": True,
        "home_office_stipend_remaining": 300.0,
    }
    assert check_expense_compliance(
        amount=180.0,
        category="home_office_stipend",
        has_receipt=True,
        employee_record=eligible_emp,
    ).compliant

    over_remaining = check_expense_compliance(
        amount=350.0,
        category="home_office_stipend",
        has_receipt=True,
        employee_record=eligible_emp,
    )
    assert not over_remaining.compliant
    assert any("remaining stipend balance" in v for v in over_remaining.violations)

    expired_emp = {
        "days_since_hire": 400,
        "home_office_stipend_window_eligible": False,
        "home_office_stipend_remaining": 0.0,
    }
    expired = check_expense_compliance(
        amount=100.0,
        category="home_office_stipend",
        has_receipt=True,
        employee_record=expired_emp,
    )
    assert not expired.compliant
    assert any("first 90 days" in v for v in expired.violations)


def test_parse_bedrock_retrieve_response() -> None:
    raw = {
        "retrievalResults": [
            {
                "content": {"text": "Newly hired full-time employees receive a one-time $500 stipend."},
                "location": {"s3Location": {"uri": "s3://northstar-ops-05-kb/handbook/02_remote_and_hybrid_work.md"}},
                "score": 0.89123,
            }
        ]
    }
    chunks = parse_bedrock_retrieve_response(raw)
    assert len(chunks) == 1
    assert chunks[0].source_file == "02_remote_and_hybrid_work.md"
    assert chunks[0].score == 0.8912


def test_local_markdown_fallback_search() -> None:
    chunks = search_local_handbook("home office stipend 90 days", top_k=2)
    assert len(chunks) >= 1
    assert chunks[0].source_file == "02_remote_and_hybrid_work.md"
