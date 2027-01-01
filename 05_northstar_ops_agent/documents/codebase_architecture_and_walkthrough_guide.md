# Codebase Architecture & Layer-by-Layer Walkthrough Guide

> **Project Context:** `05_northstar_ops_agent` (`Northstar Cloud HR & Expense Operations Agent`)  
> **Purpose:** Complete onboarding & code-reading guide for engineers (including Java/J2EE developers brushing up on Python) explaining how all **11 Python modules in `app/`** fit together, what runs locally in PyCharm vs. remotely in AWS, how exceptions bubble safely, and how mocked offline tests differ from live AWS runs.  
> **Companion Deep-Dives:** See Section 7 for links to focused guides on UI/FastAPI wiring, Strands tool-calling loops, End-to-End Traceability, IAM, MCP, and Memory.

---

## 1. Big-Picture Module Map (2 Processes, 11 Files, 4 Layers)

Even though all 11 Python files live together in `app/`, they run as **two separate processes** (Container 2 = Web UI, Container 1 = Operations Agent) sharing a small common foundation:

```mermaid
flowchart LR
    subgraph UI_Proc["Container 2: Web UI Process (:7860)"]
        UI["ui.py (469 lines)\nGradio screens, Login, FastAPI Server-Timing"] --> CL["client.py (155 lines)\nLocal HTTP or AWS AgentCore SDK"]
    end

    CL -->|"JSON Contract\n(Local HTTP :8080\nOR AWS invoke_agent_runtime)"| SRV

    subgraph Agent_Proc["Container 1: Agent Process (:8080)"]
        SRV["agent_server.py (55 lines)\nTiny BedrockAgentCoreApp entrypoint"] --> SVC["agent_service.py (486 lines)\nBrain: Strands Agent, Memory, MCP, BOLA Hook"]
        SVC --> TOOLS["tools.py (397 lines)\n@tool wrappers + TurnContext"]
        TOOLS --> RULES["policy_rules.py (178 lines)\nPure-Python math/rules (0 AWS)"]
        TOOLS --> SEARCH["policy_search.py (118 lines)\nManaged Bedrock KB + .md fallback"]
        TOOLS --> DDB["dynamodb_store.py (430 lines)\n5 DynamoDB tables + TransactWriteItems"]
    end

    Shared["Shared Foundation (used by both)\nconfig.py (170) • models.py (89) • observability.py (56)"] -.-> UI_Proc
    Shared -.-> Agent_Proc
```

### Complete 11-File Inventory (`app/`)

| Layer | File | Lines | Single Responsibility |
| :--- | :--- | :---: | :--- |
| **1. Foundation** | [`app/config.py`](../app/config.py) | 170 | Frozen `AppSettings`, `.env` loader (`override=False`), persona map, `boto3` session factory |
| **1. Foundation** | [`app/models.py`](../app/models.py) | 89 | Pydantic JSON contracts (`ChatRequest`, `ConfirmRequest`, `AgentResponse`, `PendingAction`, `TraceStep`) |
| **1. Foundation** | [`app/observability.py`](../app/observability.py) | 56 | Active OTel `trace_id`/`span_id` lookup, AWS X-Ray `1-<8>-<24>` & W3C `Server-Timing` formatting |
| **2. UI & Bridge** | [`app/client.py`](../app/client.py) | 155 | Transport switch: local `httpx` (`:8080`) vs. AWS `bedrock-agentcore.invoke_agent_runtime` |
| **2. UI & Bridge** | [`app/ui.py`](../app/ui.py) | 469 | Gradio `Blocks` UI, `gr.State` per tab, persona login, HITL card, FastAPI `Server-Timing` filter, `uvicorn` |
| **3. Agent Brain** | [`app/agent_server.py`](../app/agent_server.py) | 55 | Thin `@app.entrypoint` HTTP wrapper (`POST /invocations` & `GET /ping` on `:8080`) |
| **3. Agent Brain** | [`app/agent_service.py`](../app/agent_service.py) | 486 | Strands `Agent`, `SYSTEM_PROMPT`, `GuardrailHookProvider` (`max_steps` + BOLA), MCP & Memory wiring, `handle_confirm()` |
| **4. Hands** | [`app/tools.py`](../app/tools.py) | 397 | Per-turn `TurnContext` + `@tool` functions (`search_handbook_policy`, `check_expense_compliance`, `submit_*`) |
| **4. Hands** | [`app/policy_rules.py`](../app/policy_rules.py) | 178 | 100% pure-Python deterministic HR/expense threshold rules (zero AWS/LLM calls) |
| **4. Hands** | [`app/policy_search.py`](../app/policy_search.py) | 118 | Managed Bedrock KB `retrieve()` (`managedSearchConfiguration`) + offline Markdown fallback |
| **4. Hands** | [`app/dynamodb_store.py`](../app/dynamodb_store.py) | 430 | `Decimal` conversion, employee tenure enrichment, HITL staging, atomic `TransactWriteItems`, Live DB Inspector |

---

## 2. Local PyCharm (`APP_MODE=local`) vs. AWS Cloud (`APP_MODE=aws`) & Mocked Testing

A common onboarding question is: **"What runs on my laptop in `APP_MODE=local` vs. what moves into AWS containers in `APP_MODE=aws`?"**

### Mode A — Local PyCharm (`APP_MODE=local`)
Both Python apps run on your laptop (`:7860` → `:8080` over local `httpx`), while still calling **live AWS `us-east-1` backends** using temporary STS `AssumeRole` credentials (`northstar-05-workload`):

```mermaid
flowchart LR
    subgraph Laptop["Your Laptop (PyCharm — APP_MODE=local)"]
        B["Browser\nhttp://127.0.0.1:7860"] --> P2["Process 2: python -m app.ui\nuvicorn + FastAPI + Gradio (:7860)"]
        P2 -->|"httpx.post()\nhttp://127.0.0.1:8080/invocations"| P1["Process 1: python -m app.agent_server\nBedrockAgentCoreApp (:8080)"]
    end

    subgraph AWS["Live AWS us-east-1 (via temporary STS AssumeRole: northstar-05-workload)"]
        LLM["Bedrock Nova Lite / Pro"]
        KB["Managed Bedrock KB"]
        MEM["AgentCore Memory (STM + LTM)"]
        MCP["AgentCore MCP Gateway -> Lambda"]
        DDB["DynamoDB (5 Tables)"]
    end

    P1 -->|"HTTPS SigV4 (STS)"| LLM
    P1 -->|"HTTPS SigV4 (STS)"| KB
    P1 -->|"HTTPS SigV4 (STS)"| MEM
    P1 -->|"HTTPS SigV4 (STS)"| MCP
    P1 -->|"HTTPS SigV4 (STS)"| DDB
    P2 -.->|"Live DB Inspector (RO)"| DDB
```

### Mode B — AWS Production (`APP_MODE=aws`, Zero Code Changes)
The exact same Python files run inside **two AWS containers** (`Dockerfile.ui` on ECS Fargate + `Dockerfile.agent` on AgentCore Runtime V2), authenticating with **native IAM Roles** (zero `.env` / zero static keys) and switching `client.py` to `invoke_agent_runtime()`:

```mermaid
flowchart LR
    B["User Browser\nhttps://ops-agent.DOMAIN"] --> Edge["Route 53 + ALB SG + ACM TLS 1.3\n+ WAFv2 + ALB (lb_cookie)"]

    subgraph AWS_Prod["AWS us-east-1 (APP_MODE=aws — Native IAM Roles, Zero Static Keys)"]
        Edge -->|"Private VPC :7860"| C2["Container 2: ECS Fargate UI\nDockerfile.ui (X86_64, ADOT)\nui-task-role"]
        C2 -->|"bedrock-agentcore:\ninvoke_agent_runtime()\n(SigV4 + traceParent)"| C1["Container 1: AgentCore Runtime V2\nDockerfile.agent (ARM64 microVM, ADOT)\nruntime-role"]

        C1 -->|"HTTPS SigV4 (IAM Role)"| LLM["Bedrock Nova Lite / Pro"]
        C1 -->|"HTTPS SigV4 (IAM Role)"| KB["Managed Bedrock KB"]
        C1 -->|"HTTPS SigV4 (IAM Role)"| MEM["AgentCore Memory (STM + LTM)"]
        C1 -->|"HTTPS SigV4 (IAM Role)"| MCP["AgentCore MCP Gateway -> Lambda"]
        C1 -->|"HTTPS SigV4 (IAM Role)"| DDB["DynamoDB (5 Tables)"]
        C2 -.->|"Live DB Inspector (RO)"| DDB
    end
```

### What Changes Across All 5 Run & Test Modes (Zero Code Changes!)

| Mode / Test Tier | Command | Where UI & Agent Run | Mocked Locally vs. Live AWS `us-east-1` |
| :--- | :--- | :--- | :--- |
| **1. Offline Unit Tests** (`17/17`, ~4s, `$0`) | `pytest -m "not integration" -v` | Single pytest process (no HTTP servers) | **100% Mocked / Offline:** DynamoDB mocked in RAM via **`moto`** (`with mock_aws():` in [`tests/conftest.py`](../tests/conftest.py)), KB uses local `.md` fallback (`use_local_fallback=True`), MCP & Memory disabled (`enable_mcp=False, enable_memory=False` in [`tests/test_agent_unit.py`](../tests/test_agent_unit.py)), and tools/hooks tested directly without calling Bedrock LLM. **Zero AWS calls.** |
| **2. Live AWS Integration Tests** (`2/2`) | `pytest -m integration -v` | Single pytest process calling `OpsAgentService` | **Live AWS `us-east-1`:** Real Bedrock KB, Nova Lite, MCP Gateway → Lambda, and DynamoDB (staged HITL actions are cleanly rolled back via `REJECT`). |
| **3. Golden Trajectory + Judge Evals** (`4/4`) | `python tests/eval_trajectory.py [--with-judge]` | Single eval runner calling `OpsAgentService` | **Live AWS `us-east-1`:** Real end-to-end tool trajectories + optional `amazon.nova-pro-v1:0` LLM-as-a-Judge. |
| **4. Local PyCharm Dev** (`APP_MODE=local`) | `python -m app.agent_server` + `python -m app.ui` | **2 local processes:** `:8080` + `:7860` (`httpx` bridge) | **Live AWS `us-east-1` backends** authenticated via temporary STS `AssumeRole` (`AWS_PROFILE=northstar-05-workload` in `.env`). |
| **5. AWS Production** (`APP_MODE=aws`) | ECS Fargate + AgentCore Runtime V2 | **2 AWS containers:** ECS (`:7860`) → `invoke_agent_runtime()` → AgentCore microVM (`:8080`) | **Identical `us-east-1` backends** authenticated via native IAM roles (`ui-task-role` & `runtime-role`, zero static keys, Terraform env vars). |

*(See [`env_config_substitution_local_vs_aws_guide.md`](env_config_substitution_local_vs_aws_guide.md) for the full `.env` vs. Terraform variable mapping.)*

---

## 3. Layer-by-Layer Design Highlights

### Layer 1 — Shared Foundation (`config.py`, `models.py`, `observability.py`)
* **Immutable Settings:** `AppSettings` uses `@dataclass(frozen=True)` loaded via `AppSettings.from_env()` with `load_dotenv(override=False)` so AWS container env vars always override `.env`. In `APP_MODE=aws`, `aws_profile` is forced to `""` so `boto3` always uses the container's IAM role.
* **Strict JSON Contracts:** `ChatRequest`, `ConfirmRequest`, and `AgentResponse` use Pydantic `BaseModel` + `Literal[...]` enums so UI and Agent validate payloads identically in local and cloud modes.
* **Safe OTel Helpers:** `get_current_trace_context()` reads the active OpenTelemetry span and converts the 32-hex `trace_id` into AWS X-Ray (`1-<8>-<24>`) and W3C `Server-Timing` formats—gracefully returning empty strings in offline tests.

### Layer 2 — Web UI & Transport (`client.py`, `ui.py`)
* **1-Line Transport Switch (`client.py`):** `_invoke()` routes to `_invoke_aws_runtime()` (`boto3` `invoke_agent_runtime` with `runtimeSessionId`, `runtimeUserId`, `traceParent`, `traceId`) when `APP_MODE=aws`, or `_invoke_local_http()` (`httpx.post` to `127.0.0.1:8080/invocations` with `traceparent` header) locally.
* **Gradio Mounted Inside FastAPI (`ui.py`):** `create_asgi_app()` mounts `gr.Blocks` onto `FastAPI()` via `gr.mount_gradio_app(...)` and runs it with `uvicorn`, allowing `@fastapi_app.middleware("http")` to stamp the W3C `Server-Timing` header onto every HTTP response.
* **Per-Tab State & Persona Locking:** `on_page_load()` inspects `request.username`, locks `employee_dropdown` (`gr.update(value=active_emp, interactive=is_admin)`) for non-admins, and stores `session_id` in per-tab `gr.State`.

### Layer 3 — Agent Server & Brain (`agent_server.py`, `agent_service.py`)
* **Thin Entrypoint (`agent_server.py`):** Only 55 lines—`@app.entrypoint` delegates straight to `OpsAgentService.handle_invocation()` so all business logic can be unit-tested without HTTP.
* **Hidden Strands Loop + 4 Control Points (`agent_service.py`):**
  1. `agent = Agent(**agent_kwargs)` wires `BedrockModel(streaming=False, temperature=0.1, max_tokens=1024)`, `SYSTEM_PROMPT`, tools, hooks, and `AgentCoreMemorySessionManager` (`batch_size=1` STM + `/preferences/{actorId}/` & `/facts/{actorId}/` LTM).
  2. `result = agent(enriched_prompt)` invokes `agent.__call__()`, running Strands' internal `while stopReason == "tool_use"` loop.
  3. `GuardrailHookProvider.on_before_tool_call()` fires before **every** tool call to enforce `max_steps` (6) and server-side BOLA employee isolation (`event.cancel_tool = denied`).
  4. `handle_confirm()` **bypasses the LLM completely** on Approve/Reject for 100% deterministic atomic commits.

### Layer 4 — Tools, Pure Rules, KB Search & DynamoDB (`tools.py`, `policy_rules.py`, `policy_search.py`, `dynamodb_store.py`)
* **Pure-Python Compliance (`policy_rules.py`):** Enforces `$25` receipt, `30d` window, `$75/day` meal cap, `$500/90d` stipend, and PTO/parental/bereavement limits deterministically—reused both at staging (`tools.py`) and at final commit (`dynamodb_store.py`).
* **Managed KB + Offline Fallback (`policy_search.py`):** Uses `managedSearchConfiguration` against Bedrock KB in live mode and keyword-scored local `.md` search in offline tests.
* **Stage-Only Write Tools (`tools.py`):** `submit_pto_request` and `submit_expense_claim` never touch business tables—they only write `pending_actions[ACT-...]` (`status=PENDING`) and return `PENDING_HUMAN_APPROVAL`.
* **Atomic Commits (`dynamodb_store.py`):** `confirm_pending_action()` verifies ownership and runs one all-or-nothing `client.transact_write_items(...)` across `pending_actions` (`ConditionExpression: #st = :pending`), `pto_requests`/`expense_claims`, `employees` balance (`ConditionExpression: pto_balance_days >= :days`), and immutable `audit_log` (recording `trace_id`).

---

## 4. Follow One 2-Turn PTO Request Through the Python Files

```mermaid
sequenceDiagram
    autonumber
    participant UI as app/ui.py
    participant CL as app/client.py
    participant SRV as app/agent_server.py
    participant SVC as app/agent_service.py
    participant TLS as app/tools.py + policy_rules.py
    participant DDB as app/dynamodb_store.py

    Note over UI,DDB: Turn 1 - User Submits 2-Day PTO Request
    UI->>CL: on_send() -> send_chat(session_id, employee_id, prompt)
    CL->>SRV: POST /invocations (local) OR invoke_agent_runtime (AWS)
    SRV->>SVC: handle_invocation() -> handle_chat(ChatRequest)
    SVC->>TLS: Strands loop -> GuardrailHook -> MCP lookup + submit_pto_request()
    TLS->>DDB: create_pending_action() -> Put pending_actions[ACT-...] (PENDING)
    DDB-->>SVC: PendingAction(ACT-...) -> 0 business table writes!
    SVC-->>CL: AgentResponse(status="awaiting_confirmation", pending_action, trace)
    CL-->>UI: Renders reply + Live Trace + reveals HITL Approve/Reject card

    Note over UI,DDB: Turn 2 - User Clicks Approve & Commit (NO LLM CALL!)
    UI->>CL: on_hitl_decision("APPROVE") -> send_confirm(action_id)
    CL->>SRV: action="confirm", decision="APPROVE"
    SRV->>SVC: handle_invocation() -> handle_confirm(ConfirmRequest)
    SVC->>DDB: confirm_pending_action() -> re-check rules + atomic TransactWriteItems
    DDB-->>SVC: Committed PTO-... + deducted balance + audit_log(trace_id)
    SVC-->>CL: AgentResponse(status="confirmed")
    CL-->>UI: Hides HITL card + refreshes Live DynamoDB State Inspector
```

---

## 5. Exception Bubbling & 3-Layer Safety Net

Tools and `dynamodb_store.py` deliberately **do not** swallow exceptions silently—exceptions bubble cleanly upward like Java unchecked exceptions (`RuntimeException`) and are caught at 3 deliberate layers:

```mermaid
flowchart TD
    Err["Exception Raised\n(e.g. DynamoDB ClientError in create_pending_action)"] --> L1["Layer 1: Strands @tool Executor\nCatches tool error, marks OTel span ERROR,\nsends toolResult(status=error) to Nova Lite"]
    L1 -->|"Nova Lite replies gracefully\n(no broken HITL card)"| SafeUI["Gradio UI renders clean message"]
    L1 -->|"If exception escapes Strands\n(e.g. Bedrock outage)"| L2["Layer 2: agent_service.handle_invocation()\nLogs full traceback + returns AgentResponse(status=error)"]
    L2 -->|"If Container 1 is unreachable\nor times out"| L3["Layer 3: client.py _invoke_*()\nReturns AgentResponse(status=error) with hint"]
    L3 --> SafeUI
```

---

## 6. Python-to-Java Quick Reference (Patterns Used in `app/`)

| Python Pattern in This Codebase | Where Used | Plain-English Meaning | Java / J2EE Equivalent |
| :--- | :--- | :--- | :--- |
| `@dataclass(frozen=True)` | `config.py` | Auto-generates constructor/equality; immutable after `__init__` | Java 16+ `record` / Lombok `@Value` |
| `@classmethod def from_env(cls, ...)` | `config.py` | Factory method called on the class itself | `public static AppSettings fromEnv(...)` |
| `@property` | `config.py` | Computed read-only getter accessed without `()` | Getter `hasBedrockKb()` |
| `Literal["completed", "error", ...]` | `models.py` | Inline string enum validated at edit & runtime | `enum Status { COMPLETED, ERROR }` |
| `Field(default_factory=list)` | `models.py` | Gives each new instance its own fresh `[]` list | `private List<String> v = new ArrayList<>();` |
| `model_validate()` / `model_dump()` | `client.py`, `agent_service.py` | JSON `dict` ↔ typed Pydantic object | Jackson `objectMapper.convertValue(...)` |
| `uvicorn` + `ASGI` + `FastAPI` middleware | `ui.py` | HTTP engine + server/app spec + in-process HTTP filter | Tomcat + Servlet API + Spring Boot + Servlet `Filter` |
| `gr.State(...)` / `request: gr.Request` | `ui.py` | Per-tab server-side RAM session / injected HTTP request | `HttpSession` / `HttpServletRequest` |
| `[*history, new_item]` | `ui.py` | Unpacks existing list into a new list + appends item | `new ArrayList<>(history)` + `.add(...)` |
| `lambda aid, h, ...: fn("APPROVE", ...)` | `ui.py` | Inline callback pre-binding `"APPROVE"` (runs on click, not startup) | `(aid, h) -> fn("APPROVE", aid, h)` |
| `Callable[..., Any]` | `tools.py` | Function taking any number/types of args (`...`) returning `Any` | Functional interface `Function<?, Object>` |
| `with ExitStack() as stack:` | `agent_service.py` | Dynamic/conditional resource auto-closer | Conditional `try-with-resources` |
| `Agent(...)` vs. `agent(prompt)` | `agent_service.py` | Capital `A` = constructor `__init__`; lowercase `a` = `__call__()` | `new Agent(...)` vs. `agent.invoke(prompt)` |
| `re.DOTALL` | `agent_service.py` | Makes regex `.` match newlines (`\n`) across multi-line blocks | `Pattern.DOTALL` |
| `@pytest.mark.integration` | `tests/` | Custom test tag filtered via `pytest -m` | JUnit 5 `@Tag("integration")` |

---

## 7. Production Hardening Notes & Companion Deep-Dive Guides

### Demo-vs-Production Callouts (Noted During Code Review)
* **Record IDs (`[:8]` hex in `dynamodb_store.py`):** 8 hex chars ($2^{32}$) are convenient for demo readability, but by the Birthday Paradox collisions start around ~65k records. For high-volume production, switch `ACT-`/`PTO-`/`EXP-`/`AUD-` to full **128-bit `uuid.uuid4().hex` or ULID/UUIDv7** plus `ConditionExpression="attribute_not_exists(...)"` on `put_item`.
* **UI Session State (`gr.State` in `ui.py`):** Ideal for internal enterprise tools behind ALB `lb_cookie` stickiness; for hyperscale public apps (100k–millions of users), swap Container 2 for a stateless React/Next.js SPA on CloudFront with zero changes to Container 1.

### Companion Deep-Dive Guides (`documents/`)
* **UI / FastAPI / Uvicorn / `gr.State`:** [`ui_fastapi_uvicorn_gradio_wiring_guide.md`](ui_fastapi_uvicorn_gradio_wiring_guide.md)
* **Gradio SPA, Per-Request SSE & Hyperscale Swap:** [`gradio_spa_sse_and_scaling_guide.md`](gradio_spa_sse_and_scaling_guide.md)
* **Strands Iterative Tool-Calling Loop & `stopReason`:** [`strands_agent_tool_calling_loop_guide.md`](strands_agent_tool_calling_loop_guide.md)
* **Runaway Loop Guardrail (`max_steps`):** [`agent_max_steps_loop_guardrail_guide.md`](agent_max_steps_loop_guardrail_guide.md)
* **End-to-End Traceability & AWS Observability:** [`end_to_end_traceability_and_observability_guide.md`](end_to_end_traceability_and_observability_guide.md)
* **IAM Roles & Service-to-Service Auth Patterns:** [`iam_policies_and_roles_guide.md`](iam_policies_and_roles_guide.md)
* **MCP Gateway & Lambda:** [`mcp_and_agentcore_gateway_guide.md`](mcp_and_agentcore_gateway_guide.md)
* **AgentCore Memory (STM + LTM):** [`agentcore_memory_stm_ltm_guide.md`](agentcore_memory_stm_ltm_guide.md)
* **Local vs. AWS Config Substitution:** [`env_config_substitution_local_vs_aws_guide.md`](env_config_substitution_local_vs_aws_guide.md)
