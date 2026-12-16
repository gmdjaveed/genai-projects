# Gradio SPA, Per-Request SSE Streaming & Scaling Architecture — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains how **Gradio** works under the hood compared to classic server-rendered **HTML/JSP**, why clicking **Send** flows `Browser → WAFv2 → ALB → ECS Fargate UI → AgentCore Runtime` (never `ALB → AgentCore` directly), how Gradio's **per-request Server-Sent Events (SSE)** lifecycle works with **ALB `lb_cookie` sticky sessions**, and how our decoupled 2-container contract scales to millions of users by swapping the frontend without touching the agent backend.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../app/ui.py`](../app/ui.py), [`../app/client.py`](../app/client.py), [`../infra/ecs_ui.tf`](../infra/ecs_ui.tf), and [`../infra/network_alb.tf`](../infra/network_alb.tf).

---

## 1. Gradio vs. Classic HTML/JSP vs. Hyperscale Frontend

| Dimension | Classic HTML / JSP (Spring MVC) | Gradio 5/6 (`Container 2` in `05_*`) | Hyperscale SPA (Millions of Users, e.g. ChatGPT) |
| :--- | :--- | :--- | :--- |
| **Rendering Model** | Server renders a full new HTML page on every form `POST` (full browser reload) | **Single-Page App (SPA):** Svelte JS frontend + FastAPI Python backend; browser downloads JS once and updates DOM without reloading | Static **React / Next.js** on **S3 + CloudFront** calling stateless REST/streaming APIs |
| **Chat Submit Transport** | Synchronous `POST` waiting for full HTML response | Two AJAX calls: `POST /gradio_api/queue/join` + short-lived **SSE** `GET /gradio_api/queue/data` | Short-lived HTTP/2 `fetch` stream (`ReadableStream` / SSE) |
| **Idle Open Connections** | 0 | **0** (SSE stream closes immediately after `process_completed`) | **0** (CDN serves static assets; API stream opens only while tokens arrive) |
| **Session State Location** | Server HTTP Session (Tomcat/Redis) | In-memory Python RAM (`gr.State` + queue) inside the ECS container | Externalized (**Redis / DynamoDB / AgentCore Memory**) — 100% stateless API tier |
| **ALB Sticky Sessions** | Required unless session is externalized | **Required (`lb_cookie`)** so `/queue/join` and `/queue/data` hit the same ECS task | **Not required** (any backend instance can serve any request) |
| **Best Fit** | Traditional multi-page web apps | Internal tools, prototypes, live demos (tens to hundreds of concurrent users) | Millions of concurrent public users |

---

## 2. Two-Phase Request Flow: Initial Page Load vs. Clicking `Send`

Two key architectural facts govern traffic in `05_northstar_ops_agent`:
1. **DNS Caching on Submit:** On the initial visit to `https://ops-agent.<YOUR_DOMAIN>`, your browser queries **Route 53** to resolve the ALB IP and caches it. Subsequent clicks on **Send** reuse the cached ALB IP directly (skipping Route 53).
2. **Why Traffic Always Flows `ALB → ECS Fargate UI → AgentCore Runtime` (Never `ALB → AgentCore` Directly):**
   - An **ALB** only forwards HTTP to VPC Target Groups (our ECS Fargate `:7860` tasks)—it cannot sign AWS IAM SigV4 API requests to Bedrock AgentCore.
   - The **browser holds zero AWS credentials**. The **ECS Fargate UI Task** holds the least-privilege `northstar-ops-05-ui-task-role`, validates the logged-in persona (`APP_DEMO_USERS`), and calls `boto3.client("bedrock-agentcore").invoke_agent_runtime(...)` outbound via the **NAT Gateway** to AWS's Bedrock AgentCore endpoint.

```mermaid
sequenceDiagram
    actor Browser as Browser (Gradio SPA JS)
    participant R53 as Route 53 (DNS)
    participant ALB as WAFv2 + ALB (:443 TLS 1.3)
    participant UI as ECS Fargate UI (:7860)
    participant AC as AgentCore Runtime V2 (Container 1)

    Note over Browser,UI: PHASE 1 — Initial Page Load (user types https://ops-agent.<YOUR_DOMAIN>)
    Browser->>R53: 1. DNS lookup -> returns ALB Public IP (cached in browser/OS)
    Browser->>ALB: 2. HTTPS GET / (ACM TLS 1.3 termination + WAFv2 inspection)
    ALB->>UI: 3. Forward HTTP :7860 inside Private VPC (ALB sets AWSALB sticky cookie)
    UI-->>Browser: 4. Returns Gradio SPA HTML + JS bundle (and Multi-User Login Gate)

    Note over Browser,AC: PHASE 2 — User Clicks "Send" (DNS cached -> skips Route 53!)
    Browser->>ALB: 5. HTTPS POST /gradio_api/queue/join (submits prompt -> returns event_id)
    ALB->>UI: 6. Sticky-routed via AWSALB cookie to SAME ECS Fargate task (:7860)
    Browser->>ALB: 7. HTTPS GET /gradio_api/queue/data (opens per-request SSE stream)
    ALB->>UI: 8. Sticky-routed to SAME ECS Fargate task (:7860)
    UI->>AC: 9. IAM-signed InvokeAgentRuntime (via NAT Gateway -> AWS API)
    Note over AC: Strands + Nova Lite + Managed KB + STM/LTM Memory + MCP Lambda + DynamoDB
    AC-->>UI: 10. Returns JSON AgentResponse (reply + Live Trace + PendingAction)
    UI-->>ALB: 11. Pushes process_completed JSON over SSE and CLOSES the SSE stream
    ALB-->>Browser: 12. Browser JS updates Chat, Live Trace & HITL Card (no page reload)
```

---

## 3. Per-Request SSE Lifecycle & Why Sticky Sessions Matter Under Auto Scaling

### How SSE (Server-Sent Events) Works Under the Hood
A common misconception is that the server opens a new connection back to the browser's IP to push the answer. In reality, **the server can never initiate an inbound connection to a browser** (which sits behind a home/corporate NAT router and firewall). Instead, **the browser initiates both HTTP connections**:

1. **Connection 1 (`POST /gradio_api/queue/join`):** Browser submits the prompt + `session_hash`, receives `200 OK {"event_id": "..."}`, and Connection 1 closes.
2. **Connection 2 (`GET /gradio_api/queue/data?session_hash=...` — `Content-Type: text/event-stream`):** Browser immediately opens Connection 2 and **keeps it open listening** (like staying on the phone line while your order is prepared).
3. **Server pushes events down that same open socket:** `data: {"msg": "process_starts"}` (UI spinner) → `data: {"msg": "process_completed", ...}` (final LLM reply + trace JSON).
4. **Immediate close:** As soon as `process_completed` is delivered (~3–6s), Connection 2 closes—so an idle user reading the screen holds **0 open SSE connections**.

> **Edge Packet Order Note:** On every HTTPS call, the exact order at the AWS edge is **`Route 53 (DNS → ALB IP)` → `ALB + ACM (TLS 1.3 decrypt on :443)` → `AWS WAFv2 (inspect decrypted HTTP)` → `ALB (sticky route to ECS :7860)`**. TLS termination must happen before WAFv2 because WAF cannot inspect encrypted bytes.

When ECS Fargate scales out (e.g., `1 → 3` running UI tasks):

1. **Why `lb_cookie` Stickiness Is Configured in [`infra/network_alb.tf`](../infra/network_alb.tf):**
   - Connection 1 (`POST /gradio_api/queue/join`) places the user's request into Python memory on **Task A**, and milliseconds later Connection 2 (`GET /gradio_api/queue/data`) asks for that `event_id`'s result.
   - Without ALB `lb_cookie` stickiness, round-robin routing could send Connection 2 to **Task B** (which doesn't have Task A's in-memory `event_id` or `gr.State`), breaking the chat turn.
2. **Why Response Headers Behave Differently on SSE:**
   - On a standard REST API `POST`, HTTP response headers are written when the handler finishes.
   - On Gradio's `/gradio_api/queue/data` SSE stream, HTTP response headers flush **immediately when Connection 2 opens** (before the LLM finishes). That is why returning `trace_id` / `xray_trace_id` inside the **`AgentResponse` JSON payload** (rendered in the Live Agent Execution Trace panel) is essential alongside any HTTP `X-Trace-Id` response headers.

---

## 4. Scaling to Millions of Users: Swapping Only Container 2

Because `05_northstar_ops_agent` cleanly separates the **Web Presentation Tier (Container 2)** from the **Serverless Agent Execution Tier (Container 1)** behind a strict JSON contract (`ChatRequest` / `ConfirmRequest` → `AgentResponse`), you can scale from an internal demo to millions of users **without changing a single line of Container 1**:

```mermaid
flowchart LR
    subgraph Demo["Current Demo Web Tier (Dozens-Hundreds Users)"]
        U1["Browser"] --> ALB1["WAFv2 + ALB (lb_cookie)"] --> G["ECS Fargate: Gradio UI\n(Container 2)"]
    end

    subgraph Scale["Hyperscale Web Tier (Millions of Users)"]
        U2["Browser / Mobile App"] --> CF["CloudFront + S3\n(Static React / Next.js)"]
        U2 --> APIGW["WAFv2 + API Gateway / ALB\n(Stateless, No Sticky Sessions)"]
        APIGW --> API["Stateless API Fleet\n(FastAPI / Go / Lambda Streaming)\nEchoes X-Trace-Id Header"]
    end

    subgraph SharedBackend["Unchanged Agentic Backend (Container 1 — Scales Per Session)"]
        AC["Bedrock AgentCore Runtime V2\n(1 Firecracker microVM per Session)\nStrands + Nova Lite + KB + Memory + MCP + DDB"]
    end

    G -- "InvokeAgentRuntime\n(Same JSON Contract)" --> AC
    API -- "InvokeAgentRuntime\n(Same JSON Contract + traceParent)" --> AC
```

### Summary Takeaways
- **Gradio** is a fast, Python-native SPA with per-request SSE (0 idle connections), ideal for prototypes, demos, and internal apps.
- **Traffic on Submit** skips Route 53 (cached DNS) and always flows `WAFv2 → ALB (sticky) → ECS UI → AgentCore Runtime` so the browser never needs AWS credentials.
- **For millions of users**, replace only Container 2 (Gradio) with `CloudFront + React/Next.js + Stateless API` (no sticky sessions, full `X-Trace-Id` response headers + `traceParent` propagation) while keeping **Container 1 (AgentCore Runtime V2)** and all AWS backends 100% untouched.
