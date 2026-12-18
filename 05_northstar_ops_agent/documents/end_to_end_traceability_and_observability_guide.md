# End-to-End Request Traceability & GenAI Observability — Reference & Walkthrough Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Step-by-step runbook to **enable CloudWatch GenAI Observability (Transaction Search)**, trace a single user request under **ONE unbroken `trace_id`** from **Route 53 DNS through ACM TLS 1.3, WAFv2, ALB, ECS Fargate UI (ADOT OpenTelemetry), AgentCore Runtime (ADOT OpenTelemetry), Bedrock KB/Nova Lite, AgentCore Memory, MCP Gateway → Lambda (Active X-Ray), and DynamoDB back to the browser (`Server-Timing` header)**, explain every hop clearly, and **disable Transaction Search + tear down to `$0`** when done.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md), and [`../infra/README.md`](../infra/README.md).

---

## 1. End-to-End Observability Checklist (Enable → Trace → Disable & Teardown)

### Step A — Enable GenAI Observability (One-Time Account Toggle)
Both **Container 2 (`Dockerfile.ui`)** and **Container 1 (`Dockerfile.agent`)** launch under **ADOT (`aws-opentelemetry-distro` / `opentelemetry-instrument`)**—ECS UI exports spans directly to X-Ray over OTLP/SigV4 while AgentCore Runtime ships GenAI spans and OTel logs (`otel-rt-logs`). To unlock visual spans in **CloudWatch GenAI Observability** and **X-Ray Traces**, enable **Transaction Search** once in `us-east-1`:

1. Open **AWS Console → CloudWatch** (confirm region is **`us-east-1`**).
2. In the left menu, open **Application Signals (APM) → Transaction search** *(or **GenAI Observability → Bedrock AgentCore**, which shows the same banner)*.
3. Click **Enable Transaction Search**.
4. Check **Ingest spans as structured logs** (creates the `aws/spans` log group; free tier covers low sandbox volume) and click **Save**.
5. Wait **~1–2 minutes** for activation to complete.

### Step B — Send a Fresh Traced Request
1. Open **`https://ops-agent.<YOUR_DOMAIN>`** and sign in (e.g., as `marcus` or `admin`).
2. **Copy the `Session ID`** shown in the UI textbox (e.g., `ns-ops-e-102-...`) — this is your **correlation key** across Gradio, AgentCore Runtime logs, AgentCore Memory, CloudWatch GenAI Observability, and DynamoDB `audit_log`.
3. Send a multi-tool prompt that touches **every** layer (KB + MCP + Lambda + DynamoDB + HITL + Memory):
   > `Based on my tenure, what is my annual PTO accrual tier, how many PTO days do I have, and please submit a 2-day PTO request for E-102 from 2027-03-10 to 2027-03-11.`
4. Click **Approve & Commit** on the HITL Confirmation Card so DynamoDB `TransactWriteItems` and `audit_log` also fire.

### Step C — Walk Through & Capture Screenshots (Section 4 Table Below)
Inspect each hop in order from **Route 53 → WAFv2 → ALB → ECS Fargate → GenAI Observability / X-Ray → AgentCore Memory → Lambda → DynamoDB** (blur your 12-digit AWS Account ID before saving screenshots into `outputs/`).

### Step D — IMPORTANT: Disable Transaction Search & Zero-Cost Teardown When Done
1. **Disable CloudWatch Transaction Search (Recommended after demos):**
   Run via `boto3` in `../.venv` (or via AWS Console → CloudWatch → **Settings** → **Transaction Search**):
   ```bash
   cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent
   # Disable aws/spans ingestion (switch destination back to XRay)
   ../.venv/Scripts/python.exe -c "import boto3; c=boto3.Session(profile_name='admin', region_name='us-east-1').client('xray'); print(c.update_trace_segment_destination(Destination='XRay'))"
   # Verify status (to re-enable later, use Destination='CloudWatchLogs')
   ../.venv/Scripts/python.exe -c "import boto3; c=boto3.Session(profile_name='admin', region_name='us-east-1').client('xray'); print(c.get_trace_segment_destination())"
   ```
2. **Destroy all `05_*` AWS resources back to `$0.00/hr`:**
   ```bash
   cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
   export AWS_PROFILE=admin
   terraform destroy -var-file="terraform.tfvars"
   ```
   *(Deletes NAT Gateway, ALB, WAFv2, ECS Fargate, AgentCore Runtime/Memory/Gateway, Lambda, Bedrock KB, S3, DynamoDB, ECR, ACM cert, and `ops-agent` DNS record — preserves your pre-existing root Route 53 Hosted Zone.)*

---

## 2. End-to-End Request & Observability Topology

This diagram maps the **data path** (left) alongside **exactly where you observe each hop in AWS** (right):

```mermaid
flowchart TD
    subgraph Edge["1. Public Edge Layer"]
        B["Browser\nhttps://ops-agent.<DOMAIN>"] --> R53["Route 53\nA-Alias -> ALB"]
        R53 --> ACM["ALB HTTPS :443\n(ACM TLS 1.3 Termination)"]
        ACM --> WAF["AWS WAFv2 Regional ACL\n(Rate Limit 100/5m + OWASP)"]
        WAF --> ALB["Application Load Balancer\n(lb_cookie sticky sessions -> :7860)"]
    end

    subgraph WebTier["2. Private VPC Web Tier (ECS Fargate + ADOT OTel)"]
        ALB -- "X-Amzn-Trace-Id" --> ECS["ECS Fargate Task (Container 2)\nDockerfile.ui (Gradio + Login Gate)\nopentelemetry-instrument (ADOT) + Server-Timing\n(Private Subnet, no public IP)"]
    end

    subgraph AgentTier["3. Serverless Agent Tier (AgentCore Runtime V2 + ADOT OTel)"]
        ECS -- "bedrock-agentcore:\nInvokeAgentRuntime\n(runtimeSessionId, runtimeUserId,\ntraceParent, traceId)" --> RT["Firecracker microVM (Container 1)\nDockerfile.agent (linux/arm64)\nStrands + opentelemetry-instrument (ADOT)"]
    end

    subgraph Backends["4. Grounded Data, Tools & State"]
        RT -- "bedrock:Retrieve" --> KB["Managed Bedrock KB\n(Titan Embed V2 + S3)"]
        RT -- "bedrock:Converse" --> LLM["Amazon Bedrock\nNova Lite"]
        RT -- "STM + LTM" --> MEM["AgentCore Memory\n/preferences/ & /facts/"]
        RT -- "MCP + SigV4" --> GW["AgentCore Gateway\n-> Lambda get_employee_record"]
        GW -- "GetItem RO" --> DDB["DynamoDB (5 Tables)\nemployees, pto_requests,\nexpense_claims, pending_actions, audit_log"]
        RT -- "HITL TransactWriteItems" --> DDB
    end

    subgraph Obs["Where You Observe Each Hop in AWS Console"]
        O_WAF["WAFv2 -> Sampled Requests"]
        O_ALB["EC2 -> Load Balancers -> Monitoring"]
        O_ECS["CloudWatch Logs: /ecs/northstar-ops-05-ui (trace_id)\n+ X-Ray Spans (OTLP/SigV4) + ECS Auto Scaling Alarms"]
        O_OTEL["CloudWatch GenAI Observability\n+ X-Ray Traces & Service Map\n+ /aws/bedrock-agentcore/runtimes/..."]
        O_Lfn["CloudWatch Logs:\n/aws/lambda/northstar-ops-05-get-employee-record\n+ Active X-Ray"]
        O_DDB["DynamoDB audit_log (trace_id) + Gradio Live Trace"]
    end

    WAF -.-> O_WAF
    ALB -.-> O_ALB
    ECS -.-> O_ECS
    ECS -.-> O_OTEL
    RT -.-> O_OTEL
    GW -.-> O_Lfn
    DDB -.-> O_DDB
```

---

## 3. End-to-End Trace Correlation Sequence (`Route 53` → `Browser Response`)

```mermaid
sequenceDiagram
    actor Browser as User Browser
    participant Edge as Route 53 + ALB SG + ACM + WAFv2 + ALB
    participant UI as ECS Fargate UI (ADOT OTel)
    participant Agent as AgentCore Runtime V2 (ADOT OTel)
    participant OTel as CloudWatch GenAI Obs. + X-Ray
    participant Tools as Bedrock KB + Nova Lite + Memory + MCP Lambda (Active X-Ray) + DDB

    Browser->>Edge: 1. DNS lookup ops-agent.DOMAIN -> TLS 1.3 HTTPS :443
    Note over Edge: ACM decrypts TLS 1.3, WAFv2 inspects HTTP, ALB mints ONE trace_id (X-Amzn-Trace-Id)
    Edge->>UI: 2. Forward plain HTTP :7860 + X-Amzn-Trace-Id inside Private VPC
    activate UI
    Note over UI: UI ADOT adopts SAME trace_id (span_id=AAAA), enforces APP_DEMO_USERS, attaches runtimeSessionId
    UI-->>OTel: Export UI span (OTLP/SigV4 -> X-Ray) + log trace_id in /ecs/northstar-ops-05-ui
    UI->>Agent: 3. InvokeAgentRuntime(runtimeSessionId, runtimeUserId, traceParent, traceId)

    activate Agent
    Note over Agent: AgentCore ADOT reads traceParent and inherits SAME trace_id (span_id=BBBB, parent=AAAA)
    Agent->>Tools: 4a. AgentCore Memory load (STM + LTM /preferences/ & /facts/)
    Agent->>Tools: 4b. Bedrock Converse (Nova Lite) -> toolUse: search_handbook_policy
    Agent->>Tools: 4c. Managed Bedrock KB retrieve() -> handbook chunks + S3 citations
    Agent->>Tools: 4d. MCP Gateway (SigV4) -> Lambda get_employee_record (Active X-Ray) -> DynamoDB GetItem
    Note over Tools: Lambda logs to /aws/lambda/northstar-ops-05-get-employee-record & emits X-Ray child span
    Agent->>Tools: 4e. Pure-Python compliance check + HITL PendingAction (or TransactWriteItems + audit_log with trace_id)
    Agent->>Tools: 4f. Bedrock Converse final reply + save STM turn (triggers async LTM)
    Agent-->>OTel: Export GenAI child spans (model latency, tokens, tool calls) to aws/spans + X-Ray + GenAI Obs.
    deactivate Agent

    Agent-->>UI: 5. JSON AgentResponse (reply + SAME trace_id & xray_trace_id + Live Trace + PendingAction)
    Note over UI: FastAPI middleware echoes SAME trace_id in Server-Timing header (traceparent desc 00-trace_id-span_id-01)
    UI-->>Edge: 6. Gradio response + Server-Timing header + Live Trace Panel (:7860)
    deactivate UI
    Edge-->>Browser: 7. Encrypted HTTPS :443 response delivered to client (DevTools Timing + UI Live Trace)
```

---

## 4. Hop-by-Hop AWS Console Verification & Explanation Guide

Use **Table 4A** to follow the **exact runtime request order** from DNS to DynamoDB, and **Table 4B** to open the **cross-cutting observability dashboards** that stitch those hops together:

### 4A. Request Data Path (Hops 1 → 9 in Exact Runtime Order)

| Hop | AWS Layer | AWS Console Click-Path (`us-east-1`) | Correlation Key / What to Look For | How to Explain It (1-Sentence Talking Point) |
| :---: | :--- | :--- | :--- | :--- |
| **1** | **DNS (Route 53)** | **Route 53 → Hosted zones → `<YOUR_DOMAIN>`** | `A` Alias record `ops-agent.<YOUR_DOMAIN>` pointing to ALB DNS name | *"Route 53 resolves our custom subdomain to the ALB via an Alias record; the root Hosted Zone is referenced read-only so teardown never touches it."* |
| **2** | **ALB + TLS 1.3 (ACM)** | **Certificate Manager (ACM) → Certificates** | `ops-agent.<YOUR_DOMAIN>` (`Status: Issued`, `In use: Yes`, DNS-validated) | *"The ALB uses the free, auto-renewing ACM certificate on listener `:443` to complete the TLS 1.3 handshake and decrypt the HTTPS request."* |
| **3** | **Firewall (WAFv2 on ALB)** | **WAF & Shield → Web ACLs → `northstar-ops-05-alb-waf` → Sampled requests** | Allowed/blocked requests by IP rate limit (100/5m), OWASP Common Rules, Known Bad Inputs | *"Once the ALB decrypts TLS 1.3, the attached AWS WAFv2 Web ACL inspects the plaintext HTTP headers, URI, and body—blocking bots, floods, and OWASP payloads (`403`) before forwarding to ECS."* |
| **4** | **ALB Routing & Stickiness** | **EC2 → Load Balancers → `northstar-ops-05-alb` → Monitoring & Target Groups** | `RequestCount`, `TargetResponseTime`, `HTTPCode_Target_2XX_Count`, healthy target on `:7860`, `lb_cookie` stickiness | *"For WAF-allowed requests, the ALB mints `X-Amzn-Trace-Id`, redirects HTTP 80 → HTTPS 443, and routes sticky (`lb_cookie`) Gradio sessions to our private VPC subnet on port 7860."* |
| **5** | **Web UI (ECS Fargate + ADOT)** | **ECS → `northstar-ops-05-ui-cluster` → `northstar-ops-05-ui-service`** & **CloudWatch Logs → `/ecs/northstar-ops-05-ui`** | Running `X86_64` task(s) in private subnet (no public IP), Target Tracking Auto Scaling (CPU/Mem > 80%), `ui_chat_completed trace_id=...` logs, `Server-Timing` header | *"The Gradio UI runs in private subnets under `opentelemetry-instrument` (ADOT), adopts the ALB `trace_id`, echoes it via `Server-Timing`, and forwards `traceParent` + `traceId` to AgentCore over IAM."* |
| **6** | **Agent Runtime (AgentCore V2 + ADOT)** | **Amazon Bedrock AgentCore → Agent runtime → `northstar_ops_05_agent`** & **CloudWatch Logs → `/aws/bedrock-agentcore/runtimes/...`** | Per-session `runtime-logs-ns-ops-...` stream auto-stamped with `[trace_id=... span_id=...]` + `otel-rt-logs` stream | *"Container 1 runs on ARM64 Firecracker microVMs via `opentelemetry-instrument` (ADOT), inheriting the UI's `trace_id` and orchestrating Strands Agents, Nova Lite, and Managed Bedrock KB."* |
| **7** | **AgentCore Memory (STM + LTM)** | **Amazon Bedrock AgentCore → Memory → `northstar_ops_05_memory`** | STM conversation events per `session_id` + extracted LTM records in `/preferences/E-102/` and `/facts/E-102/` | *"Short-term memory persists every turn immediately (`batch_size=1`), while background LTM strategies extract durable preferences and facts across new sessions."* |
| **8** | **MCP Gateway & Lambda** | **Amazon Bedrock AgentCore → Gateways** & **CloudWatch Logs → `/aws/lambda/northstar-ops-05-get-employee-record`** | `Invoked MCP tool=get_employee_record payload_keys=['employee_id']` + Active X-Ray child span | *"Employee lookups traverse AgentCore Gateway over SigV4-authenticated MCP into a dedicated read-only Python Lambda with Active X-Ray tracing."* |
| **9** | **Operational DB & Audit Trail** | **DynamoDB → Tables → `northstar-ops-05-*`** (or Gradio **Live DynamoDB State Inspector**) | `pending_actions` (`PENDING` → `APPROVED`/`REJECTED`), `pto_requests`/`expense_claims`, updated `employees` balance, and immutable `audit_log` keyed by `session_id`, `action_id`, and `trace_id` | *"Write tools never mutate business tables until human approval, then commit atomically via `TransactWriteItems` with an immutable audit record tied to the exact `session_id` and `trace_id`."* |

### 4B. Cross-Cutting Observability Views (AWS Console Click-Paths)

These three CloudWatch dashboards are **not** separate network hops—they are observability lenses that read telemetry shipped asynchronously from Hops 5, 6, and 8:

| Observability View | AWS Console Click-Path (`us-east-1`) | Filter / Correlation Key | What It Shows |
| :--- | :--- | :--- | :--- |
| **AWS X-Ray Traces & Service Map** | **CloudWatch → X-Ray traces → Traces** & **Service Map** | **X-Ray Trace ID** (`1-<first 8>-<last 24>`) | Full end-to-end millisecond waterfall & Service Map stitching **ECS Fargate UI → AgentCore Runtime → Bedrock → MCP Lambda (Active X-Ray) → DynamoDB** under ONE `trace_id`. |
| **CloudWatch GenAI Observability** | **CloudWatch → GenAI Observability → Bedrock AgentCore → `northstar_ops_05_agent`** | **Session ID** (`ns-ops-e-102-...`) | AI-specific view: multi-turn session timeline, Nova Lite input/output token counts, latency, Strands agent turns, and child tool spans (`gen_ai.*`). |
| **CloudWatch Logs Insights** | **CloudWatch → Logs → Logs Insights** | **OTel Trace ID** (`<32-hex>`) | Interleaved raw text logs across `/ecs/northstar-ops-05-ui`, `/aws/bedrock-agentcore/runtimes/...`, `/aws/lambda/...`, and `aws/spans` sorted by exact millisecond. |

---

## 5. Observability & Correlation IDs Explained (`Trace ID`, `Span ID`, `Session ID` & Domain IDs)

Think of the IDs tracked across `05_northstar_ops_agent` as a **zoom hierarchy**—from a **user across all time** down to a **single millisecond-level API call**:

```text
actor_id (E-102 — Marcus across ALL sessions forever)
 └── session_id / runtimeSessionId (ns-ops-e-102-f86a85f1... — ONE conversation / Firecracker microVM)
      ├── Turn 1: ALB X-Amzn-Trace-Id -> ONE OTel/X-Ray Trace ID #1 (1-675f1a2b-3c4d5e6f...) + AgentCore requestId (1321db45-...)
      │    └── Root Span (Span ID: 0000, Parent: ALB)  ECS Fargate UI (ADOT) -> echoes Server-Timing [Total: 4,260 ms]
      │         └── Child Span (Span ID: AAAA, Parent: 0000)  AgentCore POST /invocations (ADOT) [4,200 ms]
      │              ├── Grandchild Span (Span ID: BBBB, Parent: AAAA)  AgentCore Memory Load (STM + LTM)  [210 ms]
      │              ├── Grandchild Span (Span ID: CCCC, Parent: AAAA)  Bedrock Converse — Nova Lite Turn 1 [1,350 ms]
      │              ├── Grandchild Span (Span ID: DDDD, Parent: AAAA)  Tool: search_handbook_policy        [320 ms]
      │              │    └── Span (Span ID: EEEE, Parent: DDDD)  bedrock-agent-runtime:Retrieve
      │              ├── Grandchild Span (Span ID: FFFF, Parent: AAAA)  Tool: get_employee_record           [410 ms]
      │              │    └── Span (Span ID: GGGG, Parent: FFFF)  MCP Gateway -> Lambda (Active X-Ray) -> DDB
      │              └── Grandchild Span (Span ID: HHHH, Parent: AAAA)  Tool: submit_pto_request -> stages ACT-9f2c1b4a
      │                   └── Memory STM event_id (0000001797353088045#bf2ca7cf)
      └── Turn 2: User clicks "Approve & Commit" -> requestId + OTel/X-Ray Trace ID #2
           └── DynamoDB TransactWriteItems -> commits PTO-4a1e8c20 + immutable audit_id (AUD-2f8a6c11)
```

> **Architectural Note on Where the Trace Starts (Option 2 — Full End-to-End Propagation Enabled):**
> - **Route 53 (DNS)** is UDP DNS (no HTTP headers, cached by OS/ISP) and **ACM (TLS 1.3)** is pre-HTTP—neither can carry an HTTP `trace_id` (tracked via Route 53 Query Logs & ALB TLS metrics).
> - **ALB → ECS Fargate UI → AgentCore Runtime → Downstream:** ALB injects `X-Amzn-Trace-Id`, **Container 2 (`Dockerfile.ui`)** runs under `opentelemetry-instrument` (`aws-opentelemetry-distro`) to extract that `trace_id`, echoes W3C **`Server-Timing: traceparent;desc="00-<trace_id>-<span_id>-01"`** on HTTP responses, logs `[trace_id=...]` into `/ecs/northstar-ops-05-ui`, and passes `traceParent` + `traceId` directly into `bedrock-agentcore:InvokeAgentRuntime` so **Container 1**, **Bedrock**, **Memory**, **MCP Lambda (Active X-Ray)**, and **DynamoDB `audit_log`** all share **ONE unbroken `trace_id`**!

### Complete ID Reference Table

| ID | Format / Example | Generated By | Scope (1 per...) | Role & Where You See It |
| :--- | :--- | :--- | :--- | :--- |
| **`actor_id` / `employee_id`** | `E-102` | Gradio Login (`APP_DEMO_USERS`) | **User (forever)** | Isolates AgentCore **LTM** (`/preferences/E-102/`, `/facts/E-102/`), server-side BOLA checks, and DynamoDB rows. |
| **`session_id` / `runtimeSessionId`** | `ns-ops-e-102-<32-hex>` (45 chars, ≥33 req.) | Gradio UI (`app/client.py`) | **Conversation** | Pins 1 dedicated AgentCore microVM, groups **STM** turns, names the log stream (`runtime-logs-ns-ops-...`), groups **GenAI Observability → Sessions**, and links `pending_actions` / `audit_log`. |
| **`requestId`** | UUID (`1321db45-...`) | `BedrockAgentCoreApp` / AWS | **Single `/invocations` call** | Identifies one HTTP/API round-trip in `/aws/bedrock-agentcore/runtimes/...` logs. |
| **`Trace ID`** | 32-hex OTel / `1-<8-hex>-<24-hex>` X-Ray | **ALB** (`X-Amzn-Trace-Id`), adopted by **UI & AgentCore ADOT** *(or UI ADOT locally)* | **Single end-to-end turn** | Shared across **every** hop triggered by one turn (ALB → ECS UI → AgentCore → Bedrock → KB → MCP Lambda → DynamoDB) and echoed back to the browser in `Server-Timing`. Search one Trace ID in X-Ray / CloudWatch to view the full turn. |
| **`Span ID`** & **`Parent Span ID`** | 16-hex (`a1b2c3d4e5f60708`) | `opentelemetry-instrument` + Strands | **Single operation inside a Trace** | Each LLM call, `@tool`, KB `Retrieve`, or MCP call gets its own `Span ID` pointing to its caller's `Parent Span ID`. This tree builds the **X-Ray latency waterfall** and **Service Map**. |
| **`action_id`** | `ACT-<8-hex>` (`ACT-9f2c1b4a`) | `app/dynamodb_store.py` | **Staged HITL write** | Links the UI HITL Approve/Reject card to the `PENDING` checkpoint row in `pending_actions`. |
| **`request_id` / `claim_id`** | `PTO-<8-hex>` / `EXP-<8-hex>` | `app/dynamodb_store.py` | **Approved business record** | Created **only** inside atomic `TransactWriteItems` when the user clicks **Approve**. |
| **`audit_id`** | `AUD-<8-hex>` (`AUD-2f8a6c11`) | `app/dynamodb_store.py` | **HITL decision** | Immutable compliance record in `audit_log` tying `session_id`, `action_id`, `employee_id`, and `APPROVE`/`REJECT`. |
| **Memory `event_id`** | `0000001797...#bf2ca7cf` | AgentCore Memory | **Single STM event** | Individual user/assistant/tool message persisted in AgentCore STM (`batch_size=1`). |

### Concrete Example Flow — Tracing Marcus (`E-102`) Across Two Turns

Suppose Marcus signs into `https://ops-agent.<YOUR_DOMAIN>` (`actor_id = E-102`). Gradio creates one session ID **`ns-ops-e-102-f86a85f1...`**, and Marcus runs a 2-turn HITL PTO workflow:

```mermaid
flowchart TD
    Actor["actor_id = E-102 (Marcus)\nLTM: /preferences/E-102/ & /facts/E-102/"] --> Sess["session_id = ns-ops-e-102-f86a85f1...\n1 Firecracker microVM + CloudWatch log stream"]

    Sess --> T1["Turn 1: 'Check PTO & submit 2 days'\nTrace ID #1: 1-675f1a2b-...\nrequestId: 1321db45-..."]
    T1 --> S0["Root Span (Span: AAAA, Parent: none)\nPOST /invocations (4,200 ms)"]
    S0 --> S1["Span: BBBB (Parent: AAAA)\nAgentCore Memory Load (210 ms)"]
    S0 --> S2["Span: CCCC (Parent: AAAA)\nBedrock Nova Lite Turn 1 (1,350 ms)"]
    S0 --> S3["Span: DDDD (Parent: AAAA)\nMCP Tool: get_employee_record (410 ms)"]
    S3 --> S3a["Span: GGGG (Parent: DDDD)\nGateway -> Lambda -> DDB GetItem"]
    S0 --> S4["Span: HHHH (Parent: AAAA)\nHITL Tool: submit_pto_request\nStages action_id = ACT-9f2c1b4a (PENDING)"]

    Sess --> T2["Turn 2: Click 'Approve & Commit'\nTrace ID #2: 1-675f1a90-...\nrequestId: feb87be4-..."]
    T2 --> Commit["DynamoDB TransactWriteItems\n• pending_actions[ACT-9f2c1b4a] -> APPROVED\n• pto_requests[PTO-4a1e8c20] -> Put\n• employees[E-102].pto_balance -> 14.0 -> 12.0\n• audit_log[AUD-2f8a6c11] -> Put (session_id + ACT-9f2c1b4a)"]
```

### One-Sentence Summary (`Session ID` vs. `Trace ID` vs. `Span ID`)
- **`Session ID`** groups **multiple turns** in one conversation (memory & microVM scope).
- **`Trace ID`** tracks **one single turn** end-to-end across **ALB → ECS UI → AgentCore → Bedrock → MCP Lambda → DynamoDB**.
- **`Span ID`** (linked via **`Parent Span ID`**) measures **each individual step** inside that Trace so you can pinpoint latency, tokens, and errors down to the millisecond.

---

## 6. Hands-On Walkthrough: Trace One Single Chat Request End-to-End

Follow these 7 steps to trace **one single click** from your browser through every AWS layer and back:

1. **Browser DevTools (`F12 → Network`) & Gradio UI:**
   - Open `https://ops-agent.<YOUR_DOMAIN>`, sign in (e.g., `marcus`), and copy the **`Session ID`** (`ns-ops-e-102-...`).
   - Send one prompt. In **DevTools → Network → Timing**, inspect the **`Server-Timing: traceparent;desc="00-<TRACE_ID>-<SPAN_ID>-01"`** response header.
   - In the Gradio **Live Agent Execution Trace** panel, copy the **`OTel Trace ID`** (`<TRACE_ID>`) and **`X-Ray Trace ID`** (`1-<first 8>-<last 24>`).
2. **Edge Layer (Route 53 / WAFv2 / ALB):**
   - **WAFv2 → `northstar-ops-05-alb-waf` → Sampled requests:** Confirm `ALLOW` around your UTC minute.
   - **EC2 → Load Balancers → `northstar-ops-05-alb` → Monitoring:** Confirm `2XX` routing to your healthy ECS target.
3. **Interleaved UI + Agent Logs in CloudWatch Logs Insights:**
   - Select **both** `/ecs/northstar-ops-05-ui` and `/aws/bedrock-agentcore/runtimes/northstar_ops_05_agent-...-northstar_ops_05_endpoint` and run:
     ```sql
     fields @timestamp, @logStream, @message
     | filter @message like /<TRACE_ID>/
     | parse @message /trace_id=(?<trace_id>[0-9a-f]+)\s+span_id=(?<span_id>[0-9a-f]+)/
     | display @timestamp, @logStream, trace_id, span_id, @message
     | sort @timestamp asc
     | limit 200
     ```
4. **OpenTelemetry Span Tree in `aws/spans` (CloudWatch Logs Insights):**
   - Select log group **`aws/spans`** and run:
     ```sql
     fields @timestamp, name, kind, spanId, parentSpanId, durationNano/1000000 as duration_ms, status.code
     | filter traceId = "<TRACE_ID>"
     | sort startTimeUnixNano asc
     | limit 200
     ```
5. **Visual Waterfall & Service Map (X-Ray + GenAI Observability):**
   - **CloudWatch → X-Ray traces → Traces:** Filter by Trace ID **`1-<first 8>-<last 24>`** to view the unbroken waterfall (`ECS UI → AgentCore Runtime → Bedrock → MCP Lambda → DynamoDB`).
   - **CloudWatch → GenAI Observability → Bedrock AgentCore → `northstar_ops_05_agent`:** Filter by **`<SESSION_ID>`** to inspect tokens, prompts, and tool spans.
6. **Downstream Lambda & AgentCore Memory:**
   - **CloudWatch Logs → `/aws/lambda/northstar-ops-05-get-employee-record`:** Confirm `Invoked MCP tool=get_employee_record`.
   - **Bedrock AgentCore → Memory → `northstar_ops_05_memory`:** Confirm STM events + extracted LTM records (`/preferences/E-102/`, `/facts/E-102/`).
7. **DynamoDB Audit Trail:**
   - Open `northstar-ops-05-audit-log` (or Gradio's **Live DynamoDB State Inspector**) → verify the `audit_id` (`AUD-...`) row contains matching `session_id`, `action_id`, and `trace_id` inside `details_json`.

> **Screenshot Redaction Reminder:** Before saving any terminal log or AWS Console screenshot into `outputs/`, always blur/redact your **12-digit AWS Account ID**.

### Direct 1-Click AWS Console Shortcuts (`us-east-1`)
* **Open ONE X-Ray Trace (`1-...` ID from UI):** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#xray:traces/<XRAY_TRACE_ID>`
* **X-Ray Traces Query Page:** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#xray:traces/query`
* **X-Ray Trace Map (Service Map):** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#xray:service-map/map`
* **CloudWatch GenAI Observability (Bedrock AgentCore):** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#gen-ai-observability/agent-core`
* **CloudWatch Transaction Search (Enable / Disable):** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#application-signals:transaction-search`
* **CloudWatch Logs Insights:** `https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#logsV2:logs-insights`

### Quick Bash One-Liner (Prints Direct Console URLs + Queries for Any `trace_id`)
```bash
TRACE_ID="<32-hex-OTEL-TRACE-ID>"
XRAY_ID="1-${TRACE_ID:0:8}-${TRACE_ID:8}"
echo "X-Ray Trace:  https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#xray:traces/${XRAY_ID}"
echo "GenAI Obs:    https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#gen-ai-observability/agent-core"
echo "Logs Filter:  filter @message like /${TRACE_ID}/ | sort @timestamp asc"
echo "Spans Filter: filter traceId = \"${TRACE_ID}\" | sort startTimeUnixNano asc"
```
