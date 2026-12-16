# Step-by-Step Execution Plan — `05_northstar_ops_agent`

## 1. Objective & Scope
Build **`05_northstar_ops_agent`** (**Northstar Cloud HR & Expense Operations Agent**) as a single unified codebase that runs and debugs locally in **PyCharm** and deploys identically to **AWS (`us-east-1`)** via modular, idempotent **Terraform**—with clean **`terraform destroy` → `$0`** teardown.

### Core Engineering Milestones
1. **Strands Agents + `BedrockAgentCoreApp` + Agentic RAG:** Unified Python agent server (`:8080`) using **`amazon.nova-lite-v1:0`**, dedicated `05_*` **S3 + Managed Bedrock Knowledge Base (`amazon.titan-embed-text-v2:0`)**, deterministic Python compliance validation, `max_steps` guardrail, and **Human-in-the-Loop (HITL)** DynamoDB checkpoints.
2. **AWS Bedrock AgentCore Suite:** **AgentCore Runtime (V2, `linux/arm64`)**, **AgentCore Memory (STM + LTM `USER_PREFERENCE` & `SEMANTIC`)**, **AgentCore Gateway (`MCP` + `AWS_IAM`/SigV4 → `get_employee_record` Lambda → DynamoDB)**, and **OpenTelemetry (`aws-opentelemetry-distro`)** → CloudWatch GenAI Observability + X-Ray.
3. **Production Public Edge & Auto-Scaled UI:** **Gradio UI** (`Dockerfile.ui`, `linux/amd64`) on **ECS Fargate** with **CPU/Memory Target Tracking Auto Scaling (`min=1, max=2`)** behind **Route 53 (`ops-agent.<YOUR_DOMAIN>`) + ACM HTTPS `:443` + AWS WAFv2 + ALB + Persona-Aware Multi-User Login (`APP_DEMO_USERS`)**.
4. **Automated Testing & Golden Trajectory Eval Scorecard:** Fast offline `pytest` suite (`moto`/mocked, < 2s, `$0`), live AWS integration suite (`@pytest.mark.integration`), and **`tests/eval_trajectory.py`** golden scenario scorecard runner.

---

## 2. Step-by-Step Execution Roadmap

### Step 1 — Design Sign-Off (`DESIGN.md` + `IMPLEMENTATION_PLAN.md`) ✅
* **Deliverables:**
  * [`DESIGN.md`](DESIGN.md) (HLD with `4d. OTel` & Managed Bedrock KB, Section 3.3 Fargate vs. AgentCore comparison, LLD, `APP_DEMO_USERS` persona login, AgentCore STM+LTM memory, payload & MCP IAM contracts, HITL state machine, OTel observability, trajectory evals, cost table).
  * [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) (this roadmap).
* **Verification Checkpoint:** User reviews and approves both documents before any Terraform or Python code is written.

---

### Step 2 — Terraform IaC (`infra/`), Pass-1 Cloud Provisioning & Bedrock KB Ingestion Sync
> **Infra Runbook Mapping:** Follow [`infra/README.md`](infra/README.md) **Steps 1–5** for Pass 1 Terraform provisioning, KB ingestion sync, and local STS workload profile setup. **Pause `infra/README.md` after Step 5** (do not run `infra/README.md` Step 6 yet) and proceed to **Step 3** below to build the app, tests, and Dockerfiles first.

* **Deliverables:**
  * Copy Northstar Cloud handbook Markdown files (`01_pto_and_leave.md` .. `04_it_security_and_equipment.md`) into `data/northstar_handbook/` (so Terraform uploads them to S3 in Pass 1).
  * `infra/README.md`, `infra/versions.tf` (`hashicorp/aws >= 6.64.0` for Managed KB + AgentCore), `variables.tf`, `terraform.tfvars.example` (zero secrets/account IDs), `outputs.tf`.
  * `infra/iam.tf`: Segregated least-privilege roles (`kb-service`, `runtime`, `gateway`, `lambda`, `ui-task`, `ecs-exec`, and local STS `workload`).
  * `infra/storage_kb.tf`: Isolated `05_*` S3 bucket (`force_destroy = true`), uploaded handbook Markdown docs, **Managed Bedrock Knowledge Base** (`amazon.titan-embed-text-v2:0`, 1024 dims), and S3 data source connector.
  * `infra/dynamodb.tf`: 5 On-Demand DynamoDB tables in `us-east-1` (`employees`, `pto_requests`, `expense_claims`, `pending_actions`, `audit_log`).
  * `infra/lambda_gateway.tf` + `lambda/get_employee_record/handler.py`: Packages Lambda ZIP (`archive_file`), provisions Lambda + **AgentCore Gateway (`MCP` + `AWS_IAM`)** + Lambda MCP target.
  * `infra/agentcore.tf`: Agent ECR repository, **AgentCore Memory** (`northstar_ops_05_memory`) with **2 LTM strategies** (`USER_PREFERENCE` on `/preferences/{actorId}/` + `SEMANTIC` on `/facts/{actorId}/`), conditional **AgentCore Runtime V2 + Endpoint** (`count = var.deploy_agent_runtime ? 1 : 0`).
  * `infra/network_alb.tf`, `infra/dns_tls_waf.tf`, `infra/ecs_ui.tf`: VPC (`10.50.0.0/16`), NAT, ALB (`lb_cookie` stickiness), read-only `data "aws_route53_zone"`, free ACM TLS cert + DNS validation + HTTPS `:443`, **AWS WAFv2** (IP Rate Limit + Common Rules + Bad Inputs), UI ECR repo, ECS Fargate Service (`APP_DEMO_USERS` env var) + **Target Tracking Auto Scaling (CPU > 80% / Memory > 80%, `min=1, max=2`)**.
* **Cygwin / Bash Verification Checkpoint (Pass 1 + KB Sync — `admin` profile):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
  export AWS_PROFILE=admin
  terraform init
  terraform fmt -check -diff
  terraform validate
  terraform plan -var-file="terraform.tfvars" -out=tfplan
  terraform apply tfplan && rm -f tfplan
  terraform output

  # Trigger and verify the 05_* Bedrock Knowledge Base data source ingestion sync
  aws bedrock-agent start-ingestion-job \
    --knowledge-base-id <KNOWLEDGE_BASE_ID> \
    --data-source-id <DATA_SOURCE_ID> \
    --region us-east-1 \
    --profile admin

  # Poll until status == COMPLETE, then test direct retrieve
  aws bedrock-agent list-ingestion-jobs \
    --knowledge-base-id <KNOWLEDGE_BASE_ID> \
    --data-source-id <DATA_SOURCE_ID> \
    --region us-east-1 \
    --profile admin
  ```
  *Confirm:* `05_*` Managed Bedrock KB ingestion job reaches `COMPLETE`, DynamoDB tables, `get_employee_record` Lambda, AgentCore Gateway URL, AgentCore Memory ID (with 2 LTM strategies), ECR repos, WAFv2, ACM cert (`ISSUED`), and Route 53 Alias record are live.

---

### Step 3 — Application Code (`app/`) & DynamoDB Seeding
* **Deliverables:**
  * `requirements-agent.txt`, `requirements-ui.txt`, `requirements-dev.txt`, `.env.example`, `pytest.ini`, `README.md`.
  * `scripts/seed_dynamodb.py`: Seeds the 4 Northstar Cloud employee personas (`E-101`..`E-104`) idempotently into DynamoDB.
  * `app/config.py` & `app/models.py`: Typed settings loader (including `BEDROCK_KB_ID` and `APP_DEMO_USERS` persona parser) + Pydantic/dataclass response & trace models.
  * `app/dynamodb_store.py`: DynamoDB operations + atomic `TransactWriteItems` for HITL Approve/Reject + Live DB Inspector snapshot.
  * `app/policy_search.py` & `app/policy_rules.py`: **Bedrock Knowledge Base `retrieve()` client** (with offline local Markdown fallback for unit tests) + deterministic pure-Python compliance rules.
  * `app/tools.py` & `app/agent_service.py`: Strands `@tool` definitions, `MCPClient` + `mcp-proxy-for-aws` SigV4 connection to AgentCore Gateway, `AgentCoreMemorySessionManager` (STM + LTM `RetrievalConfig` for `/preferences/{actorId}/` and `/facts/{actorId}/`, `batch_size=1`), `max_steps` loop guardrail, **server-side cross-employee authorization hook** (blocks prompt-injected cross-employee tool calls & HITL confirmations for non-admin personas), and HITL `confirm_action()` handler.
  * `app/agent_server.py`: `BedrockAgentCoreApp` server (`:8080`, `POST /invocations`, `GET /ping`).
  * `app/client.py` & `app/ui.py`: Unified Local/AWS client + Gradio UI with persona-aware multi-user login (`APP_DEMO_USERS`), Employee Selector (locked per employee, unlocked for `admin`), Chat, HITL Approve/Reject Card, Live **Agent Execution Trace**, and collapsible **Live DynamoDB State Inspector**.
* **One-Time Local STS `AssumeRole` Setup (`~/.aws/config` + `genai-local-dev-group` IAM Policy):**
  1. Ensure the IAM policy attached to `genai-local-dev-group` (for user `genai-local-dev`) allows `sts:AssumeRole` on `northstar-ops-05-workload-role`:
     ```json
     {
       "Effect": "Allow",
       "Action": "sts:AssumeRole",
       "Resource": "arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role"
     }
     ```
  2. Add the workload profile to `~/.aws/config` (replace `<AWS_ACCOUNT_ID>` or copy `workload_role_arn` from `cd infra && terraform output`):
     ```ini
     [profile northstar-05-workload]
     region = us-east-1
     source_profile = genai-dev
     role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role
     ```
* **Cygwin / Bash Commands to Execute (Local PyCharm / CLI Mode):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 1. Verify local STS workload role assumption (expected Arn: arn:aws:sts::<ID>:assumed-role/northstar-ops-05-workload-role/...)
  aws sts get-caller-identity --profile northstar-05-workload

  # 2. Install Agent, UI & Dev dependencies into shared ../.venv
  ../.venv/Scripts/python.exe -m pip install \
    -r requirements-agent.txt -r requirements-ui.txt -r requirements-dev.txt

  # 3. Print Pass 1 Terraform outputs, then create gitignored .env and fill BEDROCK_KB_ID, AGENTCORE_MEMORY_ID & AGENTCORE_GATEWAY_URL
  (cd infra && terraform output)
  cp .env.example .env

  # 4. Seed the 4 Northstar Cloud employee personas (E-101..E-104) idempotently into DynamoDB
  #    (Add `--reset` anytime to also wipe pto_requests, expense_claims, pending_actions & audit_log)
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe scripts/seed_dynamodb.py
  # Full clean reset before a fresh test/demo run:
  # ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset

  # 5. Terminal 1 — Launch BedrockAgentCoreApp server (:8080)
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe -m app.agent_server

  # 6. Terminal 2 — Health-check agent (:8080) & launch Gradio UI (:7860)
  curl -s http://127.0.0.1:8080/ping
  unset AWS_PROFILE
  ../.venv/Scripts/python.exe -m app.ui
  ```
* **Verification Checkpoint (Local PyCharm Mode — open `http://127.0.0.1:7860`):**
  1. Ensure your `genai-local-dev-group` IAM policy permits `sts:AssumeRole` on `arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role`, add `[profile northstar-05-workload]` (`source_profile = genai-dev`, `role_arn = <WORKLOAD_ROLE_ARN>`) to `~/.aws/config`, and verify with `aws sts get-caller-identity --profile northstar-05-workload`.
  2. Confirm `seed_dynamodb.py` populates `employees` (`E-101`..`E-104`) and is visible in the **Live DynamoDB State Inspector**.
  3. Run end-to-end checks in the Gradio UI:
     * Verify policy Q&A retrieves grounded chunks with S3 citations from the **`05_*` Managed Bedrock Knowledge Base**.
     * Verify `get_employee_record` runs through **live AWS AgentCore Gateway (MCP → Lambda → DynamoDB)**.
     * Verify non-compliant expense (e.g., \$88 travel meal without receipt) is blocked deterministically.
     * Verify compliant expense/PTO pauses at **HITL Gate** with **0 DB writes**, **Reject** leaves DB untouched, and **Approve** atomically updates DynamoDB + writes `audit_log`.
     * **Verify LTM Cross-Session Recall:** Tell Maya (`E-101`) a preference + fact in Session 1, wait ~30s, click **New Session** (brand-new `runtimeSessionId`), and confirm Session 2 recalls it from AgentCore LTM!

---

### Step 4 — Automated Offline Tests, Live Integration Tests & Trajectory Eval Scorecard (`tests/`)
* **Deliverables:**
  * `tests/conftest.py`: Shared fixtures + `moto` DynamoDB test tables.
  * `tests/test_policy_rules.py`: Exhaustive unit tests for every handbook rule (\$25 receipt, 30-day window, \$75/day meal cap, \$500/90-day stipend, internet bill exclusion, alcohol rule, PTO accrual tiers) and Bedrock KB result parsing.
  * `tests/test_agent_unit.py`: Offline mocked tests verifying HITL zero-write-before-approval, Reject leaves balances unchanged, Approve commits atomically + blocks duplicate approvals, `APP_DEMO_USERS` parsing, **server-side cross-employee access blocking** (non-admin `E-101` blocked from querying/confirming `E-102`), and `max_steps` termination.
  * `tests/test_agent_integration.py` (`@pytest.mark.integration`): Live end-to-end tests against real `us-east-1` Managed Bedrock KB, Nova Lite, MCP Gateway, AgentCore Memory, and DynamoDB.
  * `tests/eval_trajectory.json` & `tests/eval_trajectory.py`: Hybrid multi-step trajectory + LLM-as-a-Judge evaluation runner (modeled after `04_*`'s `eval_judge.py`) grading tool-sequence accuracy, HITL safety gate accuracy, expected fact grounding, and optional `--with-judge` semantic groundedness/completeness via **`amazon.nova-pro-v1:0`**.
* **Cygwin / Bash Verification Checkpoint:**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

  # 1. Fast offline unit tests (< 2s, $0)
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

### Step 5 — Containerize (ARM64 + AMD64), Deploy to AWS & Verify Production Edge
> **Infra Runbook Mapping:** After creating `Dockerfile.agent`, `Dockerfile.ui`, and `.dockerignore` below (and confirming Steps 3–4 pass locally), resume [`infra/README.md`](infra/README.md) at **Steps 6–7** to build/push both images to ECR and activate Pass 2 (`deploy_agent_runtime=true`, `ui_desired_count=1`).

* **Deliverables:**
  * `Dockerfile.agent` (`python:3.13-slim`, `linux/arm64`, launches via `opentelemetry-instrument python -m app.agent_server` on `:8080`).
  * `Dockerfile.ui` (`python:3.13-slim`, `linux/amd64`, launches `python -m app.ui` on `0.0.0.0:7860`).
  * `.dockerignore`.
* **Build, Push & Deploy Sequence (Cygwin / Bash — `admin` profile):**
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

  # 4. Pass 2 Terraform apply: activate AgentCore Runtime V2 + ECS Fargate UI Service
  cd infra
  export AWS_PROFILE=admin
  terraform apply -var-file="terraform.tfvars" \
    -var="deploy_agent_runtime=true" -var="ui_desired_count=1"

  # 5. Print live HTTPS URL
  terraform output app_url
  ```
* **Production End-to-End Verification Checklist:**
  1. Open **`https://ops-agent.<YOUR_DOMAIN>`** from any browser → confirm valid **ACM HTTPS padlock** and **Gradio Multi-User Login Gate**.
  2. Sign in as **`maya`** (confirm locked to `E-101`) and as **`admin`** (confirm switcher across `E-101`..`E-104`) and run a full HR & Expense workflow (Bedrock KB lookup → MCP lookup → compliance check → HITL Approve & Reject → cross-session LTM recall).
  3. Verify **AWS Console** telemetry:
     * **CloudWatch → GenAI Observability / X-Ray:** live OpenTelemetry traces for Strands + Nova Lite + Bedrock KB + MCP Gateway.
     * **Bedrock AgentCore → Memory:** inspect STM events and extracted LTM records (`/preferences/E-101/`, `/facts/E-101/`).
     * **AWS WAFv2:** sampled allowed/inspected requests on the ALB Web ACL.
     * **ECS Service → Auto Scaling:** Target Tracking CPU/Memory (> 80%) policies and CloudWatch Alarms active.
  4. Save verification screenshots in `outputs/`.

---

### Step 6 — Zero-Cost Teardown (`terraform destroy`)
> **Infra Runbook Mapping:** Corresponds to [`infra/README.md`](infra/README.md) **Step 8**.

* **Action (Cygwin / Bash — `admin` profile):**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
  export AWS_PROFILE=admin
  terraform destroy -var-file="terraform.tfvars"
  ```
* **Verification Checkpoint:** Confirm AgentCore Runtime, AgentCore Memory (STM+LTM), AgentCore Gateway, Lambda, **`05_*` Managed Bedrock Knowledge Base & S3 handbook bucket**, DynamoDB tables, ECR repos, ECS Fargate Service, ALB, NAT Gateway, WAFv2 Web ACL, ACM cert, and `ops-agent` DNS record are all deleted (**\$0 ongoing `05_*` cost**), while your root Route 53 Public Hosted Zone remains untouched for future projects.
