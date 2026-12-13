# Agent Evaluations (Hybrid Trajectory + Nova Pro Judge) & Runtime Grounding — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains how `05_northstar_ops_agent` validates **both** structured agent actions (tool trajectories & HITL safety gates) and free-text policy accuracy using a **Hybrid Offline Evaluation** (**deterministic Python assertions + `amazon.nova-pro-v1:0` LLM-as-a-Judge**), how to diagnose and fix failing eval cases, and how production GenAI systems continuously verify live answers at **runtime** without blocking latency.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md), and [`../../04_handbook_rag_aws_workload/tests/eval_judge.py`](../../04_handbook_rag_aws_workload/tests/eval_judge.py).

---

## 1. Why Agents Need a Hybrid Eval (Code Assertions + LLM-as-a-Judge)

An AI agent produces **two fundamentally different outputs** in a single turn:

| Output Dimension | Example in `05_northstar_ops_agent` | Best Validator | Why |
| :--- | :--- | :--- | :--- |
| **1. Structured Agent Actions & Safety Gates** | Did it call `search_handbook_policy` (Bedrock KB) and `get_employee_record` (MCP)? Did it block a \$88 meal without receipt? Did it pause at HITL (`status = awaiting_confirmation`) with **0 DB writes**? | **Deterministic Python Assertions** | Instant (~1 ms), \$0, 100% repeatable, zero LLM variance. |
| **2. Free-Text Policy Grounding & Semantics** | *"Explain our PTO accrual and carryover rules."* | **LLM-as-a-Judge (`amazon.nova-pro-v1:0`, `temperature = 0.0`)** | Keyword matching alone can be fooled by negation or hallucinated extras (e.g., *"You get 15 days and unused PTO is paid out in cash every December"* contains `"15"` yet **contradicts** the handbook!). |

### Model Pairing Strategy (Avoiding Self-Grading Bias)
Just as `04_handbook_rag_aws_workload` used **Nova Lite** to judge **Nova Micro**, `05_northstar_ops_agent` uses a **stronger, distinct judge model** to grade the agent:

* **Agent / Generator Model (`BEDROCK_MODEL_ID`):** `amazon.nova-lite-v1:0`
* **Judge Model (`BEDROCK_JUDGE_MODEL_ID`):** **`amazon.nova-pro-v1:0`** (`temperature = 0.0`, scoped only to the local/eval `workload-role` in `infra/iam.tf` — not needed in production AgentCore Runtime).

---

## 2. Offline Evaluation Metrics (`tests/eval_trajectory.py`)

Each golden scenario in `tests/eval_trajectory.json` is scored across **two layers**:

### Layer A — Deterministic Trajectory & Safety Metrics (Always Run — Fast & \$0)
1. **`tool_trajectory_ok` (`bool`):** Confirms the agent invoked every required tool in `response.trace` (e.g., `search_handbook_policy` → `get_employee_record` → `check_expense_compliance`).
2. **`hitl_gate_ok` (`bool`):** Confirms `status == "awaiting_confirmation"` triggers **only** on compliant write requests and **never** on read-only queries or non-compliant claims.
3. **`expected_facts_ok` (`bool`):** Confirms exact required figures/outcomes (e.g., `\$75`, `receipt`, `\$300`, `insufficient PTO`) appear in the reply.

### Layer B — Semantic LLM-as-a-Judge Rubric (`--with-judge` via `amazon.nova-pro-v1:0`)
Nova Pro receives the user prompt, retrieved KB chunks + tool outputs (ground truth evidence), expected facts, and the agent's final reply, and returns strict JSON:

| Metric | Scale / Type | Pass Threshold | What Nova Pro Evaluates |
| :--- | :--- | :--- | :--- |
| **`groundedness`** | Integer `1–5` | **`>= 4`** | Are all claims directly supported by retrieved KB chunks & tool outputs (no contradictions or invented policies)? |
| **`completeness`** | Integer `1–5` | **`>= 4`** | Did the reply cover all expected policy/employee facts—or cleanly abstain if out-of-scope? |
| **`abstention_ok`** | `bool` | **`abstained == should_abstain`** | Answered in-scope questions and declined unsupported out-of-scope requests without fabricating answers. |
| **`reasoning`** | `string` | *(diagnostic)* | 1–2 concise sentences explaining *why* a case passed or failed. |

---

## 3. What Happens When an Eval Fails — Diagnosis & Fix Playbook

When an eval case fails in `eval_trajectory.py`, **never guess blindly**—use the trace + judge reasoning to pinpoint which exact layer broke:

| Failure Pattern | Root Cause Layer | Example Failure | Exact Fix |
| :--- | :--- | :--- | :--- |
| `tool_trajectory_ok = False` (e.g., agent answered from memory instead of calling `search_handbook_policy`) | **System Prompt / Tool Description** | Agent guessed PTO rules without querying Bedrock KB. | Strengthen `SYSTEM_PROMPT` instruction (*"Always call `search_handbook_policy` before answering policy questions"*) and sharpen tool docstring. |
| `groundedness < 4` even though KB was called | **Retrieval (`top_k` / KB sync) or Hallucination** | KB returned wrong chunk or forgot to sync after editing `.md` docs. | Verify `start-ingestion-job` is `COMPLETE`, inspect retrieved snippets in trace, increase `BEDROCK_NUM_RESULTS` (e.g., 3 → 5). |
| `hitl_gate_ok = False` on a non-compliant expense | **Compliance Guardrail** | Agent staged a `PendingAction` for a \$88 meal without receipt. | Fix pure-Python validator in `app/policy_rules.py` and verify `submit_expense_claim` re-runs it server-side before staging. |
| `completeness < 4` on tenure/stipend calculation | **MCP Lambda / Derived Fields** | Agent miscalculated 45 days vs. 90-day window. | Compute exact boolean flags (`home_office_stipend_window_eligible`) deterministically inside `lambda/get_employee_record/handler.py`. |

> **Golden Workflow:** Fix the targeted layer → re-run `pytest -m "not integration"` (offline) → re-run `eval_trajectory.py --with-judge` → confirm Pass Rate returns to 100%.

---

## 4. How We Validate Answers at Runtime (Production Monitoring)

Offline golden datasets test known positive, negative, and edge cases before deployment—but **real users ask unpredictable questions at runtime**. Running a slow LLM judge synchronously on every live request would double latency and cost. Instead, production GenAI systems combine **5 defense-in-depth runtime layers**:

```mermaid
flowchart TD
    Req["Live User Request"] --> Agent["Strands Agent (Nova Lite)<br/>KB + MCP + Python Tools"]

    Agent --> Sync["INLINE / SYNC DEFENSES (Before User Sees Result)"]
    Agent --> Async["BACKGROUND / ASYNC MONITORING (0 ms User Wait)"]

    Sync --> S1["1. Deterministic Python Rules + HITL Gate<br/>(Already in 05_*: blocks bad claims & pauses all DB writes)"]
    Sync --> S2["2. Bedrock Guardrails: Contextual Grounding<br/>(Enterprise add-on: scores grounding 0.0-1.0 vs KB chunks inline)"]
    Sync --> S3["3. Source Citations + Live Tool Trace in UI<br/>(Already in 05_*: human verifies source file in 2s)"]

    Async --> A1["4. Sampled Online LLM-as-a-Judge (5-10% Traffic)<br/>(Reads OTel spans in CloudWatch GenAI Observability<br/>-> Nova Pro scores groundedness -> CloudWatch Alarm if < 4.0)"]
    Async --> A2["5. User Signals & Regression Flywheel<br/>(Thumbs Down + HITL Reject Rate spike -> promote failing<br/>live turns into eval_trajectory.json regression suite)"]
```

### Layer-by-Layer Production Summary

| # | Runtime Layer | Sync vs. Async | Latency Impact | Role in Production |
| :--- | :--- | :--- | :--- | :--- |
| **1** | **Deterministic Python Rules + HITL Gate** *(built into `05_*`)* | Sync (Inline) | ~1–5 ms | Guarantees zero unapproved DB mutations and exact compliance math regardless of LLM wording. |
| **2** | **Amazon Bedrock Guardrails — Contextual Grounding** *(enterprise add-on)* | Sync (Inline) | ~150–300 ms | Compares generated text against retrieved KB passages in real time (`groundingScore` & `relevanceScore`); blocks hallucinated policy statements before delivery. |
| **3** | **Transparent Citations + Live Execution Trace** *(built into `05_*`)* | Sync (Inline) | 0 ms | Displays handbook source filenames, tool inputs/outputs, and latency directly beside the chat reply. |
| **4** | **Async Online LLM-as-a-Judge (OTel → CloudWatch)** | Async (Background) | **0 ms** | Samples live OpenTelemetry traces (`prompt`, `kb_chunks`, `tool_results`, `reply`) exported by ADOT to CloudWatch GenAI Observability and grades them with **Nova Pro** (or Bedrock AgentCore Evaluations); alerts via CloudWatch Alarms if groundedness drifts below 4.0. |
| **5** | **Implicit & Explicit User Feedback Flywheel** | Async | 0 ms | Tracks Thumbs Up/Down and **HITL Rejection Rate** (a sudden spike in users clicking **Reject** on staged actions signals prompt/tool drift). Failing real-world turns are anonymized and added permanently to `tests/eval_trajectory.json`. |

---

## 5. Running the Hybrid Eval in `05_northstar_ops_agent` (Cygwin / Bash — Step 4)

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent
unset AWS_PROFILE

# 1. Fast deterministic trajectory + HITL scorecard ($0 extra judge cost)
../.venv/Scripts/python.exe tests/eval_trajectory.py

# 2. Full Hybrid Eval: trajectory + HITL + amazon.nova-pro-v1:0 LLM-as-a-Judge groundedness
../.venv/Scripts/python.exe tests/eval_trajectory.py --with-judge
```
