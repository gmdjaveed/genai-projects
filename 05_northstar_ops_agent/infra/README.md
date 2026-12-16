# Terraform Infrastructure — `05_northstar_ops_agent/infra`

> **Application:** Northstar Cloud HR & Expense Operations Agent (`05_northstar_ops_agent`)  
> **Region:** `us-east-1` · **IaC Identity:** non-root `admin` CLI profile · **Local STS Runtime Identity:** `northstar-ops-05-workload-role`

This directory defines modular, idempotent Terraform infrastructure (`hashicorp/aws >= 6.64.0`) supporting both:

1. **Production AWS Workload (`APP_MODE=aws`)** — Two decoupled containers: Container 1 (`Dockerfile.agent`, `linux/arm64`) running on **Amazon Bedrock AgentCore Runtime** (with **STM + LTM Memory**, **MCP Gateway → Lambda**, **Managed Bedrock KB**, and **ADOT OpenTelemetry**), and Container 2 (`Dockerfile.ui`, `linux/amd64`) running Gradio on **ECS Fargate** with **CPU/Memory Auto Scaling** behind **Route 53 + ACM HTTPS `:443` + AWS WAFv2 + ALB**.
2. **Local PyCharm / CLI Development (`APP_MODE=local`)** — Authenticating via `genai-local-dev` and assuming `northstar-ops-05-workload-role` via temporary STS credentials (`ASIA...`) against real `us-east-1` Bedrock KB, Nova Lite/Pro, AgentCore Memory, MCP Gateway, and DynamoDB.

---

## 1. Terraform Files Overview

| File | Responsibility | Key Resources & Configuration |
| :--- | :--- | :--- |
| **`versions.tf`** | Provider constraints & tags | Requires Terraform `>= 1.6.0`, `hashicorp/aws >= 6.64.0` (Managed KB + AgentCore), and `hashicorp/archive >= 2.4.0`; applies default tags (`Project`, `ManagedBy`, `Environment`). |
| **`variables.tf`** | Parameterization | Centralizes `aws_region`, `aws_account_id`, `project_prefix`, `allowed_cidr`, `vpc_cidr` (`10.50.0.0/16`), Bedrock models (`foundation_model_id`, `judge_model_id`, `embedding_model_id`), Pass-1/Pass-2 toggles (`deploy_agent_runtime`, `ui_desired_count`, `ui_max_capacity`), `domain_name`, `subdomain`, `enable_waf`, `app_demo_users` (sensitive), and `workload_assume_role_principals`. |
| **`terraform.tfvars.example`** | Variable template | Safe-to-commit template copied to gitignored `terraform.tfvars` (zero real secrets/account IDs/domains). |
| **`iam.tf`** | 7 segregated least-privilege roles | Creates:<br>• `northstar-ops-05-kb-service-role` (`bedrock.amazonaws.com` + `SourceAccount`/`SourceArn` → S3 handbook + Titan Embed V2).<br>• `northstar-ops-05-runtime-role` (`bedrock-agentcore.amazonaws.com` → Nova Lite, `05_*` KB `Retrieve`, Gateway `InvokeGateway`, Memory STM/LTM, DynamoDB CRUD, ECR pull, CloudWatch + X-Ray OTel).<br>• `northstar-ops-05-gateway-role` (`bedrock-agentcore.amazonaws.com` → `lambda:InvokeFunction` exclusively on `get_employee_record`).<br>• `northstar-ops-05-lambda-role` (`lambda.amazonaws.com` → read-only `dynamodb:GetItem` exclusively on `employees` + Logs).<br>• `northstar-ops-05-ui-task-role` (`ecs-tasks.amazonaws.com` → `InvokeAgentRuntime` + read-only DynamoDB Inspector).<br>• `northstar-ops-05-ecs-exec-role` (`AmazonECSTaskExecutionRolePolicy`).<br>• `northstar-ops-05-workload-role` (local STS `AssumeRole` → Nova Lite + Nova Pro judge, `05_*` KB, Gateway, Memory, Runtime, DynamoDB). |
| **`storage_kb.tf`** | Dedicated `05_*` S3 + Managed KB | Creates `northstar-ops-05-kb-<account_id>` (`force_destroy = true`, public access blocked), uploads `../data/northstar_handbook/*.md`, and provisions the **Managed Bedrock KB** (`MANAGED` + `amazon.titan-embed-text-v2:0`, 1024 dims) + S3 connector (`MANAGED_KNOWLEDGE_BASE_CONNECTOR`). |
| **`dynamodb.tf`** | 5 On-Demand tables (`us-east-1`) | `employees`, `pto_requests`, `expense_claims`, `pending_actions` (with TTL on `ttl_epoch`), and `audit_log` — all `PAY_PER_REQUEST` (**\$0 idle cost**). |
| **`lambda_gateway.tf`** | MCP Lambda + AgentCore Gateway | Packages `../lambda/get_employee_record/handler.py` ZIP via `archive_file`, deploys Python 3.13 Lambda, creates `aws_bedrockagentcore_gateway` (`MCP` + `AWS_IAM`), and attaches `hr-employee-directory` Lambda MCP target (`get_employee_record`). |
| **`agentcore.tf`** | Agent ECR, Memory & Runtime | Agent ECR repo (`force_delete = true`), **AgentCore Memory** (`northstar_ops_05_memory`, 30d STM + `USER_PREFERENCE` `/preferences/{actorId}/` + `SEMANTIC` `/facts/{actorId}/`), and Pass-2 conditional **AgentCore Runtime + Endpoint** (`count = var.deploy_agent_runtime ? 1 : 0`). |
| **`network_alb.tf`** | Multi-AZ VPC & ALB | Dedicated VPC (`10.50.0.0/16`) across 2 AZs, public subnets (ALB + single NAT Gateway), private subnets (ECS UI), chained Security Groups (`allowed_cidr` → ALB `:80/:443` → ECS `:7860`), ALB Target Group (`lb_cookie` stickiness), and HTTP `:80` listener (`301 → :443` when custom domain is enabled). |
| **`dns_tls_waf.tf`** | Route 53, ACM TLS & WAFv2 | Read-only `data "aws_route53_zone"` (never deletes your root Hosted Zone), free ACM DNS-validated TLS cert, HTTPS `:443` listener (`TLS13-1-2`), Route 53 `A` Alias (`ops-agent.<YOUR_DOMAIN>`), and **AWS WAFv2 Regional Web ACL** (IP rate limit 100/5m + Common Rules + Known Bad Inputs). |
| **`ecs_ui.tf`** | UI ECR, ECS Fargate & Auto Scaling | UI ECR repo (`force_delete = true`), CloudWatch Log Group (`/ecs/northstar-ops-05-ui`), ECS Cluster, Fargate Task Definition (`X86_64`), ECS Service (`ui_desired_count = 0` in Pass 1), and Pass-2 **Target Tracking Auto Scaling** (CPU > 80% & Memory > 80%, `min=1, max=2`). |
| **`outputs.tf`** | Handoff outputs | Exports `s3_bucket_name`, `knowledge_base_id`, `data_source_id`, `agentcore_memory_id`, `agentcore_gateway_id`, `agentcore_gateway_url`, `employee_lambda_arn`, `agent_ecr_repository_url`, `ui_ecr_repository_url`, `agent_runtime_arn`, `dynamodb_tables`, `workload_role_arn`, `waf_web_acl_arn`, `alb_url`, and `app_url`. |

---

## 2. Order of Execution (Cygwin / Bash)

Run all Terraform commands from **`05_northstar_ops_agent/infra/`** using your **non-root `admin`** AWS CLI profile.

> **Two-Phase Handoff with [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md):**
> * **Phase A (`infra/README.md` Steps 1–5):** Run during **`IMPLEMENTATION_PLAN.md` Step 2** (Pass 1 base cloud stack + KB ingestion sync + local STS profile).
> * **Pause after Step 5:** Switch back to **`IMPLEMENTATION_PLAN.md` Steps 3–5** to build `app/`, `scripts/seed_dynamodb.py`, `tests/`, and `Dockerfile.agent` / `Dockerfile.ui` and verify them locally.
> * **Phase B (`infra/README.md` Steps 6–8):** Return here once the app, tests, and Dockerfiles exist and pass locally to push to ECR (Step 6), activate Pass 2 (Step 7), and tear down to `$0` when done (Step 8).

### Step 1 — Prepare `terraform.tfvars` (Gitignored)
Copy the template and replace placeholders:
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
cp terraform.tfvars.example terraform.tfvars
```
Update these values in `terraform.tfvars`:
* `aws_account_id` — your 12-digit AWS account ID
* `domain_name` — your pre-existing Route 53 Public Hosted Zone root domain (or `""` for HTTP-only ALB)
* `allowed_cidr` — `"0.0.0.0/0"` for public WAF + Login sharing, or `"<YOUR_PUBLIC_IP>/32"` (`curl -s https://checkip.amazonaws.com`)
* `app_demo_users` — replace `<DEMO_PASSWORD>` with a strong demo password for `maya`, `marcus`, `priya`, `devon`, and `admin`
* `workload_assume_role_principals` — `["arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev"]`

---

### Step 2 — Verify Active Non-Root `admin` Identity
```bash
export AWS_PROFILE=admin
aws sts get-caller-identity
```
Confirm the returned ARN is your non-root IAM admin identity (never `:root`).

---

### Step 3 — Pass 1: Initialize, Validate, Plan & Apply Base Cloud Stack
Pass 1 runs with `deploy_agent_runtime = false` and `ui_desired_count = 0` (provisions KB, DynamoDB, Lambda + MCP Gateway, Memory STM+LTM, ECR repos, VPC/ALB/WAFv2/ACM/Route 53):
```bash
terraform init
terraform fmt -check -diff
terraform validate

# Dry-run and save the exact reviewed plan
terraform plan -var-file="terraform.tfvars" -out=tfplan

# Optional: inspect human-readable plan before applying
terraform show tfplan

# Apply the exact saved plan and clean up binary plan file
terraform apply tfplan && rm -f tfplan

# Verify idempotency (should report: No changes.)
terraform plan -var-file="terraform.tfvars"

# Capture handoff outputs for local .env and KB sync
terraform output
```

> **Cost Note:** Once Pass 1 `terraform apply` runs, the **NAT Gateway** (~\$0.045/hr), **ALB** (~\$0.0225/hr), and **WAFv2** (~\$0.011/hr) begin billing even while `ui_desired_count = 0`. Run **Step 8 (`terraform destroy`)** when you finish your testing window.
>
> **Common First-Run Notes:**
> * If `aws_bedrockagent_knowledge_base.handbook` fails on the first run with `Unable to verify the specified embedding model`, wait ~10 seconds for IAM role propagation and re-run `terraform apply -var-file="terraform.tfvars"`.
> * If `aws_acm_certificate_validation.ui[0]` stays `PENDING_VALIDATION` beyond ~15 minutes, verify your external domain registrar has no stale DNSSEC `DS` records pointing to an old DNS host while Route 53 DNSSEC signing is disabled.

---

### Step 4 — Trigger & Verify `05_*` Managed Bedrock Knowledge Base Ingestion Sync
Using `knowledge_base_id` and `data_source_id` from `terraform output`:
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

---

### Step 5 — Configure Local `genai-local-dev` STS Role Assumption (PyCharm / `pytest`)
1. **IAM Caller Permission Check:** Ensure the IAM policy attached to `genai-local-dev-group` (for user `genai-local-dev`) allows `sts:AssumeRole` on `arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role` (e.g., `arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-*-workload-role` or adding the `05` role ARN explicitly).
2. Confirm `workload_assume_role_principals` in `terraform.tfvars` includes `arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev`.
3. Add a role-assumption profile to `~/.aws/config`:
   ```ini
   [profile northstar-05-workload]
   region = us-east-1
   source_profile = genai-dev
   role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-ops-05-workload-role
   ```
4. Verify temporary STS credentials (`ASIA...`):
   ```bash
   aws sts get-caller-identity --profile northstar-05-workload
   ```
   Expected `Arn` format: `arn:aws:sts::<AWS_ACCOUNT_ID>:assumed-role/northstar-ops-05-workload-role/botocore-session-...`

---

### Step 6 — Build & Push Both Containers to ECR (After `IMPLEMENTATION_PLAN.md` Steps 3–5)

> **PAUSE HERE before running Step 6:**  
> Do **not** run Step 6 or Step 7 until the application code, tests, and Dockerfiles have been created and verified locally. Complete these milestones in [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) first:
> 1. **Step 3 — Application Code & Seeding:** Create `app/`, `scripts/seed_dynamodb.py`, `requirements-*.txt`, and `.env`, then verify the app locally in PyCharm.
> 2. **Step 4 — Automated Tests & Evals:** Create `tests/` and verify offline unit tests, live AWS integration tests, and trajectory evals pass.
> 3. **Step 5 — Containerization:** Create `Dockerfile.agent` (`linux/arm64`), `Dockerfile.ui` (`linux/amd64`), and `.dockerignore`.
>
> Once those files exist and pass locally, return here to build/push both images to ECR (Step 6) and activate Pass 2 (Step 7).

From **`05_northstar_ops_agent/`** *(ensure **Docker Desktop** is running first; fetch `<AGENT_ECR_REPOSITORY_URL>` and `<UI_ECR_REPOSITORY_URL>` via `cd infra && terraform output`)*:
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

# 0. Verify Docker daemon & buildx are ready, and print ECR repository URLs
docker info >/dev/null && docker buildx version
(cd infra && terraform output agent_ecr_repository_url && terraform output ui_ecr_repository_url)

# 1. Authenticate Docker to Amazon ECR
aws ecr get-login-password --region us-east-1 --profile admin \
  | docker login --username AWS --password-stdin <AWS_ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com

# 2. Build & push Container 1: Agent (REQUIRED: linux/arm64 for AgentCore Runtime!)
docker buildx build --platform linux/arm64 -f Dockerfile.agent \
  -t <AGENT_ECR_REPOSITORY_URL>:latest --push .

# 3. Build & push Container 2: Gradio UI (linux/amd64 for ECS Fargate)
docker buildx build --platform linux/amd64 -f Dockerfile.ui \
  -t <UI_ECR_REPOSITORY_URL>:latest --push .
```

---

### Step 7 — Pass 2: Activate AgentCore Runtime + ECS Fargate UI Service & Auto Scaling
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
export AWS_PROFILE=admin

terraform apply -var-file="terraform.tfvars" \
  -var="deploy_agent_runtime=true" \
  -var="ui_desired_count=1"

terraform output app_url
```
Wait **~1–2 minutes** for the ECS Fargate task to pass ALB target health checks (while starting, the URL briefly returns `503`). Optional: run `unset AWS_PROFILE && ../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset` from `05_northstar_ops_agent/` for a clean demo DB state.

Open **`https://ops-agent.<YOUR_DOMAIN>`** (or `alb_url` if `domain_name = ""`) and verify HTTPS padlock, multi-user login, end-to-end tool/KB/MCP/HITL/LTM flows, CloudWatch GenAI Observability traces, WAFv2 sampled requests, and ECS Auto Scaling policies.

---

### Step 8 — Zero-Cost Teardown (`terraform destroy`)
When testing and demos are finished, destroy every `05_*` resource cleanly in reverse dependency order:
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent/infra
export AWS_PROFILE=admin

terraform destroy -var-file="terraform.tfvars"
```
**Teardown Verification:**
* Deletes AgentCore Runtime & Endpoint, AgentCore Memory (STM+LTM), AgentCore Gateway & Target, Lambda, `05_*` Managed Bedrock KB & S3 bucket (`force_destroy = true`), 5 DynamoDB tables, both ECR repos (`force_delete = true`), ECS Fargate Service & Auto Scaling, ALB, NAT Gateway, VPC, WAFv2 Web ACL, ACM cert, and the `ops-agent` Route 53 Alias & validation records (**\$0.00 ongoing `05_*` cost**).
* **Preserves** your pre-existing root Route 53 Public Hosted Zone untouched (referenced read-only via `data "aws_route53_zone"`).

---

## 3. Related Documentation

* [`../DESIGN.md`](../DESIGN.md) — Complete HLD/LLD, DynamoDB ER diagram, IAM segregation model, and cost table
* [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) — 6-step end-to-end execution roadmap
* [`../documents/mcp_and_agentcore_gateway_guide.md`](../documents/mcp_and_agentcore_gateway_guide.md) — MCP & AgentCore Gateway (`MCP → Lambda → DynamoDB`) guide
* [`../documents/agentcore_memory_stm_ltm_guide.md`](../documents/agentcore_memory_stm_ltm_guide.md) — AgentCore Memory (`STM + USER_PREFERENCE + SEMANTIC LTM`) guide
* [`../documents/env_config_substitution_local_vs_aws_guide.md`](../documents/env_config_substitution_local_vs_aws_guide.md) — Local `.env` vs. AWS Terraform env substitution guide
* [`../documents/acm_route53_alb_https_guide.md`](../documents/acm_route53_alb_https_guide.md) — ACM TLS, Route 53 DNS validation & ALB HTTPS `:443` guide
* [`../documents/agent_evals_and_runtime_grounding_guide.md`](../documents/agent_evals_and_runtime_grounding_guide.md) — Hybrid trajectory + Nova Pro judge evals & runtime grounding guide
* [`../documents/agent_max_steps_loop_guardrail_guide.md`](../documents/agent_max_steps_loop_guardrail_guide.md) — `max_steps` loop guardrail & runaway protection guide
* [`../documents/iam_policies_and_roles_guide.md`](../documents/iam_policies_and_roles_guide.md) — AWS IAM policy types, `:root` trust policy delegation, and `infra/iam.tf` role topology
* [`../documents/optional_cognito_alb_auth_impact_guide.md`](../documents/optional_cognito_alb_auth_impact_guide.md) — Optional Amazon Cognito + ALB authentication impact analysis
