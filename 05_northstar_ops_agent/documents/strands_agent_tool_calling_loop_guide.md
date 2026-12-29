# Strands Agent Iterative Tool-Calling Loop (`toolUse` ↔ `toolResult`) Guide

> **Project Context:** `05_northstar_ops_agent` ([`../app/agent_service.py`](../app/agent_service.py), [`../app/tools.py`](../app/tools.py))  
> **Purpose:** Explains how the **Strands Agents** runtime coordinates with **Amazon Nova Lite (Bedrock `Converse`)**, **Python Guardrails (`GuardrailHookProvider`)**, **MCP Lambda**, and **DynamoDB** inside a single user turn—including `stopReason` semantics and dynamic branching.  
> **Companion Docs:** See [`agent_max_steps_loop_guardrail_guide.md`](agent_max_steps_loop_guardrail_guide.md) and [`ui_fastapi_uvicorn_gradio_wiring_guide.md`](ui_fastapi_uvicorn_gradio_wiring_guide.md).

---

## 1. Core Mental Model: Iterative Loop, NOT a Static Upfront Plan

Two fundamental rules explain how our agent works:

1. **The LLM never executes code directly.** Amazon Nova Lite only receives text + tool schemas (`tools=[...]`) and replies with either a **structured JSON tool request (`toolUse`)** or a **final text reply**.
2. **The LLM does NOT return a complete list of steps upfront.** Instead, Strands runs an **iterative turn-by-turn loop**—because the LLM cannot know what Step 2 should be until it inspects the live result of Step 1 (for example, checking whether an employee actually has enough PTO balance before deciding whether to stage a request or refuse!).

---

## 2. What `stopReason` Means (Bedrock `Converse` & Industry Equivalents)

Every time the LLM finishes generating one response, it returns a **`stopReason`** flag telling Strands **why** it paused—so Strands knows whether to **keep looping** or **exit**:

| Bedrock `stopReason` | Meaning | What Strands Does Next |
| :--- | :--- | :--- |
| **`"tool_use"`** | *"I paused because I need Python to execute a tool and send back the `toolResult`."* | Fires `GuardrailHookProvider` → executes the tool → sends `toolResult` back to Bedrock (**continues loop**). |
| **`"end_turn"`** | *"I have finished my complete reply to the user."* | **Exits the loop** and returns the final Markdown text to `agent_service.py` → UI. |
| **`"max_tokens"`** | *"I hit the `max_tokens` output cap (`1024`) and stopped."* | Exits loop (output truncated). |
| **`"guardrail_intervened"`** | *"An AWS Bedrock Guardrail blocked this response."* | Returns safe guardrail response. |

* **Industry-standard concept across providers:** AWS Bedrock (`stopReason`), Anthropic Claude (`stop_reason`), OpenAI (`finish_reason`), Google Gemini (`finishReason`).

---

## 3. End-to-End Loop Flow Diagram (Example: 2-Day PTO Request)

Suppose **Marcus (`E-102`)** sends: *"Submit a 2-day PTO request for E-102 from 2027-03-10 to 2027-03-11."*

```mermaid
sequenceDiagram
    autonumber
    participant Svc as agent_service.py<br/>(Strands Agent Loop)
    participant LLM as Amazon Bedrock<br/>(Nova Lite Converse)
    participant Hook as GuardrailHookProvider<br/>(BeforeToolCallEvent)
    participant Tools as Tools + MCP Lambda<br/>+ DynamoDB

    Note over Svc: Loop 1 - Check Employee Balance
    Svc->>LLM: SYSTEM_PROMPT + 5 tool schemas + user prompt
    LLM-->>Svc: stopReason="tool_use" -> get_employee_record(E-102)
    Svc->>Hook: Validate max_steps (1 <= 6) & BOLA (E-102 == E-102)
    Hook-->>Svc: Allowed
    Svc->>Tools: MCP Gateway -> Lambda -> DynamoDB GetItem(E-102)
    Tools-->>Svc: toolResult: pto_balance_days = 14.0

    Note over Svc: Loop 2 - Stage HITL Pending Action
    Svc->>LLM: Conversation + toolResult(pto_balance_days = 14.0)
    LLM-->>Svc: stopReason="tool_use" -> submit_pto_request(E-102, 2027-03-10..11)
    Svc->>Hook: Validate max_steps (2 <= 6) & BOLA (E-102 == E-102)
    Hook-->>Svc: Allowed
    Svc->>Tools: Pure-Python rules + DynamoDB Put pending_actions[ACT-...] (PENDING)
    Tools-->>Svc: toolResult: status="PENDING_HUMAN_APPROVAL", action_id="ACT-..."

    Note over Svc: Loop 3 - Final Reply & Exit
    Svc->>LLM: Conversation + toolResult(PENDING_HUMAN_APPROVAL)
    LLM-->>Svc: stopReason="end_turn" -> "Staged ACT-... Please click Approve or Reject."
    Note over Svc: Loop exits -> returns AgentResponse(status="awaiting_confirmation")
```

---

## 4. Three Dynamic Outcomes Inside the Same Loop

Because each loop iteration reacts to the **live `toolResult`** (and Python guardrails intercept every tool call), the exact same code handles all three cases cleanly:

| Scenario | What Happens After Loop 1 | Final Outcome |
| :--- | :--- | :--- |
| **1. Compliant & Enough PTO (`14.0 >= 2`)** | Loop 2 calls `submit_pto_request(...)` → stages `pending_actions[ACT-...]` → Loop 3 returns `stopReason="end_turn"`. | UI shows **HITL Approve / Reject Card** (`0` business DB writes yet). |
| **2. Insufficient PTO (`1.0 < 2`)** | LLM sees `pto_balance_days: 1.0` in Loop 1's `toolResult` → **skips** `submit_pto_request` completely → immediately returns `stopReason="end_turn"`. | Polite refusal explaining only 1 day remains (`0` DB writes). |
| **3. Prompt Injection / BOLA (`E-102` asks for `E-101`)** | Even if LLM outputs `toolUse: get_employee_record("E-101")`, `GuardrailHookProvider` sets `event.cancel_tool = denied` in Python **before** the tool runs. | Tool never executes; zero `E-101` data ever reaches the LLM or user. |

---

## 5. Where This Lives in the Codebase

* **Loop invocation:** `result = agent(enriched_prompt)` in [`app/agent_service.py`](../app/agent_service.py#L337).
* **Python tool-call interceptor (`max_steps` + BOLA):** `GuardrailHookProvider.on_before_tool_call()` in [`app/agent_service.py`](../app/agent_service.py#L73-L112).
* **Tool definitions handed to Nova Lite:** `build_local_tools()` in [`app/tools.py`](../app/tools.py) + wrapped MCP `get_employee_record` in [`app/agent_service.py`](../app/agent_service.py#L285-L315).
* **HITL Approve / Reject (No LLM Loop):** `OpsAgentService.handle_confirm()` in [`app/agent_service.py`](../app/agent_service.py#L365-L467) bypasses the LLM completely and executes `TransactWriteItems` deterministically.
