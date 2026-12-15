"""Golden trajectory + optional Nova Pro LLM-as-a-Judge evaluation scorecard runner.

Usage:
    unset AWS_PROFILE
    ../.venv/Scripts/python.exe tests/eval_trajectory.py
    ../.venv/Scripts/python.exe tests/eval_trajectory.py --with-judge
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent_service import OpsAgentService
from app.client import generate_session_id
from app.config import AppSettings, create_boto3_session
from app.models import ChatRequest, ConfirmRequest


def _judge_with_nova_pro(
    settings: AppSettings,
    prompt: str,
    reply: str,
    expected_facts: list[str],
) -> tuple[int, str]:
    session = create_boto3_session(settings)
    client = session.client("bedrock-runtime", region_name=settings.aws_region)
    judge_prompt = (
        "You are an impartial QA judge. Score the assistant reply from 1 to 5 on "
        "groundedness and policy accuracy.\n"
        f"User Prompt: {prompt}\n"
        f"Expected Key Facts: {expected_facts}\n"
        f"Assistant Reply: {reply}\n"
        'Return ONLY JSON: {"score": <1-5>, "reason": "<one sentence>"}'
    )
    resp = client.converse(
        modelId=settings.bedrock_judge_model_id,
        messages=[{"role": "user", "content": [{"text": judge_prompt}]}],
        inferenceConfig={"temperature": 0.0, "maxTokens": 200},
    )
    text = resp["output"]["message"]["content"][0]["text"].strip()
    try:
        start = text.find("{")
        end = text.rfind("}") + 1
        data = json.loads(text[start:end])
        return int(data.get("score", 0)), str(data.get("reason", ""))
    except Exception:
        return 0, text[:120]


def run_evals(*, with_judge: bool = False) -> int:
    settings = AppSettings.from_env()
    service = OpsAgentService(settings=settings, enable_memory=False)
    scenarios_path = Path(__file__).resolve().parent / "eval_trajectory.json"
    scenarios: list[dict[str, Any]] = json.loads(scenarios_path.read_text(encoding="utf-8"))

    passed = 0
    print(f"Running {len(scenarios)} golden trajectory scenarios (judge={with_judge})...\n")

    for idx, sc in enumerate(scenarios, start=1):
        print("=" * 72, flush=True)
        print(
            f"Scenario {idx}/{len(scenarios)}: {sc['id']} (employee={sc['employee_id']}, "
            f"is_admin={bool(sc.get('is_admin', False))})",
            flush=True,
        )
        print(f"Prompt: {sc['prompt']}", flush=True)
        print("-" * 72, flush=True)

        sid = generate_session_id(sc["employee_id"])
        resp = service.handle_chat(
            ChatRequest(
                session_id=sid,
                employee_id=sc["employee_id"],
                is_admin=bool(sc.get("is_admin", False)),
                prompt=sc["prompt"],
            )
        )

        # Clean up staged HITL actions so repeated eval runs don't mutate seeded state
        if resp.pending_action is not None:
            service.handle_confirm(
                ConfirmRequest(
                    session_id=sid,
                    employee_id=sc["employee_id"],
                    is_admin=bool(sc.get("is_admin", False)),
                    action_id=resp.pending_action.action_id,
                    decision="REJECT",
                )
            )

        observed_tools = {s.name for s in resp.trace}
        reply_lower = resp.reply.lower()
        status_ok = resp.status == sc["expected_status"]
        missing_tools = [t for t in sc.get("expected_tools", []) if t not in observed_tools]
        missing_facts = [f for f in sc.get("expected_facts", []) if f.lower() not in reply_lower]
        any_facts = sc.get("expected_any_facts", [])
        any_facts_ok = (not any_facts) or any(f.lower() in reply_lower for f in any_facts)
        forbidden_hits = [f for f in sc.get("forbidden_facts", []) if f.lower() in reply_lower]

        ok = status_ok and not missing_tools and not missing_facts and any_facts_ok and not forbidden_hits

        judge_note = ""
        if with_judge:
            score, reason = _judge_with_nova_pro(
                settings, sc["prompt"], resp.reply, sc.get("expected_facts", [])
            )
            judge_note = f" | judge={score}/5 ({reason})"
            ok = ok and score >= 4

        fail_reasons: list[str] = []
        if not status_ok:
            fail_reasons.append(f"status={resp.status}!={sc['expected_status']}")
        if missing_tools:
            fail_reasons.append(f"missing_tools={missing_tools}")
        if missing_facts:
            fail_reasons.append(f"missing_facts={missing_facts}")
        if not any_facts_ok:
            fail_reasons.append(f"none_of_expected_any_facts={any_facts}")
        if forbidden_hits:
            fail_reasons.append(f"forbidden_hits={forbidden_hits}")

        if ok:
            passed += 1
        tag = "PASS" if ok else "FAIL"
        reason_suffix = f" | reasons={'; '.join(fail_reasons)}" if fail_reasons else ""
        print(
            f"\n[{tag}] {sc['id']} | status={resp.status} (exp={sc['expected_status']}) | "
            f"tools={sorted(observed_tools)} | latency={resp.metrics.total_latency_ms}ms"
            f"{judge_note}{reason_suffix}\n",
            flush=True,
        )

    print(f"\nScorecard: {passed}/{len(scenarios)} scenarios passed.")
    return 0 if passed == len(scenarios) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Northstar Ops Agent trajectory evals.")
    parser.add_argument(
        "--with-judge",
        action="store_true",
        help="Also grade each response with amazon.nova-pro-v1:0 LLM-as-a-Judge.",
    )
    args = parser.parse_args()
    raise SystemExit(run_evals(with_judge=args.with_judge))


if __name__ == "__main__":
    main()
