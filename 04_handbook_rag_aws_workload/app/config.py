"""Configuration loader for the Northstar Cloud Handbook RAG workload.

Reads environment variables injected by ECS/Docker or loaded locally from a
gitignored `.env` file (`override=False` ensures explicit OS/container env vars
always take precedence over `.env`).
"""

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULT_REGION = "us-east-1"
DEFAULT_MODEL_ID = "amazon.nova-micro-v1:0"
DEFAULT_JUDGE_MODEL_ID = "amazon.nova-lite-v1:0"
DEFAULT_NUM_RESULTS = 5
DEFAULT_APP_HOST = "127.0.0.1"
DEFAULT_APP_PORT = 7860


def _get_positive_int_env(
    name: str,
    default: int,
    environ: Mapping[str, str],
) -> int:
    """Read a positive integer from `environ`, falling back to `default`."""
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


@dataclass(frozen=True)
class AppSettings:
    """Immutable runtime settings shared across the RAG service, UI, and tests."""

    aws_region: str = DEFAULT_REGION
    aws_profile: str = ""
    kb_id: str = ""
    model_id: str = DEFAULT_MODEL_ID
    judge_model_id: str = DEFAULT_JUDGE_MODEL_ID
    num_results: int = DEFAULT_NUM_RESULTS
    user_id: str = ""
    app_host: str = DEFAULT_APP_HOST
    app_port: int = DEFAULT_APP_PORT


def load_settings(
    env_path: Path | None = None,
    *,
    load_dotenv_file: bool = True,
    environ: Mapping[str, str] | None = None,
) -> AppSettings:
    """Load runtime configuration from `.env` (if present) and environment variables.

    Precedence:
      1. Explicitly passed `environ` mapping (used in unit tests) or `os.environ`
      2. Project `.env` file (loaded with `override=False`)
      3. Safe module defaults
    """
    if load_dotenv_file and environ is None:
        candidate = env_path if env_path is not None else (PROJECT_DIR / ".env")
        if candidate.exists():
            load_dotenv(dotenv_path=candidate, override=False)

    env: Mapping[str, str] = os.environ if environ is None else environ

    aws_region = env.get("AWS_REGION", "").strip() or DEFAULT_REGION
    aws_profile = env.get("AWS_PROFILE", "").strip()
    kb_id = env.get("BEDROCK_KB_ID", "").strip()
    model_id = (
        env.get("BEDROCK_MODEL_ARN", "").strip()
        or env.get("BEDROCK_MODEL_ID", "").strip()
        or DEFAULT_MODEL_ID
    )
    judge_model_id = (
        env.get("BEDROCK_JUDGE_MODEL_ID", "").strip() or DEFAULT_JUDGE_MODEL_ID
    )
    num_results = _get_positive_int_env("BEDROCK_NUM_RESULTS", DEFAULT_NUM_RESULTS, env)
    user_id = env.get("BEDROCK_USER_ID", "").strip()
    app_host = env.get("APP_HOST", "").strip() or DEFAULT_APP_HOST
    app_port = _get_positive_int_env("APP_PORT", DEFAULT_APP_PORT, env)

    return AppSettings(
        aws_region=aws_region,
        aws_profile=aws_profile,
        kb_id=kb_id,
        model_id=model_id,
        judge_model_id=judge_model_id,
        num_results=num_results,
        user_id=user_id,
        app_host=app_host,
        app_port=app_port,
    )
