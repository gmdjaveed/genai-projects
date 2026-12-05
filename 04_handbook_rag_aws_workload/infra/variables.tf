variable "aws_region" {
  description = "AWS region where all 04_handbook_rag_aws_workload resources are created."
  type        = string
  default     = "us-east-1"
}

variable "aws_account_id" {
  description = "12-digit AWS account ID used for constructing resource ARNs and unique names."
  type        = string
  default     = "<AWS_ACCOUNT_ID>"
}

variable "project_prefix" {
  description = "Unique prefix for isolating all 04_handbook_rag_aws_workload resources."
  type        = string
  default     = "northstar-handbook-04"
}

variable "allowed_cidr" {
  description = "CIDR block allowed to reach the internet-facing ALB on port 80 (e.g., <YOUR_PUBLIC_IP>/32)."
  type        = string
  default     = "<YOUR_PUBLIC_IP>/32"
}

variable "vpc_cidr" {
  description = "CIDR block for the dedicated workload VPC."
  type        = string
  default     = "10.40.0.0/16"
}

variable "handbook_s3_prefix" {
  description = "S3 key prefix where Northstar Cloud Markdown handbook files are stored."
  type        = string
  default     = "handbook"
}

variable "handbook_local_dir" {
  description = "Relative path from infra/ to the Northstar Cloud Markdown documents."
  type        = string
  default     = "../data/northstar_handbook"
}

variable "embedding_model_id" {
  description = "Bedrock embedding model ID used by the Knowledge Base."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "foundation_model_id" {
  description = "Bedrock foundation model ID used for grounded answer generation."
  type        = string
  default     = "amazon.nova-micro-v1:0"
}

variable "judge_model_id" {
  description = "Bedrock model ID used for low-cost LLM-as-a-Judge evaluation."
  type        = string
  default     = "amazon.nova-lite-v1:0"
}

variable "bedrock_num_results" {
  description = "Default number of retrieved chunks returned by Bedrock Knowledge Base retrieve."
  type        = number
  default     = 5
}

variable "container_port" {
  description = "Port on which the Gradio application listens inside the Fargate container."
  type        = number
  default     = 7860
}

variable "task_cpu" {
  description = "Fargate task CPU units (512 = 0.5 vCPU)."
  type        = string
  default     = "512"
}

variable "task_memory" {
  description = "Fargate task memory in MiB (1024 = 1 GB)."
  type        = string
  default     = "1024"
}

variable "desired_count" {
  description = "Desired number of running ECS Fargate tasks (set to 0 initially until image is pushed to ECR)."
  type        = number
  default     = 0
}

variable "log_retention_days" {
  description = "CloudWatch log group retention period in days."
  type        = number
  default     = 7
}

variable "workload_assume_role_principals" {
  description = "IAM principal ARNs (such as genai-local-dev user ARN) allowed to assume the workload role locally via STS."
  type        = list(string)
  default     = []
}