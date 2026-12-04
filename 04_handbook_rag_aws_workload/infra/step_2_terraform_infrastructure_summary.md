# Step 2 Summary — Terraform Infrastructure (`04_handbook_rag_aws_workload/infra/`)

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** Concise reference summary of all modular Terraform files created under `04_handbook_rag_aws_workload/infra/`, what AWS resources each module provisions, and pre-apply validation commands.

## 1. Summary of Created Terraform Files

| File Path | Module Role | Key Resources & Highlights |
| :--- | :--- | :--- |
| **`infra/versions.tf`** | Provider & Terraform version constraints | Requires Terraform `>= 1.5.0` and `hashicorp/aws ~> 5.80`; configures default resource tags (`Project`, `ManagedBy = "Terraform"`, `Environment = "sandbox"`). |
| **`infra/variables.tf`** | Centralized configuration & placeholders | Single-place parameterization for `aws_region` (`us-east-1`), `aws_account_id` (`<AWS_ACCOUNT_ID>`), `project_prefix` (`northstar-handbook-04`), `allowed_cidr` (`<YOUR_PUBLIC_IP>/32`), Bedrock model IDs, and `desired_count`. |
| **`infra/terraform.tfvars.example`** | Environment variable template | Safe-to-commit template copied to gitignored `terraform.tfvars` before running `terraform plan` / `apply` / `destroy`. |
| **`infra/iam.tf`** | Segregated IAM roles & least-privilege policies | Provisions three distinct roles:<br>1. `northstar-handbook-04-workload-role` (runtime `bedrock:Retrieve` on `04_*` KB + `bedrock:InvokeModel` on Nova Micro & Nova Lite)<br>2. `northstar-handbook-04-ecs-execution-role` (Fargate platform agent ECR pull + CloudWatch `awslogs` shipping)<br>3. `northstar-handbook-04-kb-service-role` (Bedrock KB S3 read + Titan Text Embeddings V2 invocation) |
| **`infra/storage_kb.tf`** | Isolated S3 document bucket & Bedrock KB | Creates `northstar-handbook-04-kb-<account_id>` (`force_destroy = true`, public access blocked), uploads `data/northstar_handbook/*.md`, and provisions a Bedrock Managed Knowledge Base (`MANAGED`) and S3 connector data source (`MANAGED_KNOWLEDGE_BASE_CONNECTOR`). |
| **`infra/alb_network.tf`** | Multi-AZ VPC, Security Groups & ALB | Provisions a dedicated VPC (`10.40.0.0/16`) across 2 AZs with public subnets (ALB + NAT Gateway) and private subnets (ECS Fargate tasks), chained Security Groups (ALB allows `:80` from `allowed_cidr`; ECS tasks allow `:7860` exclusively from the ALB SG), and an ALB Target Group (`target_type = "ip"`, health check `/`). |
| **`infra/ecs_fargate.tf`** | Container registry, logs & serverless compute | Creates ECR repository (`force_delete = true`, scan on push, lifecycle policy keeping last 5 images), CloudWatch log group (`/ecs/northstar-handbook-04`), ECS Cluster, Fargate Task Definition (`awsvpc`, `X86_64`, `0.5 vCPU` / `1 GB`), and ECS Service. |
| **`infra/outputs.tf`** | CLI & application handoff outputs | Exports `s3_bucket_name`, `knowledge_base_id`, `data_source_id`, `workload_role_arn`, `ecs_execution_role_arn`, `kb_service_role_arn`, `ecr_repository_url`, `cloudwatch_log_group`, and `alb_url`. |
| **`infra/README.md`** | Provisioning & zero-cost teardown runbook | Quickstart CLI commands for `terraform init`, `plan`, `apply`, and `terraform destroy` using the `admin` profile. |

## 2. Pre-Apply Validation & Provisioning Reminder

Before provisioning resources in `us-east-1`, validate your local configuration using your `admin` profile:

```bash
cd 04_handbook_rag_aws_workload/infra
cp terraform.tfvars.example terraform.tfvars
# Update <AWS_ACCOUNT_ID> and <YOUR_PUBLIC_IP>/32 inside terraform.tfvars

terraform init
terraform validate
terraform plan -var-file="terraform.tfvars"
```

> **Note:** Because `MANAGED_KNOWLEDGE_BASE_CONNECTOR` schemas can vary slightly across AWS provider and Bedrock versions, running `terraform validate` and `terraform plan` first verifies provider compatibility before creating live resources.