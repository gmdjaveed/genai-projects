resource "aws_s3_bucket" "handbook" {
  bucket        = "${var.project_prefix}-kb-${local.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "handbook" {
  bucket = aws_s3_bucket.handbook.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "handbook_docs" {
  for_each = fileset("${path.module}/${var.handbook_local_dir}", "*.md")

  bucket       = aws_s3_bucket.handbook.id
  key          = "${var.handbook_s3_prefix}/${each.value}"
  source       = "${path.module}/${var.handbook_local_dir}/${each.value}"
  etag         = filemd5("${path.module}/${var.handbook_local_dir}/${each.value}")
  content_type = "text/markdown; charset=utf-8"

  depends_on = [aws_s3_bucket_public_access_block.handbook]
}

# resource "aws_bedrockagent_knowledge_base" "handbook" {
#   name        = "${var.project_prefix}-kb"
#   description = "Isolated Bedrock Knowledge Base for ${var.project_prefix} Northstar Cloud handbook"
#   role_arn    = aws_iam_role.kb_service.arn
#
#   knowledge_base_configuration {
#     type = "MANAGED"
#     managed_knowledge_base_configuration {
#       embedding_model_arn = "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.embedding_model_id}"
#     }
#   }
#
#   depends_on = [
#     aws_iam_role_policy.kb_service,
#     aws_s3_object.handbook_docs
#   ]
# }

#test
resource "aws_bedrockagent_knowledge_base" "handbook" {
  name = "${var.project_prefix}-kb"
  # description = "Northstar Cloud employee handbook RAG knowledge base"
  description = "Isolated Bedrock Knowledge Base for ${var.project_prefix} Northstar Cloud handbook"
  role_arn    = aws_iam_role.kb_service.arn

  knowledge_base_configuration {
    type = "MANAGED"

    managed_knowledge_base_configuration {
      # Check the exact attributes supported by your installed aws provider schema
    }
  }
}

# resource "aws_bedrockagent_data_source" "handbook_s3" {
#   name              = "${var.project_prefix}-s3-source"
#   knowledge_base_id = aws_bedrockagent_knowledge_base.handbook.id
#   data_source_type  = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
#
#   data_source_configuration {
#     type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
#     managed_knowledge_base_connector_configuration {
#       connector_type = "S3"
#       connector_parameters {
#         s3 {
#           bucket_arn         = aws_s3_bucket.handbook.arn
#           inclusion_prefixes = ["${var.handbook_s3_prefix}/"]
#         }
#       }
#     }
#   }
# }

resource "aws_bedrockagent_data_source" "handbook_s3" {
  knowledge_base_id = aws_bedrockagent_knowledge_base.handbook.id
  name              = "${var.project_prefix}-s3-source"

  data_source_configuration {
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      connector_parameters = jsonencode({
        type    = "S3"
        version = "1"
        connectionConfiguration = {
          bucketArn = aws_s3_bucket.handbook.arn
          # Add prefix/filter fields here if your AWS API version requires them
        }
      })
    }
  }

  depends_on = [aws_s3_object.handbook_docs]
}