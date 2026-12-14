# Container 1 (Dockerfile.agent) ECR + AgentCore Memory (STM + 2 LTM strategies) + Conditional AgentCore Runtime

resource "aws_ecr_repository" "agent" {
  name                 = "${var.project_prefix}-agent"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "agent" {
  repository = aws_ecr_repository.agent.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep last 5 ARM64 agent container images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 5
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

# AgentCore Memory (underscores only: ^[a-zA-Z][a-zA-Z0-9_]{0,47}$)
resource "aws_bedrockagentcore_memory" "ops" {
  name                  = "${local.agentcore_name_prefix}_memory"
  description           = "Short-term session memory + long-term user preferences and semantic facts for ${var.project_prefix}"
  event_expiry_duration = 30
}

resource "aws_bedrockagentcore_memory_strategy" "user_preference" {
  name        = "${local.agentcore_name_prefix}_user_prefs"
  memory_id   = aws_bedrockagentcore_memory.ops.id
  type        = "USER_PREFERENCE"
  description = "Extracts employee communication and operational preferences across sessions"

  namespace_templates = [
    "/preferences/{actorId}/"
  ]
}

resource "aws_bedrockagentcore_memory_strategy" "semantic" {
  name        = "${local.agentcore_name_prefix}_semantic_facts"
  memory_id   = aws_bedrockagentcore_memory.ops.id
  type        = "SEMANTIC"
  description = "Extracts durable employee context and project/team facts across sessions"

  namespace_templates = [
    "/facts/{actorId}/"
  ]
}

# Pass 2: Activate AgentCore Runtime after pushing linux/arm64 Dockerfile.agent image to ECR
resource "aws_bedrockagentcore_agent_runtime" "ops" {
  count = var.deploy_agent_runtime ? 1 : 0

  agent_runtime_name = "${local.agentcore_name_prefix}_agent"
  description        = "Northstar Cloud HR & Expense Operations Strands Agent (BedrockAgentCoreApp on ARM64)"
  role_arn           = aws_iam_role.runtime.arn
  platform_version   = "V2"

  agent_runtime_artifact {
    container_configuration {
      container_uri = "${aws_ecr_repository.agent.repository_url}:${var.agent_image_tag}"
    }
  }

  network_configuration {
    network_mode = "PUBLIC"
  }

  protocol_configuration {
    server_protocol = "HTTP"
  }

  lifecycle_configuration {
    idle_runtime_session_timeout = 900
    max_lifetime                 = 3600
  }

  environment_variables = {
    APP_MODE                    = "aws"
    AWS_REGION                  = var.aws_region
    BEDROCK_MODEL_ID            = var.foundation_model_id
    BEDROCK_KB_ID               = aws_bedrockagent_knowledge_base.handbook.id
    BEDROCK_NUM_RESULTS         = tostring(var.bedrock_num_results)
    AGENTCORE_MEMORY_ID         = aws_bedrockagentcore_memory.ops.id
    AGENTCORE_GATEWAY_URL       = aws_bedrockagentcore_gateway.ops.gateway_url
    DDB_EMPLOYEES_TABLE         = aws_dynamodb_table.employees.name
    DDB_PTO_REQUESTS_TABLE      = aws_dynamodb_table.pto_requests.name
    DDB_EXPENSE_CLAIMS_TABLE    = aws_dynamodb_table.expense_claims.name
    DDB_PENDING_ACTIONS_TABLE   = aws_dynamodb_table.pending_actions.name
    DDB_AUDIT_LOG_TABLE         = aws_dynamodb_table.audit_log.name
    MAX_AGENT_STEPS             = "6"
    AGENT_OBSERVABILITY_ENABLED = "true"
  }

  depends_on = [
    aws_iam_role_policy.runtime,
    aws_bedrockagentcore_gateway_target.employee_record,
    aws_bedrockagentcore_memory_strategy.user_preference,
    aws_bedrockagentcore_memory_strategy.semantic
  ]
}

resource "aws_bedrockagentcore_agent_runtime_endpoint" "ops" {
  count = var.deploy_agent_runtime ? 1 : 0

  name                  = "${local.agentcore_name_prefix}_endpoint"
  agent_runtime_id      = aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_id
  agent_runtime_version = aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_version
  description           = "Active endpoint for Northstar Cloud Ops Agent"
}
