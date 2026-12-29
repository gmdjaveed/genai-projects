# Agent Loop Guardrail (`max_steps`) & Runaway Protection — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains how the **`max_steps` loop guardrail** prevents runaway LLM tool-calling loops and token burn, concrete real-world scenarios that trigger it, exact runtime behavior when tripped, and the 4-layer production strategy for preventing, handling, and debugging agent loops.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md), [`./strands_agent_tool_calling_loop_guide.md`](./strands_agent_tool_calling_loop_guide.md), and [`./agent_evals_and_runtime_grounding_guide.md`](./agent_evals_and_runtime_grounding_guide.md).

---

## 1. Why AI Agents Need a Hard `max_steps` Guardrail

Unlike a traditional fixed 2-step RAG pipeline (`retrieve` → `converse` in `04_handbook_rag_aws_workload`), an **agentic ReAct loop** lets the LLM decide at runtime whether to call another tool or finish:

```text
User Prompt -> LLM thinks -> toolUse -> Python/MCP/KB executes -> toolResult -> LLM thinks again -> ...
```

Under normal operation in `05_northstar_ops_agent`, a complete HR or expense workflow resolves in **2–4 tool calls** (`search_handbook_policy` → `get_employee_record` → `check_expense_compliance` → `submit_*`). Without a hard code-level upper bound, an edge case or tool error can trap the LLM in an infinite retry loop—burning Bedrock tokens, hitting API rate limits, and hanging the user's browser until ALB/Gateway timeout.

### Java / Enterprise Mental Model

| Agent Loop Concept | Plain-English Meaning | Java / Distributed Systems Equivalent |
| :--- | :--- | :--- |
| **`max_steps` (e.g., `6`)** | Hard cap on total tool executions allowed in a single user turn. | **Circuit Breaker / Max Retry Count / TTL Hop Limit** (prevents infinite recursion or retry storms). |
| **Duplicate-Call Guard** | Rejects calling the exact same tool with identical arguments twice in one turn. | **Idempotency / Cycle Detection Guard** inside a workflow engine. |
| **Terminal Tool Signal (`do_not_retry`)** | Explicit hint in tool JSON telling the LLM a rejection is final, not a transient error. | **HTTP `400 Bad Request` (non-retryable)** vs. **`503 Service Unavailable` (retryable)**. |
| **Graceful Fallback Response** | Structured JSON (`status = "max_steps_exceeded"`) + partial trace + user guidance. | **Resilience4j Fallback Method** returning a clean degraded response instead of HTTP 500. |

---

## 2. What Happens When `max_steps` Is Exceeded (Runtime Flow)

```mermaid
flowchart TD
    Start["User Prompt Arrives"] --> Loop["Strands ReAct Loop:<br/>LLM Requests Tool Call"]
    Loop --> Check{"Tool Call Count<br/><= MAX_AGENT_STEPS (6)?"}
    Check -->|Yes| Dup{"Exact Same Tool +<br/>Args Already Called?"}
    Dup -->|No| Exec["Execute Tool (KB / MCP / Python)<br/>+ Append TraceStep"]
    Exec --> Done{"LLM Ready with<br/>Final Answer?"}
    Done -->|No| Loop
    Done -->|Yes| OK["Return status = ok OR<br/>awaiting_confirmation + Trace"]

    Dup -->|Yes| StopHint["Return Deterministic Hint:<br/>Do not retry same call;<br/>answer with existing data"]
    StopHint --> Loop

    Check -->|No - Limit Exceeded| Abort["Circuit Breaker Trips:<br/>Raise MaxStepsExceededError<br/>(0 Further LLM/Tool Calls)"]
    Abort --> Safe["Verify Zero Business DB Writes<br/>(HITL Gate Uncommitted)"]
    Safe --> Fallback["Return Structured AgentResponse:<br/>status = max_steps_exceeded<br/>+ Graceful User Message<br/>+ Full Partial Trace (Steps 1..6)"]
    Fallback --> OTel["Export OTel Error Span to<br/>CloudWatch GenAI Observability"]
```

### Exact Behavior When the Guardrail Trips
1. **Immediate Loop Termination:** A Python hook (`BeforeToolCallEvent` / tool-step counter in `app/agent_service.py`) blocks the `(N+1)`th tool invocation and raises `MaxStepsExceededError`—**zero** additional Bedrock `Converse` or MCP Gateway calls occur.
2. **Zero Side Effects in DynamoDB:** All write operations sit behind the HITL `PendingAction` checkpoint and atomic `TransactWriteItems`, so aborting mid-loop leaves `employees`, `pto_requests`, and `expense_claims` untouched.
3. **Structured JSON Response (Never a Raw 500):**
   ```json
   {
     "status": "max_steps_exceeded",
     "reply": "I reached my safety step limit (6 tool calls) before fully resolving your request. Based on what I checked so far, please narrow your request to a single employee or action, or contact HR Ops for policy exceptions.",
     "pending_action": null,
     "trace": [
       {"step": 1, "type": "kb_tool", "name": "search_handbook_policy", "latency_ms": 210, "status": "ok"},
       {"step": 6, "type": "guardrail", "name": "max_steps_circuit_breaker", "latency_ms": 0, "status": "limit_exceeded"}
     ],
     "metrics": {"model_id": "amazon.nova-lite-v1:0", "total_latency_ms": 3420, "steps": 6}
   }
   ```
4. **Live Visibility & Alerting:** The Gradio **Live Agent Execution Trace** shows every step up to the cutoff, and OpenTelemetry marks the span as `ERROR` (`agent.max_steps_exceeded=true`) in CloudWatch GenAI Observability / X-Ray.

---

## 3. Three Realistic Scenarios That Trigger a Loop

| # | Scenario in `05_northstar_ops_agent` | Why the Agent Loops |
| :--- | :--- | :--- |
| **1. Uncovered Policy ("Search Rabbit Hole")** | *"Can I expense a \$400 standing desk converter as a part-time intern in Germany?"* | The Northstar Cloud handbook does not cover interns or Germany. Instead of abstaining, the LLM repeatedly rewrites `search_handbook_policy(...)` queries (`"intern desk"`, `"contractor equipment"`, `"Germany remote"`) hoping for a match. |
| **2. Policy Rejection Misread as Tool Failure** | *"Submit my \$88 travel dinner without a receipt"* or *"Check PTO for Maya"* (name instead of `E-101`). | `check_expense_compliance` returns `compliant: false` (or MCP Lambda returns `found: false`). A model can misinterpret the negative response as an error and retry with tweaked arguments (`category="other"`, `category="team_lunch"`, `employee_id="MAYA"`). |
| **3. Overloaded Multi-Entity Request** | *"Compare PTO for E-101, E-102, E-103, and E-104, validate 3 expenses for each, and stage claims for every eligible one."* | Even with every tool succeeding on the first try, fulfilling 12+ sequential lookups exceeds the single-turn step ceiling. |

---

## 4. Four-Layer Production Defense Strategy

| Layer | Where It Lives | How It Solves the Problem |
| :--- | :--- | :--- |
| **1. Prevent Loops via Terminal Signals** | `app/policy_rules.py`, `app/tools.py`, `lambda/get_employee_record/handler.py` | Return explicit non-retryable hints in tool outputs (e.g., `"do_not_retry": true, "reason": "Policy violation: receipt required for >= $25. Explain directly to user."`) and instruct the agent in `SYSTEM_PROMPT` to abstain after at most 2 KB searches with no match. |
| **2. Duplicate-Call Guard** | `app/agent_service.py` | Track `(tool_name, normalized_args)` per turn. If the LLM requests the exact same call twice, short-circuit without calling AWS and tell the LLM to respond using the previous result. |
| **3. Hard Code-Level `MAX_AGENT_STEPS`** | `app/config.py` + `app/agent_service.py` | Enforce `MAX_AGENT_STEPS` (default `6`, configurable via `.env` / Terraform) in Python via a Strands hook—**never** rely on prompt wording alone to stop loops. |
| **4. Graceful UX + Regression Flywheel** | `app/ui.py` + CloudWatch OTel + `tests/test_agent_unit.py` | Surface a friendly fallback + partial trace in Gradio, alert on `agent.max_steps_exceeded` spikes in CloudWatch, fix the underlying prompt/tool docstring, and lock in a unit test (`pytest -m "not integration"`) proving a looping mock model trips cleanly at `max_steps` with **0 DB writes**. |
