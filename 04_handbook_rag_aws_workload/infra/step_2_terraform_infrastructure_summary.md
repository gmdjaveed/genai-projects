# Step 2 Summary — Terraform Infrastructure (`04_handbook_rag_aws_workload/infra/`)

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** Reference summary of all modular Terraform files under `04_handbook_rag_aws_workload/infra/`, local PyCharm `AssumeRole` integration with `genai-local-dev`, provisioning steps with a non-root admin profile, and zero-cost teardown commands.

## 1. Summary of Terraform Files

| File Path | Module Role | Key Resources & Highlights |
| :--- | :--- | :--- |
| **`infra/versions.tf`** | Provider & Terraform version constraints | Sets Terraform (`>= 1.6.0`) and `hashicorp/aws` (`>= 6.64.0`) provider constraints and default tags (`Project = var.project_prefix`, `ManagedBy = "Terraform"`, `Environment = "sandbox"`). |
| **`infra/variables.tf`** | Centralized configuration & placeholders | Parameterizes `aws_region`, `aws_account_id`, `project_prefix` (`northstar-handbook-04`), `allowed_cidr`, Bedrock model IDs, `desired_count`, and `workload_assume_role_principals`. |
| **`infra/terraform.tfvars.example`** | Environment variable template | Safe-to-commit template copied to gitignored `terraform.tfvars` before running `terraform plan` / `apply` / `destroy`. |
| **`infra/iam.tf`** | Segregated IAM roles & least-privilege policies | Provisions:<br>1. `northstar-handbook-04-workload-role` (ECS task role + local `sts:AssumeRole` trust for `var.workload_assume_role_principals` such as `genai-local-dev`)<br>2. `northstar-handbook-04-ecs-execution-role` (ECR pull + CloudWatch `awslogs`)<br>3. `northstar-handbook-04-kb-service-role` (S3 read + Bedrock embeddings) |
| **`infra/storage_kb.tf`** | Isolated S3 bucket & Bedrock KB | Creates `northstar-handbook-04-kb-<account_id>`, uploads `*.md` docs from `var.handbook_local_dir`, and defines the Managed Knowledge Base (`MANAGED` with `CUSTOM` embedding `amazon.titan-embed-text-v2:0`, 1024 dimensions) and S3 connector data source (`MANAGED_KNOWLEDGE_BASE_CONNECTOR` using `bucketName`, `bucketOwnerAccountId`, and `inclusionPrefixes = ["handbook/"]`). |
| **`infra/alb_network.tf`** | Multi-AZ VPC, Security Groups & ALB | Creates VPC (`10.40.0.0/16`) across 2 AZs with public subnets (ALB + NAT Gateway), private subnets (ECS tasks), chained Security Groups, and an ALB target group (`target_type = "ip"`). |
| **`infra/ecs_fargate.tf`** | Container registry, logs & serverless compute | Creates ECR repository (`force_delete = true`), CloudWatch log group, ECS cluster, Fargate task definition (`awsvpc`, `X86_64`), and ECS service. |
| **`infra/outputs.tf`** | CLI & application handoff outputs | Exports S3 bucket name, Knowledge Base ID, data source ID, IAM role ARNs (`workload_role_arn`, `ecs_execution_role_arn`, `kb_service_role_arn`), ECR URL, log group, and ALB URL. |
| **`infra/README.md`** | Provisioning, role assumption & teardown runbook | Quickstart commands for `terraform fmt`, `validate`, `plan`, `apply`, and `destroy`. |

## 2. Usage (with Non-Root Admin Provisioning Profile)

Before provisioning resources in `us-east-1`, verify you are authenticated as a non-root IAM admin identity (such as `admin1`, not `:root`), prepare `terraform.tfvars`, and run validation and planning inside `infra/`:

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
cp terraform.tfvars.example terraform.tfvars
# Update <AWS_ACCOUNT_ID>, <YOUR_PUBLIC_IP>/32, and workload_assume_role_principals in terraform.tfvars

export AWS_PROFILE=admin
aws sts get-caller-identity

terraform init
terraform fmt
terraform validate
terraform plan -var-file="terraform.tfvars"
terraform apply -var-file="terraform.tfvars"
```
