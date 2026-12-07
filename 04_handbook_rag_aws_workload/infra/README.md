# Terraform Infrastructure — `04_handbook_rag_aws_workload/infra`

> **Application:** Northstar Cloud Handbook Assistant (`04_handbook_rag_aws_workload`)  
> **Region:** `us-east-1` · **IaC Identity:** non-root `admin` CLI profile · **Runtime Identity:** `northstar-handbook-04-workload-role`

This directory defines idempotent Terraform infrastructure supporting both:

1. **AWS ECS Fargate Workload** — containerized Python/Gradio app running in private subnets behind an ALB, assuming `northstar-handbook-04-workload-role` automatically as its ECS Task Role.
2. **Local PyCharm / CLI Development** — authenticating via `genai-local-dev` (`genai-local-dev-group` + `northstar-handbook-local-dev-policy`) and assuming `northstar-handbook-04-workload-role` via temporary STS credentials.

---

## 1. Terraform Files Overview

| File | Responsibility | Key Resources & Configuration |
| :--- | :--- | :--- |
| **`versions.tf`** | Provider constraints & tags | Requires Terraform `>= 1.6.0` and `hashicorp/aws >= 6.64.0`; applies default tags (`Project`, `ManagedBy`, `Environment`). |
| **`variables.tf`** | Parameterization | Centralizes `aws_region`, `aws_account_id`, `project_prefix`, `allowed_cidr`, Bedrock model IDs, `desired_count`, and `workload_assume_role_principals`. |
| **`terraform.tfvars.example`** | Variable template | Safe-to-commit template copied to gitignored `terraform.tfvars`. |
| **`iam.tf`** | Segregated IAM roles | Creates:<br>• `northstar-handbook-04-workload-role` — ECS Task Role + local `sts:AssumeRole` trust; `bedrock:Retrieve` scoped to the exact `04` KB ARN + `bedrock:InvokeModel` on Nova Micro & Nova Lite.<br>• `northstar-handbook-04-ecs-execution-role` — `AmazonECSTaskExecutionRolePolicy` for ECR pulls & CloudWatch logs.<br>• `northstar-handbook-04-kb-service-role` — `bedrock.amazonaws.com` trust with `aws:SourceAccount` & `aws:SourceArn` confused-deputy conditions; S3 read + Titan Embed V2 invoke. |
| **`storage_kb.tf`** | Storage & Bedrock KB | Creates `northstar-handbook-04-kb-<account_id>` (`force_destroy = true`, public access blocked), uploads `*.md` from `var.handbook_local_dir`, and provisions the Managed KB (`MANAGED` + `CUSTOM` embedding `amazon.titan-embed-text-v2:0`, 1024 dims) and S3 connector (`MANAGED_KNOWLEDGE_BASE_CONNECTOR` with `bucketName`, `bucketOwnerAccountId`, and `inclusionPrefixes = ["handbook/"]`). |
| **`alb_network.tf`** | Multi-AZ VPC & ALB | Dedicated VPC (`10.40.0.0/16`) across 2 AZs with public subnets (ALB + NAT Gateway), private subnets (ECS tasks), chained Security Groups (`allowed_cidr` → ALB `:80` → ECS `:7860`), and ALB target group (`target_type = "ip"`). |
| **`ecs_fargate.tf`** | Registry, logs & compute | ECR repository (`force_delete = true`, keep last 5 images), CloudWatch log group (`/ecs/northstar-handbook-04`), ECS cluster, Fargate task definition (`awsvpc`, `X86_64`), and ECS service (`desired_count = 0` initially). |
| **`outputs.tf`** | Handoff outputs | Exports `s3_bucket_name`, `knowledge_base_id`, `data_source_id`, `workload_role_arn`, `ecs_execution_role_arn`, `kb_service_role_arn`, `ecr_repository_url`, `cloudwatch_log_group`, and `alb_url`. |

---

## 2. Order of Execution

Run all Terraform commands from **`04_handbook_rag_aws_workload/infra/`** using your **non-root `admin`** AWS CLI profile.

### Step 1 — Prepare `terraform.tfvars` (Gitignored)
Copy the template and replace all placeholders:
```bash
cp terraform.tfvars.example terraform.tfvars
```
Update these values in `terraform.tfvars`:
* `aws_account_id` — your 12-digit AWS account ID
* `allowed_cidr` — your **public** IPv4 address with `/32` (find it via `curl -s https://checkip.amazonaws.com` — do *not* use a private `192.168.x.x` LAN IP)
* `workload_assume_role_principals` — `["arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev"]`

### Step 2 — Verify Active Non-Root `admin` Identity
```bash
# Cygwin / Git Bash
export AWS_PROFILE=admin
aws sts get-caller-identity
```
```powershell
# PowerShell
$env:AWS_PROFILE = "admin"
aws sts get-caller-identity
```
Confirm the returned ARN is a non-root IAM admin identity (never `:root`).

### Step 3 — Initialize, Format, Validate & Plan (Dry Run)
```bash
terraform init
terraform fmt -check -diff
terraform validate

# Check your current public IP still matches allowed_cidr in terraform.tfvars
echo "Current IP: $(curl -s https://checkip.amazonaws.com)/32" && grep allowed_cidr terraform.tfvars

# Dry-run and save the exact reviewed plan to a binary file (recommended)
terraform plan -var-file="terraform.tfvars" -out=tfplan
```
Verify the plan includes 4 `aws_s3_object.handbook_docs` uploads, the `MANAGED` Bedrock KB + S3 connector, 3 IAM roles, VPC/ALB, ECR, and ECS service (`desired_count = 0`).

#### Inspecting a Saved `tfplan` File
`tfplan` is a **binary** file (gitignored via `.gitignore`)—opening it in a text editor or running `cat tfplan` displays raw binary characters. Always inspect it with `terraform show`:
```bash
# Human-readable view of the saved plan
terraform show tfplan

# Optional: JSON format (for automation / policy checks)
terraform show -json tfplan
```
> **Tip:** Generate a fresh `tfplan` right before applying (if your public IP, `.tf` files, or AWS state change later, an older `tfplan` becomes stale). If you are only dry-running and not applying right away, clean it up with `rm -f tfplan`.

### Step 4 — Apply, Clean Up Plan File & Verify Idempotency
```bash
# Apply the exact saved plan from Step 3 (runs immediately without a second yes/no prompt)
terraform apply tfplan

# Remove the temporary binary plan file once applied
rm -f tfplan

# Verify idempotency (should report: No changes. Your infrastructure matches the configuration.)
terraform plan -var-file="terraform.tfvars"

# Capture handoff outputs (knowledge_base_id, data_source_id, workload_role_arn, ecr_repository_url, alb_url)
terraform output
```
*(Alternative for quick interactive sandbox runs: `terraform apply -var-file="terraform.tfvars"` recalculates a fresh plan and waits for you to type `yes`.)*

> **Cost Note:** Once `terraform apply` runs, the **NAT Gateway** (~$0.045/hr) and **ALB** (~$0.0225/hr) begin billing even while `desired_count = 0`. Run **Step 8 (`terraform destroy`)** when you finish your testing window.

### Step 5 — Trigger Bedrock Knowledge Base Ingestion Sync
Using `knowledge_base_id` and `data_source_id` from `terraform output`:
```bash
aws bedrock-agent start-ingestion-job \
  --knowledge-base-id <KNOWLEDGE_BASE_ID> \
  --data-source-id <DATA_SOURCE_ID> \
  --region us-east-1 \
  --profile admin
```
Confirm the job reaches status `COMPLETE` before querying the Knowledge Base.

### Step 6 — Configure Local `genai-local-dev` Role Assumption (PyCharm / `pytest`)
1. Confirm `northstar-handbook-local-dev-policy` (attached to `genai-local-dev-group` with `genai-local-dev`) permits `sts:AssumeRole` on `arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role`.
2. Confirm `workload_assume_role_principals` in `terraform.tfvars` includes `arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev`.
3. Add a role-assumption profile to `~/.aws/config`:
   ```ini
   [profile northstar-04-workload]
   region = us-east-1
   source_profile = genai-dev
   role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role
   ```
4. Verify temporary STS assumption:
   ```bash
   aws sts get-caller-identity --profile northstar-04-workload
   ```

### Step 7 — Scale ECS Fargate (After Building & Pushing Docker Image to ECR)
Once the container image is pushed to `<ECR_REPO_URL>:latest` (see [`../README.md`](../README.md) and [`../DESIGN.md`](../DESIGN.md)):
```bash
terraform apply -var-file="terraform.tfvars" -var="desired_count=1"
```

### Step 8 — Zero-Cost Teardown
When testing is finished, remove all `04_*` AWS resources in reverse dependency order:
```bash
terraform destroy -var-file="terraform.tfvars"
```

---

## 3. Related Documentation

* [`../README.md`](../README.md) — End-to-end standalone runbook (infra, local STS + Gradio UI, tests, Docker/ECR/ECS, teardown)
* [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) — 6-step end-to-end project roadmap
* [`../DESIGN.md`](../DESIGN.md) — HLD/LLD diagrams, end-to-end flows, Docker/ECR commands, and cost breakdown
* [`../documents/terraform_bedrock_troubleshooting_lessons_learned.md`](../documents/terraform_bedrock_troubleshooting_lessons_learned.md) — Common Terraform, Bedrock KB & Cygwin issues and fixes
* [`../documents/terraform_iac_concepts_and_components_guide.md`](../documents/terraform_iac_concepts_and_components_guide.md) — Terraform concepts, Java/Spring Boot mental model, state diagram & component map
* [`../documents/terraform_windows_setup_and_cli_guide.md`](../documents/terraform_windows_setup_and_cli_guide.md) — Windows 11 installation (`winget`/PATH), `fmt`/`validate` walkthrough & CLI cheatsheet
* [`../documents/iam_roles_permissions_confused_deputy_guide.md`](../documents/iam_roles_permissions_confused_deputy_guide.md) — Visual IAM roles, permissions, and confused-deputy protection guide
