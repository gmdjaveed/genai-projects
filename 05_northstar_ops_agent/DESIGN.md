# Architecture & Design Document — `05_northstar_ops_agent`

> **Application Name:** Northstar Cloud HR & Expense Operations Agent (`05_northstar_ops_agent`)  
> **Region & Target Stack:** AWS (`us-east-1`) · Strands Agents · Amazon Bedrock (`amazon.nova-lite-v1:0`) · Amazon Bedrock AgentCore (Runtime V2, Memory, Gateway MCP, Identity/IAM, Observability/OTel) · AWS Lambda · Amazon DynamoDB · Amazon ECS on Fargate (with Auto Scaling) · ALB + AWS WAFv2 + ACM TLS + Route 53 · Terraform IaC · Python 3.13 + Gradio + `pytest`  
> **Purpose:** Complete High-Level Design (HLD), Low-Level Design (LLD), tool & MCP contracts, HITL state machine, IAM least-privilege chain, OpenTelemetry observability design, and Terraform provisioning / zero-cost teardown architecture.

---

## 1. Application Requirements & Project Scope

### 1.1 Evolution from `04_handbook_rag_aws_workload`
In `04_handbook_rag_aws_workload`, we deployed a fixed 2-step **RAG** pipeline (`retrieve` → `converse`) over fictitious **Northstar Cloud** employee handbook policies (`01_pto_and_leave.md` through `04_it_security_and_equipment.md`) on ECS Fargate + ALB + Terraform.

**`05_northstar_ops_agent`** evolves Northstar Cloud from a read-only Q&A assistant into an **enterprise AI Operations Agent** with full **local-to-cloud parity** (develop & test in PyCharm first, then deploy the exact same codebase to AWS via Terraform):

* **Goal-Driven Agent Orchestration (Strands Agents + Bedrock `nova-lite`):** Dynamically plans multi-step reasoning loops combining handbook policy search, employee record lookup, deterministic expense rule validation, and state-changing HR/Expense submissions.
* **Managed Agent Infrastructure (Amazon Bedrock AgentCore Suite):**
  * **AgentCore Runtime (V2):** Runs our Dockerized (`linux/arm64`) `BedrockAgentCoreApp` + Strands Agent in hardware-isolated **Firecracker microVMs** (1 microVM per `runtimeSessionId`, pay-per-second, idle memory reclamation after 120s).
  * **AgentCore Memory:** Persists short-term conversation history across turns via `AgentCoreMemorySessionManager` (zero custom session-history boilerplate).
  * **AgentCore Gateway (MCP + `AWS_IAM`):** Exposes our `get_employee_record` **AWS Lambda** function as a governed **Model Context Protocol (MCP)** tool authenticated with **AWS SigV4**.
  * **AgentCore Observability (OpenTelemetry / ADOT):** Streams GenAI spans (model calls, tokens, latency, `@tool` calls, MCP calls) directly to **Amazon CloudWatch GenAI Observability** and **AWS X-Ray**.
* **Production Safety Guardrails:**
  * **Deterministic Python Validator:** Hard policy thresholds (≥ \$25 receipt, ≤ 30-day window, ≤ \$75/day travel meal cap, \$500 one-time home office stipend within first 90 days, recurring internet bills ineligible, alcohol disallowed unless client-event approved) are enforced in pure Python—never left to LLM math.
  * **Human-in-the-Loop (HITL) Confirmation Gate:** Write tools (`submit_pto_request`, `submit_expense_claim`) never mutate business tables immediately. They persist a `PendingAction` checkpoint in DynamoDB (`status = PENDING`), pause, and require explicit **Approve** or **Reject** from the human. Only **Approve** executes an atomic DynamoDB `TransactWriteItems` commit + immutable `audit_log` entry.
  * **Loop Guardrail (`max_steps`):** Enforces a hard upper bound on tool iterations per turn to prevent runaway loops or token burn.
* **Production-Grade Public Edge & Compute:**
  * **Two Decoupled Containers:** `Dockerfile.agent` (`linux/arm64` → AgentCore Runtime) and `Dockerfile.ui` (`linux/amd64` → ECS Fargate Service with CPU/Memory Target Tracking Auto Scaling).
  * **Defense-in-Depth Public Entry:** Route 53 (`ops-agent.<YOUR_DOMAIN>` via read-only lookup of a pre-existing Public Hosted Zone) → Free **AWS ACM HTTPS `:443`** → **AWS WAFv2** (IP Rate Limit + OWASP Common Rules + Known Bad Inputs) → **ALB** (`lb_cookie` sticky sessions) → **Gradio Login Gate** (`APP_DEMO_USER` / `APP_DEMO_PASSWORD`).
* **Single-Codebase Local-to-Cloud Parity & Zero-Cost Teardown:**
  * Local PyCharm runs `app/agent_server.py` (`localhost:8080`) + `app/ui.py` (`127.0.0.1:7860`) using temporary STS credentials (`northstar-ops-05-workload-role`) against real `us-east-1` DynamoDB, Bedrock, AgentCore Memory, and AgentCore Gateway.
  * One-command **`terraform destroy`** deletes every `05_*` resource back to **\$0** without touching the pre-existing Route 53 Public Hosted Zone.

### 1.2 Functional & Non-Functional Requirements

| Category | Requirement | Implementation Choice |
| :--- | :--- | :--- |
| **Agent Framework & Model** | Dynamic multi-step tool calling with high JSON accuracy at low cost. | **Strands Agents** (`strands-agents`) + **`amazon.nova-lite-v1:0`** (overrideable via `BEDROCK_MODEL_ID`). |
| **MCP Tool Integration** | Hands-on Model Context Protocol tool discovery & execution over IAM. | **AgentCore Gateway (`MCP` + `AWS_IAM`)** → **Lambda (`get_employee_record`)** → **DynamoDB (`employees`)** via `mcp-proxy-for-aws` SigV4. |
| **Operational Data Store** | Single-region atomic HR/Expense state & HITL checkpoints. | **Amazon DynamoDB** (`us-east-1`, On-Demand): `employees`, `pto_requests`, `expense_claims`, `pending_actions`, `audit_log`. |
| **Write Safety (HITL)** | Zero business DB writes before explicit human approval. | `PendingAction` checkpoint + server-side compliance re-check + DynamoDB `TransactWriteItems` on **Approve**. |
| **Observability** | Live UI trace + production distributed telemetry. | Gradio **Agent Execution Trace** panel + **OpenTelemetry (`aws-opentelemetry-distro>=0.22.0`)** → CloudWatch GenAI Observability + X-Ray. |
| **Public Edge Security** | Safe temporary public sharing from any browser. | **Route 53** + **ACM HTTPS `:443`** + **WAFv2** (Rate Limit + Managed Rules) + **Gradio Auth** (`APP_DEMO_USER`/`APP_DEMO_PASSWORD`). |
| **Auto Scaling** | Hands-on ECS scaling + serverless microVM scaling. | ECS Fargate **Target Tracking Auto Scaling** (CPU > 80% & Memory > 80%, `min=1, max=2`) + AgentCore microVMs (per-session auto-scaling). |
| **Testing & Evals** | Fast offline unit tests + live trajectory verification. | `pytest -m "not integration"` (mocked/in-process, < 2s, \$0) + `pytest -m integration` (live AWS trajectory & HITL tests). |

---

## 2. Project Directory Layout

```text
genai-projects/
└── 05_northstar_ops_agent/
    ├── DESIGN.md                       # This HLD, LLD, contracts, IAM & cost document
    ├── IMPLEMENTATION_PLAN.md          # Step-by-step execution & verification roadmap
    ├── README.md                       # Concise Cygwin/Bash CLI runbook & teardown checklist
    ├── Dockerfile.agent                # Container 1 (linux/arm64) -> ECR -> AgentCore Runtime V2
    ├── Dockerfile.ui                   # Container 2 (linux/amd64) -> ECR -> ECS Fargate UI
    ├── .dockerignore                   # Excludes .venv, .env, .git, infra state & tests
    ├── .env.example                    # Local PyCharm config template (zero secrets)
    ├── requirements-agent.txt          # strands-agents, bedrock-agentcore, mcp-proxy-for-aws, boto3, ADOT
    ├── requirements-ui.txt             # gradio, boto3, httpx, python-dotenv
    ├── requirements-dev.txt            # pytest, moto, ruff (for local testing)
    ├── pytest.ini                      # Registers `integration` marker
    ├── app/
    │   ├── __init__.py
    │   ├── config.py                   # Typed AppSettings loader (.env override=False + os.environ)
    │   ├── models.py                   # Pydantic/dataclass models (TraceStep, PendingAction, AgentResponse)
    │   ├── dynamodb_store.py           # DynamoDB client + TransactWriteItems + seed helper
    │   ├── policy_search.py            # Local Northstar Cloud Markdown policy section scorer
    │   ├── policy_rules.py             # Deterministic pure-Python expense & PTO compliance rules
    │   ├── tools.py                    # Strands @tool definitions (search, compliance, HITL submit tools)
    │   ├── agent_service.py            # Strands Agent builder (MCP Gateway + AgentCore Memory + HITL confirm)
    │   ├── agent_server.py             # BedrockAgentCoreApp entrypoint (:8080 /invocations, /ping)
    │   ├── client.py                   # Unified UI client (APP_MODE=local HTTP vs. APP_MODE=aws boto3)
    │   └── ui.py                       # Gradio UI (Chat, HITL Approve/Reject, Live Trace, Live DB Inspector)
    ├── lambda/
    │   └── get_employee_record/
    │       └── handler.py              # Tiny Python Lambda behind AgentCore Gateway (MCP -> DynamoDB)
    ├── scripts/
    │   └── seed_dynamodb.py            # Idempotent seeder for 4 Northstar Cloud demo personas (E-101..E-104)
    ├── data/
    │   └── northstar_handbook/         # Copied Northstar Cloud Markdown policies (from 04_*)
    │       ├── 01_pto_and_leave.md
    │       ├── 02_remote_and_hybrid_work.md
    │       ├── 03_expenses_and_travel.md
    │       └── 04_it_security_and_equipment.md
    ├── infra/                          # Modular, idempotent Terraform IaC (hashicorp/aws >= 6.22.0)
    │   ├── versions.tf                 # AWS provider >= 6.22.0 + default tags
    │   ├── variables.tf                # Centralized config & placeholders (toggleable domain/WAF/runtime)
    │   ├── terraform.tfvars.example    # Template (<AWS_ACCOUNT_ID>, <YOUR_DOMAIN>, <DEMO_PASSWORD>)
    │   ├── iam.tf                      # Least-privilege roles (Workload, Runtime, Gateway, Lambda, ECS Exec)
    │   ├── dynamodb.tf                 # 5 On-Demand DynamoDB tables in us-east-1
    │   ├── lambda_gateway.tf           # Lambda ZIP + AgentCore Gateway (MCP + AWS_IAM) + Lambda Target
    │   ├── agentcore.tf                # ECR (agent), AgentCore Memory, AgentCore Runtime V2 + Endpoint
    │   ├── network_alb.tf              # VPC (10.50.0.0/16), public/private subnets, NAT, SGs, ALB
    │   ├── dns_tls_waf.tf              # Read-only Route 53 zone lookup, ACM TLS, HTTPS :443, WAFv2 ACL
    │   ├── ecs_ui.tf                   # ECR (ui), CloudWatch Logs, ECS Fargate Service + Auto Scaling
    │   └── outputs.tf                  # URLs, Runtime ARN, Memory ID, Gateway URL, Table names, Role ARNs
    ├── outputs/                        # Verification screenshots (local + AWS + CloudWatch OTel traces)
    └── tests/
        ├── conftest.py                 # Shared fixtures, moto DynamoDB setup & marker registration
        ├── test_policy_rules.py        # Offline deterministic compliance & policy search tests
        ├── test_agent_unit.py          # Offline HITL checkpoint, Approve/Reject atomicity & max_steps tests
        └── test_agent_integration.py   # Live AWS Bedrock + MCP Gateway + DynamoDB trajectory tests
```

---

## 3. High-Level Design (HLD)

### 3.1 Production AWS Architecture (`us-east-1`)

```text
                      [User / Tester Browser (Any Public IP)]
                                        │
                      1. DNS lookup: ops-agent.<YOUR_DOMAIN>
                                        ▼
                      [Amazon Route 53 Public Hosted Zone]  (Pre-existing — NOT destroyed)
                                        │
                      2. HTTPS :443 (Free AWS ACM TLS Cert)
                                        ▼
                      [AWS WAFv2 Web ACL]
                        • IP Rate-Based Limit (100 req / 5 min)
                        • AWSManagedRulesCommonRuleSet + KnownBadInputsRuleSet
                                        │
+---------------------------------------┼-------------------------------------------------------+
| AWS CLOUD — us-east-1                 ▼                                                       |
|                                                                                               |
|  +-----------------------------------------------------------------------------------------+  |
|  | DEDICATED VPC (10.50.0.0/16)                                                            |  |
|  |                                                                                         |  |
|  |  PUBLIC SUBNETS (10.50.1.0/24, 10.50.2.0/24)                                            |  |
|  |    [Application Load Balancer (ALB)]                  [NAT Gateway + Internet Gateway]  |  |
|  |      • HTTPS :443 (ACM TLS) + HTTP :80 -> :443          • Outbound AWS API egress       |  |
|  |      • Target Group :7860 (`lb_cookie` stickiness)                                      |  |
|  |                          │ (Private VPC :7860 only)                                     |  |
|  |                          ▼                                                              |  |
|  |  PRIVATE SUBNETS (10.50.11.0/24, 10.50.12.0/24 — No Public IPs)                         |  |
|  |    [ECS Fargate Service — Container 2: `Dockerfile.ui` (linux/amd64)]                   |  |
|  |      • Target Tracking Auto Scaling: CPU > 80% & Memory > 80% (min=1, max=2)            |  |
|  |      • Gradio Web UI (`app/ui.py`) + Login Gate (`APP_DEMO_USER`/`APP_DEMO_PASSWORD`)   |  |
|  |      • Workload Task Role -> `bedrock-agentcore:InvokeAgentRuntime` + DynamoDB RO       |  |
|  +--------------------------┼--------------------------------------------------------------+  |
|                             │ 3. invoke_agent_runtime(runtimeSessionId >= 33 chars)           |
|                             ▼                                                                 |
|  +-----------------------------------------------------------------------------------------+  |
|  | AMAZON BEDROCK AGENTCORE RUNTIME (V2 Serverless Firecracker microVM per Session)        |  |
|  |   Container 1: `Dockerfile.agent` (linux/arm64 from Amazon ECR)                         |  |
|  |   • `BedrockAgentCoreApp` (:8080 `/invocations`, `/ping`)                               |  |
|  |   • `Strands Agent` + Deterministic Compliance + HITL Gate + `opentelemetry-instrument` |  |
|  +-------+------------------------+---------------------------+-------------------------+--+  |
|          │                        │                           │                         │     |
|          ▼ 4a. Converse           ▼ 4b. STM Session           ▼ 4c. MCP + SigV4         ▼ 4d. |
|  +----------------+   +------------------------+   +---------------------+   +--------------+ |
|  | Amazon Bedrock |   | Bedrock AgentCore      |   | Bedrock AgentCore   |   | CloudWatch   | |
|  | Runtime        |   | Memory                 |   | Gateway (MCP)       |   | GenAI Obs.   | |
|  | (Nova Lite)    |   | (`northstar_ops_05_...`) | | (`AWS_IAM` Auth)    |   | + X-Ray OTel | |
|  +----------------+   +------------------------+   +----------+----------+   +--------------+ |
|                                                               │ 5. InvokeFunction             |
|          ┌─────────────────────────(Write after HITL Approve)─┼───────────────────────┐       |
|          ▼                                                    ▼                       │       |
|  +--------------------------------------+          +------------------------+         │       |
|  | Amazon DynamoDB (us-east-1 On-Demand)| ◄─────── | AWS Lambda (Python)    |         │       |
|  | • `employees`   • `pto_requests`     | GetItem  | `get_employee_record`  |         │       |
|  | • `expense_claims` • `audit_log`     | (RO)     +------------------------+         │       |
|  | • `pending_actions` (HITL checkpoints)                                             │       |
|  +------------------------------------------------------------------------------------+       |
+-----------------------------------------------------------------------------------------------+
```

### 3.2 Local PyCharm vs. AWS Workload Parity

| Layer | Local PyCharm Mode (`APP_MODE=local`) | AWS Deployed Mode (`APP_MODE=aws`) |
| :--- | :--- | :--- |
| **Gradio UI (`app/ui.py`)** | `http://127.0.0.1:7860` (optional login if env vars set) | `https://ops-agent.<YOUR_DOMAIN>` behind Route 53 + ACM + WAFv2 + ALB + Login Gate |
| **Agent Backend (`app/agent_server.py`)** | `http://127.0.0.1:8080/invocations` (`BedrockAgentCoreApp`) | Bedrock AgentCore Runtime V2 (`linux/arm64` ECR container) |
| **UI → Agent Transport (`app/client.py`)** | `httpx.post("http://127.0.0.1:8080/invocations", ...)` | `boto3.client("bedrock-agentcore").invoke_agent_runtime(...)` |
| **AWS Credentials** | Local STS `AssumeRole` profile (`northstar-05-workload`) | ECS Workload Task Role + AgentCore Runtime Execution Role (zero static keys) |
| **Bedrock / Memory / MCP Gateway / DynamoDB** | Real `us-east-1` AWS resources | Identical `us-east-1` AWS resources |

---

## 4. Low-Level Design (LLD)

### 4.1 Agent Payload Protocol (`/invocations` & `invoke_agent_runtime`)
Both Local HTTP mode and AWS `invoke_agent_runtime` speak the **exact same JSON contract**:

* **Chat Turn Request:**
  ```json
  {
    "action": "chat",
    "session_id": "ns-ops-550e8400-e29b-41d4-a716-446655440000",
    "employee_id": "E-101",
    "prompt": "Can I submit a $180 ergonomic chair claim with receipt?"
  }
  ```
  *(Note: `session_id` is always ≥ 33 characters to satisfy AgentCore Runtime's `runtimeSessionId` requirement.)*

* **HITL Confirmation Request:**
  ```json
  {
    "action": "confirm",
    "session_id": "ns-ops-550e8400-e29b-41d4-a716-446655440000",
    "employee_id": "E-101",
    "action_id": "ACT-9f2c1b",
    "decision": "APPROVE"
  }
  ```

* **Unified JSON Response:**
  ```json
  {
    "status": "awaiting_confirmation",
    "reply": "Your $180.00 home office chair claim passed all policy checks. Please review and click Approve or Reject below.",
    "pending_action": {
      "action_id": "ACT-9f2c1b",
      "tool_name": "submit_expense_claim",
      "summary": "Submit $180.00 home_office_stipend claim for E-101 (Maya Lin)",
      "payload": {"employee_id": "E-101", "amount": 180.0, "category": "home_office_stipend", "has_receipt": true}
    },
    "trace": [
      {"step": 1, "type": "mcp_tool", "name": "get_employee_record", "latency_ms": 142, "status": "ok"},
      {"step": 2, "type": "tool", "name": "check_expense_compliance", "latency_ms": 3, "status": "ok"},
      {"step": 3, "type": "hitl_gate", "name": "submit_expense_claim", "latency_ms": 68, "status": "pending_approval"}
    ],
    "metrics": {"model_id": "amazon.nova-lite-v1:0", "total_latency_ms": 2140, "steps": 3}
  }
  ```

### 4.2 Tool Contracts (4 Core Capabilities / 5 Tools)

| # | Tool Name | Execution Location | Mode | Contract & Policy Guardrails |
| :--- | :--- | :--- | :--- | :--- |
| **1** | `get_employee_record` | **AgentCore Gateway (MCP) → AWS Lambda → DynamoDB** | Read | Input: `employee_id: str`. Returns employee profile, hire date, `days_since_hire`, `tenure_years`, PTO entitlement (15 vs. 20 days), `pto_balance_days`, `pto_carryover_days`, `home_office_stipend_used`, `home_office_stipend_remaining`, and manager. |
| **2** | `search_handbook_policy` | Strands `@tool` (in Agent container) | Read | Input: `query: str`, `top_k: int = 3`. BM25/keyword section scorer over `data/northstar_handbook/*.md`; returns `{source_file, section, snippet, score}`. |
| **3** | `check_expense_compliance` | Strands `@tool` (Pure Python rules) | Read | Input: `amount`, `category` (`travel_meal`, `home_office_stipend`, `team_lunch`, `recurring_internet`, `flight`, `other`), `has_receipt`, `days_since_expense`, `includes_alcohol`, `client_event_approved`, optional `employee_id`. Deterministically enforces: ≥ \$25 receipt, ≤ 30 days, ≤ \$75/day travel meal, \$500/90-day home office stipend, no recurring internet, no unapproved alcohol. |
| **4a** | `submit_pto_request` | Strands `@tool` (**HITL Gate**) | **Write (Staged)** | Input: `employee_id`, `start_date`, `end_date`, `days_requested`, `leave_type` (`pto`/`parental`/`bereavement`), `reason`. Server-side checks employee existence + sufficient PTO balance. Writes **only** to `pending_actions` (`status=PENDING`) and returns `PENDING_HUMAN_APPROVAL` so Strands stops and asks the human to confirm. |
| **4b** | `submit_expense_claim` | Strands `@tool` (**HITL Gate**) | **Write (Staged)** | Input: `employee_id`, `amount`, `category`, `description`, `has_receipt`, `days_since_expense`, `includes_alcohol`, `client_event_approved`. Re-runs `check_expense_compliance` internally as a **hard defense-in-depth guardrail**; if non-compliant, rejects immediately without creating a `PendingAction`. If compliant, stages a `PendingAction` in DynamoDB (`status=PENDING`). |

### 4.3 DynamoDB Single-Region Schema (`us-east-1`, On-Demand)

Prefix: `<project_prefix>` (e.g., `northstar-ops-05`). All 5 tables use `PAY_PER_REQUEST` (On-Demand) for **\$0 idle cost**:

| Table Name | Partition Key | Key Attributes | Access Pattern |
| :--- | :--- | :--- | :--- |
| `<prefix>-employees` | `employee_id` (S) | `name`, `role`, `department`, `manager_name`, `hire_date`, `pto_balance_days`, `pto_carryover_days`, `home_office_stipend_limit`, `home_office_stipend_used` | Read by MCP Lambda (`GetItem`); atomically updated on HITL Approve (`TransactWriteItems`). |
| `<prefix>-pto-requests` | `request_id` (S) | `employee_id`, `start_date`, `end_date`, `days_requested`, `leave_type`, `reason`, `status`, `created_at` | Inserted atomically on HITL Approve; scanned for Live DB Inspector. |
| `<prefix>-expense-claims` | `claim_id` (S) | `employee_id`, `amount`, `category`, `description`, `has_receipt`, `status`, `created_at` | Inserted atomically on HITL Approve; scanned for Live DB Inspector. |
| `<prefix>-pending-actions` | `action_id` (S) | `session_id`, `employee_id`, `tool_name`, `payload_json`, `summary`, `status` (`PENDING`/`APPROVED`/`REJECTED`), `created_at`, `ttl_epoch` | Created by HITL write tools; conditionally updated (`status = PENDING`) on Approve/Reject to prevent double-submission! |
| `<prefix>-audit-log` | `audit_id` (S) | `timestamp`, `session_id`, `action_id`, `employee_id`, `event_type`, `decision`, `details_json` | Immutable audit trail written on every HITL Approve or Reject. |

### 4.4 Seeded Demo Personas (`scripts/seed_dynamodb.py`)
* **`E-101` Maya Lin** (Software Engineer, hired 45 days ago) — 15-day PTO tier, 10.5 PTO days left, \$200/\$500 stipend used (**\$300 remaining** — ideal for eligible \$180 chair vs. over-limit \$350 desk tests).
* **`E-102` Marcus Vance** (Staff Engineer, 3.5 years tenure) — 20-day PTO tier, 14.0 PTO days + 3.0 Q1 carryover days, > 90 days tenure (home office stipend window expired).
* **`E-103` Priya Patel** (Product Manager, 1.5 years tenure) — 15-day PTO tier, only **2.0 PTO days left** (triggers insufficient-balance server-side guardrail on a 5-day PTO request).
* **`E-104` Devon Brooks** (Account Executive, 2.2 years tenure) — frequent business travel (tests \$75/day meal cap, \$25 receipt rule, and client-event alcohol approval).

---

## 5. End-to-End Flows & IAM Segregation Model

### 5.1 HITL Pause/Resume & Atomic Commit Flow

```mermaid
sequenceDiagram
    actor User as Tester Browser
    participant Edge as Route 53 + ACM + WAFv2 + ALB
    participant UI as Gradio UI (PyCharm or ECS)
    participant Agent as AgentCore App + Strands
    participant GW as AgentCore Gateway (MCP) -> Lambda
    participant DDB as DynamoDB (us-east-1)

    User->>Edge: HTTPS https://ops-agent.<YOUR_DOMAIN> + Login
    Edge->>UI: Authenticated request (:7860)
    User->>UI: "Submit $180 ergonomic chair claim with receipt for E-101"
    UI->>Agent: action="chat", session_id (>=33 chars), prompt

    Agent->>GW: MCP tools/call get_employee_record("E-101") [SigV4]
    GW->>DDB: Lambda GetItem employees[E-101]
    GW-->>Agent: hired 45d ago, $300 stipend remaining

    Note over Agent: check_expense_compliance() -> compliant = true
    Note over Agent,DDB: submit_expense_claim() re-validates & writes ONLY pending_actions[status=PENDING]
    Agent-->>UI: status="awaiting_confirmation" + PendingAction + Trace
    UI-->>User: Display HITL Card [Approve] [Reject] + Live Trace

    alt User clicks APPROVE
        User->>UI: Click Approve (action_id)
        UI->>Agent: action="confirm", decision="APPROVE"
        Agent->>DDB: TransactWriteItems: Put expense_claims + Update employees.stipend_used + Put audit_log + ConditionUpdate pending_actions=APPROVED
        Agent-->>UI: Confirmed (claim_id + updated balance)
    else User clicks REJECT
        User->>UI: Click Reject (action_id)
        UI->>Agent: action="confirm", decision="REJECT"
        Agent->>DDB: ConditionUpdate pending_actions=REJECTED + Put audit_log (ZERO business writes!)
        Agent-->>UI: Cancelled cleanly
    end
```

### 5.2 Least-Privilege IAM Role Segregation (Zero Static Keys)

| IAM Role | Assumed By | Least-Privilege Permissions |
| :--- | :--- | :--- |
| **`admin` profile** *(existing)* | Local Terraform CLI only | Provisions/destroys all `05_*` AWS resources via `infra/`. Never used by app runtime. |
| **`<prefix>-runtime-role`** | `bedrock-agentcore.amazonaws.com` (AgentCore Runtime) | `bedrock:InvokeModel` / `InvokeModelWithResponseStream` (Nova Lite), `bedrock-agentcore:InvokeGateway` (only `05_*` Gateway ARN), AgentCore Memory APIs (only `05_*` Memory ARN), DynamoDB CRUD on `05_*` tables, ECR pull, CloudWatch Logs + X-Ray OTel delivery. |
| **`<prefix>-gateway-role`** | `bedrock-agentcore.amazonaws.com` (AgentCore Gateway) | `lambda:InvokeFunction` **exclusively** on `<prefix>-get-employee-record` Lambda ARN. |
| **`<prefix>-lambda-role`** | `lambda.amazonaws.com` (`get_employee_record`) | **Read-only** `dynamodb:GetItem` **exclusively** on `<prefix>-employees` table ARN + CloudWatch Logs. |
| **`<prefix>-ui-task-role`** | `ecs-tasks.amazonaws.com` (ECS Fargate UI Task) | `bedrock-agentcore:InvokeAgentRuntime` on `05_*` Runtime ARN + **read-only** `dynamodb:Scan`/`GetItem` on `05_*` tables (for Live DB Inspector). |
| **`<prefix>-ecs-exec-role`** | `ecs-tasks.amazonaws.com` (ECS Fargate Agent) | Managed `AmazonECSTaskExecutionRolePolicy` (ECR image pull + `/ecs/<prefix>-ui` CloudWatch logs). |
| **`<prefix>-workload-role`** | Local STS `AssumeRole` (`genai-dev` → PyCharm) | Combines Runtime + UI read permissions so local PyCharm can test `agent_server.py` + `ui.py` + `pytest -m integration` with temporary `ASIA...` credentials. |

---

## 6. Observability Design (OpenTelemetry + CloudWatch GenAI)

1. **In-App Live Trace (Gradio UI):** Every tool call, MCP Gateway call, HITL checkpoint, and latency figure is captured in a lightweight structured trace list (`TraceStep`) and displayed live next to the chat window.
2. **Production Distributed Telemetry (OpenTelemetry / ADOT):**
   * `Dockerfile.agent` installs `aws-opentelemetry-distro>=0.22.0` and starts `app/agent_server.py` via `opentelemetry-instrument python -m app.agent_server`.
   * Strands Agents automatically emits standard OTel GenAI semantic convention spans (`gen_ai.chat`, `gen_ai.tool`, token usage, latency).
   * In AWS AgentCore Runtime, spans export automatically to **CloudWatch GenAI Observability** + **AWS X-Ray** (zero vendor lock-in; portable to Datadog/Grafana/Langfuse by changing `OTEL_EXPORTER_OTLP_ENDPOINT`).

---

## 7. Terraform Provisioning, Cost Hygiene & Zero-Cost Teardown

### 7.1 Two-Pass Deployment Pattern (`infra/terraform.tfvars`)
Because both ECR images must exist before AgentCore Runtime and ECS Fargate launch:
1. **Pass 1 (`deploy_agent_runtime = false`, `ui_desired_count = 0`):** Provisions IAM roles, DynamoDB tables, Lambda + AgentCore Gateway (MCP), AgentCore Memory, ECR repos, VPC/ALB/WAFv2/Route 53/ACM TLS, and ECS Cluster.
2. **Local PyCharm Dev & Tests:** Seed DynamoDB, verify local `agent_server.py` + `ui.py` + `pytest`.
3. **Build & Push 2 Containers:** `Dockerfile.agent` (`--platform linux/arm64`) + `Dockerfile.ui` (`--platform linux/amd64`) to their respective ECR repos.
4. **Pass 2 (`deploy_agent_runtime = true`, `ui_desired_count = 1`):** Launches AgentCore Runtime V2 + Endpoint, ECS Fargate UI Service (with Target Tracking Auto Scaling `min=1, max=2`), and live HTTPS endpoint `https://ops-agent.<YOUR_DOMAIN>`.
5. **Teardown (`terraform destroy`):** Removes every `05_*` resource in reverse dependency order. Because Route 53 Hosted Zone is referenced via read-only `data "aws_route53_zone"`, **only the `ops-agent` A-Alias & ACM validation records are deleted**—your root Hosted Zone stays intact.

### 7.2 Cost Breakdown (Well Within \$20 Learning Budget)

| Resource | Active Testing Cost | Post-`terraform destroy` |
| :--- | :--- | :--- |
| **Bedrock AgentCore Runtime V2 + Memory + Gateway** | Pay-per-use (~pennies to ~\$0.50/day; idle memory reclaimed in 120s) | **\$0.00** |
| **Amazon Bedrock (`amazon.nova-lite-v1:0`)** | Pay-per-token (fractions of a cent per test session) | **\$0.00** |
| **DynamoDB (On-Demand) + AWS Lambda** | Free-tier / fractions of a penny for dev traffic | **\$0.00** |
| **ALB + NAT Gateway + ECS Fargate UI (1 task)** | ~\$0.09/hr while running (~\$1–\$2 for a full demo day) | **\$0.00** |
| **AWS WAFv2 (1 Web ACL + 3 Rules)** | ~\$0.011/hr (prorated; < \$0.30/day) | **\$0.00** |
| **AWS ACM TLS Certificate + ECS Auto Scaling + IAM** | Free | **\$0.00** |
| **Pre-existing Route 53 Public Hosted Zone** *(outside `05_*` state)* | \$0.50/month (retained for future projects) | \$0.50/month |
