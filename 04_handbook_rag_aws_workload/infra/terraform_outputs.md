output "s3_bucket_name" {
  description = "S3 bucket name storing the Northstar Cloud handbook documents."
  value       = aws_s3_bucket.handbook.bucket
}

output "knowledge_base_id" {
  description = "Bedrock Knowledge Base ID for 04_handbook_rag_aws_workload."
  value       = aws_bedrockagent_knowledge_base.handbook.id
}

output "data_source_id" {
  description = "Bedrock Knowledge Base S3 data source ID."
  value       = aws_bedrockagent_data_source.handbook_s3.data_source_id
}

output "workload_role_arn" {
  description = "ARN of the runtime workload IAM role (ECS Task Role and local STS AssumeRole target)."
  value       = aws_iam_role.workload.arn
}

output "ecs_execution_role_arn" {
  description = "ARN of the ECS Task Execution role used by the Fargate platform agent."
  value       = aws_iam_role.ecs_execution.arn
}

output "kb_service_role_arn" {
  description = "ARN of the Bedrock Knowledge Base service role."
  value       = aws_iam_role.kb_service.arn
}

output "ecr_repository_url" {
  description = "ECR repository URL where the Docker container image is pushed."
  value       = aws_ecr_repository.app.repository_url
}

output "cloudwatch_log_group" {
  description = "CloudWatch log group receiving ECS container stdout/stderr logs."
  value       = aws_cloudwatch_log_group.app.name
}

output "alb_url" {
  description = "HTTP endpoint URL for the Application Load Balancer."
  value       = "http://${aws_lb.main.dns_name}"
}