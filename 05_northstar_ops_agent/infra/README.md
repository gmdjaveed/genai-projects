# Terraform Infrastructure Reference — `05_northstar_ops_agent/infra`

> **Application:** Northstar Cloud HR & Expense Operations Agent (`05_northstar_ops_agent`)  
> **Region:** `us-east-1` · **IaC Identity:** non-root `admin` CLI profile · **Local STS Runtime Identity:** `northstar-ops-05-workload-role`  
> **Step-by-Step Execution Runbook:** For linear build, deploy, test, and teardown commands (Steps 1 → 6), follow [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md). This file is the **infrastructure architecture, variable, output, cost, and troubleshooting reference**.

This directory defines modular, idempotent Terraform infrastructure (`hashicorp/aws >= 6.64.0`) supporting both:

1. **Production AWS Workload (`APP_MODE=aws`)** — Two decoupled containers: Container 1 (`Dockerfile.agent`, `linux/arm64`) running on **Amazon Bedrock AgentCore Runtime V2** (with **STM + LTM Memory**, **MCP Gateway → Lambda**, **Managed Bedrock KB**, and **ADOT OpenTelemetry**), and Container 2 (`Dockerfile.ui`, `linux/amd64`) running Gradio on **ECS Fargate** with **CPU/Memory Auto Scaling** behind **Route 53 + ACM HTTPS `:443` + AWS WAFv2 + ALB**.
2. **Local PyCharm / CLI Development (`APP_MODE=local`)** — Authenticating via `genai-local-dev` and assuming `northstar-ops-05-workload-role` via temporary STS credentials (`ASIA...`) against real `us-east-1` Bedrock KB, Nova Lite/Pro, AgentCore Memory, MCP Gateway, and DynamoDB.

---

## 1. Terraform Files Overview

| File | Responsibility | Key Resources & Configuration |
| :--- | :--- | :--- |
| **`versions.tf`** | Provider constraints & tags | Requires Terraform `>= 1.6.0`, `hashicorp/aws >= 6.64.0` (Managed KB + AgentCore), and `hashicorp/archive >= 2.4.0`; applies default tags (`Project`, `ManagedBy`, `Environment`). No hardcoded AWS credentials (uses `AWS_PROFILE` / default SDK chain). |
| **`variables.tf`** | Parameterization | Centralizes `aws_region`, `aws_account_id`, `project_prefix`, `allowed_cidr`, `vpc_cidr` (`10.50.0.0/16`), Bedrock models (`foundation_model_id`, `judge_model_id`, `embedding_model_id`), Pass-1/Pass-2 toggles (`deploy_agent_runtime`, `ui_desired_count`, `ui_max_capacity`), `domain_name`, `subdomain`, `enable_waf`, `app_demo_users` (sensitive), and `workload_assume_role_principals`. |
| **`terraform.tfvars.example`** | Variable template | Safe-to-commit template copied to gitignored `terraform.tfvars` (zero real secrets/account IDs/domains). |
| **`iam.tf`** | 7 segregated least-privilege roles | Creates:<br>• `northstar-ops-05-kb-service-role` (`bedrock.amazonaws.com` + `SourceAccount`/`SourceArn` → S3 handbook + Titan Embed V2).<br>• `northstar-ops-05-runtime-role` (`bedrock-agentcore.amazonaws.com` → Nova Lite, `05_*` KB `Retrieve`, Gateway `InvokeGateway`, Memory STM/LTM, DynamoDB CRUD, ECR pull, CloudWatch + X-Ray OTel).<br>• `northstar-ops-05-gateway-role` (`bedrock-agentcore.amazonaws.com` → `lambda:InvokeFunction` exclusively on `get_employee_record`).<br>• `northstar-ops-05-lambda-role` (`lambda.amazonaws.com` → read-only `dynamodb:GetItem` exclusively on `employees` + Logs).<br>• `northstar-ops-05-ui-task-role` (`ecs-tasks.amazonaws.com` → `InvokeAgentRuntime` + read-only DynamoDB Inspector).<br>• `northstar-ops-05-ecs-exec-role` (`AmazonECSTaskExecutionRolePolicy`).<br>• `northstar-ops-05-workload-role` (local STS `AssumeRole` → Nova Lite + Nova Pro judge, `05_*` KB, Gateway, Memory, Runtime, DynamoDB). |
| **`storage_kb.tf`** | Dedicated `05_*` S3 + Managed KB | Creates `northstar-ops-05-kb-<account_id>` (`force_destroy = true`, public access blocked), uploads `../data/northstar_handbook/*.md`, and provisions the **Managed Bedrock KB** (`MANAGED` + `amazon.titan-embed-text-v2:0`, 1024 dims) + S3 connector (`MANAGED_KNOWLEDGE_BASE_CONNECTOR`). |
| **`dynamodb.tf`** | 5 On-Demand tables (`us-east-1`) | `employees`, `pto_requests`, `expense_claims`, `pending_actions` (with TTL on `ttl_epoch`), and `audit_log` — all `PAY_PER_REQUEST` (**\$0 idle cost**). |
| **`lambda_gateway.tf`** | MCP Lambda + AgentCore Gateway | Packages `../lambda/get_employee_record/handler.py` ZIP via `archive_file`, deploys Python 3.13 Lambda, creates `aws_bedrockagentcore_gateway` (`MCP` + `AWS_IAM`), and attaches `hr-employee-directory` Lambda MCP target (`get_employee_record`). |
| **`agentcore.tf`** | Agent ECR, Memory & Runtime | Agent ECR repo (`force_delete = true`), **AgentCore Memory** (`northstar_ops_05_memory`, 30d STM + `USER_PREFERENCE` `/preferences/{actorId}/` + `SEMANTIC` `/facts/{actorId}/`), and Pass-2 conditional **AgentCore Runtime V2 + Endpoint** (`count = var.deploy_agent_runtime ? 1 : 0`). |
| **`network_alb.tf`** | Multi-AZ VPC & ALB | Dedicated VPC (`10.50.0.0/16`) across 2 AZs, public subnets (ALB + single NAT Gateway), private subnets (ECS UI), chained Security Groups (`allowed_cidr` → ALB `:80/:443` → ECS `:7860`), ALB Target Group (`lb_cookie` stickiness), and HTTP `:80` listener (`301 → :443` when custom domain is enabled). |
| **`dns_tls_waf.tf`** | Route 53, ACM TLS & WAFv2 | Read-only `data "aws_route53_zone"` (never deletes your root Hosted Zone), free ACM DNS-validated TLS cert, HTTPS `:443` listener (`TLS13-1-2`), Route 53 `A` Alias (`ops-agent.<YOUR_DOMAIN>`), and **AWS WAFv2 Regional Web ACL** (IP rate limit 100/5m + Common Rules + Known Bad Inputs). |
| **`ecs_ui.tf`** | UI ECR, ECS Fargate & Auto Scaling | UI ECR repo (`force_delete = true`), CloudWatch Log Group (`/ecs/northstar-ops-05-ui`), ECS Cluster, Fargate Task Definition (`X86_64`), ECS Service (`ui_desired_count = 0` in Pass 1), and Pass-2 **Target Tracking Auto Scaling** (CPU > 80% & Memory > 80%, `min=1, max=2`). |
| **`outputs.tf`** | Handoff outputs | Exports `s3_bucket_name`, `knowledge_base_id`, `data_source_id`, `agentcore_memory_id`, `agentcore_gateway_id`, `agentcore_gateway_url`, `employee_lambda_arn`, `agent_ecr_repository_url`, `ui_ecr_repository_url`, `agent_runtime_arn`, `dynamodb_tables`, `workload_role_arn`, `waf_web_acl_arn`, `alb_url`, and `app_url`. |

---

## 2. Key Variables, Pass-1 vs. Pass-2 Toggles & Outputs

### Required Placeholders in `terraform.tfvars` (Gitignored)

| Variable | Purpose | Example Value |
| :--- | :--- | :--- |
| `aws_account_id` | 12-digit AWS account ID (falls back to `sts:GetCallerIdentity` if left as placeholder) | `"123456789012"` |
| `domain_name` | Pre-existing Route 53 Public Hosted Zone root domain (`""` disables ACM/HTTPS and uses HTTP-only ALB) | `"example.com"` |
| `allowed_cidr` | Ingress CIDR for ALB Security Group | `"0.0.0.0/0"` (public WAF + login) or `"<YOUR_IP>/32"` |
| `app_demo_users` | Sensitive comma-separated Gradio persona logins injected into ECS Fargate | `"maya:<PW>,marcus:<PW>,priya:<PW>,devon:<PW>,admin:<PW>"` |
| `workload_assume_role_principals` | Explicit IAM principal ARN(s) allowed to assume `northstar-ops-05-workload-role` | `["arn:aws:iam::<ID>:user/genai-local-dev"]` |

### Two-Pass Deployment Toggles (68 Pass-1 Resources + 5 Pass-2 Resources = 73 Total)

| Toggle Variable | Pass 1 Default (`IMPLEMENTATION_PLAN.md` Step 2) | Pass 2 Override (`IMPLEMENTATION_PLAN.md` Step 5) | Resources Activated in Pass 2 |
| :--- | :---: | :---: | :--- |
| `deploy_agent_runtime` | `false` | `true` | `aws_bedrockagentcore_agent_runtime.ops[0]` + `aws_bedrockagentcore_agent_runtime_endpoint.ops[0]` |
| `ui_desired_count` | `0` | `1` | Starts ECS Fargate Gradio UI task + creates `aws_appautoscaling_target.ui`, `ui_cpu`, and `ui_memory` |

### Key `terraform output` Consumers

| Output Name | Consumed By |
| :--- | :--- |
| `knowledge_base_id`, `data_source_id` | Bedrock KB ingestion sync (`aws bedrock-agent start-ingestion-job`) and local `.env` (`BEDROCK_KB_ID`) |
| `agentcore_memory_id`, `agentcore_gateway_url` | Local `.env` (`AGENTCORE_MEMORY_ID`, `AGENTCORE_GATEWAY_URL`); auto-injected into AgentCore Runtime in AWS |
| `workload_role_arn` | `~/.aws/config` `[profile northstar-05-workload]` for local STS `AssumeRole` |
| `agent_ecr_repository_url`, `ui_ecr_repository_url` | `docker buildx build ... --push` target image URIs |
| `app_url`, `alb_url` | Browser verification URL (`https://ops-agent.<YOUR_DOMAIN>` or HTTP ALB URL) |

---

## 3. Cost Profile & Teardown Safety

* **Hourly Billing While Running:**
  * **Pass 1 (base stack up, `ui_desired_count = 0`):** NAT Gateway (~\$0.045/hr) + ALB (~\$0.0225/hr) + WAFv2 (~\$0.011/hr) ≈ **~\$0.08/hr**.
  * **Pass 2 (`ui_desired_count = 1`):** Adds 1 ECS Fargate task (0.5 vCPU / 1 GB ≈ ~\$0.025/hr) + pay-per-use AgentCore microVMs & Bedrock tokens.
  * **\$0 Idle Resources:** DynamoDB (On-Demand), Lambda, IAM, ACM TLS cert, ECR (minimal storage), AgentCore Memory/Gateway.
* **Teardown (`terraform destroy -var-file="terraform.tfvars"`):**
  * **Deletes every `05_*` resource** (`force_destroy = true` on S3, `force_delete = true` on both ECR repos) back to **\$0.00/hr**.
  * **Preserves** your pre-existing root Route 53 Public Hosted Zone untouched (referenced read-only via `data "aws_route53_zone"`).

---

## 4. Common Infrastructure Troubleshooting

* **Managed Bedrock KB fails on first `terraform apply` (`Unable to verify the specified embedding model`):**  
  Caused by AWS IAM eventual consistency (~10s) right after `aws_iam_role.kb_service` is created. Wait ~10 seconds and re-run `terraform apply -var-file="terraform.tfvars"`.
* **`aws_acm_certificate_validation.ui[0]` stays `PENDING_VALIDATION` beyond ~15 minutes:**  
  Check your external domain registrar (e.g., GoDaddy/Namecheap) for stale DNSSEC **`DS` records** pointing to an old DNS host while Route 53 DNSSEC signing is `NOT_SIGNING`. Deleting stale `DS` records clears DNSSEC `SERVFAIL` within one TTL window (~15m) so ACM immediately flips to `ISSUED`.
* **Brief `503 Service Temporarily Unavailable` right after Pass 2 `terraform apply`:**  
  Expected for ~1–2 minutes while the new ECS Fargate UI container boots and passes ALB target group health checks on `:7860`.

---

## 5. Related Documentation

* [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) — **Linear 6-step end-to-end execution runbook** (Pass 1 → Local → Tests/Evals → ECR/Pass 2 → Teardown)
* [`../DESIGN.md`](../DESIGN.md) — Complete HLD/LLD, DynamoDB ER diagram, IAM segregation model, and cost table
* [`../documents/end_to_end_traceability_and_observability_guide.md`](../documents/end_to_end_traceability_and_observability_guide.md) — End-to-end request traceability (Route 53 → WAF → ALB → ECS → AgentCore OTel/X-Ray → MCP → DynamoDB) & Transaction Search enable/disable checklist
* [`../documents/gradio_spa_sse_and_scaling_guide.md`](../documents/gradio_spa_sse_and_scaling_guide.md) — Gradio SPA vs. JSP, per-request SSE streaming, ALB `lb_cookie` stickiness, and scaling to millions of users
* [`../documents/iam_policies_and_roles_guide.md`](../documents/iam_policies_and_roles_guide.md) — AWS IAM policy types, `:root` trust policy delegation, and `infra/iam.tf` role topology
* [`../documents/mcp_and_agentcore_gateway_guide.md`](../documents/mcp_and_agentcore_gateway_guide.md) — MCP & AgentCore Gateway (`MCP → Lambda → DynamoDB`) guide
* [`../documents/agentcore_memory_stm_ltm_guide.md`](../documents/agentcore_memory_stm_ltm_guide.md) — AgentCore Memory (`STM + USER_PREFERENCE + SEMANTIC LTM`) guide
* [`../documents/env_config_substitution_local_vs_aws_guide.md`](../documents/env_config_substitution_local_vs_aws_guide.md) — Local `.env` vs. AWS Terraform env substitution guide
* [`../documents/acm_route53_alb_https_guide.md`](../documents/acm_route53_alb_https_guide.md) — ACM TLS, Route 53 DNS validation & ALB HTTPS `:443` guide
* [`../documents/agent_evals_and_runtime_grounding_guide.md`](../documents/agent_evals_and_runtime_grounding_guide.md) — Hybrid trajectory + Nova Pro judge evals & runtime grounding guide
* [`../documents/agent_max_steps_loop_guardrail_guide.md`](../documents/agent_max_steps_loop_guardrail_guide.md) — `max_steps` loop guardrail & runaway protection guide
* [`../documents/optional_cognito_alb_auth_impact_guide.md`](../documents/optional_cognito_alb_auth_impact_guide.md) — Optional Amazon Cognito + ALB authentication impact analysis
