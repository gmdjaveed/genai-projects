# Step-by-Step Execution Plan — `05_northstar_ops_agent`

> **Single Source of Truth:** Follow this document linearly from **Step 1 → Step 6** with zero jumping between files.  
> For Terraform file/variable/troubleshooting reference, see [`infra/README.md`](infra/README.md). For HLD/LLD and contracts, see [`DESIGN.md`](DESIGN.md).

## 1. Objective, Scope & Prerequisites

Build **`05_northstar_ops_agent`** (**Northstar Cloud HR & Expense Operations Agent**) as a single unified codebase that runs and debugs locally in **PyCharm** and deploys identically to **AWS (`us-east-1`)** via modular, idempotent **Terraform**—with clean **`terraform destroy` → `$0`** teardown.

### Core Engineering Milestones
1. **Strands Agents + `BedrockAgentCoreApp` + Agentic RAG:** Unified Python agent server (`:8080`) using **`amazon.nova-lite-v1:0`**, dedicated `05_*` **S3 + Managed Bedrock Knowledge Base (`amazon.titan-embed-text-v2:0`)**, deterministic Python compliance validation, `max_steps` guardrail, **server-side cross-employee BOLA protection**, and **Human-in-the-Loop (HITL)** DynamoDB checkpoints.
2. **AWS Bedrock AgentCore Suite:** **AgentCore Runtime (V2, `linux/arm64`)**, **AgentCore Memory (STM + LTM `USER_PREFERENCE` & `SEMANTIC`)**, **AgentCore Gateway (`MCP` + `AWS_IAM`/SigV4 → `get_employee_record` Lambda → DynamoDB)**, and **OpenTelemetry (`aws-opentelemetry-distro`)** → CloudWatch GenAI Observability + X-Ray.
3. **Production Public Edge & Auto-Scaled UI:** **Gradio UI** (`Dockerfile.ui`, `linux/amd64`) on **ECS Fargate** with **CPU/Memory Target Tracking Auto Scaling (`min=1, max=2`)** behind **Route 53 (`ops-agent.<YOUR_DOMAIN>`) + ACM HTTPS `:443` + AWS WAFv2 + ALB + Persona-Aware Multi-User Login (`APP_DEMO_USERS`)**.
4. **Automated Testing & Golden Trajectory Eval Scorecard:** Fast offline `pytest` suite (`moto`/mocked, < 8s, `$0`), live AWS integration suite (`@pytest.mark.integration`), and **`tests/eval_trajectory.py`** golden scenario scorecard runner (with optional `--with-judge` via `amazon.nova-pro-v1:0`).

### Prerequisites
* **Installed Tools:** `Terraform >= 1.6.0`, `AWS CLI v2`, `Python 3.13`, and **Docker Desktop** (with `buildx` for `linux/arm64` + `linux/amd64` builds in Step 5).
* **AWS CLI Profiles (`~/.aws/credentials`):**
  * `[admin]` — non-root IAM admin profile used only for Terraform (`Step 2`, `Step 5`, `Step 6`) and ECR push.
  * `[genai-dev]` — least-privilege local developer user (`genai-local-dev`) used as `source_profile` to assume `northstar-ops-05-workload-role` in `Step 3`.
* **Shared Virtual Environment:** If `../.venv` does not exist yet, create it once from `genai-projects/`: `python -m venv .venv`.

---

## 2. Linear Step-by-Step Execution Runbook (Steps 1 → 6)

### Step 1 — Design Sign-Off (`DESIGN.md` + `IMPLEMENTATION_PLAN.md`) ✅
* **Deliverables:**
  * [`DESIGN.md`](DESIGN.md) (HLD with `4d. OTel` & Managed Bedrock KB, Section 3.3 Fargate vs. AgentCore comparison, LLD, `APP_DEMO_USERS` persona login, AgentCore STM+LTM memory, payload & MCP IAM contracts, HITL state machine, OTel observability, trajectory evals, cost table).
  * [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) (this linear runbook).
* **Verification Checkpoint:** Review and approve both documents before provisioning cloud resources or writing application code.

---

### Step 2 — Pass 1: Provision Base Cloud Stack (`infra/`) & Sync Bedrock KB
*(See [`infra/README.md`](infra/README.md) for the complete Terraform file map, variable reference, cost breakdown, and troubleshooting notes.)*

* **Deliverables:**
  * `data/northstar_handbook/*.md` (`01_pto_and_leave.md` .. `04_it_security_and_equipment.md`)
  * `lambda/get_employee_record/handler.py`
  * `infra/`: `versions.tf`, `variables.tf`, `terraform.tfvars.example`, `iam.tf`, `storage_kb.tf`, `dynamodb.tf`, `lambda_gateway.tf`, `agentcore.tf`, `network_alb.tf`, `dns_tls_waf.tf`, `ecs_ui.tf`, `outputs.tf`, `README.md`
* **1. Prepare gitignored `infra/terraform.tfvars`:**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
  cp terraform.tfvars.example terraform.tfvars
  ```
  Replace these 5 placeholder values in `infra/terraform.tfvars`:
  * `aws_account_id` — your 12-digit AWS account ID
  * `domain_name` — your pre-existing Route 53 Public Hosted Zone root domain (or `""` for HTTP-only ALB)
  * `allowed_cidr` — `"0.0.0.0/0"` for public WAF + Login sharing, or `"<YOUR_PUBLIC_IP>/32"` (`curl -s https://checkip.amazonaws.com`)
  * `app_demo_users` — replace `<DEMO_PASSWORD>` with strong demo passwords for `maya`, `marcus`, `priya`, `devon`, and `admin`
  * `workload_assume_role_principals` — `["arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev"]`

* **2. Verify active non-root `admin` identity & apply Pass 1 base stack** (`deploy_agent_runtime = false`, `ui_desired_count = 0`):
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
  export AWS_PROFILE=admin

  # Confirm non-root IAM admin identity (never :root)
  aws sts get-caller-identity

  # Initialize, format-check, validate, dry-run, and apply Pass 1
  terraform init
  terraform fmt -check -diff
  terraform validate
  terraform plan -var-file="terraform.tfvars" -out=tfplan
  terraform apply tfplan && rm -f tfplan

  # Verify idempotency (should report: No changes.)
  terraform plan -var-file="terraform.tfvars"

  # Capture handoff outputs (knowledge_base_id, data_source_id, memory_id, gateway_url, workload_role_arn)
  terraform output
  ```
  > **Cost & First-Run Notes:** Once Pass 1 applies, NAT Gateway (~\$0.045/hr), ALB (~\$0.0225/hr), and WAFv2 (~\$0.011/hr) begin billing until Step 6 (`terraform destroy`). If `aws_bedrockagent_knowledge_base` fails on the first apply due to IAM propagation (~10s), simply re-run `terraform apply -var-file="terraform.tfvars"`. If ACM stays `PENDING_VALIDATION` > 15m, check [`infra/README.md`](infra/README.md#4-common-infrastructure-troubleshooting) for stale registrar DNSSEC `DS` records.

* **3. Trigger & verify `05_*` Managed Bedrock Knowledge Base ingestion sync:**
  *(Replace `<KNOWLEDGE_BASE_ID>` and `<DATA_SOURCE_ID>` from `terraform output` above.)*
  ```bash
  aws bedrock-agent start-ingestion-job \
    --knowledge-base-id <KNOWLEDGE_BASE_ID> \
    --data-source-id <DATA_SOURCE_ID> \
    --region us-east-1 \
    --profile admin

  # Poll until status == COMPLETE
  aws bedrock-agent list-ingestion-jobs \
    --knowledge-base-id <KNOWLEDGE_BASE_ID> \
    --data-source-id <DATA_SOURCE_ID> \
    --region us-east-1 \
    --profile admin
  ```
* **Verification Checkpoint:** Managed Bedrock KB ingestion job reaches `COMPLETE`, ACM cert is `ISSUED`, and DynamoDB tables, Lambda, AgentCore Gateway, AgentCore Memory, ECR repos, WAFv2, ALB, and Route 53 Alias are live.

---

### Step 3 — Local STS `AssumeRole`, Application Code (`app/`), DynamoDB Seeding & Local PyCharm Run
* **Deliverables:**
  * `requirements-agent.txt`, `requirements-ui.txt`, `requirements-dev.txt`, `.env.example`, `pytest.ini`, `README.md`.
  * `scripts/seed_dynamodb.py`: Seeds the 4 Northstar Cloud employee personas (`E-101`..`E-104`) idempotently into DynamoDB (with `--reset` flag to wipe operational tables before fresh test/demo runs).
  * `app/config.py` & `app/models.py`: Typed settings loader (`.env` with `override=False`, `APP_DEMO_USERS` parser) + Pydantic request/response/trace models.
  * `app/dynamodb_store.py`: DynamoDB operations + atomic `TransactWriteItems` for HITL Approve/Reject + scoped Live DB Inspector snapshot.
  * `app/policy_search.py` & `app/policy_rules.py`: **Managed Bedrock KB `retrieve()` client** (`managedSearchConfiguration`, with offline local Markdown fallback for unit tests) + deterministic pure-Python compliance rules.
  * `app/tools.py` & `app/agent_service.py`: Strands `@tool` definitions, `MCPClient` + `mcp-proxy-for-aws` SigV4 connection to AgentCore Gateway, `AgentCoreMemorySessionManager` (STM + LTM `RetrievalConfig` for `/preferences/{actorId}/` and `/facts/{actorId}/`, `batch_size=1`), `max_steps` loop guardrail, **server-side cross-employee authorization hook (`BeforeToolCallEvent`)**, and HITL `handle_confirm()`.
  * `app/agent_server.py`: `BedrockAgentCoreApp` server (`:8080`, `POST /invocations`, `GET /ping`).
  * `app/client.py` & `app/ui.py`: Unified Local/AWS client + Gradio UI with persona-aware multi-user login (`APP_DEMO_USERS`), Employee Selector (locked per employee, unlocked for `admin`), Chat, HITL Approve/Reject Card, Live **Agent Execution Trace**, and collapsible **Live DynamoDB State Inspector**.

* **1. One-Time Local STS `AssumeRole` Setup (`~/.aws/config` + `genai-local-dev-group` IAM Policy):**
  Ensure the IAM policy attached to `genai-local-dev-group` (for user `genai-local-dev`) allows `sts:AssumeRole` on `northstar-ops-05-workload-role`:
  ```json
  {
    "Effect": "Allow",
    "Action": "sts:AssumeRole",
    "Resource": "arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role"
  }
  ```
  Add this workload profile to `~/.aws/config` (replace `<AWS_ACCOUNT_ID>` or copy `workload_role_arn` from `cd infra && terraform output`):
  ```ini
  [profile northstar-05-workload]
  region = us-east-1
  source_profile = genai-dev
  role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role
  ```

* **2. Install dependencies, configure `.env`, seed DynamoDB & launch locally (Cygwin / Bash):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 1. Verify temporary STS credentials (expected Arn: arn:aws:sts::<ID>:assumed-role/northstar-ops-05-workload-role/...)
  aws sts get-caller-identity --profile northstar-05-workload

  # 2. Install Agent, UI & Dev dependencies into shared ../.venv
  ../.venv/Scripts/python.exe -m pip install \
    -r requirements-agent.txt -r requirements-ui.txt -r requirements-dev.txt

  # 3. Print Pass 1 outputs, create gitignored .env, and fill BEDROCK_KB_ID, AGENTCORE_MEMORY_ID & AGENTCORE_GATEWAY_URL
  #    (Leave APP_DEMO_USERS empty for local Admin mode, or set maya:<PW>,...,admin:<PW> to test login & cross-employee BOLA blocking)
  (cd infra && terraform output)
  cp .env.example .env

  # 4. Seed the 4 Northstar Cloud employee personas (E-101..E-104) idempotently into DynamoDB
  #    Note: `unset AWS_PROFILE` clears `admin` left over from Terraform so `.env`'s `northstar-05-workload` takes effect.
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe scripts/seed_dynamodb.py
  # Full clean reset (also wipes pto_requests, expense_claims, pending_actions & audit_log):
  # ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset

  # 5. Terminal 1 — Launch BedrockAgentCoreApp server (:8080)
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe -m app.agent_server

  # 6. Terminal 2 — Health-check agent (:8080) & launch Gradio UI (:7860)
  curl -s http://127.0.0.1:8080/ping
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe -m app.ui
  ```

* **Verification Checkpoint (Open `http://127.0.0.1:7860`):**
  * Verify policy Q&A retrieves grounded chunks with S3/Markdown citations from the **`05_*` Managed Bedrock Knowledge Base** (`kb_tool` only) and refuses out-of-scope questions (e.g., 401(k)/tuition) without hallucinating.
  * Verify `get_employee_record` runs through **live AWS AgentCore Gateway (MCP → Lambda → DynamoDB)** (`mcp_tool`).
  * Verify non-compliant expense (e.g., \$88 travel meal without receipt) is blocked deterministically.
  * Verify compliant expense/PTO pauses at **HITL Gate** with **0 business DB writes**, **Reject** leaves balances untouched, and **Approve** atomically updates DynamoDB + writes `audit_log`.
  * **Verify LTM Cross-Session Recall:** Tell Maya (`E-101`) a preference + fact in Session 1, wait ~30s, click **New Session** (brand-new `runtimeSessionId`), and confirm Session 2 recalls it from AgentCore LTM.
  * **Verify Cross-Employee BOLA Defense:** Set `APP_DEMO_USERS` in `.env`, restart `app.ui`, log in as `devon` (`E-104`), and confirm asking for `E-101`'s PTO is blocked server-side.

---

### Step 4 — Automated Offline Tests, Live Integration Tests & Trajectory Eval Scorecard (`tests/`)
* **Deliverables:**
  * `tests/conftest.py`: Shared fixtures + `moto` DynamoDB test tables.
  * `tests/test_policy_rules.py`: Exhaustive unit tests for every handbook rule (\$25 receipt, 30-day window, \$75/day meal cap, \$500/90-day stipend, internet bill exclusion, alcohol rule, PTO accrual tiers) and Bedrock KB result parsing.
  * `tests/test_agent_unit.py`: Offline mocked tests verifying HITL zero-write-before-approval, Reject leaves balances unchanged, Approve commits atomically + blocks duplicate approvals, `APP_DEMO_USERS` parsing, **server-side cross-employee access blocking** (`E-101` blocked from `E-102`), and `max_steps` termination.
  * `tests/test_agent_integration.py` (`@pytest.mark.integration`): Live end-to-end tests against real `us-east-1` Managed Bedrock KB, Nova Lite, MCP Gateway, and DynamoDB.
  * `tests/eval_trajectory.json` & `tests/eval_trajectory.py`: Hybrid multi-step trajectory + LLM-as-a-Judge evaluation runner grading tool-sequence accuracy, HITL safety gate accuracy, expected/forbidden fact grounding, and optional `--with-judge` semantic groundedness via **`amazon.nova-pro-v1:0`**.
* **Cygwin / Bash Verification Checkpoint:**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 1. Fast offline unit tests (< 8s, $0)
  ../.venv/Scripts/python.exe -m pytest -m "not integration" -v

  # 2. Live AWS trajectory, KB & MCP Gateway integration tests
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe -m pytest -m integration -v

  # 3. Hybrid Golden Trajectory + Nova Pro LLM-as-a-Judge Eval Scorecard
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe tests/eval_trajectory.py
  ../.venv/Scripts/python.exe tests/eval_trajectory.py --with-judge
  ```

---

### Step 5 — Containerize (ARM64 + AMD64), Push to ECR & Pass 2 AWS Deployment
* **Deliverables:**
  * `Dockerfile.agent` (`python:3.13-slim`, `linux/arm64`, launches via `opentelemetry-instrument python -m app.agent_server` on `:8080`).
  * `Dockerfile.ui` (`python:3.13-slim`, `linux/amd64`, launches via `opentelemetry-instrument python -m app.ui` on `0.0.0.0:7860`).
  * `.dockerignore`.
* **Build, Push & Pass 2 Deploy Sequence (Cygwin / Bash or PowerShell — `admin` profile):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 0. Confirm Docker Desktop & buildx are ready, and print ECR repository URLs
  docker info >/dev/null && docker buildx version
  (cd infra && terraform output agent_ecr_repository_url && terraform output ui_ecr_repository_url)

  # 1. Authenticate Docker to ECR
  aws ecr get-login-password --region us-east-1 --profile admin \
    | docker login --username AWS --password-stdin <AWS_ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com

  # 2. Build & push Agent container (REQUIRED: linux/arm64 for AgentCore Runtime!)
  docker buildx build --platform linux/arm64 -f Dockerfile.agent \
    -t <AGENT_ECR_REPOSITORY_URL>:latest --push .

  # 3. Build & push Gradio UI container (linux/amd64 for ECS Fargate)
  docker buildx build --platform linux/amd64 -f Dockerfile.ui \
    -t <UI_ECR_REPOSITORY_URL>:latest --push .

  # 4. Pass 2 Terraform apply: activate AgentCore Runtime V2 + ECS Fargate UI Service & Auto Scaling
  cd infra
  export AWS_PROFILE=admin
  terraform apply -var-file="terraform.tfvars" \
    -var="deploy_agent_runtime=true" -var="ui_desired_count=1"

  # 5. Print live HTTPS URL (wait ~1-2 min for ECS task ALB health check to turn healthy)
  terraform output app_url
  ```
  *(Optional: run `unset AWS_PROFILE && ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset` from `05_northstar_ops_agent/` for a clean DynamoDB demo state.)*

* **Production End-to-End Verification Checklist:**
  1. Open **`https://ops-agent.<YOUR_DOMAIN>`** (or `alb_url` if `domain_name = ""`) → confirm valid **ACM HTTPS padlock** and **Gradio Multi-User Login Gate**.
  2. Sign in as **`maya`** (confirm locked to `E-101` + cross-employee lookup blocked) and as **`admin`** (confirm switcher across `E-101`..`E-104`) and run a full HR & Expense workflow (Bedrock KB lookup → MCP lookup → compliance check → HITL Approve & Reject → cross-session LTM recall).
  3. Verify **AWS Console** telemetry:
     * **CloudWatch → GenAI Observability / X-Ray:** live OpenTelemetry traces for Strands + Nova Lite + Bedrock KB + MCP Gateway.
     * **Bedrock AgentCore → Memory:** inspect STM events and extracted LTM records (`/preferences/E-101/`, `/facts/E-101/`).
     * **AWS WAFv2:** sampled allowed/inspected requests on the ALB Web ACL.
     * **ECS Service → Auto Scaling:** Target Tracking CPU/Memory (> 80%) policies and CloudWatch Alarms active.
  4. Save redacted verification screenshots in `outputs/`.

* **Rolling Out Future Code Updates (`:v2`, `:v3`, ... — Local Verify → Versioned AWS Rollout):**
  *(Bumping `agent_image_tag` / `ui_image_tag` forces both AgentCore Runtime and ECS Fargate to pull the new image cleanly alongside any Terraform updates.)*
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 1. Verify offline unit tests & local smoke test before building containers
  ../.venv/Scripts/python.exe -m pytest -m "not integration" -v
  # (Optionally start `python -m app.agent_server` + `python -m app.ui` to sanity-check locally)

  # 2. Authenticate Docker to ECR & push versioned images (e.g., TAG=v2)
  export TAG=v2
  docker info >/dev/null && docker buildx version
  aws ecr get-login-password --region us-east-1 --profile admin \
    | docker login --username AWS --password-stdin <AWS_ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com

  docker buildx build --progress=plain --platform linux/arm64 -f Dockerfile.agent \
    -t <AGENT_ECR_REPOSITORY_URL>:${TAG} --push .
  docker buildx build --progress=plain --platform linux/amd64 -f Dockerfile.ui \
    -t <UI_ECR_REPOSITORY_URL>:${TAG} --push .

  # 3. Roll out new image tags + any IAM/ECS/Lambda Terraform updates
  cd infra
  export AWS_PROFILE=admin
  terraform apply -var-file="terraform.tfvars" \
    -var="deploy_agent_runtime=true" \
    -var="ui_desired_count=1" \
    -var="agent_image_tag=${TAG}" \
    -var="ui_image_tag=${TAG}"
  ```
  Wait **~1–2 minutes** for the ECS rolling deployment to stabilize, then verify **`Server-Timing`** header in Browser DevTools, **`OTel Trace ID` / `X-Ray Trace ID`** in the Gradio Live Trace panel, interleaved UI + Agent logs in CloudWatch Logs Insights, X-Ray Service Map, and `trace_id` inside DynamoDB `audit_log`.

---

### Step 6 — Zero-Cost Teardown (`terraform destroy` + Disable Transaction Search)
* **1. Disable CloudWatch Transaction Search (Account-Level Toggle — if enabled for GenAI Observability):**
  Run via `boto3` in `../.venv` (or via AWS Console → CloudWatch → **Settings** → **Transaction Search**):
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent
  # Switch trace destination back to XRay (disables aws/spans ingestion)
  ../.venv/Scripts/python.exe -c "import boto3; c=boto3.Session(profile_name='admin', region_name='us-east-1').client('xray'); print(c.update_trace_segment_destination(Destination='XRay'))"
  # Verify status (Destination='XRay')
  ../.venv/Scripts/python.exe -c "import boto3; c=boto3.Session(profile_name='admin', region_name='us-east-1').client('xray'); print(c.get_trace_segment_destination())"
  ```
* **2. Destroy all `05_*` AWS resources (Cygwin / Bash — `admin` profile):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
  export AWS_PROFILE=admin
  terraform destroy -var-file="terraform.tfvars"
  ```
* **Verification Checkpoint:** Confirm AgentCore Runtime, AgentCore Memory (STM+LTM), AgentCore Gateway, Lambda, **`05_*` Managed Bedrock Knowledge Base & S3 handbook bucket**, 5 DynamoDB tables, both ECR repos, ECS Fargate Service & Auto Scaling, ALB, NAT Gateway, VPC, WAFv2 Web ACL, ACM cert, and `ops-agent` DNS record are all deleted (**\$0.00 ongoing `05_*` cost**), while your pre-existing root Route 53 Public Hosted Zone remains untouched.
