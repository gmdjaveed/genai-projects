"""Amazon Bedrock AgentCore Runtime entrypoint (``:8080`` ``/invocations`` & ``/ping``).

Runs identically in local PyCharm (``python -m app.agent_server``) and inside
Container 1 (``Dockerfile.agent`` -> ``opentelemetry-instrument python -m app.agent_server``).
"""

from __future__ import annotations

import logging
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from app.agent_service import OpsAgentService
from app.config import AppSettings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

settings = AppSettings.from_env()
service = OpsAgentService(settings=settings)
app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Handle both local HTTP ``POST /invocations`` and AWS ``invoke_agent_runtime``."""
    _ = context
    logger.info(
        "Received invocation action=%s employee_id=%s session_id=%s",
        payload.get("action", "chat"),
        payload.get("employee_id", ""),
        str(payload.get("session_id", ""))[:16],
    )
    return service.handle_invocation(payload)


def main() -> None:
    host = "0.0.0.0" if settings.app_mode == "aws" else settings.agent_host
    logger.info(
        "Starting Northstar Ops Agent server on %s:%s (mode=%s, model=%s, kb=%s)",
        host,
        settings.agent_port,
        settings.app_mode,
        settings.bedrock_model_id,
        settings.bedrock_kb_id or "local-fallback",
    )
    app.run(host=host, port=settings.agent_port)


if __name__ == "__main__":
    main()
