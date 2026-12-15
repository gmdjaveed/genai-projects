# Northstar Cloud HR & Expense Operations Agent (`05_northstar_ops_agent`)

An enterprise **Agentic RAG + Operations Agent** built with **Strands Agents**, **Amazon Bedrock (`amazon.nova-lite-v1:0` + Managed Bedrock Knowledge Base)**, **Amazon Bedrock AgentCore (Runtime V2, STM + LTM Memory, MCP Gateway → Lambda, ADOT OpenTelemetry)**, **DynamoDB**, **Gradio on ECS Fargate**, and **Terraform**.

* **Architecture & Contracts:** [`DESIGN.md`](DESIGN.md)
* **Step-by-Step Build & Verification Plan:** [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md)
* **Terraform Runbook (Pass 1 / KB Sync / Pass 2 / Teardown):** [`infra/README.md`](infra/README.md)

---

## Prerequisites

* **Tools:** `Terraform >= 1.6.0`, `AWS CLI v2`, `Python 3.13`, and **Docker Desktop** (with `buildx` for `linux/arm64` + `linux/amd64` builds in Phase 3).
* **AWS CLI Profiles (`~/.aws/credentials`):**
  * `[admin]` — non-root IAM admin profile used only for Terraform (`Pass 1`, `Pass 2`, `destroy`) and ECR push.
  * `[genai-dev]` — least-privilege local developer user (`genai-local-dev`) used as `source_profile` to assume `northstar-ops-05-workload-role`.
* **Shared Virtual Environment:** If `../.venv` does not exist yet, create it once from `genai-projects/`: `python -m venv .venv`.

---

## End-to-End Execution Map

| Phase | Where to Follow | What It Does |
| :---: | :--- | :--- |
| **1. Base Cloud Stack (Pass 1)** | [`infra/README.md`](infra/README.md) **Steps 1–5** (`IMPLEMENTATION_PLAN.md` Step 2) | Provision KB, DynamoDB, Lambda + MCP Gateway, AgentCore Memory, ECR repos, VPC/ALB/WAFv2/ACM/Route 53 → run KB sync → verify `northstar-05-workload` STS profile. **Pause `infra/README.md` after Step 5.** |
| **2. Local Run, Seed & Tests** | Commands below (`IMPLEMENTATION_PLAN.md` Steps 3–4) | Install deps into `../.venv`, populate `.env` from `terraform output`, seed DynamoDB, run local Agent (`:8080`) + Gradio UI (`:7860`), and pass offline + live integration + trajectory evals. |
| **3. Containers & AWS Deploy (Pass 2)** | [`infra/README.md`](infra/README.md) **Steps 6–7** (`IMPLEMENTATION_PLAN.md` Step 5) | Build & push `Dockerfile.agent` (`linux/arm64`) and `Dockerfile.ui` (`linux/amd64`) to ECR, then activate AgentCore Runtime + ECS Fargate UI (`deploy_agent_runtime=true`, `ui_desired_count=1`). |
| **4. Zero-Cost Teardown** | [`infra/README.md`](infra/README.md) **Step 8** (`IMPLEMENTATION_PLAN.md` Step 6) | Run `terraform destroy -var-file="terraform.tfvars"` → `$0.00` ongoing `05_*` cost (preserves root Route 53 Hosted Zone). |

---

## Phase 2 — Local PyCharm / Cygwin Runbook

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

# 1. Verify local STS workload profile (configured in infra/README.md Step 5)
aws sts get-caller-identity --profile northstar-05-workload

# 2. Install Agent, UI & Dev dependencies into shared ../.venv
../.venv/Scripts/python.exe -m pip install \
  -r requirements-agent.txt -r requirements-ui.txt -r requirements-dev.txt

# 3. Print Pass 1 outputs, create gitignored .env, and fill:
#    BEDROCK_KB_ID, AGENTCORE_MEMORY_ID, and AGENTCORE_GATEWAY_URL
#    (Leave APP_DEMO_USERS empty for local Admin mode, or set maya:<PW>,...,admin:<PW> to test login & cross-employee blocking)
(cd infra && terraform output)
cp .env.example .env

# 4. Seed 4 Northstar Cloud employee personas (E-101..E-104) idempotently into DynamoDB
#    Note: `unset AWS_PROFILE` clears `admin` left over from Terraform so `.env`'s `northstar-05-workload` takes effect.
#    (Add `--reset` anytime to also clear pto_requests, expense_claims, pending_actions & audit_log)
unset AWS_PROFILE
../.venv/Scripts/python.exe scripts/seed_dynamodb.py
# Full clean reset before a fresh test/demo run:
# ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset

# 5. Terminal 1 — Start BedrockAgentCoreApp server (:8080)
unset AWS_PROFILE
../.venv/Scripts/python.exe -m app.agent_server

# 6. Terminal 2 — Health-check agent (:8080) and start Gradio UI (:7860)
curl -s http://127.0.0.1:8080/ping
unset AWS_PROFILE
../.venv/Scripts/python.exe -m app.ui
```

Open **`http://127.0.0.1:7860`** to verify policy RAG citations, MCP Gateway lookup, deterministic compliance checks, HITL Approve/Reject atomic commits, and cross-session LTM recall (`New Session`).

---

## Tests & Trajectory Eval Scorecard

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

# 1. Fast offline unit tests (< 8s, $0 — moto DynamoDB + local Markdown fallback)
../.venv/Scripts/python.exe -m pytest -m "not integration" -v

# 2. Live AWS integration tests (requires Pass 1 infra + KB sync + seeded DynamoDB)
unset AWS_PROFILE
../.venv/Scripts/python.exe -m pytest -m integration -v

# 3. Golden Trajectory Eval Scorecard (+ optional Nova Pro LLM-as-a-Judge)
unset AWS_PROFILE
../.venv/Scripts/python.exe tests/eval_trajectory.py
../.venv/Scripts/python.exe tests/eval_trajectory.py --with-judge
```
