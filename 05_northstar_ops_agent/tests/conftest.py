"""Shared pytest fixtures and moto DynamoDB test tables for offline unit tests."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import AppSettings
from app.dynamodb_store import DynamoDBStore
from app.policy_search import PolicySearchService
from scripts.seed_dynamodb import build_seed_employees


@pytest.fixture
def test_settings() -> AppSettings:
    """Isolated offline settings pointing to moto DynamoDB and local Markdown KB."""
    return AppSettings(
        app_mode="local",
        aws_region="us-east-1",
        aws_profile="",
        bedrock_kb_id="",
        agentcore_memory_id="",
        agentcore_gateway_url="",
        ddb_employees_table="test-employees",
        ddb_pto_requests_table="test-pto-requests",
        ddb_expense_claims_table="test-expense-claims",
        ddb_pending_actions_table="test-pending-actions",
        ddb_audit_log_table="test-audit-log",
        max_agent_steps=4,
    )


@pytest.fixture
def moto_ddb_store(test_settings: AppSettings) -> Iterator[DynamoDBStore]:
    """Spin up all 5 DynamoDB tables in moto and seed the 4 demo personas."""
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    os.environ.setdefault("AWS_SECURITY_TOKEN", "testing")
    os.environ.setdefault("AWS_SESSION_TOKEN", "testing")

    with mock_aws():
        session = boto3.Session(region_name=test_settings.aws_region)
        client = session.client("dynamodb", region_name=test_settings.aws_region)

        table_defs = [
            (test_settings.ddb_employees_table, "employee_id"),
            (test_settings.ddb_pto_requests_table, "request_id"),
            (test_settings.ddb_expense_claims_table, "claim_id"),
            (test_settings.ddb_pending_actions_table, "action_id"),
            (test_settings.ddb_audit_log_table, "audit_id"),
        ]
        for table_name, pk in table_defs:
            client.create_table(
                TableName=table_name,
                BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": pk, "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": pk, "AttributeType": "S"}],
            )

        store = DynamoDBStore(test_settings, session=session)
        for emp in build_seed_employees():
            store.employees_table.put_item(Item=emp)
        yield store


@pytest.fixture
def local_policy_search(test_settings: AppSettings) -> PolicySearchService:
    """Offline handbook search service using data/northstar_handbook/*.md."""
    return PolicySearchService(test_settings, use_local_fallback=True)
