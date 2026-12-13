variable "aws_region" {
  description = "AWS region where all 05_northstar_ops_agent resources are deployed (single-region)."
  type        = string
  default     = "us-east-1"
}

variable "aws_account_id" {
  description = "12-digit AWS account ID (leave placeholder to resolve dynamically via STS caller identity)."
  type        = string
  default     = "<AWS_ACCOUNT_ID>"
}

variable "project_prefix" {
  description = "Unique prefix isolating all 05_northstar_ops_agent AWS resources."
  type        = string
  default     = "northstar-ops-05"
}

variable "allowed_cidr" {
  description = "CIDR block allowed to reach the internet-facing ALB (0.0.0.0/0 for WAF+login public demo, or <YOUR_PUBLIC_IP>/32)."
  type        = string
  default     = "0.0.0.0/0"
}

variable "vpc_cidr" {
  description = "CIDR block for the dedicated 05_northstar_ops_agent VPC."
  type        = string
  default     = "10.50.0.0/16"
}

variable "handbook_s3_prefix" {
  description = "S3 key prefix where Northstar Cloud Markdown handbook files are stored."
  type        = string
  default     = "handbook"
}

variable "handbook_local_dir" {
  description = "Relative path from infra/ to the Northstar Cloud Markdown handbook directory."
  type        = string
  default     = "../data/northstar_handbook"
}

variable "embedding_model_id" {
  description = "Bedrock embedding model ID used by the Managed Bedrock Knowledge Base."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "foundation_model_id" {
  description = "Bedrock foundation model ID used by the Strands agent."
  type        = string
  default     = "amazon.nova-lite-v1:0"
}

variable "judge_model_id" {
  description = "Bedrock foundation model ID used as optional LLM-as-a-Judge in offline trajectory evals."
  type        = string
  default     = "amazon.nova-pro-v1:0"
}

variable "bedrock_num_results" {
  description = "Default number of passages retrieved from the Managed Bedrock Knowledge Base."
  type        = number
  default     = 3
}

variable "agent_port" {
  description = "HTTP port exposed by BedrockAgentCoreApp inside Container 1 (Dockerfile.agent)."
  type        = number
  default     = 8080
}

variable "ui_port" {
  description = "HTTP port exposed by the Gradio UI inside Container 2 (Dockerfile.ui)."
  type        = number
  default     = 7860
}

variable "ui_task_cpu" {
  description = "ECS Fargate CPU units for the Gradio UI task (512 = 0.5 vCPU)."
  type        = string
  default     = "512"
}

variable "ui_task_memory" {
  description = "ECS Fargate memory in MiB for the Gradio UI task (1024 = 1 GB)."
  type        = string
  default     = "1024"
}

variable "ui_desired_count" {
  description = "Desired number of running ECS Fargate UI tasks (0 in Pass 1 before ECR push, 1 in Pass 2)."
  type        = number
  default     = 0
}

variable "ui_max_capacity" {
  description = "Maximum ECS Fargate UI task count for CPU/Memory (> 80%) Target Tracking Auto Scaling."
  type        = number
  default     = 2
}

variable "deploy_agent_runtime" {
  description = "Set false in Pass 1 (before ARM64 image is pushed to ECR) and true in Pass 2."
  type        = bool
  default     = false
}

variable "agent_image_tag" {
  description = "Container image tag deployed to AgentCore Runtime (linux/arm64)."
  type        = string
  default     = "latest"
}

variable "ui_image_tag" {
  description = "Container image tag deployed to ECS Fargate Gradio UI (linux/amd64)."
  type        = string
  default     = "latest"
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days."
  type        = number
  default     = 7
}

variable "domain_name" {
  description = "Pre-existing Route 53 Public Hosted Zone root domain (e.g., example.com). Leave empty for HTTP-only ALB."
  type        = string
  default     = ""
}

variable "subdomain" {
  description = "Subdomain prefix for the custom HTTPS URL (e.g., ops-agent -> https://ops-agent.<domain_name>)."
  type        = string
  default     = "ops-agent"
}

variable "enable_waf" {
  description = "Attach an AWS WAFv2 Regional Web ACL (IP rate limit + AWS Managed Rules) to the ALB."
  type        = bool
  default     = true
}

variable "waf_rate_limit" {
  description = "Maximum requests per 5-minute window per client IP before WAFv2 blocks (AWS minimum is 100)."
  type        = number
  default     = 100
}

variable "app_demo_users" {
  description = "Comma-separated Gradio persona login credentials (maya:<PW>,marcus:<PW>,priya:<PW>,devon:<PW>,admin:<PW>)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "workload_assume_role_principals" {
  description = "IAM principal ARNs (e.g., genai-local-dev user ARN) permitted to assume the local STS workload role."
  type        = list(string)
  default     = []
}
