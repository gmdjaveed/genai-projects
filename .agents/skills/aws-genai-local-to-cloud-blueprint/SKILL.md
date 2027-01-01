---
name: aws-genai-local-to-cloud-blueprint
description: >-
  Repeatable end-to-end engineering blueprint for building production-grade AWS GenAI
  applications (Bedrock, Strands Agents, AgentCore, ECS Fargate, DynamoDB, Lambda, Terraform)
  with Design-first docs and Mermaid diagrams, modular two-pass Terraform IaC, local PyCharm
  development via STS AssumeRole, zero-code-change AWS deployment, end-to-end OpenTelemetry
  traceability, full unit/integration/trajectory-eval testing, cost modeling, and $0 teardown.
---

# AWS GenAI Local-to-Cloud Engineering Blueprint

Follow this 7-phase playbook whenever starting or evolving a new AWS GenAI project in this repository.

---

## Phase 1 — Design-First Sign-Off (`DESIGN.md` + `IMPLEMENTATION_PLAN.md`)

Never write Terraform or Python code until the design is documented and approved:

1. **`DESIGN.md` (HLD + LLD):**
   - Functional & Non-Functional Requirements table.
   - **Mermaid Diagrams:** Production AWS Architecture (`flowchart TD`), End-to-End Request/Tool/HITL Sequence (`sequenceDiagram`), DynamoDB Logical ER Diagram (`erDiagram`), and IAM / Observability topology.
   - Exact **JSON payload contracts** shared identically between local HTTP and AWS runtime invocations.
   - **Defense-in-depth guardrails:** Deterministic pure-Python compliance rules (never rely on LLM math), Human-in-the-Loop (HITL) staging + atomic `TransactWriteItems`, `max_steps` loop breaker, and server-side actor/tenant isolation (BOLA protection via `BeforeToolCallEvent` + ownership checks).
   - **IAM least-privilege segregation** (separate role per component + dedicated local STS `workload-role`).
   - **FinOps Cost Table** separating hourly-while-deployed vs. `$0`-idle pay-as-you-go services.
2. **Single-Source-of-Truth Documentation Split (avoid duplicate competing runbooks!):**
   - **`IMPLEMENTATION_PLAN.md`:** The **only** linear, chronological step-by-step execution runbook (Steps 1 → 6, zero jumping between files), including Prerequisites, exact CLI commands, STS `~/.aws/config` + IAM policy snippets, versioned rollout (`TAG=v2`), and teardown.
   - **`infra/README.md`:** Pure **Terraform Infrastructure Reference** (`.tf` file map, variable placeholders, Pass-1 vs. Pass-2 toggles, `terraform output` consumers, cost/teardown guarantees, troubleshooting).
   - **`README.md`:** Short project landing page + day-to-day local dev/test cheatsheet.
   - **`documents/*_guide.md`:** Focused deep-dive reference guides with Mermaid diagrams (IAM & the 3 AWS service-to-service auth patterns—Identity-Based STS, Resource-Based Policy, Service-Linked Role—plus MCP, Memory, HTTPS/ACM, Gradio/SSE, and End-to-End Traceability).

---

## Phase 2 — Modular Two-Pass Terraform (`infra/`) & IAM Hygiene

1. **Two-Pass Provisioning Pattern:**
   - **Pass 1 (defaults: `deploy_agent_runtime = false`, `ui_desired_count = 0`):** Provisions base cloud stack (S3 + Managed Bedrock KB—avoiding expensive OpenSearch OCUs—On-Demand DynamoDB, Lambda, AgentCore Gateway & Memory, ECR repos with `force_delete = true`, VPC/NAT/ALB with separated perimeter controls `Route 53 (DNS) → ALB SG (L4) → ALB+ACM (TLS 1.3 decrypt) → WAFv2 (L7) → ALB sticky route → ECS SG + Private Subnets`, read-only `data "aws_route53_zone"`, and 7 least-privilege IAM roles).
   - **Pass 2 (`-var="deploy_agent_runtime=true" -var="ui_desired_count=1"`):** Activates serverless AgentCore Runtime + ECS Fargate UI + Target Tracking Auto Scaling *after* container images are built and pushed to ECR.
2. **Security & Secrets Hygiene:**
   - Commit only `terraform.tfvars.example` with placeholders (`<AWS_ACCOUNT_ID>`, `<YOUR_DOMAIN>`, `<DEMO_PASSWORD>`). Keep `terraform.tfvars` and `.env` strictly gitignored.
   - Use a **non-root admin CLI profile** (`export AWS_PROFILE=<admin-profile>`) for Terraform/ECR only.
   - Pin explicit `workload_assume_role_principals` in `terraform.tfvars` (with `:root` account-delegation fallback only when empty so `terraform apply` stays valid).
   - Always reference pre-existing Route 53 Public Hosted Zones read-only via `data "aws_route53_zone"` so `terraform destroy` **never** deletes root DNS.
3. **Known AWS First-Run Gotchas to Document:**
   - Managed Bedrock KB IAM propagation (~10s): retry `terraform apply` once if `Unable to verify the specified embedding model` appears on initial creation.
   - ACM DNS validation stuck >15m: check external domain registrar for stale DNSSEC `DS` records when Route 53 DNSSEC signing is `NOT_SIGNING`.

---

## Phase 3 — Single-Codebase Local-to-Cloud App (`APP_MODE=local` vs `APP_MODE=aws`)

Build **one unified codebase** that runs and debugs in PyCharm first and deploys to AWS with **zero code changes**:

1. **Configuration (`app/config.py`):**
   - Load `.env` with `load_dotenv(override=False)` so Terraform/container env vars always win in AWS.
   - In `APP_MODE=local`, authenticate via temporary STS `AssumeRole` (`AWS_PROFILE=<project>-workload` with `source_profile = <local-dev-profile>`, after `unset AWS_PROFILE` in shell). In `APP_MODE=aws`, use native IAM task/runtime roles (zero static keys).
2. **Decoupled 2-Container Transport (`app/client.py`):**
   - `APP_MODE=local` → `httpx.post("http://127.0.0.1:8080/invocations", ...)`
   - `APP_MODE=aws` → `boto3.client("bedrock-agentcore").invoke_agent_runtime(...)`
   - Always generate `runtimeSessionId` ≥ 33 characters.
3. **Bedrock & AgentCore Best Practices:**
   - Use `managedSearchConfiguration` (not `vectorSearchConfiguration`) for Managed Bedrock KBs.
   - Use `streaming=False` (`Converse`) with Amazon Nova Lite + clean underscore-only tool names (wrap hyphenated MCP Gateway tools while still delegating live to `mcp_client.call_tool_sync()`).
   - Pin compatible `bedrock-agentcore[strands-agents]` + `mcp<2.0.0` + `mcp-proxy-for-aws<2.0.0` in `requirements-agent.txt`.
   - Include an idempotent `scripts/seed_dynamodb.py` with a `--reset` flag (using least-privilege `DeleteItem`, not `BatchWriteItem`) for clean repeatable test/demo runs.

---

## Phase 4 — End-to-End Production Observability & Traceability

Implement **one unbroken `trace_id`** from `ALB → Web UI → Agent Runtime → Downstream`:

1. **Instrument Both Containers with ADOT (`aws-opentelemetry-distro`):**
   - Launch both `Dockerfile.agent` and `Dockerfile.ui` with `opentelemetry-instrument python -m ...`.
   - Configure ECS UI with `OTEL_PROPAGATORS=tracecontext,baggage,xray` and direct OTLP SigV4 export (`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://xray.<region>.amazonaws.com/v1/traces`) + X-Ray IAM permissions on `ui_task` and `lambda` (`tracing_config { mode = "Active" }`).
2. **Forward Propagation + Edge Response Header (`app/observability.py`, `app/client.py`, `app/ui.py`):**
   - **Forward (service-to-service):** Pass `traceParent` + `traceId` + `runtimeUserId` into `invoke_agent_runtime(...)` (and `traceparent` HTTP header locally). Grant both `InvokeAgentRuntime` and `InvokeAgentRuntimeForUser` in IAM.
   - **Return (edge → browser):** Attach W3C **`Server-Timing: traceparent;desc="00-<trace_id>-<span_id>-01"`** via FastAPI/Starlette middleware (modern W3C replacement for `traceresponse`) AND display `OTel Trace ID` + `X-Ray Trace ID` (`1-<8>-<24>`) in the UI Live Trace panel (essential for SSE streams).
   - **Audit Correlation:** Log `trace_id` + `session_id` in UI logs and persist `trace_id` in DynamoDB `audit_log.details_json`.

---

## Phase 5 — Testing Pyramid & Hybrid Trajectory Evals (`tests/`)

Always build all three tiers and verify before pushing containers:

1. **Fast Offline Unit Tests (`pytest -m "not integration" -v`, <10s, `$0`):**
   - Use `moto[dynamodb]` + local Markdown fallback.
   - Test every deterministic policy rule, HITL zero-write-before-approval, Reject leaves balances intact, Approve commits atomically + blocks duplicate approvals, `APP_DEMO_USERS` parsing, server-side BOLA cross-employee blocking, `max_steps`, and OTel trace helpers + `audit_log` `trace_id`.
2. **Live AWS Integration Tests (`pytest -m integration -v`):**
   - Run against real `us-east-1` Bedrock KB, LLM, MCP Gateway → Lambda, and DynamoDB (clean up staged HITL actions via `REJECT` so seeded balances stay intact).
3. **Golden Trajectory + LLM-as-a-Judge Scorecard (`tests/eval_trajectory.py`):**
   - Define scenarios in `eval_trajectory.json` checking `expected_status`, `expected_tools`, `expected_facts`, `expected_any_facts`, and `forbidden_facts`.
   - Print clear per-scenario banners and explicit failure reasons (`missing_facts`, `missing_tools`, `forbidden_hits`).
   - Support `--with-judge` using a stronger Bedrock judge model (e.g., `amazon.nova-pro-v1:0`).

---

## Phase 6 — Containerization, Versioned Rollout & Live Verification

1. **Multi-Arch Containers:**
   - Agent container (`Dockerfile.agent`): `docker buildx build --platform linux/arm64 ... --push .` (required for AgentCore Runtime).
   - UI container (`Dockerfile.ui`): `docker buildx build --platform linux/amd64 ... --push .` (for ECS Fargate `X86_64`).
2. **Versioned Rollouts:** Use explicit image tags (`TAG=v2`, `v3`) passed via `-var="agent_image_tag=${TAG}" -var="ui_image_tag=${TAG}"` so both AgentCore Runtime and ECS Fargate cleanly roll out updates.
3. **Live Cloud Checks:** Verify HTTPS padlock, multi-user login & BOLA isolation, HITL atomic commit, cross-session LTM recall, ECS Auto Scaling, WAFv2 sampled requests, X-Ray trace waterfall, and CloudWatch GenAI Observability. Blur 12-digit AWS account IDs before saving screenshots in `outputs/`.

---

## Phase 7 — Zero-Cost Teardown, Cost Model & Presentation Deck

1. **Zero-Cost Teardown (`$0.00/hr`):**
   - Disable CloudWatch Transaction Search (`xray.update_trace_segment_destination(Destination='XRay')`) and confirm `Status='ACTIVE'`.
   - Run `terraform destroy -var-file="terraform.tfvars"`.
   - Verify via read-only AWS CLI: `0` NAT Gateways, `0` Elastic IPs, `0` ALBs, `0` WAFv2 Web ACLs, and pre-existing root Route 53 Hosted Zone preserved intact.
2. **Executive Artifacts:**
   - Generate a formula-driven **Excel cost workbook** (`documents/*_aws_cost_estimate.xlsx`) comparing *Turned Off*, *Deployed Idle (Pass 1)*, and *Low-Capacity Running (Pass 2)* by SKU, Pricing Type, and Service.
   - Generate a **Presentation Slide Deck** in both Marp Markdown (`documents/presentation_deck.md`) and cross-platform PowerPoint (`documents/*_presentation.pptx` via `python-pptx`) summarizing problem, requirements, architecture, flows, security, observability, evals, cost, and a 5-minute live demo script.
   - Generate a **Codebase Architecture & Walkthrough Guide** (`documents/codebase_architecture_and_walkthrough_guide.md`) with Mermaid module/execution/exception diagrams, Local PyCharm (`APP_MODE=local`) vs. AWS (`APP_MODE=aws`) vs. offline mocked-test breakdowns, and a Python-to-Java quick-reference table for fast team onboarding.
