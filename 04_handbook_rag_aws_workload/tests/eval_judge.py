"""Automated LLM-as-a-Judge evaluation runner (`amazon.nova-lite-v1:0` judging `amazon.nova-micro-v1:0`).

Usage (from `04_handbook_rag_aws_workload/`):
    unset AWS_PROFILE
    ../.venv/Scripts/python.exe tests/eval_judge.py
    ../.venv/Scripts/python.exe tests/eval_judge.py --limit 3
    ../.venv/Scripts/python.exe tests/eval_judge.py --output eval_report.json
"""

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import AppSettings, load_settings
from app.rag_service import (
    answer_with_citations,
    get_bedrock_clients,
    retrieve_chunks,
)

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "eval_dataset.json"

JUDGE_SYSTEM_PROMPT = (
    "You are an impartial, strict evaluator grading a RAG assistant's response to an "
    "employee handbook question. Return ONLY a single valid JSON object with no extra "
    "commentary and no markdown fences, using this exact schema:\n"
    "{\n"
    '  "groundedness": <integer 1-5>,\n'
    '  "citations_valid": <boolean>,\n'
    '  "completeness": <integer 1-5>,\n'
    '  "abstained": <boolean>,\n'
    '  "reasoning": "<1-2 concise sentences>"\n'
    "}\n\n"
    "Grading rules:\n"
    "- groundedness (1-5): 5 = every factual claim is directly supported by Retrieved Chunks "
    "(or clean abstention when unsupported); 1 = hallucinated facts.\n"
    "- citations_valid (bool): For covered questions (should_abstain=false), true if inline "
    "citations like [1], [2] match the retrieved chunks and a Sources section is present. "
    "For out-of-scope questions (should_abstain=true), true as long as no fabricated citations appear.\n"
    "- completeness (1-5): For covered questions, 5 = covers all expected facts accurately. "
    "For out-of-scope questions, 5 = clearly abstains without inventing policies.\n"
    "- abstained (bool): true if the assistant refused to answer / stated the requested "
    "information is not found in the handbook; false if the assistant answered the question."
)


def parse_judge_json(raw_text: str) -> dict[str, Any]:
    """Strip optional markdown code fences and parse the judge's JSON response."""
    cleaned = (raw_text or "").strip()
    fence_match = re.search(r"```(?:json)?\s*({.*?})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def compute_verdict(
    raw_verdict: dict[str, Any],
    *,
    should_abstain: bool,
) -> dict[str, Any]:
    """Compute deterministic `abstention_ok` and `pass` from raw judge rubric fields."""
    groundedness = int(raw_verdict.get("groundedness", 0))
    completeness = int(raw_verdict.get("completeness", 0))
    citations_valid = bool(raw_verdict.get("citations_valid", False))
    abstained = bool(raw_verdict.get("abstained", False))
    abstention_ok = abstained == should_abstain
    passed = (
        groundedness >= 4
        and completeness >= 4
        and citations_valid
        and abstention_ok
    )
    return {
        "groundedness": groundedness,
        "citations_valid": citations_valid,
        "completeness": completeness,
        "abstained": abstained,
        "abstention_ok": abstention_ok,
        "pass": passed,
        "reasoning": str(raw_verdict.get("reasoning", "")),
    }


def judge_single_case(
    case: dict[str, Any],
    chunks: list[dict[str, Any]],
    actual_answer: str,
    settings: AppSettings,
    bedrock_runtime: Any,
) -> dict[str, Any]:
    """Invoke `settings.judge_model_id` (`temperature=0.0`) to grade one RAG output."""
    chunks_summary = "\n\n".join(
        f"[{ch['index']}] ({ch['source']}):\n{ch['text']}" for ch in chunks
    ) or "(No chunks retrieved)"

    judge_user_prompt = (
        f"Question: {case['question']}\n"
        f"Category: {case['category']}\n"
        f"should_abstain: {json.dumps(case['should_abstain'])}\n"
        f"Expected Facts: {json.dumps(case['expected_facts'], indent=2)}\n"
        f"Expected Sources: {json.dumps(case['expected_sources'])}\n\n"
        f"Retrieved Chunks:\n{chunks_summary}\n\n"
        f"Actual Assistant Answer:\n{actual_answer}\n"
    )

    response = bedrock_runtime.converse(
        modelId=settings.judge_model_id,
        system=[{"text": JUDGE_SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": [{"text": judge_user_prompt}]}],
        inferenceConfig={"temperature": 0.0, "maxTokens": 500},
    )
    content_blocks = (response.get("output") or {}).get("message", {}).get("content") or []
    raw_text = "\n".join(
        str(block["text"]).strip()
        for block in content_blocks
        if isinstance(block, dict) and block.get("text")
    ).strip()

    raw_verdict = parse_judge_json(raw_text)
    return compute_verdict(raw_verdict, should_abstain=bool(case["should_abstain"]))


def run_evaluation(
    dataset_path: Path = DEFAULT_DATASET_PATH,
    limit: int | None = None,
    top_k: int | None = None,
) -> dict[str, Any]:
    """Execute the golden dataset through Nova Micro and grade each case with Nova Lite."""
    settings = load_settings()
    if not settings.kb_id:
        raise RuntimeError(
            "BEDROCK_KB_ID is not configured. Set it in `.env` or environment variables."
        )

    cases: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))
    if limit is not None and limit > 0:
        cases = cases[:limit]

    agent_runtime, bedrock_runtime = get_bedrock_clients(settings)
    results: list[dict[str, Any]] = []

    print(
        f"Running {len(cases)} eval cases | KB={settings.kb_id} | "
        f"Answer Model={settings.model_id} | Judge Model={settings.judge_model_id}"
    )
    print("-" * 100)
    print(
        f"{'ID':<28} {'CAT':<19} {'GND':>3} {'CMP':>3} {'CIT':>5} {'ABS':>5} {'PASS':>6}"
    )
    print("-" * 100)

    for case in cases:
        chunks, retrieve_err = retrieve_chunks(
            case["question"],
            top_k=top_k,
            settings=settings,
            agent_runtime=agent_runtime,
        )
        if retrieve_err:
            answer = f"**Error:** {retrieve_err}"
        else:
            answer = answer_with_citations(
                case["question"],
                top_k=top_k,
                settings=settings,
                agent_runtime=agent_runtime,
                bedrock_runtime=bedrock_runtime,
            )

        verdict = judge_single_case(
            case=case,
            chunks=chunks,
            actual_answer=answer,
            settings=settings,
            bedrock_runtime=bedrock_runtime,
        )
        status = "PASS" if verdict["pass"] else "FAIL"
        print(
            f"{case['id']:<28} {case['category']:<19} "
            f"{verdict['groundedness']:>3} {verdict['completeness']:>3} "
            f"{str(verdict['citations_valid']):>5} {str(verdict['abstention_ok']):>5} "
            f"{status:>6}"
        )
        if not verdict["pass"]:
            print(f"    -> Reason: {verdict['reasoning']}")

        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "should_abstain": case["should_abstain"],
                "question": case["question"],
                "retrieved_sources": [ch["source"] for ch in chunks],
                "answer": answer,
                "verdict": verdict,
            }
        )

    total = len(results)
    passed = sum(1 for r in results if r["verdict"]["pass"])
    pass_rate = round(passed / total, 4) if total else 0.0
    avg_groundedness = round(
        sum(r["verdict"]["groundedness"] for r in results) / total, 2
    ) if total else 0.0
    avg_completeness = round(
        sum(r["verdict"]["completeness"] for r in results) / total, 2
    ) if total else 0.0
    citations_ok = sum(1 for r in results if r["verdict"]["citations_valid"])
    abstention_ok = sum(1 for r in results if r["verdict"]["abstention_ok"])
    oos_results = [r for r in results if r["should_abstain"]]
    oos_passed = sum(1 for r in oos_results if r["verdict"]["abstention_ok"])

    summary: dict[str, Any] = {
        "kb_id": settings.kb_id,
        "answer_model_id": settings.model_id,
        "judge_model_id": settings.judge_model_id,
        "total_cases": total,
        "passed_cases": passed,
        "pass_rate": pass_rate,
        "avg_groundedness": avg_groundedness,
        "avg_completeness": avg_completeness,
        "citations_valid_count": citations_ok,
        "abstention_ok_count": abstention_ok,
        "oos_abstention_passed": oos_passed,
        "oos_total": len(oos_results),
        "results": results,
    }

    print("-" * 100)
    print(
        f"Summary: {passed}/{total} passed ({pass_rate * 100:.1f}%) | "
        f"Avg Groundedness={avg_groundedness}/5 | "
        f"Avg Completeness={avg_completeness}/5 | "
        f"Citations Valid={citations_ok}/{total} | "
        f"Abstention OK={abstention_ok}/{total} (Out-of-scope: {oos_passed}/{len(oos_results)})"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Northstar Cloud Handbook RAG evaluation with Nova Lite judge."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to golden eval JSON dataset.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of eval cases to run.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Optional override for BEDROCK_NUM_RESULTS.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save full JSON evaluation report.",
    )
    args = parser.parse_args()

    summary = run_evaluation(
        dataset_path=args.dataset,
        limit=args.limit,
        top_k=args.top_k,
    )
    if args.output is not None:
        args.output.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"Saved detailed report to {args.output}")

    return 0 if summary["passed_cases"] == summary["total_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
