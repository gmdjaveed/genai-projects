"""Typed application configuration and AWS session helpers.

Loads ``.env`` with ``override=False`` so container/Terraform-injected
environment variables always take precedence in AWS deployments.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import boto3
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HANDBOOK_DIR = PROJECT_ROOT / "data" / "northstar_handbook"

# Persona-to-employee_id binding for Gradio multi-user login (`APP_DEMO_USERS`).
# `None` indicates unrestricted admin access across all 4 demo personas.
USER_PERSONA_MAP: dict[str, str | None] = {
    "maya": "E-101",
    "marcus": "E-102",
    "priya": "E-103",
    "devon": "E-104",
    "admin": None,
}

DEMO_EMPLOYEE_CHOICES: list[tuple[str, str]] = [
    ("E-101 — Maya Lin (Software Engineer)", "E-101"),
    ("E-102 — Marcus Vance (Staff Engineer)", "E-102"),
    ("E-103 — Priya Patel (Product Manager)", "E-103"),
    ("E-104 — Devon Brooks (Account Executive)", "E-104"),
]


def parse_demo_users(raw: str) -> dict[str, str]:
    """Parse ``APP_DEMO_USERS`` (``user1:pw1,user2:pw2``) into a credential map."""
    creds: dict[str, str] = {}
    if not raw or not raw.strip():
        return creds
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry or ":" not in entry:
            continue
        username, password = entry.split(":", 1)
        username = username.strip().lower()
        password = password.strip()
        if username and password and password != "<DEMO_PASSWORD>":
            creds[username] = password
    return creds


def resolve_user_persona(username: str | None) -> tuple[str | None, bool]:
    """Return ``(bound_employee_id, is_admin)`` for an authenticated username.

    Unauthenticated local dev (``username is None``) or ``admin`` gets admin mode.
    """
    if not username:
        return None, True
    key = username.strip().lower()
    if key == "admin":
        return None, True
    if key in USER_PERSONA_MAP:
        bound = USER_PERSONA_MAP[key]
        return bound, bound is None
    return "E-101", False


def _is_placeholder(value: str) -> bool:
    v = value.strip()
    return not v or (v.startswith("<") and v.endswith(">"))


@dataclass(frozen=True)
class AppSettings:
    """Unified settings shared by the Agent Server, Gradio UI, and scripts."""

    app_mode: str = "local"
    aws_region: str = "us-east-1"
    aws_profile: str = ""

    bedrock_model_id: str = "amazon.nova-lite-v1:0"
    bedrock_judge_model_id: str = "amazon.nova-pro-v1:0"
    bedrock_kb_id: str = ""
    bedrock_num_results: int = 3

    agentcore_memory_id: str = ""
    agentcore_gateway_url: str = ""
    agent_runtime_arn: str = ""
    agent_endpoint_name: str = ""

    local_agent_url: str = "http://127.0.0.1:8080/invocations"
    agent_host: str = "127.0.0.1"
    agent_port: int = 8080
    app_host: str = "127.0.0.1"
    app_port: int = 7860

    ddb_employees_table: str = "northstar-ops-05-employees"
    ddb_pto_requests_table: str = "northstar-ops-05-pto-requests"
    ddb_expense_claims_table: str = "northstar-ops-05-expense-claims"
    ddb_pending_actions_table: str = "northstar-ops-05-pending-actions"
    ddb_audit_log_table: str = "northstar-ops-05-audit-log"

    max_agent_steps: int = 6
    agent_observability_enabled: bool = False
    app_demo_users: str = ""

    @property
    def demo_users_map(self) -> dict[str, str]:
        return parse_demo_users(self.app_demo_users)

    @property
    def has_bedrock_kb(self) -> bool:
        return not _is_placeholder(self.bedrock_kb_id)

    @property
    def has_agentcore_memory(self) -> bool:
        return not _is_placeholder(self.agentcore_memory_id)

    @property
    def has_agentcore_gateway(self) -> bool:
        return not _is_placeholder(self.agentcore_gateway_url)

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> AppSettings:
        """Load settings from process env + optional ``.env`` (``override=False``)."""
        dotenv_path = env_file or (PROJECT_ROOT / ".env")
        if dotenv_path.exists():
            load_dotenv(dotenv_path=dotenv_path, override=False)

        mode = os.environ.get("APP_MODE", "local").strip().lower() or "local"
        raw_profile = os.environ.get("AWS_PROFILE", "").strip()
        # Never use a named CLI profile inside AWS containers (IAM role only).
        aws_profile = raw_profile if mode == "local" else ""

        return cls(
            app_mode=mode,
            aws_region=os.environ.get("AWS_REGION", "us-east-1").strip() or "us-east-1",
            aws_profile=aws_profile,
            bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0").strip(),
            bedrock_judge_model_id=os.environ.get("BEDROCK_JUDGE_MODEL_ID", "amazon.nova-pro-v1:0").strip(),
            bedrock_kb_id=os.environ.get("BEDROCK_KB_ID", "").strip(),
            bedrock_num_results=int(os.environ.get("BEDROCK_NUM_RESULTS", "3")),
            agentcore_memory_id=os.environ.get("AGENTCORE_MEMORY_ID", "").strip(),
            agentcore_gateway_url=os.environ.get("AGENTCORE_GATEWAY_URL", "").strip(),
            agent_runtime_arn=os.environ.get("AGENT_RUNTIME_ARN", "").strip(),
            agent_endpoint_name=os.environ.get("AGENT_ENDPOINT_NAME", "").strip(),
            local_agent_url=os.environ.get("LOCAL_AGENT_URL", "http://127.0.0.1:8080/invocations").strip(),
            agent_host=os.environ.get("AGENT_HOST", "127.0.0.1").strip(),
            agent_port=int(os.environ.get("AGENT_PORT", "8080")),
            app_host=os.environ.get("APP_HOST", "127.0.0.1").strip(),
            app_port=int(os.environ.get("APP_PORT", "7860")),
            ddb_employees_table=os.environ.get("DDB_EMPLOYEES_TABLE", "northstar-ops-05-employees").strip(),
            ddb_pto_requests_table=os.environ.get("DDB_PTO_REQUESTS_TABLE", "northstar-ops-05-pto-requests").strip(),
            ddb_expense_claims_table=os.environ.get("DDB_EXPENSE_CLAIMS_TABLE", "northstar-ops-05-expense-claims").strip(),
            ddb_pending_actions_table=os.environ.get("DDB_PENDING_ACTIONS_TABLE", "northstar-ops-05-pending-actions").strip(),
            ddb_audit_log_table=os.environ.get("DDB_AUDIT_LOG_TABLE", "northstar-ops-05-audit-log").strip(),
            max_agent_steps=int(os.environ.get("MAX_AGENT_STEPS", "6")),
            agent_observability_enabled=os.environ.get("AGENT_OBSERVABILITY_ENABLED", "false").strip().lower()
            in {"1", "true", "yes"},
            app_demo_users=os.environ.get("APP_DEMO_USERS", "").strip(),
        )


def create_boto3_session(settings: AppSettings) -> boto3.Session:
    """Create a boto3 Session using IAM roles in AWS or STS profile locally."""
    if settings.app_mode == "local" and settings.aws_profile:
        return boto3.Session(profile_name=settings.aws_profile, region_name=settings.aws_region)
    return boto3.Session(region_name=settings.aws_region)
