data "aws_caller_identity" "current" {}

locals {
  account_id = var.aws_account_id != "<AWS_ACCOUNT_ID>" ? var.aws_account_id : data.aws_caller_identity.current.account_id
}

# 1. Dedicated Runtime Workload Role (used by ECS Fargate Task Role and local STS AssumeRole from PyCharm)
resource "aws_iam_role" "workload" {
  name = "${var.project_prefix}-workload-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid    = "AllowEcsTasksAssumeRole"
          Effect = "Allow"
          Principal = {
            Service = "ecs-tasks.amazonaws.com"
          }
          Action = "sts:AssumeRole"
        }
      ],
      length(var.workload_assume_role_principals) > 0 ? [
        {
          Sid    = "AllowLocalDevPrincipalsAssumeRole"
          Effect = "Allow"
          Principal = {
            AWS = var.workload_assume_role_principals
          }
          Action = "sts:AssumeRole"
        }
      ] : []
    )
  })
}

resource "aws_iam_role_policy" "workload" {
  name = "${var.project_prefix}-workload-policy"
  role = aws_iam_role.workload.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "BedrockKbRetrieveScoped"
        Effect = "Allow"
        Action = [
          "bedrock:Retrieve"
        ]
        Resource = aws_bedrockagent_knowledge_base.handbook.arn
      },
      {
        Sid    = "BedrockRuntimeModelsScoped"
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream"
        ]
        Resource = [
          "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.foundation_model_id}",
          "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.judge_model_id}"
        ]
      }
    ]
  })
}

# 2. ECS Task Execution Role (used by Fargate platform agent to pull ECR images & ship awslogs)
resource "aws_iam_role" "ecs_execution" {
  name = "${var.project_prefix}-ecs-execution-role"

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

# 3. Bedrock Knowledge Base Service Role (used by Bedrock to read S3 docs & invoke embeddings)
resource "aws_iam_role" "kb_service" {
  name = "${var.project_prefix}-kb-service-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowBedrockAssumeRole"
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
