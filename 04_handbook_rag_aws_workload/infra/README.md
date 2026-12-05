# Terraform Infrastructure — `04_handbook_rag_aws_workload/infra`

This directory defines idempotent Terraform infrastructure for the **Northstar Cloud Handbook Assistant (`04_handbook_rag_aws_workload`)** in `us-east-1`, supporting both:
1. **AWS ECS Fargate Workload** running with task role `northstar-handbook-04-workload-role`.
2. **Local PyCharm / CLI Development** authenticating via `genai-local-dev` (`genai-local-dev-group` + `northstar-handbook-local-dev-policy`) and assuming `northstar-handbook-04-workload-role` via STS `AssumeRole`.

## Modules

- **IAM (`iam.tf`):** Provisions `northstar-handbook-04-workload-role` (with trust policy for `ecs-tasks.amazonaws.com` and `var.workload_assume_role_principals`, plus scoped Bedrock retrieve/invoke permissions), `northstar-handbook-04-ecs-execution-role`, and `northstar-handbook-04-kb-service-role`.
- **Storage & Bedrock KB (`storage_kb.tf`):** Creates `northstar-handbook-04-kb-<account_id>` (`force_destroy = true`, public access blocked), uploads `*.md` files from `var.handbook_local_dir`, and defines the Bedrock Managed Knowledge Base (`MANAGED` with `CUSTOM` embedding `amazon.titan-embed-text-v2:0`, 1024 dimensions) and S3 connector data source (`MANAGED_KNOWLEDGE_BASE_CONNECTOR` using `bucketName`, `bucketOwnerAccountId`, and `inclusionPrefixes = ["handbook/"]`).
- **VPC & ALB (`alb_network.tf`):** Provisions a dedicated VPC (`10.40.0.0/16`) across two Availability Zones with public subnets (ALB + NAT Gateway), private subnets (ECS Fargate tasks), chained Security Groups, and an ALB target group (`target_type = "ip"`).
- **ECS Fargate (`ecs_fargate.tf`):** Provisions an ECR repository (`force_delete = true`), CloudWatch log group, ECS cluster, Fargate task definition (`awsvpc`, `X86_64`), and ECS service.

## Local `genai-local-dev` Role Assumption Setup

1. Ensure `northstar-handbook-local-dev-policy` (attached to `genai-local-dev-group` with `genai-local-dev`) permits `sts:AssumeRole` on `arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role`.
2. Set `workload_assume_role_principals = ["arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev"]` in `terraform.tfvars`.
3. Configure a role profile in `~/.aws/config` pointing to `source_profile = genai-dev` and `role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role`, then verify with:
   ```bash
   aws sts get-caller-identity --profile <your-role-profile>
   ```
