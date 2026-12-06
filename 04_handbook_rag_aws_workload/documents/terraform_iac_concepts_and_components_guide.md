# Terraform Infrastructure as Code (IaC) — Concepts & Project Component Guide

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)  
> **Purpose:** A beginner-friendly reference explaining core Terraform concepts (mapped to Java/Spring Boot equivalents), state & idempotency, every AWS resource provisioned in `04_handbook_rag_aws_workload/infra/`, and common troubleshooting tips.  
> **Companion Guides:** See [`terraform_windows_setup_and_cli_guide.md`](./terraform_windows_setup_and_cli_guide.md) for Windows 11 installation & CLI cheatsheet, and [`../infra/README.md`](../infra/README.md) for the exact step-by-step execution and teardown runbook.

---

## 1. What Is Terraform & Why Use It?

**Terraform** is an open-source **Infrastructure as Code (IaC)** tool by HashiCorp. Instead of clicking through the AWS Management Console or writing fragile imperative shell scripts (`aws iam create-role ...`, `aws s3api create-bucket ...`), you describe your desired AWS infrastructure in human-readable `.tf` files using **HCL** (*HashiCorp Configuration Language*).

### Key Advantages for This Project

1. **Declarative ("What", Not "How"):** You declare the end state you want (e.g., *"an S3 bucket with public access blocked and 4 handbook `.md` files uploaded"*). Terraform figures out the creation order and API calls automatically.
2. **Idempotency:** Re-running `terraform apply` when resources already exist does **not** fail with `EntityAlreadyExists` errors or create duplicates. Terraform compares `.tf` files against its state file and prints `No changes. Your infrastructure matches the configuration.` if everything already matches.
3. **Single-Place Parameterization:** All environment-specific values (`<AWS_ACCOUNT_ID>`, `us-east-1`, `<PROJECT_PREFIX>`, `<ALLOWED_CIDR>`) live in `variables.tf` / `terraform.tfvars` rather than scattered across scripts.
4. **Clean, Zero-Cost Teardown (`terraform destroy`):** When your testing window ends, one command tears down every resource in reverse dependency order (ECS Service $\rightarrow$ ALB $\rightarrow$ NAT Gateway $\rightarrow$ Bedrock KB $\rightarrow$ S3 $\rightarrow$ IAM Roles) so ongoing AWS bills return to **`$0`**.

---

## 2. Core Terraform Building Blocks (Java / Spring Boot Mental Model)

If you are coming from Java and Spring Boot, every HCL block maps cleanly to familiar application concepts:

| Terraform Block / File | Purpose in HCL | Java / Spring Boot Equivalent |
| :--- | :--- | :--- |
| **`terraform { required_providers }`** (`versions.tf`) | Declares the AWS provider plugin (`hashicorp/aws`) and minimum version constraints. | Like `<dependencies>` in `pom.xml` or `build.gradle`. |
| **`provider "aws"`** (`versions.tf`) | Configures which AWS Region (`us-east-1`) and CLI profile (`admin`) Terraform uses to make API calls. | Like configuring an AWS SDK client bean or `DataSource`. |
| **`variable "..."`** (`variables.tf`) | Defines typed input parameters (`string`, `number`, `bool`) with descriptions and safe defaults. | Like `@Value("${...}")` property declarations in `application.yml`. |
| **`terraform.tfvars`** *(gitignored)* | Supplies your concrete environment values (account ID, your workstation public IP CIDR, prefix) in one file. | Like a local `application-local.yml` excluded from Git. |
| **`locals { ... }`** | Defines internal computed constants (standard tags, role names, ARNs) reused across `.tf` files. | Like `private static final` constants in a `@Configuration` class. |
| **`data "..."`** | Queries **existing** AWS information without creating or modifying anything (e.g., `aws_caller_identity`, `aws_availability_zones`). | Like a read-only `GET` lookup or `repository.findById(...)`. |
| **`resource "..."`** | Creates, updates, and destroys an actual AWS resource (IAM role, S3 bucket, ALB, ECS service). | Like a managed Spring Bean with full lifecycle (`@PostConstruct` + `@PreDestroy`). |
| **`output "..."`** (`outputs.tf`) | Prints important values after `terraform apply` (new KB ID, ALB DNS URL, ECR repo URL, Workload Role ARN). | Like startup log lines printing active server endpoints and IDs. |

---

## 3. How Terraform State (`terraform.tfstate`) & Idempotency Work

When you run `terraform apply`, Terraform writes a JSON file named **`terraform.tfstate`** inside `infra/` mapping each HCL `resource` address (e.g., `aws_iam_role.workload`) to the real AWS resource ID/ARN.

```text
  [Your .tf Files]  +  [terraform.tfstate]  +  [Live AWS Account]
         │                      │                       │
         └──────────────────────┼───────────────────────┘
                                ▼
                   `terraform plan / apply`
                     • Missing in AWS?   ──► + Create
                     • Matches desired?  ──► = No-op (Idempotent!)
                     • Config changed?   ──► ~ Update in-place (or -/+ Replace)
                     • `terraform destroy` ──► - Destroy in dependency order
```

### Important State & Git Hygiene Rules

* **Never commit `terraform.tfstate`, `terraform.tfstate.backup`, `crash.log`, `.terraform/`, or `terraform.tfvars` to Git.** They contain account-specific metadata and local plugin binaries.
* **Keep `terraform.tfvars.example` in Git** with safe placeholders (`<AWS_ACCOUNT_ID>`, `<YOUR_PUBLIC_IP>/32`) so anyone cloning the repo knows what values to supply.
* **Run Terraform with a non-root `admin` CLI profile:** Provisioning IAM roles, VPCs, ALBs, Bedrock Knowledge Bases, and ECS clusters requires administrative permissions (`iam:CreateRole`, `iam:PassRole`, `ec2:*`, `ecs:*`, `bedrock:*`), whereas the running app uses the scoped `northstar-handbook-04-workload-role`.

---

## 4. The 4-Command Daily Terraform Workflow

All Terraform commands run inside `04_handbook_rag_aws_workload/infra/` using your non-root `admin` AWS profile (see [`../infra/README.md`](../infra/README.md) for the complete 8-step order of execution including KB sync and local STS setup):

```bash
# 1. Initialize working directory & download the AWS provider plugin (run once)
terraform init

# 2. Preview all planned additions, updates, or deletions (safe dry-run)
terraform plan -var-file="terraform.tfvars"

# 3. Provision or update AWS infrastructure idempotently
terraform apply -var-file="terraform.tfvars"

# 4. Tear down ALL managed 04_* AWS resources when done testing ($0 ongoing cost)
terraform destroy -var-file="terraform.tfvars"
```

> **Tip on Checking Idempotency:** Immediately after step 3 (`terraform apply`) finishes, run `terraform plan -var-file="terraform.tfvars"` again. Seeing **`No changes. Your infrastructure matches the configuration.`** proves your IaC configuration is cleanly idempotent.

---

## 5. Complete Map of Terraform Components Used in `04_handbook_rag_aws_workload`

Our `infra/` directory organizes resources into clean, single-responsibility files:

### A. Core Setup & Parameterization (`versions.tf`, `variables.tf`, `outputs.tf`)

| Terraform Block | Purpose in `04_handbook_rag_aws_workload` |
| :--- | :--- |
| `terraform` & `provider "aws"` | Requires Terraform `>= 1.6.0` and `hashicorp/aws >= 6.64.0` (for Managed KB + Managed S3 Connector support) and targets `var.aws_region` (`us-east-1`) with default `Project`, `ManagedBy = "Terraform"`, and `Environment = "sandbox"` tags. |
| `data "aws_caller_identity" "current"` | Dynamically reads your active AWS Account ID so ARNs don't need hardcoded numbers. |
| `data "aws_availability_zones" "available"` | Discovers two active Availability Zones in `us-east-1` for multi-AZ ALB and ECS subnets. |
| `output` blocks | Exports `knowledge_base_id`, `data_source_id`, `s3_bucket_name`, `workload_role_arn`, `ecs_execution_role_arn`, `kb_service_role_arn`, `ecr_repository_url`, `cloudwatch_log_group`, and `alb_url`. |

### B. IAM Roles & Least-Privilege Policies (`iam.tf`)

*(For visual flow diagrams and confused-deputy details, see [`iam_roles_permissions_confused_deputy_guide.md`](./iam_roles_permissions_confused_deputy_guide.md).)*

| Terraform Resource | AWS Resource Created | Role & Least-Privilege Scope |
| :--- | :--- | :--- |
| `aws_iam_role.workload` & `aws_iam_role_policy.workload` | `northstar-handbook-04-workload-role` | **Application Runtime Role** (ECS Task Role + local `sts:AssumeRole` for `var.workload_assume_role_principals`). Grants `bedrock:Retrieve` scoped to the exact `04` KB ARN (`aws_bedrockagent_knowledge_base.handbook.arn`) and `bedrock:InvokeModel` on `amazon.nova-micro-v1:0` and `amazon.nova-lite-v1:0`. |
| `aws_iam_role.ecs_execution` & `aws_iam_role_policy_attachment.ecs_execution_managed` | `northstar-handbook-04-ecs-execution-role` | **ECS Platform Agent Role** (`AmazonECSTaskExecutionRolePolicy`). Pulls Docker images from ECR and writes container logs to CloudWatch. |
| `aws_iam_role.kb_service` & `aws_iam_role_policy.kb_service` | `northstar-handbook-04-kb-service-role` | **Bedrock KB Ingestion Role** (`bedrock.amazonaws.com` trust hardened with `aws:SourceAccount` & `aws:SourceArn` confused-deputy conditions). Reads `handbook/*.md` from the `04_*` S3 bucket and invokes `amazon.titan-embed-text-v2:0`. |

### C. Storage & Isolated Bedrock Knowledge Base (`storage_kb.tf`)

| Terraform Resource | AWS Resource Created | Purpose |
| :--- | :--- | :--- |
| `aws_s3_bucket.handbook` | `northstar-handbook-04-kb-<account_id>` | Dedicated S3 bucket for `04_*` handbook docs (`force_destroy = true` so `terraform destroy` empties and deletes it cleanly). |
| `aws_s3_bucket_public_access_block.handbook` | S3 Public Access Block | Blocks all public ACLs and bucket policies. |
| `aws_s3_object.handbook_docs` | `handbook/01_*.md` .. `04_*.md` | Declaratively uploads all Markdown files from `data/northstar_handbook/` using `for_each` and `etag = filemd5(...)` so edits are detected automatically. |
| `aws_bedrockagent_knowledge_base.handbook` | `northstar-handbook-04-kb` | Creates an isolated Bedrock **Managed Knowledge Base** (`type = "MANAGED"`) configured with `embedding_model_type = "CUSTOM"` using `amazon.titan-embed-text-v2:0` (1024 dimensions) and `kb_service` role. |
| `aws_bedrockagent_data_source.handbook_s3` | `northstar-handbook-04-s3-source` | Connects the `s3://<bucket>/handbook/` prefix via `MANAGED_KNOWLEDGE_BASE_CONNECTOR` (`bucketName`, `bucketOwnerAccountId`, `aclEnabled = false`, `inclusionPrefixes = ["handbook/"]`, `maxFileSizeInMegaBytes = "500"`). |

### D. Production-Style VPC Networking & Application Load Balancer (`alb_network.tf`)

| Terraform Resource | AWS Resource Created | Purpose |
| :--- | :--- | :--- |
| `aws_vpc`, `aws_subnet` (2 public + 2 private) | Dedicated VPC (`10.40.0.0/16`) across 2 AZs | Isolates public load-balancer entry points from private Fargate container tasks. |
| `aws_internet_gateway`, `aws_eip`, `aws_nat_gateway`, `aws_route_table` | Internet & NAT routing | Allows inbound HTTP to the public ALB while letting private Fargate tasks reach ECR, CloudWatch, and Bedrock outbound. |
| `aws_security_group.alb` | ALB Security Group | Allows inbound HTTP `:80` **only** from `var.allowed_cidr` (your workstation public IP) during testing. |
| `aws_security_group.ecs_tasks` | ECS Task Security Group | Allows inbound `:7860` **only** from `aws_security_group.alb` (security group chaining). |
| `aws_lb`, `aws_lb_target_group`, `aws_lb_listener` | Application Load Balancer | Exposes a stable DNS endpoint on `:80`, checks health on `/`, and forwards traffic to ECS tasks on `:7860`. |

### E. Container Registry, Logs & ECS Fargate (`ecs_fargate.tf`)

| Terraform Resource | AWS Resource Created | Purpose |
| :--- | :--- | :--- |
| `aws_ecr_repository.app` & `aws_ecr_lifecycle_policy.app` | Private ECR Repository | Stores Docker images (`force_delete = true` for clean teardown; retains last 5 images). |
| `aws_cloudwatch_log_group.app` | `/ecs/northstar-handbook-04` | Captures container `stdout`/`stderr` logs with a 7-day retention window. |
| `aws_ecs_cluster.main` | `northstar-handbook-04-cluster` | Serverless ECS Fargate cluster. |
| `aws_ecs_task_definition.app` | `northstar-handbook-04-task` | Configures `X86_64`, `0.5 vCPU`, `1 GB RAM`, port `7860`, non-secret env vars (`AWS_REGION`, `BEDROCK_KB_ID`, `BEDROCK_MODEL_ID`, `BEDROCK_JUDGE_MODEL_ID`, `BEDROCK_NUM_RESULTS`, `APP_HOST=0.0.0.0`, `APP_PORT=7860`), Execution Role, and Workload Task Role. |
| `aws_ecs_service.app` | `northstar-handbook-04-service` | Runs `var.desired_count` Fargate tasks in private subnets and registers them with the ALB Target Group. |

---

## 6. Quick Troubleshooting Cheatsheet for Terraform

* **`AccessDenied` during `terraform plan/apply`:** Check `aws sts get-caller-identity`—ensure you are using your non-root `admin` provisioning profile, not the runtime `workload` role.
* **`EntityAlreadyExists` on first apply:** Happens only if a resource with the exact same name was created manually outside Terraform; either choose a fresh `project_prefix` in `terraform.tfvars` or import the existing resource (`terraform import`).
* **ECS Service hangs waiting for steady state on initial `apply`:** Before the Docker image is pushed to ECR, keep `desired_count = 0` on the initial infrastructure `apply`, push your Docker image to ECR, and then set `desired_count = 1` and run `terraform apply`.
* **S3 or ECR fails to delete during `terraform destroy`:** Ensure `force_destroy = true` (S3) and `force_delete = true` (ECR) are enabled in `storage_kb.tf` and `ecs_fargate.tf` so non-empty buckets/repos delete cleanly.
