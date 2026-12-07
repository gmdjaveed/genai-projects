"""Shared pytest fixtures for offline unit tests and live AWS integration tests."""

from pathlib import Path
import sys
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import AppSettings, load_settings


@pytest.fixture
def sample_settings() -> AppSettings:
    """Deterministic settings for fast offline unit tests (no AWS calls)."""
    return AppSettings(
        aws_region="us-east-1",
        aws_profile="",
        kb_id="TESTKB1234",
        model_id="amazon.nova-micro-v1:0",
        judge_model_id="amazon.nova-lite-v1:0",
        num_results=5,
        user_id="",
        app_host="127.0.0.1",
        app_port=7860,
    )


@pytest.fixture
def sample_raw_retrieval_results() -> list[dict[str, Any]]:
    """Representative Bedrock Managed KB `retrieve` payload items."""
    return [
        {
            "content": {
                "text": (
                    "Up to 5 unused PTO days may carry over into Q1 of the next "
                    "calendar year and expire on March 31 if not used."
                )
            },
            "location": {
                "s3Location": {
                    "uri": "https://northstar-handbook-04-kb-example.s3.amazonaws.com/handbook/01_pto_and_leave.md"
                }
            },
            "score": 0.8742,
        },
        {
            "content": {"text": "   "},
            "location": {"s3Location": {"uri": "s3://bucket/empty.md"}},
            "score": 0.1000,
        },
        {
            "content": {
                "text": "Itemized receipts are required for any expense of $25 or more."
            },
            "location": {
                "s3Location": {
                    "uri": "s3://northstar-handbook-04-kb-example/handbook/03_expenses_and_travel.md"
                }
            },
            "score": 0.7125,
        },
    ]


@pytest.fixture(scope="session")
def live_settings() -> AppSettings:
    """Load real `.env` / OS environment settings for live AWS integration tests."""
    settings = load_settings()
    if not settings.kb_id:
        pytest.skip("BEDROCK_KB_ID is not configured; skipping live integration tests.")
    return settings
