output "s3_bucket_name" {
  description = "Isolated 05_* S3 bucket storing Northstar Cloud handbook Markdown files."
  value       = aws_s3_bucket.handbook.bucket
}

output "knowledge_base_id" {
  description = "Dedicated 05_* Managed Bedrock Knowledge Base ID (set as BEDROCK_KB_ID in .env)."
  value       = aws_bedrockagent_knowledge_base.handbook.id
}

output "data_source_id" {
  description = "Dedicated 05_* Managed Bedrock Knowledge Base S3 Data Source ID (for start-ingestion-job)."
  value       = aws_bedrockagent_data_source.handbook_s3.data_source_id
}

output "agentcore_memory_id" {
  description = "AgentCore Memory ID (STM + USER_PREFERENCE + SEMANTIC LTM; set as AGENTCORE_MEMORY_ID in .env)."
  value       = aws_bedrockagentcore_memory.ops.id
}

output "agentcore_gateway_id" {
  description = "AgentCore MCP Gateway ID."
  value       = aws_bedrockagentcore_gateway.ops.gateway_id
}

output "agentcore_gateway_url" {
  description = "AgentCore MCP Gateway URL (SigV4 AWS_IAM; set as AGENTCORE_GATEWAY_URL in .env)."
  value       = aws_bedrockagentcore_gateway.ops.gateway_url
}

output "employee_lambda_arn" {
  description = "ARN of the read-only get_employee_record Lambda backing the MCP Gateway."
  value       = aws_lambda_function.get_employee_record.arn
}

output "agent_ecr_repository_url" {
  description = "ECR repository URL for Container 1 (Dockerfile.agent, linux/arm64)."
  value       = aws_ecr_repository.agent.repository_url
}

output "ui_ecr_repository_url" {
  description = "ECR repository URL for Container 2 (Dockerfile.ui, linux/amd64)."
  value       = aws_ecr_repository.ui.repository_url
}

output "agent_runtime_arn" {
  description = "AgentCore Runtime ARN (populated in Pass 2 when deploy_agent_runtime = true)."
  value       = var.deploy_agent_runtime ? aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_arn : null
}

output "agent_runtime_endpoint_name" {
  description = "AgentCore Runtime Endpoint name (populated in Pass 2)."
  value       = var.deploy_agent_runtime ? aws_bedrockagentcore_agent_runtime_endpoint.ops[0].name : null
}

output "dynamodb_tables" {
  description = "Map of all 5 operational DynamoDB table names in us-east-1."
  value = {
    employees       = aws_dynamodb_table.employees.name
    pto_requests    = aws_dynamodb_table.pto_requests.name
    expense_claims  = aws_dynamodb_table.expense_claims.name
    pending_actions = aws_dynamodb_table.pending_actions.name
    audit_log       = aws_dynamodb_table.audit_log.name
  }
}

output "workload_role_arn" {
  description = "Local STS AssumeRole target ARN for PyCharm/CLI profile [northstar-05-workload]."
  value       = aws_iam_role.workload.arn
}

output "runtime_role_arn" {
  description = "AgentCore Runtime IAM execution role ARN."
  value       = aws_iam_role.runtime.arn
}

output "kb_service_role_arn" {
  description = "Bedrock Knowledge Base service role ARN."
  value       = aws_iam_role.kb_service.arn
}

output "waf_web_acl_arn" {
  description = "AWS WAFv2 Regional Web ACL ARN protecting the ALB."
  value       = var.enable_waf ? aws_wafv2_web_acl.alb[0].arn : null
}

output "alb_url" {
  description = "ALB DNS URL."
  value       = "http://${aws_lb.main.dns_name}"
}

output "app_url" {
  description = "Primary application URL (HTTPS custom domain when configured, otherwise ALB HTTP URL)."
  value       = local.enable_custom_domain ? "https://${local.full_domain_name}" : "http://${aws_lb.main.dns_name}"
}
