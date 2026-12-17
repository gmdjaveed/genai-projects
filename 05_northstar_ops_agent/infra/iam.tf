data "aws_caller_identity" "current" {}

locals {
  account_id            = var.aws_account_id != "<AWS_ACCOUNT_ID>" ? var.aws_account_id : data.aws_caller_identity.current.account_id
  agentcore_name_prefix = replace(var.project_prefix, "-", "_")

  dynamodb_table_arns = [
    aws_dynamodb_table.employees.arn,
    aws_dynamodb_table.pto_requests.arn,
    aws_dynamodb_table.expense_claims.arn,
    aws_dynamodb_table.pending_actions.arn,
    aws_dynamodb_table.audit_log.arn,
  ]

  bedrock_model_arns = [
    "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.foundation_model_id}",
    "arn:aws:bedrock:*::foundation-model/${var.foundation_model_id}",
    "arn:aws:bedrock:${var.aws_region}:${local.account_id}:inference-profile/us.${var.foundation_model_id}",
  ]

  bedrock_judge_model_arns = [
    "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.judge_model_id}",
    "arn:aws:bedrock:*::foundation-model/${var.judge_model_id}",
    "arn:aws:bedrock:${var.aws_region}:${local.account_id}:inference-profile/us.${var.judge_model_id}",
  ]
}

# -----------------------------------------------------------------------------
# 1. Bedrock Knowledge Base Service Role
# -----------------------------------------------------------------------------
resource "aws_iam_role" "kb_service" {
  name = "${var.project_prefix}-kb-service-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowBedrockKbAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "bedrock.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = local.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:aws:bedrock:${var.aws_region}:${local.account_id}:knowledge-base/*"
          }
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "kb_service" {
  name = "${var.project_prefix}-kb-s3-embeddings-policy"
  role = aws_iam_role.kb_service.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadHandbookS3Bucket"
        Effect = "Allow"
        Action = [
          "s3:ListBucket",
          "s3:GetBucketLocation"
        ]
        Resource = aws_s3_bucket.handbook.arn
      },
      {
        Sid    = "ReadHandbookS3Objects"
        Effect = "Allow"
        Action = [
          "s3:GetObject"
        ]
        Resource = "${aws_s3_bucket.handbook.arn}/${var.handbook_s3_prefix}/*"
      },
      {
        Sid    = "InvokeEmbeddingModel"
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel"
        ]
        Resource = "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.embedding_model_id}"
      }
    ]
  })
}

# -----------------------------------------------------------------------------
# 2. AgentCore Runtime Execution Role (Container 1 microVM)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "runtime" {
  name = "${var.project_prefix}-runtime-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowAgentCoreRuntimeAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "bedrock-agentcore.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = local.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:aws:bedrock-agentcore:${var.aws_region}:${local.account_id}:*"
          }
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "runtime" {
  name = "${var.project_prefix}-runtime-policy"
  role = aws_iam_role.runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "BedrockInvokeNovaLite"
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream"
        ]
        Resource = local.bedrock_model_arns
      },
      {
        Sid    = "BedrockKbRetrieveScoped"
        Effect = "Allow"
        Action = [
          "bedrock:Retrieve"
        ]
        Resource = aws_bedrockagent_knowledge_base.handbook.arn
      },
      {
        Sid    = "AgentCoreGatewayInvokeScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:InvokeGateway"
        ]
        Resource = aws_bedrockagentcore_gateway.ops.gateway_arn
      },
      {
        Sid    = "AgentCoreMemoryDataPlaneScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:CreateEvent",
          "bedrock-agentcore:GetEvent",
          "bedrock-agentcore:ListEvents",
          "bedrock-agentcore:DeleteEvent",
          "bedrock-agentcore:RetrieveMemoryRecords",
          "bedrock-agentcore:ListMemoryRecords",
          "bedrock-agentcore:GetMemoryRecord",
          "bedrock-agentcore:ListSessions",
          "bedrock-agentcore:ListActors",
          "bedrock-agentcore:GetMemory"
        ]
        Resource = aws_bedrockagentcore_memory.ops.arn
      },
      {
        Sid    = "DynamoDbOpsTablesScoped"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:ConditionCheckItem"
        ]
        Resource = local.dynamodb_table_arns
      },
      {
        Sid    = "EcrAuthToken"
        Effect = "Allow"
        Action = [
          "ecr:GetAuthorizationToken"
        ]
        Resource = "*"
      },
      {
        Sid    = "EcrPullAgentImageScoped"
        Effect = "Allow"
        Action = [
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchCheckLayerAvailability"
        ]
        Resource = aws_ecr_repository.agent.arn
      },
      {
        Sid    = "CloudWatchLogsAgentCoreRuntime"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogStreams",
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = [
          "arn:aws:logs:${var.aws_region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*",
          "arn:aws:logs:${var.aws_region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"
        ]
      },
      {
        Sid    = "CloudWatchLogsDescribeGroups"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogGroups"
        ]
        Resource = "arn:aws:logs:${var.aws_region}:${local.account_id}:log-group:*"
      },
      {
        Sid    = "XRayOpenTelemetryExport"
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords",
          "xray:GetSamplingRules",
          "xray:GetSamplingTargets"
        ]
        Resource = "*"
      },
      {
        Sid    = "CloudWatchMetricsAgentCore"
        Effect = "Allow"
        Action = [
          "cloudwatch:PutMetricData"
        ]
        Resource = "*"
        Condition = {
          StringEquals = {
            "cloudwatch:namespace" = "bedrock-agentcore"
          }
        }
      }
    ]
  })
}

# -----------------------------------------------------------------------------
# 3. AgentCore Gateway Service Role (invokes MCP Lambda target only)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "gateway" {
  name = "${var.project_prefix}-gateway-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowAgentCoreGatewayAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "bedrock-agentcore.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = local.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:aws:bedrock-agentcore:${var.aws_region}:${local.account_id}:*"
          }
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "gateway" {
  name = "${var.project_prefix}-gateway-lambda-invoke-policy"
  role = aws_iam_role.gateway.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "InvokeEmployeeRecordLambdaOnly"
        Effect = "Allow"
        Action = [
          "lambda:InvokeFunction"
        ]
        Resource = aws_lambda_function.get_employee_record.arn
      }
    ]
  })
}

# -----------------------------------------------------------------------------
# 4. Lambda Execution Role (read-only GetItem on employees table only)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "lambda" {
  name = "${var.project_prefix}-lambda-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowLambdaAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "lambda" {
  name = "${var.project_prefix}-lambda-policy"
  role = aws_iam_role.lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadEmployeesTableOnly"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem"
        ]
        Resource = aws_dynamodb_table.employees.arn
      },
      {
        Sid    = "LambdaCloudWatchLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "${aws_cloudwatch_log_group.lambda_employee.arn}:*"
      },
      {
        Sid    = "LambdaXRayActiveTracing"
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords"
        ]
        Resource = "*"
      }
    ]
  })
}

# -----------------------------------------------------------------------------
# 5. ECS Fargate UI Task Role (calls AgentCore Runtime + read-only DB Inspector)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "ui_task" {
  name = "${var.project_prefix}-ui-task-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowEcsTasksAssumeUiRole"
        Effect = "Allow"
        Principal = {
          Service = "ecs-tasks.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "ui_task" {
  name = "${var.project_prefix}-ui-task-policy"
  role = aws_iam_role.ui_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "InvokeAgentCoreRuntimeScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:InvokeAgentRuntime",
          "bedrock-agentcore:InvokeAgentRuntimeForUser"
        ]
        Resource = var.deploy_agent_runtime ? [
          aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_arn,
          "${aws_bedrockagentcore_agent_runtime.ops[0].agent_runtime_arn}/*"
          ] : [
          "arn:aws:bedrock-agentcore:${var.aws_region}:${local.account_id}:runtime/${local.agentcore_name_prefix}_*"
        ]
      },
      {
        Sid    = "DynamoDbReadOnlyInspector"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Scan",
          "dynamodb:Query"
        ]
        Resource = local.dynamodb_table_arns
      },
      {
        Sid    = "UiTaskXRayOpenTelemetryExport"
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords",
          "xray:GetSamplingRules",
          "xray:GetSamplingTargets"
        ]
        Resource = "*"
      }
    ]
  })
}

# -----------------------------------------------------------------------------
# 6. ECS Task Execution Role (ECR image pull + awslogs)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "ecs_execution" {
  name = "${var.project_prefix}-ecs-exec-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowEcsAgentAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "ecs-tasks.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "ecs_execution_managed" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# -----------------------------------------------------------------------------
# 7. Local Developer STS Workload Role (PyCharm & pytest -m integration)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "workload" {
  name = "${var.project_prefix}-workload-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = length(var.workload_assume_role_principals) > 0 ? [
      {
        Sid    = "AllowLocalDevAssumeWorkloadRole"
        Effect = "Allow"
        Principal = {
          AWS = var.workload_assume_role_principals
        }
        Action = "sts:AssumeRole"
      }
      ] : [
      {
        Sid    = "AllowAccountRootFallback"
        Effect = "Allow"
        Principal = {
          AWS = ["arn:aws:iam::${local.account_id}:root"]
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "workload" {
  name = "${var.project_prefix}-workload-policy"
  role = aws_iam_role.workload.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "BedrockInvokeAgentAndJudgeModels"
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream"
        ]
        Resource = concat(local.bedrock_model_arns, local.bedrock_judge_model_arns)
      },
      {
        Sid    = "BedrockKbRetrieveScoped"
        Effect = "Allow"
        Action = [
          "bedrock:Retrieve"
        ]
        Resource = aws_bedrockagent_knowledge_base.handbook.arn
      },
      {
        Sid    = "AgentCoreGatewayInvokeScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:InvokeGateway"
        ]
        Resource = aws_bedrockagentcore_gateway.ops.gateway_arn
      },
      {
        Sid    = "AgentCoreMemoryDataPlaneScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:CreateEvent",
          "bedrock-agentcore:GetEvent",
          "bedrock-agentcore:ListEvents",
          "bedrock-agentcore:DeleteEvent",
          "bedrock-agentcore:RetrieveMemoryRecords",
          "bedrock-agentcore:ListMemoryRecords",
          "bedrock-agentcore:GetMemoryRecord",
          "bedrock-agentcore:ListSessions",
          "bedrock-agentcore:ListActors",
          "bedrock-agentcore:GetMemory"
        ]
        Resource = aws_bedrockagentcore_memory.ops.arn
      },
      {
        Sid    = "AgentCoreRuntimeInvokeScoped"
        Effect = "Allow"
        Action = [
          "bedrock-agentcore:InvokeAgentRuntime",
          "bedrock-agentcore:InvokeAgentRuntimeForUser"
        ]
        Resource = [
          "arn:aws:bedrock-agentcore:${var.aws_region}:${local.account_id}:runtime/${local.agentcore_name_prefix}_*"
        ]
      },
      {
        Sid    = "DynamoDbOpsTablesScoped"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:ConditionCheckItem"
        ]
        Resource = local.dynamodb_table_arns
      }
    ]
  })
}
