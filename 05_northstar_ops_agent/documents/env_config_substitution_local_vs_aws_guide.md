# Environment & Config Variable Substitution (Local `.env` vs. AWS Cloud) — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains how runtime configuration (`BEDROCK_MODEL_ID`, `BEDROCK_KB_ID`, `AGENTCORE_MEMORY_ID`, `AGENTCORE_GATEWAY_URL`, DynamoDB table names, `APP_DEMO_USERS`, etc.) is substituted identically across **local PyCharm development** and **AWS cloud deployments** without ever shipping `.env` files or secrets inside Docker images.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../infra/agentcore.tf`](../infra/agentcore.tf), [`../infra/ecs_ui.tf`](../infra/ecs_ui.tf), and [`../infra/lambda_gateway.tf`](../infra/lambda_gateway.tf).

---

## 1. Core Principle: Single Codebase, Zero `.env` in Docker Images

* **Never bake `.env` or `terraform.tfvars` into Git or Docker images:**
  * Root `.gitignore` excludes `.env`, `.env.*` (except `.env.example`), and `terraform.tfvars`.
  * `.dockerignore` excludes `.env` so container images stay completely environment-agnostic and portable.
* **Single Python config loader (`app/config.py`):**
  * Calls `load_dotenv(override=False)` and reads values from `os.environ`.
  * **Locally (PyCharm / Cygwin):** `.env` exists on disk (populated from Pass-1 `terraform output`), so `load_dotenv(override=False)` populates `os.environ`.
  * **In AWS Cloud (AgentCore Runtime / ECS Fargate):** No `.env` file exists inside the container (`load_dotenv` is a safe no-op), and `override=False` guarantees **cloud-injected container environment variables always win**.

### Java / Spring Boot Mental Model
| Pattern in `05_northstar_ops_agent` | Java / Spring Boot Equivalent |
| :--- | :--- |
| Local `.env` + `load_dotenv(override=False)` | Local `application-local.yml` / `.env` in IntelliJ |
| Terraform `environment_variables` / ECS `environment` | Kubernetes Deployment `env:` / ECS Task Definition `environment` |
| `app/config.py` (`@dataclass(frozen=True) AppSettings`) | `@ConfigurationProperties` typed settings bean |
| `AWS Secrets Manager` (enterprise prod upgrade) | External Secrets Operator / Spring Cloud AWS Secrets Manager |

---

## 2. Visual Substitution Flow (Local vs. AWS Cloud)

```text
LOCAL PYCHARM / CYGWIN (APP_MODE=local)
  Pass 1 `terraform apply` ──► `terraform output` ──► copy IDs into gitignored `.env`
                                                           │
                                                           ▼
                                             load_dotenv(override=False)
                                                           │
                                                           ▼
                                           app/config.py reads `os.environ`

AWS CLOUD (APP_MODE=aws — zero manual ID copy/paste!)
  gitignored `infra/terraform.tfvars` + live Terraform resource attributes
       │                                      │                               │
       ▼                                      ▼                               ▼
  infra/agentcore.tf                     infra/ecs_ui.tf                 infra/lambda_gateway.tf
  (environment_variables map)            (container_definitions.env)     (lambda environment.variables)
       │                                      │                               │
       ▼                                      ▼                               ▼
  AgentCore Runtime microVM              ECS Fargate UI Task             AWS Lambda (MCP backend)
  (Container 1 OS env vars)              (Container 2 OS env vars)       (`EMPLOYEES_TABLE`)
       │                                      │
       └──────────────► app/config.py reads `os.environ` ◄──────────────┘
```

---

## 3. Exact Terraform-to-Container Substitution Map

### 3.1 Container 1 — AgentCore Runtime ([`infra/agentcore.tf`](../infra/agentcore.tf))

Terraform dynamically resolves each newly created AWS resource attribute and injects it into `aws_bedrockagentcore_agent_runtime.ops.environment_variables`:

| OS Env Var Inside Container 1 | Substituted From (Terraform Expression) | Example / Purpose |
| :--- | :--- | :--- |
| `APP_MODE` | `"aws"` | Selects AWS cloud runtime behavior |
| `AWS_REGION` | `var.aws_region` | `us-east-1` |
| `BEDROCK_MODEL_ID` | `var.foundation_model_id` | `amazon.nova-lite-v1:0` |
| `BEDROCK_KB_ID` | `aws_bedrockagent_knowledge_base.handbook.id` | Auto-generated `05_*` Managed KB ID |
| `BEDROCK_NUM_RESULTS` | `tostring(var.bedrock_num_results)` | `3` |
| `AGENTCORE_MEMORY_ID` | `aws_bedrockagentcore_memory.ops.id` | Auto-generated `northstar_ops_05_memory` ID |
| `AGENTCORE_GATEWAY_URL` | `aws_bedrockagentcore_gateway.ops.gateway_url` | Auto-generated SigV4 MCP endpoint URL |
| `DDB_EMPLOYEES_TABLE` | `aws_dynamodb_table.employees.name` | `northstar-ops-05-employees` |
| `DDB_PTO_REQUESTS_TABLE` | `aws_dynamodb_table.pto_requests.name` | `northstar-ops-05-pto-requests` |
| `DDB_EXPENSE_CLAIMS_TABLE` | `aws_dynamodb_table.expense_claims.name` | `northstar-ops-05-expense-claims` |
| `DDB_PENDING_ACTIONS_TABLE` | `aws_dynamodb_table.pending_actions.name` | `northstar-ops-05-pending-actions` |
| `DDB_AUDIT_LOG_TABLE` | `aws_dynamodb_table.audit_log.name` | `northstar-ops-05-audit-log` |
| `MAX_AGENT_STEPS` | `"6"` | Hard single-turn tool-loop circuit breaker |
| `AGENT_OBSERVABILITY_ENABLED` | `"true"` | Enables ADOT OpenTelemetry export to CloudWatch + X-Ray |

### 3.2 Container 2 — ECS Fargate Gradio UI ([`infra/ecs_ui.tf`](../infra/ecs_ui.tf))

Injected into `aws_ecs_task_definition.ui.container_definitions[0].environment`:

| OS Env Var Inside Container 2 | Substituted From (Terraform Expression) | Example / Purpose |
| :--- | :--- | :--- |
| `APP_MODE` | `"aws"` | Tells `app/client.py` to call `bedrock-agentcore.invoke_agent_runtime()` instead of `localhost:8080` |
| `AWS_REGION` | `var.aws_region` | `us-east-1` |
| `AGENT_RUNTIME_ARN` | `aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_arn` | Target AgentCore Runtime ARN (injected in Pass 2) |
| `AGENT_ENDPOINT_NAME` | `aws_bedrockagentcore_agent_runtime_endpoint.ops[0].name` | Target AgentCore Runtime Endpoint name (Pass 2) |
| `DDB_*_TABLE` (all 5) | `aws_dynamodb_table.<name>.name` | Enables read-only Live DynamoDB State Inspector in Gradio UI |
| `APP_DEMO_USERS` | `var.app_demo_users` *(from gitignored `terraform.tfvars`)* | Multi-user persona login map (`maya:<PW>,...,admin:<PW>`) |
| `APP_HOST` / `APP_PORT` | `"0.0.0.0"` / `tostring(var.ui_port)` | Binds Gradio inside Fargate container on `:7860` |

### 3.3 MCP Lambda Backend ([`infra/lambda_gateway.tf`](../infra/lambda_gateway.tf))

| OS Env Var Inside Lambda | Substituted From (Terraform Expression) | Purpose |
| :--- | :--- | :--- |
| `EMPLOYEES_TABLE` | `aws_dynamodb_table.employees.name` | Read-only DynamoDB `GetItem` target in `handler.py` |

---

## 4. Why This Works Seamlessly Across `terraform destroy` & Rebuilds

1. **Pass 1 (`deploy_agent_runtime = false`, `ui_desired_count = 0`):** Terraform creates the Managed Bedrock KB, AgentCore Memory, AgentCore Gateway, Lambda, and 5 DynamoDB tables, then prints their newly generated IDs via `terraform output` (copied into local `.env` for PyCharm dev/testing).
2. **Pass 2 (`deploy_agent_runtime = true`, `ui_desired_count = 1`):** Terraform reads those exact IDs directly from its own state graph and injects them into AgentCore Runtime and ECS Fargate automatically—zero manual copy/paste for cloud deployments.
3. **Full Rebuild Safety:** If you run `terraform destroy` and recreate the entire stack later (generating brand-new KB ID, Memory ID, Gateway URL, and Runtime ARN), Terraform automatically wires every fresh ID into both containers on the next `terraform apply`.

---

## 5. Security & Production Hardening Note

* **Non-secret configuration** (`BEDROCK_MODEL_ID`, `BEDROCK_KB_ID`, `AGENTCORE_MEMORY_ID`, `AGENTCORE_GATEWAY_URL`, DynamoDB table names) belongs in container `environment` variables (exactly as implemented here).
* **Sensitive values / production secrets:** In this sandbox project, `APP_DEMO_USERS` is marked `sensitive = true` in [`infra/variables.tf`](../infra/variables.tf) and kept out of Git via gitignored `terraform.tfvars`. In enterprise production, real credentials (API keys, DB passwords, OAuth client secrets) should be stored in **AWS Secrets Manager** (or SSM Parameter Store `SecureString`) and referenced in the ECS Task Definition via `secrets` (`valueFrom = "<secret-arn>"`) rather than plain `environment`, with `secretsmanager:GetSecretValue` granted to the ECS Task Execution Role.
