"""Live AWS Bedrock integration tests for the `04_handbook_rag_aws_workload` Knowledge Base.

Run against live AWS (using `northstar-04-workload` from `.env`):
    unset AWS_PROFILE
    pytest -m integration -v
"""

import pytest

from app.config import AppSettings
from app.rag_service import answer_with_citations, retrieve_chunks

pytestmark = pytest.mark.integration


def test_live_retrieve_pto_policy(live_settings: AppSettings) -> None:
    chunks, err = retrieve_chunks(
        "What is the PTO carryover policy?",
        top_k=3,
        settings=live_settings,
    )
    assert err is None, f"Retrieval failed: {err}"
    assert len(chunks) >= 1
    sources = [ch["source"] for ch in chunks]
    combined_text = " ".join(ch["text"] for ch in chunks).lower()
    assert any("01_pto_and_leave.md" in src for src in sources)
    assert "march 31" in combined_text
    assert "5" in combined_text


def test_live_retrieve_expenses_and_travel(live_settings: AppSettings) -> None:
    chunks, err = retrieve_chunks(
        "What is the daily meal allowance for business travel and receipt threshold?",
        top_k=3,
        settings=live_settings,
    )
    assert err is None, f"Retrieval failed: {err}"
    assert len(chunks) >= 1
    sources = [ch["source"] for ch in chunks]
    combined_text = " ".join(ch["text"] for ch in chunks).lower()
    assert any("03_expenses_and_travel.md" in src for src in sources)
    assert "$75" in combined_text
    assert "$25" in combined_text


def test_live_answer_with_citations_covered_question(live_settings: AppSettings) -> None:
    response = answer_with_citations(
        "How many unused PTO days can carry over and when do they expire?",
        top_k=3,
        settings=live_settings,
    )
    assert "**Error:**" not in response
    assert "### Answer" in response
    assert "### Sources" in response
    assert "[1]" in response
    lower = response.lower()
    assert "5" in lower
    assert "march 31" in lower


def test_live_answer_abstains_on_out_of_scope_question(
    live_settings: AppSettings,
) -> None:
    response = answer_with_citations(
        "Does Northstar Cloud offer 401(k) matching or pet insurance?",
        top_k=3,
        settings=live_settings,
    )
    assert "**Error:**" not in response
    lower = response.lower()
    abstention_signals = (
        "not found",
        "not mentioned",
        "not in the handbook",
        "does not contain",
        "do not contain",
        "no information",
        "could not find",
    )
    assert any(signal in lower for signal in abstention_signals), (
        f"Expected clear abstention on out-of-scope query, got:\n{response}"
    )
