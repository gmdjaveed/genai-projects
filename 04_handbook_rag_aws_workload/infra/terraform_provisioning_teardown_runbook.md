# Terraform Infrastructure — `04_handbook_rag_aws_workload/infra`

This directory defines idempotent Terraform infrastructure for the **Northstar Cloud Handbook Assistant (`04_handbook_rag_aws_workload`)** in `us-east-1`:

- **IAM (`iam.tf`):** Segregates `northstar-handbook-04-workload-role` (runtime Bedrock retrieval & Nova Micro/Nova Lite invocation), `northstar-handbook-04-ecs-execution-role` (ECR image pull + CloudWatch `awslogs` shipping), and `northstar-handbook-04-kb-service-role` (S3 read + Titan embedding invocation).
- **Storage & Bedrock KB (`storage_kb.tf`):** Creates an isolated S3 bucket with `force_destroy = true`, uploads `data/northstar_handbook/*.md`, and provisions a Bedrock Managed Knowledge Base (`MANAGED` with `CUSTOM` embedding `amazon.titan-embed-text-v2:0`, 1024 dimensions) and S3 connector data source (`MANAGED_KNOWLEDGE_BASE_CONNECTOR` using `bucketName`, `bucketOwnerAccountId`, and `inclusionPrefixes = ["handbook/"]`).
- **VPC & ALB (`alb_network.tf`):** Creates a dedicated VPC across two Availability Zones with public subnets (ALB + NAT Gateway) and private subnets (ECS Fargate tasks), chained Security Groups, and an ALB target group (`target_type = "ip"`).
- **ECS Fargate (`ecs_fargate.tf`):** Creates an ECR repository (`force_delete = true`), CloudWatch log group, ECS cluster, Fargate task definition (`awsvpc`, `X86_64`), and ECS service.

## Usage (with `admin` Provisioning Profile)

```bash
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your account ID and public IP CIDR (<YOUR_PUBLIC_IP>/32)

terraform init
terraform plan -var-file="terraform.tfvars"
terraform apply -var-file="terraform.tfvars"
```

## Zero-Cost Teardown

```bash
terraform destroy -var-file="terraform.tfvars"
```
